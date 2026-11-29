"""Per-file backup (D6, D10, REC-011): taken before any write, verified by sha256, permissions preserved.

Layout: ``<backup root>/<absolute path of the original>`` inside the run directory (the run id is
timestamped), plus ``manifest.jsonl`` with one record per file. The first backup of a path in a run is
never overwritten. Files the user cannot read are copied with sudo through the CommandRunner. In dry run
nothing is written: ``backup()`` returns the record it would create.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from dataclasses import asdict, dataclass
from pathlib import Path

from fai_linop.core.errors import BackupError
from fai_linop.core.log import utc_now
from fai_linop.core.runner import CommandRunner

MANIFEST = "manifest.jsonl"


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
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, copy)  # content + mode + timestamps
        os.chmod(copy, record.mode)
        self._verify_copy(record)
        self._remember(record)
        return record

    def verify(self, record: BackupRecord) -> bool:
        copy = Path(record.copy)
        return copy.is_file() and sha256_file(copy) == record.sha256

    def restore(self, record: BackupRecord) -> None:
        """Put the backed-up bytes and permission bits back (used by rollback, M10)."""
        if not self.verify(record):
            raise BackupError(f"backup of {record.original} is missing or does not verify; not restoring")
        if self.dry_run:
            return
        target = Path(record.original)
        if record.sudo:
            self.runner.run(["cp", "--preserve=timestamps", record.copy, record.original], sudo=True, check=True)
            self.runner.run(["chmod", format(record.mode, "o"), record.original], sudo=True, check=True)
            self.runner.run(["chown", f"{record.uid}:{record.gid}", record.original], sudo=True, check=True)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(record.copy, target)
        os.chmod(target, record.mode)
        if sha256_file(target) != record.sha256:
            raise BackupError(f"restored {target} does not match its backup")

    # ------------------------------------------------------------ helpers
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
        copy.parent.mkdir(parents=True, exist_ok=True)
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
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / MANIFEST).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(asdict(record)) + "\n")

    def _load_manifest(self) -> dict[str, BackupRecord]:
        manifest = self.root / MANIFEST
        records: dict[str, BackupRecord] = {}
        if manifest.exists():
            for line in manifest.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = BackupRecord(**json.loads(line))
                    records.setdefault(rec.original, rec)
        return records
