#!/usr/bin/env python3
"""M11 container integration run (test-only helper, docs/TESTING.md). Drives the real `linop` inside a throw-away
distro container; it holds no product logic — every change is made by `linop` itself through ./setup.sh.

    LINOP_REAL_RUN=1 python3 tests/integration/container_check.py          # every stage, in order
    LINOP_REAL_RUN=1 python3 tests/integration/container_check.py apply    # one stage (CI runs them one by one)

Stages: bootstrap (setup.sh → uv → linop --version) · check (`linop check -v`) · plan (owner profile
profiles/mrfedai.toml, dry run) · apply (REAL apply of tests/integration/container.toml) · again (second apply must
change nothing) · rollback (`linop rollback` of the first apply; files back to the baseline, packages stay — D6) ·
reset (`linop --dry-run reset`: Smart Factory Reset plan only, nothing changed — D19) · catalog (scripts/verify_catalog.py against the real repositories).

Safety: it refuses to run unless LINOP_REAL_RUN=1 is set AND the process is inside a container (/.dockerenv,
/run/.containerenv, /run/systemd/container or $container) AND it is not root (D15: linop refuses root anyway).
Run it as a normal user with password-less sudo inside the container — never on a real machine.
Output (logs, baseline, catalog report) goes to ~/linop-it/ for the CI artifact.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pwd
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PROFILE = REPO / "tests" / "integration" / "container.toml"
OWNER_PROFILE = REPO / "profiles" / "mrfedai.toml"
STAGES = ("bootstrap", "check", "plan", "apply", "again", "rollback", "reset", "catalog")
CONTAINER_MARKERS = ("/.dockerenv", "/run/.containerenv", "/run/systemd/container")
# Files the container profile writes (relative to $HOME); rollback must bring each back to its baseline.
WATCHED = (
    ".config/terminator/config",
    ".zshrc",
    ".config/fontconfig/conf.d/50-linop-fallback.conf",
)
TERMINATOR = (".config/terminator/config", "configs/terminator/config")  # deployed byte-identical (D8)
ZSH_BLOCK = "# >>> linop >>>"


class StageFailed(Exception):
    pass


# ----------------------------------------------------------------- guards (unit tested)
def in_container(root: Path = Path("/"), env: Mapping[str, str] | None = None) -> str:
    """The container marker found, or "" on a real machine."""
    env = os.environ if env is None else env
    for marker in CONTAINER_MARKERS:
        if (root / marker.lstrip("/")).exists():
            return marker
    return f"$container={env['container']}" if env.get("container") else ""


def refusal(env: Mapping[str, str], marker: str, euid: int) -> str:
    """Why this helper must not run here ("" = allowed)."""
    if env.get("LINOP_REAL_RUN") != "1":
        return "LINOP_REAL_RUN=1 is not set: this helper makes REAL changes and only runs inside a CI container"
    if not marker:
        return "not inside a container (no /.dockerenv, /run/.containerenv, /run/systemd/container, $container)"
    if euid == 0:
        return "run it as the container's normal user with sudo, not as root (D15)"
    return ""


# ----------------------------------------------------------------- journal reading (unit tested)
def read_journal(path: Path) -> list[dict]:
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            entries.append(json.loads(line))
    return entries


def runs(state_dir: Path) -> list[tuple[str, list[dict]]]:
    """(run id, journal entries), oldest first (run ids sort by time)."""
    found = []
    runs_dir = state_dir / "runs"
    if runs_dir.is_dir():
        for run in sorted(runs_dir.iterdir()):
            journal = run / "journal.jsonl"
            if journal.is_file():
                found.append((run.name, read_journal(journal)))
    return found


def applied_steps(entries: Sequence[dict]) -> list[str]:
    """Steps a run really carried out (phase apply, completed, not a dry run)."""
    return [f"{e.get('module') or '-'}:{e.get('action') or '-'}" for e in entries
            if e.get("phase") == "apply" and e.get("status") == "completed" and not e.get("dry_run")]


def digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def snapshot(home: Path, login: str) -> dict:
    return {"files": {rel: digest(home / rel) for rel in WATCHED}, "login_shell": login}


def compare(baseline: Mapping, now: Mapping) -> list[str]:
    """Differences between the pre-apply baseline and the state after rollback."""
    problems = []
    for rel, before in baseline["files"].items():
        after = now["files"].get(rel)
        if before != after:
            state = "absent" if before is None else "different content"
            problems.append(f"~/{rel}: expected {state} as before the apply, found "
                            f"{'nothing' if after is None else 'sha256 ' + after[:12]}")
    if baseline["login_shell"] != now["login_shell"]:
        problems.append(f"login shell: expected {baseline['login_shell']}, found {now['login_shell']}")
    return problems


# ----------------------------------------------------------------- runtime
class Harness:
    def __init__(self) -> None:
        self.home = Path(os.environ.get("HOME") or Path.home())
        self.out = self.home / "linop-it"
        self.out.mkdir(parents=True, exist_ok=True)
        state = os.environ.get("XDG_STATE_HOME") or str(self.home / ".local" / "state")
        self.state_dir = Path(state) / "linop"
        self.env = {**os.environ, "COLUMNS": "200", "TERM": "dumb", "PYTHONUTF8": "1"}

    def sh(self, argv: Sequence[str], name: str, *, ok: Sequence[int] = (0,)) -> str:
        """Run one command, stream its output, keep a copy in ~/linop-it/<name>.log."""
        print(f"$ {' '.join(argv)}", flush=True)
        start = time.monotonic()
        proc = subprocess.Popen(argv, cwd=REPO, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace")
        lines = []
        assert proc.stdout is not None
        for line in proc.stdout:
            sys.stdout.write(line)
            lines.append(line)
        code = proc.wait()
        text = "".join(lines)
        (self.out / f"{name}.log").write_text(text, encoding="utf-8")
        print(f"[{name}] exit code {code} after {time.monotonic() - start:.0f} s", flush=True)
        if code not in ok:
            raise StageFailed(f"{' '.join(argv)} exited with {code} (expected {', '.join(map(str, ok))})")
        return text

    def linop(self, *args: str, name: str, ok: Sequence[int] = (0,)) -> str:
        return self.sh([str(REPO / "setup.sh"), *args], name, ok=ok)

    def login_shell(self) -> str:
        return pwd.getpwuid(os.getuid()).pw_shell

    def uv(self) -> str:
        found = shutil.which("uv")
        if found:
            return found
        private = self.home / ".local" / "share" / "linop" / "bootstrap" / "bin" / "uv"
        if private.is_file():
            return str(private)
        raise StageFailed("uv not found: run the bootstrap stage first")

    # ------------------------------------------------------------- stages
    def bootstrap(self) -> None:
        text = self.linop("--version", name="bootstrap")
        if "FAI_LinOP" not in text:
            raise StageFailed("`linop --version` did not print the FAI_LinOP version")

    def check(self) -> None:
        text = self.linop("check", "-v", name="check")
        for needle in ("container",):
            if needle not in text:
                raise StageFailed(f"`linop check` did not report '{needle}'")

    def plan(self) -> None:
        self.linop("--profile", str(OWNER_PROFILE), "plan", "-v", name="plan-owner")
        self.linop("--profile", str(PROFILE), "plan", "-v", name="plan-container")

    def apply(self) -> None:
        baseline = snapshot(self.home, self.login_shell())
        (self.out / "baseline.json").write_text(json.dumps(baseline, indent=2), encoding="utf-8")
        before = {run_id for run_id, _ in runs(self.state_dir)}
        self.linop("--profile", str(PROFILE), "apply", "--yes", name="apply-1")
        new = [(r, e) for r, e in runs(self.state_dir) if r not in before]
        if not new:
            raise StageFailed("the apply left no journal")
        run_id, entries = new[-1]
        steps = applied_steps(entries)
        print(f"apply run {run_id}: {len(steps)} step(s) applied: {', '.join(steps)}")
        if not steps:
            raise StageFailed("the first apply changed nothing (fresh container: packages and files were expected)")
        problems = []
        deployed, source = (self.home / TERMINATOR[0]), (REPO / TERMINATOR[1])
        if digest(deployed) != digest(source):
            problems.append(f"~/{TERMINATOR[0]} is not byte-identical to {TERMINATOR[1]} (D8)")
        zshrc = self.home / ".zshrc"
        if not zshrc.is_file() or ZSH_BLOCK not in zshrc.read_text(encoding="utf-8", errors="replace"):
            problems.append("~/.zshrc has no FAI_LinOP block")
        if not (self.home / ".oh-my-zsh" / "oh-my-zsh.sh").is_file():
            problems.append("~/.oh-my-zsh is not a complete checkout")
        if os.path.basename(self.login_shell()) != "zsh":
            problems.append(f"login shell is {self.login_shell()}, expected zsh")
        if problems:
            raise StageFailed("; ".join(problems))
        (self.out / "apply-run").write_text(run_id, encoding="utf-8")

    def again(self) -> None:
        before = {run_id for run_id, _ in runs(self.state_dir)}
        text = self.linop("--profile", str(PROFILE), "apply", "--yes", name="apply-2")
        new = [(r, e) for r, e in runs(self.state_dir) if r not in before]
        steps = applied_steps(new[-1][1]) if new else []
        if steps or "Nothing to do" not in text:
            raise StageFailed(f"second apply is not a no-op (idempotency): {', '.join(steps) or 'see apply-2.log'}")
        print("second apply: nothing to do (idempotent)")

    def rollback(self) -> None:
        run_file = self.out / "apply-run"
        if not run_file.is_file():
            raise StageFailed("no apply run recorded: run the apply stage first")
        run_id = run_file.read_text(encoding="utf-8").strip()
        text = self.linop("rollback", run_id, "--yes", name="rollback")
        baseline = json.loads((self.out / "baseline.json").read_text(encoding="utf-8"))
        problems = compare(baseline, snapshot(self.home, self.login_shell()))
        if "NOT rolled back" not in text:
            problems.append("rollback did not list the package installs it does not undo (D6)")
        if problems:
            raise StageFailed("; ".join(problems))
        print("rollback: watched files and login shell are back to the baseline; packages stay installed (D6)")

    def reset(self) -> None:
        """Smart Factory Reset as a DRY RUN only (D19): the explicit plan is printed, nothing is deleted."""
        before = snapshot(self.home, self.login_shell())
        text = self.linop("--dry-run", "reset", name="reset-dry")
        if "Dry run" not in text and "nothing to clean" not in text:
            raise StageFailed("reset dry run printed neither its dry-run line nor 'nothing to clean'")
        problems = compare(before, snapshot(self.home, self.login_shell()))
        if problems:
            raise StageFailed("reset dry run changed something: " + "; ".join(problems))
        print("reset dry run: plan shown, nothing changed")

    def catalog(self) -> None:
        report = self.out / "catalog.md"
        self.sh([self.uv(), "run", "--project", str(REPO), "python", "scripts/verify_catalog.py",
                 "--report", str(report)], "catalog")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("stages", nargs="*", metavar="STAGE",
                        help=f"one or more of {', '.join(STAGES)} (default: all, in order)")
    args = parser.parse_args(argv)
    unknown = [s for s in args.stages if s not in STAGES]
    if unknown:
        parser.error(f"unknown stage(s): {', '.join(unknown)} (known: {', '.join(STAGES)})")
    reason = refusal(os.environ, in_container(), os.geteuid())
    if reason:
        print(f"container_check: refused — {reason}", file=sys.stderr)
        return 2
    harness = Harness()
    selected = args.stages or list(STAGES)
    for i, stage in enumerate(selected, 1):
        print(f"\n=== [{i}/{len(selected)}] stage {stage} ===", flush=True)
        try:
            getattr(harness, stage)()
        except StageFailed as exc:
            print(f"=== stage {stage}: FAILED — {exc}", file=sys.stderr, flush=True)
            return 1
        print(f"=== stage {stage}: OK", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
