"""Per-file backup (D6, D10, REC-011): taken before any write, verified by sha256, permissions recorded.

Copies are 0600 in 0700 directories (v4.1.1 301); the original mode / owner live in the record and come back on
restore.

Layout: ``<backup root>/<absolute path of the original>`` inside the run directory (the run id is
timestamped), plus ``manifest.jsonl`` with one record per file. The first backup of a path in a run is
never overwritten. Files the user cannot read are copied with sudo through the CommandRunner. In dry run
nothing is written: ``backup()`` returns the record it would create.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import stat
from dataclasses import asdict, dataclass
from pathlib import Path

from fai_linop.core.errors import BackupError
from fai_linop.core.log import utc_now
from fai_linop.core.runner import CommandRunner
from fai_linop.core.state import PRIVATE_FILE, private_dir, private_open

MANIFEST = "manifest.jsonl"
_LOG = logging.getLogger(__name__)


def _private_copy(original: Path, copy: Path, st: os.stat_result) -> None:
    """Copy the bytes into a new 0600 file (``O_EXCL``: never another user's or an older file) + timestamps.

    The original permission bits live in the record (restore puts them back), not on the copy, so the copy is
    never readable by other users, not even for a moment (v4.1.1 301).
    """
    copy.unlink(missing_ok=True)  # a leftover of an interrupted run (not in the manifest): start clean
    fd = os.open(copy, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), PRIVATE_FILE)
    with os.fdopen(fd, "wb") as out, original.open("rb") as src:
        shutil.copyfileobj(src, out)
    os.utime(copy, ns=(st.st_atime_ns, st.st_mtime_ns))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class BackupRecord:
    original: str
    copy: str
    sha256: str
    mode: int  # permission bits (stat.S_IMODE)
    uid: int
    gid: int
    ts: str
    sudo: bool = False
    dry_run: bool = False


class BackupStore:
    def __init__(self, root: Path, runner: CommandRunner, *, dry_run: bool = False) -> None:
        self.root = root
        self.runner = runner
        self.dry_run = dry_run
        self._records: dict[str, BackupRecord] = self._load_manifest()

    # ------------------------------------------------------------- public
    def copy_path(self, original: Path) -> Path:
        absolute = Path(os.path.abspath(original))
        return self.root / absolute.relative_to(absolute.anchor)

    def records(self) -> list[BackupRecord]:
        return list(self._records.values())

    def get(self, original: Path) -> BackupRecord | None:
        return self._records.get(str(Path(os.path.abspath(original))))

    def backup(self, original: Path) -> BackupRecord:
        """Back up ``original`` once per run and verify the copy; returns the (existing) record."""
        original = Path(os.path.abspath(original))
        existing = self._records.get(str(original))
        if existing is not None:  # the first copy is the one that matters: never overwrite it
            return existing
        if not original.is_file():
            raise BackupError(f"cannot back up {original}: not a regular file")
        copy = self.copy_path(original)
        if not os.access(original, os.R_OK):
            return self._backup_with_sudo(original, copy)
        st = original.stat()
        digest = sha256_file(original)
        record = BackupRecord(
            str(original), str(copy), digest, stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid, utc_now(),
            dry_run=self.dry_run,
        )
        if self.dry_run:
            return record
        private_dir(copy.parent)
        _private_copy(original, copy, st)
        self._verify_copy(record)
        self._remember(record)
        return record

    def problem(self, record: BackupRecord) -> str | None:
        """Why ``record`` cannot be relied on (missing / corrupt copy), or None when it verifies."""
        copy = Path(record.copy)
        if not copy.is_file():
            return f"backup of {record.original} is missing ({record.copy})"
        if sha256_file(copy) != record.sha256:
            return f"backup of {record.original} is corrupt (sha256 of {record.copy} does not match)"
        return None

    def verify(self, record: BackupRecord) -> bool:
        return self.problem(record) is None

    def verify_all(self, records: list[BackupRecord] | None = None) -> list[str]:
        """Every problem of ``records`` (default: all of this run); an empty list = every copy verifies (M10)."""
        found = (self.problem(r) for r in (self.records() if records is None else records))
        return [p for p in found if p]

    def restore(self, record: BackupRecord) -> None:
        """Put the backed-up bytes, permission bits and owner back (rollback, M10).

        A missing or corrupt copy is refused before anything is touched. The bytes go to a temporary file next
        to the target and replace it in one rename only after they verify, so a failure never leaves a half
        restored file.
        """
        reason = self.problem(record)
        if reason is not None:
            raise BackupError(f"{reason}; restore refused")
        if self.dry_run:
            return
        if record.sudo:
            self._restore_with_sudo(record)
            return
        target = Path(record.original)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.linop-restore")
        shutil.copy2(record.copy, tmp)
        os.chmod(tmp, record.mode)
        self._restore_owner(tmp, record)
        if sha256_file(tmp) != record.sha256:
            tmp.unlink(missing_ok=True)
            raise BackupError(f"restored copy of {target} does not match its backup; original left untouched")
        os.replace(tmp, target)

    # ------------------------------------------------------------ helpers
    def _restore_with_sudo(self, record: BackupRecord) -> None:
        tmp = f"{record.original}.linop-restore"
        run = self.runner.run
        run(["install", "-m", format(record.mode, "o"), "-o", str(record.uid), "-g", str(record.gid),
             record.copy, tmp], sudo=True, check=True)
        digest = run(["sha256sum", tmp], sudo=True, mutating=False, check=True).stdout.split()
        if not digest or digest[0] != record.sha256:
            run(["rm", "-f", tmp], sudo=True)
            raise BackupError(f"restored copy of {record.original} does not match its backup; original left untouched")
        run(["mv", "-f", tmp, record.original], sudo=True, check=True)

    def _restore_owner(self, path: Path, record: BackupRecord) -> None:
        st = path.stat()
        if (st.st_uid, st.st_gid) == (record.uid, record.gid):
            return
        try:
            os.chown(path, record.uid, record.gid)
        except PermissionError:  # another user's file: only root may hand it back
            self.runner.run(["chown", f"{record.uid}:{record.gid}", str(path)], sudo=True, check=True)

    def _backup_with_sudo(self, original: Path, copy: Path) -> BackupRecord:
        probe = self.runner.run(["stat", "-c", "%a %u %g", str(original)], sudo=True, mutating=False, check=True)
        mode_s, uid_s, gid_s = probe.stdout.split()
        digest_out = self.runner.run(["sha256sum", str(original)], sudo=True, mutating=False, check=True)
        digest = digest_out.stdout.split()[0]
        record = BackupRecord(
            str(original), str(copy), digest, int(mode_s, 8), int(uid_s), int(gid_s), utc_now(),
            sudo=True, dry_run=self.dry_run,
        )
        if self.dry_run:
            return record
        private_dir(copy.parent)  # owner-only: root's copy is unreachable for others until it is handed over
        # copy as root, then hand the copy to the user so it can be verified and kept readable only by them
        self.runner.run(["cp", "--preserve=timestamps", str(original), str(copy)], sudo=True, check=True)
        self.runner.run(["chown", f"{os.getuid()}:{os.getgid()}", str(copy)], sudo=True, check=True)
        self.runner.run(["chmod", "600", str(copy)], sudo=True, check=True)
        self._verify_copy(record)
        self._remember(record)
        return record

    def _verify_copy(self, record: BackupRecord) -> None:
        if not self.verify(record):
            raise BackupError(f"backup of {record.original} failed sha256 verification")

    def _remember(self, record: BackupRecord) -> None:
        self._records[record.original] = record
        private_dir(self.root)
        with open(self.root / MANIFEST, "a", encoding="utf-8", opener=private_open) as fh:
            fh.write(json.dumps(asdict(record)) + "\n")

    def _load_manifest(self) -> dict[str, BackupRecord]:
        manifest = self.root / MANIFEST
        records: dict[str, BackupRecord] = {}
        if manifest.exists():
            for line in manifest.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try:
                        rec = BackupRecord(**json.loads(line))
                    except (ValueError, TypeError):
                        _LOG.warning("%s: unreadable backup manifest line skipped", manifest)
                        continue
                    records.setdefault(rec.original, rec)
        return records
