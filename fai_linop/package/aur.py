"""AUR helper provider: yay (default) or paru (SYS-035, ArCoN F15).

The helper runs as the normal user and asks for sudo itself (makepkg / pacman); it is never started with sudo
(D15: FAI_LinOP never runs a whole tool as root). Packages are only sent to the AUR when the mapping table says
``aur`` — a name missing from the official repositories is reported, never guessed into the AUR (SYS-040).

PKGBUILD review (the one unavoidable mid-run question, D14 remnant): ``pkgbuild(name)`` prints the PKGBUILD
(``yay -Gp`` / ``paru -Gp``); the installing module shows it and asks ``review_question`` before the install.
The helper's own diff / clean menus are then answered with "None" so the run stays non-interactive.

Helper bootstrap (F15): ``git clone`` of ``yay-bin`` / ``paru-bin`` from the AUR, optionally checked out at a
commit pinned in the profile (``[aur] helper_commit``; no commit is hard-coded because it would go stale), the
PKGBUILD is reviewed, then ``makepkg -si``. The clone lives in FAI_LinOP's state directory, not in the cwd.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from fai_linop.core.module import Action, Question
from fai_linop.core.runner import CommandRunner
from fai_linop.package.base import Impact, PackageInfo, PackageProvider, SearchHit
from fai_linop.package.pacman import PacmanProvider, parse_info, parse_search

HELPERS = ("yay", "paru")
AUR_GIT = "https://aur.archlinux.org/{pkg}.git"


class AurProvider(PackageProvider):
    name = "aur"
    source = "aur"
    families = ("arch",)
    needs_sudo = False  # the helper elevates per command itself

    def __init__(self, runner: CommandRunner, helper: str = "yay") -> None:
        if helper not in HELPERS:
            raise ValueError(f"unknown AUR helper '{helper}' (choose one of {', '.join(HELPERS)})")
        super().__init__(runner)
        self.helper = helper
        self.binary = helper
        self.pacman = PacmanProvider(runner)  # AUR packages live in the local pacman database

    @classmethod
    def detect_helper(cls, runner: CommandRunner, preferred: str = "yay") -> str | None:
        """The preferred helper when installed, else the other one, else None."""
        order = (preferred,) + tuple(h for h in HELPERS if h != preferred)
        return next((h for h in order if runner.which(h)), None)

    # --------------------------------------------------- command builders
    def refresh_argv(self) -> tuple[str, ...]:
        return (self.helper, "-Sya", "--noconfirm")  # AUR metadata only

    def install_argv(self, names: Sequence[str]) -> tuple[str, ...]:
        if self.helper == "paru":
            return ("paru", "-S", "--aur", "--needed", "--noconfirm", "--skipreview", *names)
        return ("yay", "-S", "--aur", "--needed", "--noconfirm", "--answerdiff", "None", "--answerclean", "None",
                "--removemake", *names)

    def remove_argv(self, names: Sequence[str]) -> tuple[str, ...]:
        return self.pacman.remove_argv(names)

    def upgrade_argv(self) -> tuple[str, ...]:
        return (self.helper, "-Sua", "--noconfirm")

    def clean_cache_argv(self, keep: int = 2) -> tuple[str, ...]:
        # The helper's build cache (~/.cache/yay, ~/.cache/paru) is user data: FAI_LinOP does not clean it.
        return ()

    # ------------------------------------------------------------ queries
    def installed(self, names: Sequence[str]) -> set[str]:
        return self.pacman.installed(names)

    def available(self, names: Sequence[str]) -> set[str]:
        if not names:
            return set()
        res = self._query([self.helper, "-Si", "--aur", *names])
        return {i.name for i in parse_info(res.stdout, installed=False)} & set(names)

    def search(self, term: str) -> list[SearchHit]:
        return parse_search(self._query([self.helper, "-Ss", "--aur", term]).stdout)

    def info(self, name: str) -> PackageInfo | None:
        if self.pacman.is_installed(name):
            return self.pacman.info(name)
        found = parse_info(self._query([self.helper, "-Si", "--aur", name]).stdout, installed=False)
        return found[0] if found else None

    def dependency_impact(self, names: Sequence[str]) -> Impact:
        return self.pacman.dependency_impact(names)

    def orphans(self) -> list[str]:
        return self.pacman.orphans()

    # ----------------------------------------------------- PKGBUILD review
    def pkgbuild(self, name: str) -> str:
        """The PKGBUILD text to show before building (read-only download)."""
        res = self._query([self.helper, "-Gp", name])
        return res.stdout if res.ok else ""

    @staticmethod
    def review_question(names: Sequence[str]) -> Question:
        return Question("aur_review_ok", "Build and install from the AUR?", default=False,
                        detail=f"after you reviewed the PKGBUILD of {', '.join(names)}")


def bootstrap_actions(build_root: Path, helper: str = "yay", commit: str = "") -> list[Action]:
    """Build ``<helper>-bin`` from the AUR (F15). Needs the AUR approved as a third-party source (repos.py)."""
    if helper not in HELPERS:
        raise ValueError(f"unknown AUR helper '{helper}'")
    pkg = f"{helper}-bin"
    workdir = build_root / pkg
    actions = [
        Action("aur.prereqs", "Install git and base-devel (needed to build AUR packages)", kind="package",
               reversible=False, needs_network=True, sudo=True,
               argv=("pacman", "-S", "--needed", "--noconfirm", "git", "base-devel")),
        Action("aur.clean-workdir", f"Remove an old {pkg} build directory", argv=("rm", "-rf", str(workdir)),
               reversible=False),
        Action("aur.clone", f"Clone {pkg} from the AUR", needs_network=True, reversible=False,
               argv=("git", "clone", "--", AUR_GIT.format(pkg=pkg), str(workdir))),
    ]
    if commit:
        actions.append(Action("aur.pin", f"Check out the pinned {pkg} commit {commit[:12]}", reversible=False,
                              argv=("git", "-C", str(workdir), "checkout", "--detach", commit)))
    actions.append(Action(
        "aur.build", f"Build and install {pkg} with makepkg (after PKGBUILD review)", kind="package",
        reversible=False, needs_network=True, argv=("env", "-C", str(workdir), "makepkg", "-si", "--noconfirm"),
        details=[f"PKGBUILD: {workdir / 'PKGBUILD'}", "pinned commit: " + (commit or "none (profile [aur] helper_commit)")],
    ))
    return actions
