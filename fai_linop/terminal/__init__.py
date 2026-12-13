"""Terminal and shell modules (M5, F24 / F25, TRM-001…TRM-019) and the helpers they share.

Shared rules (D8, D10, D12, D15, D16, D24):
  * third-party code comes from ONE pinned commit (``SOURCES`` below) by ``git fetch`` of that commit — never a
    moving branch, never ``curl | sh``; the Zsh plugins and powerlevel10k are labelled ONE-WAY (D16), Oh-My-Zsh
    itself is not (K-6: rollback removes the ``~/.oh-my-zsh`` that run created);
  * a user's rc file (``~/.zshrc``, ``~/.bashrc``, fish ``config.fish``, ``kitty.conf``) is only changed inside one
    marked block (``# >>> linop >>>`` … ``# <<< linop <<<``); every byte outside it is kept; diff + backup + journal;
  * ``chsh`` runs only when the login shell differs, one ``sudo`` command (D15), the previous shell is journaled;
  * these modules never import ``desktop/*`` and work without any desktop (D12).
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from getpass import getuser
from pathlib import Path
from typing import Any, ClassVar

from fai_linop.core.errors import PlanError
from fai_linop.core.module import Action, Check, Context, Module, ModuleResult, Plan, Problem, Question
from fai_linop.core.runner import failure_reason
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED
from fai_linop.dotfiles.diff import FileChange, read_bytes
from fai_linop.package.base import run_with_progress
from fai_linop.fonts.manager import (  # noqa: F401 - FileAction / file_action are re-exported for the modules
    FileAction,
    FontSteps,
    StepOutcome,
    apply_actions,
    file_action,
    font_steps,
    package_manager,
    rollback_files,
    unsupported_family,
    verify_files,
)
from fai_linop.require.resolver import home_of

BEGIN = "# >>> linop >>>"
END = "# <<< linop <<<"
ETC_SHELLS = Path("/etc/shells")
SHELLS = ("zsh", "fish", "bash")
CLONE_TIMEOUT = 600.0


# ===================================================================== pinned sources (D16, D24)
@dataclass(frozen=True)
class Source:
    name: str
    url: str
    ref: str  # full commit SHA; "" = not pinned -> reported and skipped
    pinned: str = ""
    themes: dict[str, str] = field(default_factory=dict)

    @property
    def is_pinned(self) -> bool:
        return bool(re.fullmatch(r"[0-9a-f]{40}", self.ref))


_V310 = "2026-09-24, v3.1.0 terminal/actions.py PINS (git ls-remote HEAD); owner verifies before changing"

# The pinned third-party sources (one table, like v3.1.0 PINS). Change a ref only to a verified full commit SHA.
SOURCES: dict[str, Source] = {
    "ohmyzsh": Source("ohmyzsh", "https://github.com/ohmyzsh/ohmyzsh.git",
                      "74965c96098134b192f00084f966b4b02438a739", _V310),
    "zsh-autosuggestions": Source("zsh-autosuggestions", "https://github.com/zsh-users/zsh-autosuggestions.git",
                                  "85919cd1ffa7d2d5412f6d3fe437ebdbeeec4fc5", _V310),
    "zsh-syntax-highlighting": Source("zsh-syntax-highlighting",
                                      "https://github.com/zsh-users/zsh-syntax-highlighting.git",
                                      "0bfcb582e71d3abe604ce67bc0fe5a21f377507e", _V310),
    "powerlevel10k": Source("powerlevel10k", "https://github.com/romkatv/powerlevel10k.git",
                            "d05a1b00f9a61f9578bf9dc19b8451942dde8734", _V310),
    "alacritty-theme": Source(
        "alacritty-theme", "https://github.com/alacritty/alacritty-theme.git",
        "52d05307d64d988e16678f98f876b54592c2777f",
        "2026-11-28, v3.1.0 terminal/actions.py ALACRITTY_THEME_URL (git ls-remote HEAD); theme names verified then",
        {t: f"themes/{t}.toml" for t in ("dracula", "nord", "gruvbox_dark", "tokyo_night", "omni")}),
    # NOT PINNED: the repository holds no verified commit or theme file names for kitty-themes (v3.1.0 used the
    # unpinned `kitty +kitten themes` download). The owner sets ref + themes; until then no Kitty theme is applied.
    "kitty-themes": Source("kitty-themes", "https://github.com/kovidgoyal/kitty-themes.git", "",
                           "not pinned: owner sets a verified commit and the theme files"),
}


def load_sources() -> dict[str, Source]:
    return dict(SOURCES)


@dataclass
class CloneAction(Action):
    """Fetch one pinned commit into ``dest`` (through a temporary folder renamed at the end)."""

    source: Source | None = None
    dest: str = ""


def clone_action(source: Source, dest: Path, *, one_way: bool = False, label: str = "") -> CloneAction:
    return CloneAction(
        id=f"git:{source.name}",
        description=f"Fetch {label or source.name} at pinned commit {source.ref[:12]} into {dest}",
        kind="git",
        reversible=not one_way,
        one_way=one_way,
        needs_network=True,
        details=[f"{source.url} @ {source.ref}", f"pinned: {source.pinned}"],
        source=source,
        dest=str(dest),
    )


def plan_clone(source: Source | None, dest: Path, complete: Callable[[Path], bool], *, one_way: bool = False,
               label: str = "") -> tuple[CloneAction | None, str]:
    """(action, note): nothing when ``dest`` is already complete; never touches a foreign / partial folder."""
    name = label or (source.name if source else "?")
    if complete(dest):
        return None, ""
    if source is None or not source.is_pinned:
        return None, f"{name}: no pinned commit (fai_linop/terminal SOURCES) — skipped, nothing downloaded"
    if dest.exists() or dest.is_symlink():
        return None, f"{name}: {dest} exists but is not a complete checkout — left untouched, move it away and re-run"
    return clone_action(source, dest, one_way=one_way, label=label), ""


def clone_handler(ctx: Context, module_id: str, action: Action) -> StepOutcome:
    """git init + fetch --depth 1 <sha> + checkout FETCH_HEAD in ``.<dest>.linop-tmp``, then rename to ``dest``
    (v3.1.0 ``pinned_clone``): a failed fetch never leaves a half-made ``dest``. Commands only via the runner."""
    assert isinstance(action, CloneAction) and action.source is not None
    src, dest = action.source, Path(action.dest)
    tmp = dest.parent / f".{dest.name}.linop-tmp"
    if not ctx.dry_run:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)
    # the download prints its progress (``--progress``: percent + git's own speed, v4.3.2 K-4) to a bar
    steps = (["git", "init", "-q", str(tmp)],
             ["git", "-C", str(tmp), "fetch", "--progress", "--depth", "1", src.url, src.ref],
             ["git", "-C", str(tmp), "checkout", "-q", "FETCH_HEAD"])
    for argv in steps:
        if "fetch" in argv:
            res = run_with_progress(ctx, argv, label=f"Downloading {src.name}", timeout=CLONE_TIMEOUT)
        else:
            res = ctx.runner.run(argv, timeout=CLONE_TIMEOUT)
        if not res.ok:
            if not ctx.dry_run:
                shutil.rmtree(tmp, ignore_errors=True)
            return StepOutcome(False, f"{' '.join(argv[:4])}… failed ({failure_reason(res, timeout=CLONE_TIMEOUT)})")
    if not ctx.dry_run and tmp.exists():
        try:
            tmp.rename(dest)
        except OSError as exc:  # dest appeared meanwhile, read-only folder…: no half-made dest (v4.1.1 303)
            shutil.rmtree(tmp, ignore_errors=True)
            return StepOutcome(False, f"{dest}: not created — {exc.strerror or exc}")
    ctx.journal.record(module_id, f"{action.id}:checkout", COMPLETED, kind="git", phase="apply", repo=src.url,
                       commit=src.ref, path=str(dest), one_way=action.one_way or None, dry_run=ctx.dry_run or None)
    return StepOutcome(True)


def has_files(path: Path) -> bool:
    """A finished checkout: a folder with something besides ``.git``."""
    return path.is_dir() and any(e.name != ".git" for e in path.iterdir())


# ===================================================================== managed block in a user file
def _decode(data: bytes | None) -> str:
    return "" if data is None else data.decode("utf-8", "surrogateescape")


def _encode(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


def find_block(text: str) -> tuple[int, int] | None:
    """Offsets of the whole managed block (from the BEGIN line to the end of the END line, newline included)."""
    begin = re.search(rf"^{re.escape(BEGIN)}[^\n]*$", text, re.M)
    if begin is None:
        if re.search(rf"^{re.escape(END)}", text, re.M):
            raise PlanError(f"found '{END}' without '{BEGIN}': the managed block is damaged — fix it by hand")
        return None
    end = re.compile(rf"^{re.escape(END)}[^\n]*$", re.M).search(text, begin.end())
    if end is None:
        raise PlanError(f"found '{BEGIN}' without '{END}': the managed block is damaged — fix it by hand")
    stop = end.end() + 1 if text[end.end():end.end() + 1] == "\n" else end.end()
    return begin.start(), stop


def render_block(lines: Sequence[str], owner: str) -> str:
    head = f"# Managed by FAI_LinOP ({owner}). Lines between the markers are rewritten by `linop`; edit outside them."
    return "\n".join([BEGIN, head, *lines, END]) + "\n"


def set_block(text: str, lines: Sequence[str] | None, owner: str, *, before: str | None = None) -> str:
    """``text`` with the managed block replaced, inserted or (``lines=None``) removed. Outside the block nothing
    changes. A new block goes right before the first line matching the regex ``before``, else at the end."""
    span = find_block(text)
    block = "" if lines is None else render_block(lines, owner)
    if span is not None:
        return text[:span[0]] + block + text[span[1]:]
    if lines is None:
        return text
    if before:
        m = re.search(before, text, re.M)
        if m:
            start = text.rfind("\n", 0, m.start()) + 1
            return text[:start] + block + text[start:]
    sep = "" if not text or text.endswith("\n") else "\n"
    return text + sep + block


def block_change(name: str, target: Path, lines: Sequence[str] | None, owner: str, *,
                 before: str | None = None) -> FileChange:
    old = read_bytes(target)
    new = _encode(set_block(_decode(old), lines, owner, before=before))
    return FileChange(name, target, new, old, f"live:~/{_rel(target)}", f"{owner} (managed block)")


def block_lines(target: Path) -> list[str] | None:
    """The body of the managed block in ``target`` (without markers / header), None when there is none."""
    text = _decode(read_bytes(target))
    try:
        span = find_block(text)
    except PlanError:
        return None
    if span is None:
        return None
    return text[span[0]:span[1]].splitlines()[2:-1]


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(home_of()))
    except ValueError:
        return str(path)


# ===================================================================== login shell (chsh)
@dataclass
class ChshAction(Action):
    login: str = ""  # the shell to switch to


def login_shell(ctx: Context) -> str:
    res = ctx.runner.run(["getent", "passwd", getuser()], mutating=False)
    entry = res.stdout.strip().splitlines()[0] if res.ok and res.stdout.strip() else ""
    return entry.split(":")[-1] if entry.count(":") >= 6 else os.environ.get("SHELL", "")


def shell_path(name: str, shells_text: str, found: str | None) -> str | None:
    """The /etc/shells entry for ``name`` (chsh accepts listed paths only); with /usr/sbin merged into /usr/bin
    the PATH hit may be an unlisted alias of a listed path (v3.1.0 finding)."""
    listed = [line.strip() for line in shells_text.splitlines() if line.strip().startswith("/")]
    if found in listed:
        return found
    target = os.path.realpath(found) if found else None
    for entry in listed:
        if os.path.basename(entry) == name and (target is None or os.path.realpath(entry) == target):
            return entry
    return None


def plan_chsh(ctx: Context, shell: str, answers: dict[str, Any]) -> ChshAction | None:
    """chsh only when this shell is the chosen login shell, ``set_default`` is on and it is not already it."""
    if answers.get("name") != shell or not answers.get("set_default"):
        return None
    current = login_shell(ctx)
    if os.path.basename(current) == shell:
        return None
    return ChshAction(id="chsh", description=f"Make {shell} the login shell (chsh; was {current or 'unknown'})",
                      kind="chsh", sudo=True, details=[f"previous: {current or 'unknown'}"], login=shell)


def chsh_handler(ctx: Context, module_id: str, action: Action) -> StepOutcome:
    assert isinstance(action, ChshAction)
    try:
        shells = ETC_SHELLS.read_text(encoding="utf-8")
    except OSError:
        shells = ""
    path = shell_path(action.login, shells, ctx.runner.which(action.login))
    if path is None:
        if not ctx.dry_run:
            return StepOutcome(False, f"{action.login} is not listed in {ETC_SHELLS}: login shell not changed")
        path = f"/usr/bin/{action.login}"  # dry run: the package that lists it is not installed yet
    previous = login_shell(ctx)
    user = getuser()
    res = ctx.runner.run(["chsh", "-s", path, user], sudo=True)
    if res.ok:
        ctx.journal.record(module_id, "login-shell", COMPLETED, kind="setting", phase="apply", user=user,
                           previous=previous, new=path, dry_run=ctx.dry_run or None)
    return StepOutcome(res.ok, "" if res.ok else f"chsh failed ({failure_reason(res)})")


def rollback_login_shell(ctx: Context, entries: Iterable[dict[str, Any]], result: ModuleResult, shell: str) -> None:
    """Put the previous login shell back (journaled by ``chsh_handler``)."""
    for entry in reversed(list(entries)):
        if entry.get("action") != "login-shell" or entry.get("status") != COMPLETED or entry.get("dry_run"):
            continue
        if os.path.basename(str(entry.get("new", ""))) != shell or not entry.get("previous"):
            continue
        res = ctx.runner.run(["chsh", "-s", str(entry["previous"]), str(entry.get("user") or getuser())], sudo=True)
        (result.done if res.ok else result.failed).append("restore:login-shell")
        break


# ===================================================================== module base
@dataclass
class StepPlan:
    """What a module plans before it becomes a Plan: actions in execution order + summary notes."""

    actions: list[Action] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    fonts: FontSteps = field(default_factory=FontSteps)  # this module's own font steps (set by plan() before steps())

    def add(self, action: Action | None, note: str = "") -> None:
        if action is not None:
            self.actions.append(action)
        if note:
            self.notes.append(note)


class TerminalModule(Module):
    """Common lifecycle of the terminal / shell modules: packages through the mapping table (M3), managed files,
    pinned clones, chsh. Subclasses fill ``steps()``; they never depend on a desktop (D12)."""

    menu = "terminal"
    packages: tuple[str, ...] = ()  # logical ids of data/packages.toml
    command: str = ""  # proves the program is installed (verify)
    emulator: ClassVar[str] = ""  # profile terminal.emulator value of an emulator module (choice group "terminal")

    def chosen_answers(self) -> dict[str, Any]:
        if self.choice_group == "terminal":
            return {"emulator": self.emulator}
        if self.choice_group == "shell":
            return {"name": self.command}
        return {}

    def default_answers(self, ctx: Context) -> dict[str, Any]:
        answers = super().default_answers(ctx)
        if self.choice_group == "shell":  # batch: the profile names the login shell
            answers.setdefault("name", ctx.profile.setting("shell", "name"))
        return answers


    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def approved_repos(self, ctx: Context, answers: dict[str, Any]) -> tuple[str, ...]:
        return ()

    def steps(self, ctx: Context, answers: dict[str, Any], out: StepPlan) -> None:
        """Module-specific steps after the package install."""

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        out = StepPlan()
        dotfiles = self.font_dotfiles(ctx, answers)
        fonts = font_steps(ctx, dotfiles) if dotfiles else FontSteps()
        out.fonts = fonts
        ids = list(dict.fromkeys([*self.package_ids(ctx, answers), *fonts.packages]))
        if ids:  # installed packages are skipped by the planner (idempotent)
            pkg = package_manager(ctx).plan_install(ids, approved=self.approved_repos(ctx, answers),
                                                    module_id=self.id)
            out.actions += pkg.actions
            out.notes += pkg.notes
        self.steps(ctx, answers, out)
        out.notes += fonts.notes  # "font JetBrains Mono: package …" in this module's own summary (K-2)
        out.actions += fonts.finish(out.actions)
        return Plan(self.id, out.actions, out.notes)

    def package_ids(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        return list(self.packages)

    def font_dotfiles(self, ctx: Context, answers: dict[str, Any]) -> list[str]:
        """requirements.toml ``dotfile`` values whose fonts this module installs itself (K-2; no desktop needed, D12)."""
        return []

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        result = apply_actions(ctx, self.id, plan.actions, {"git": clone_handler, "chsh": chsh_handler})
        if any(a.kind == "package" for a in plan.actions if a.id in result.done):
            result.messages.append("package installs are not rolled back automatically (D6)")
        return result

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        checks = verify_files(plan)
        if self.command and any(a.kind == "package" for a in plan.actions):
            checks.append(Check(f"command:{self.command}", ctx.runner.which(self.command) is not None))
        for action in plan.actions:
            if isinstance(action, CloneAction):
                checks.append(Check(action.id, has_files(Path(action.dest)), action.dest))
            if isinstance(action, ChshAction):
                checks.append(Check("login-shell", os.path.basename(login_shell(ctx)) == action.login,
                                    login_shell(ctx)))
        return checks

    def removable_clone(self, path: Path) -> bool:
        """Rollback may remove this journaled, reversible checkout (a module narrows it to its fixed paths)."""
        return True

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        result = rollback_files(ctx, self.id, entries)
        shell = self.id.split(".")[-1]
        if shell in SHELLS:
            rollback_login_shell(ctx, entries, result, shell)
        clones = [e for e in entries if e.get("kind") == "git" and e.get("status") == COMPLETED and
                  e.get("module") == self.id and e.get("path") and not e.get("dry_run")]
        removed: list[Path] = []
        # a journaled checkout was created by that run (plan_clone never fetches into an existing folder);
        # reversible ones first, outer before inner: a checkout inside a removed one went with it (no message)
        for entry in sorted(clones, key=lambda e: (bool(e.get("one_way")), len(Path(str(e["path"])).parts))):
            path = Path(str(entry["path"]))
            if any(path.is_relative_to(r) for r in removed):
                continue
            if entry.get("one_way"):
                result.messages.append(f"{path}: third-party checkout is ONE-WAY (D16) — left in place")
            elif path.is_symlink() or not self.removable_clone(path):
                result.messages.append(f"{path}: not removed (not a folder FAI_LinOP may remove)")
            elif path.is_dir() and not ctx.dry_run:
                shutil.rmtree(path)
                removed.append(path)
                result.done.append(f"remove:{path.name}")
        result.messages.append("package installs are not rolled back (D6)")
        if result.done and result.status == SKIPPED:
            result.status = COMPLETED
        if result.failed:
            result.status = FAILED if not result.done else "partial"
        return result


class EmulatorModule(TerminalModule):
    """A terminal emulator: one numbered pick among them (v2.5 "Which terminal emulator do you want?")."""

    choice_group = "terminal"
    choice_prompt = "Which terminal emulator do you want to install / use?"


class ShellModule(TerminalModule):
    """A login shell: one numbered pick among them (v2.5 "Select a shell to configure")."""

    choice_group = "shell"
    choice_prompt = "Which shell do you want to configure?"


def login_questions(ctx: Context, shell: str) -> list[Question]:
    """The login-shell question of a shell module (saved in ``[shell]``); the shell itself is the group pick.
    Not asked when ``shell`` already is the login shell (same test as ``plan_chsh``): the answer could not change
    the plan (D37); the saved ``[shell] set_default`` stays as it is."""
    if os.path.basename(login_shell(ctx)) == shell:
        return []
    return [
        Question("set_default", f"Use {shell} as your shell?", default=ctx.profile.setting("shell", "set_default"),
                 detail=f"new terminals open with {shell}"),
    ]


# ===================================================================== GNOME Terminal (TRM-010)
class GnomeTerminalModule(EmulatorModule):
    """GNOME Terminal as a plain package, no configuration (v2.5 option). It needs no running GNOME (D12)."""

    id = "terminal.gnome_terminal"
    title = "GNOME Terminal"
    choice_hint = "GNOME's own, no extra settings"
    emulator = "gnome-terminal"
    features = ("TRM-010",)
    order = 330
    packages = ("gnome-terminal",)
    command = "gnome-terminal"

    @property
    def profile_section(self) -> str:
        return "terminal"

