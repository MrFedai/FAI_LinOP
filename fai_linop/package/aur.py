"""AUR helper provider: yay (default) or paru (SYS-035, ArCoN F15).

The helper runs as the normal user and asks for sudo itself (makepkg / pacman); it is never started with sudo
(D15: FAI_LinOP never runs a whole tool as root). Packages are only sent to the AUR when the mapping table says
``aur`` — a name missing from the official repositories is reported, never guessed into the AUR (SYS-040).

PKGBUILD review (the one unavoidable mid-run question, D14 remnant; K-201): ``review()`` makes the ``Review`` that
``PackageManager.plan_install`` puts on every AUR step (helper bootstrap and install). The staged flow prints each
``pkgbuild(name)`` (``yay -Gp`` / ``paru -Gp``, or the AUR's plain PKGBUILD over https while no helper is
installed) and then asks ``review_question`` (default no); a "no" leaves the AUR steps out. A batch run
(`linop apply`, `--yes`, `linop resume`) never asks: the AUR steps are left out and reported. Only after that yes
does the helper run, with its own diff / clean menus answered "None" so the build stays non-interactive.

Helper bootstrap (F15): ``git clone`` of ``yay-bin`` / ``paru-bin`` from the AUR, optionally checked out at a
commit pinned in the profile (``[aur] helper_commit``; no commit is hard-coded because it would go stale), then
``makepkg -si`` — every step only after the PKGBUILD review above (the pinned commit's PKGBUILD is the one shown).
The clone lives in FAI_LinOP's state directory, not in the cwd.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import quote

from fai_linop.core.log import Note
from fai_linop.core.module import Action, Question, Review
from fai_linop.core.runner import CommandRunner
from fai_linop.package.base import Impact, PackageInfo, PackageProvider, SearchHit, Step, register_progress
from fai_linop.package.pacman import PacmanProvider, parse_info, parse_progress, parse_search

HELPERS = ("yay", "paru")
# makepkg's stage lines (``==> Making package: yay-bin 12.4.2-1 (…)``): a build has no percent — stage + elapsed;
# the pacman lines the helper passes through keep their counters (parse_progress)
_MAKEPKG_RE = re.compile(r"^==> (Making package|Retrieving sources|Validating source files|Extracting sources|"
                         r"Starting build|Entering fakeroot environment|Installing package)\S*:?\s*(\S*)")
_MAKEPKG_PHASES = {"Making package": "Building", "Retrieving sources": "Downloading sources",
                   "Validating source files": "Checking sources", "Extracting sources": "Extracting",
                   "Starting build": "Building", "Entering fakeroot environment": "Packaging",
                   "Installing package": "Installing"}


def parse_build(line: str) -> Step | None:
    """AUR helper / makepkg output: makepkg stages (no percent), else pacman's counters."""
    found = _MAKEPKG_RE.match(line.strip())
    if found is not None:
        return Step(_MAKEPKG_PHASES[found.group(1)], None, found.group(2))
    return parse_progress(line)


for _program in (*HELPERS, "makepkg"):
    register_progress(_program, parse_build)
AUR_GIT = "https://aur.archlinux.org/{pkg}.git"
AUR_PKGBUILD = "https://aur.archlinux.org/cgit/aur.git/plain/PKGBUILD?h={pkg}"
AUR_PAGE = "https://aur.archlinux.org/packages/{pkg}"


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
    def pkgbuild(self, name: str, commit: str = "") -> str:
        """The PKGBUILD text to show before building (read-only download; "" = could not be read). The helper's
        ``-Gp`` when it is installed; otherwise (helper bootstrap) or for a pinned commit, the AUR's plain file."""
        if self.present() and not commit:
            res = self._query([self.helper, "-Gp", name])
        else:
            url = AUR_PKGBUILD.format(pkg=quote(name, safe="")) + (f"&id={quote(commit, safe='')}" if commit else "")
            res = self._query(["curl", "-fsSL", "--max-time", "30", "--", url])
        return res.stdout if res.ok and res.stdout.strip() else ""

    @staticmethod
    def review_question(names: Sequence[str]) -> Question:
        """K-201: asked right after the PKGBUILDs are printed; default no (short question, D37)."""
        return Question("aur_review_ok", "Build and install from the AUR?", default=False,
                        detail=f"read the PKGBUILD above: {', '.join(names)} build as you, not checked by Arch")

    def review(self, names: Sequence[str], *, bootstrap: str = "", commit: str = "") -> Review:
        """The review for the AUR steps of one plan: ``bootstrap`` (``yay-bin``, at ``commit`` when pinned) first,
        then the packages. The PKGBUILDs are downloaded only when the staged flow asks (never while planning)."""
        builds = list(dict.fromkeys(([bootstrap] if bootstrap else []) + list(names)))

        def texts() -> list[tuple[str, str]]:
            out = []
            for name in builds:
                text = self.pkgbuild(name, commit if name == bootstrap else "")
                out.append((f"PKGBUILD of {name}", text or f"could not be downloaded — read it at "
                                                          f"{AUR_PAGE.format(pkg=name)} before you answer"))
            return out

        # a "no", or a batch run, which never asks: the next staged `linop` run shows the PKGBUILD and asks again
        skipped = Note(f"skipped: the AUR build needs your yes after its PKGBUILD review — {', '.join(builds)}",
                       short=f"skipped: {len(builds)} AUR build(s) need your yes after the PKGBUILD review")
        return Review(self.review_question(builds), texts, skipped=skipped)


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
