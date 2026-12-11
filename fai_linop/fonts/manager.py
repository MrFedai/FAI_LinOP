"""Font manager (TRM-020, TRM-021, TRM-022, CFG-016, TRM-004; ARCHITECTURE §8, D34e, D35).

``FontInspector`` asks fontconfig through the CommandRunner (read-only, ``mutating=False``): installed families
(``fc-list : family``), what a request resolves to (``fc-match``) and glyph coverage (``fc-list '<family>:charset=…'``,
Turkish ç ğ ı İ ö ş ü + a few general Unicode signs).

``FontsModule`` (``fonts.manager``) installs the fonts the selected dotfiles ask for when the distribution packages
them (mapping: data/packages.toml, M3), backs each fallback chain with one installable family when none of it is
present, writes FAI_LinOP's own fontconfig file (``fallback.py``: diff + verified backup + journal, idempotent),
refreshes the cache (``fc-cache``) and verifies with ``fc-match``. Nerd Fonts come in only through the settings that
need them (Kitty, hyprlock, agnoster / powerlevel10k, Starship presets with icons). Nothing is downloaded (D35).

The small "managed steps" helpers at the end (``FileAction``, ``apply_actions``, ``rollback_files``,
``package_manager``) are shared with the terminal / shell modules, which depend on this package (never the reverse).
"""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fai_linop.core.errors import LinopError, UnsupportedSystem
from fai_linop.core.module import Action, Check, Context, Module, ModuleResult, Plan, Problem
from fai_linop.core.profile import Profile, approved_repos
from fai_linop.core.runner import CommandRunner, failure_reason, os_reason
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED, STARTED
from fai_linop.dotfiles.deploy import DeployPlan, sha256, write_changes
from fai_linop.dotfiles.diff import SAME, UPDATE, FileChange, read_bytes
from fai_linop.fonts import fallback
from fai_linop.package import PackageManager
from fai_linop.require.resolver import FONT_CHAINS, Requirement, RequirementTable, Resolver, dotfiles_for_profile, home_of

FONTS_TOML = Path(__file__).resolve().parent.parent / "data" / "fonts.toml"
INSTALL_TIMEOUT = 3600.0
ZSH_THEME_DOTFILE = "generated:zsh theme (agnoster / powerlevel10k)"
STARSHIP_DOTFILE = "generated:starship.toml"


# ===================================================================== data
@dataclass(frozen=True)
class FontData:
    packages: Mapping[str, str]  # chain family -> logical package id
    turkish: str
    unicode: str
    nerd_zsh_themes: tuple[str, ...]
    nerd_starship_presets: tuple[str, ...]

    @classmethod
    def load(cls, path: Path = FONTS_TOML) -> FontData:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
        packages = {name: str(body["package"]) for name, body in data.get("family", {}).items()}
        glyphs = data.get("glyphs", {})
        nerd = data.get("nerd", {})
        return cls(packages, str(glyphs.get("turkish", "")), str(glyphs.get("unicode", "")),
                   tuple(nerd.get("zsh_themes", ())), tuple(nerd.get("starship_presets", ())))

    def package_for(self, family: str) -> str:
        for name, pid in self.packages.items():
            if name.casefold() == family.casefold():
                return pid
        return ""


# ===================================================================== fontconfig queries
def fc_escape(family: str) -> str:
    r"""A family name inside a fontconfig pattern: ``\``, ``-``, ``:`` and ``,`` are escaped."""
    out = family
    for ch in ("\\", "-", ":", ","):
        out = out.replace(ch, "\\" + ch)
    return out


def charset(chars: str) -> str:
    """fontconfig charset value: hex code points separated by spaces (e.g. ``e7 11f 131``)."""
    return " ".join(f"{ord(c):x}" for c in dict.fromkeys(chars))


class FontInspector:
    """Read-only fontconfig queries through the runner (they also run in dry run: the plan must be accurate)."""

    def __init__(self, runner: CommandRunner) -> None:
        self.runner = runner
        self._families: dict[str, str] | None = None  # casefold -> name as fontconfig prints it

    def available(self) -> bool:
        return self.runner.which("fc-list") is not None

    def families(self) -> dict[str, str]:
        if self._families is None:
            found: dict[str, str] = {}
            if self.available():
                res = self.runner.run(["fc-list", ":", "family"], mutating=False)
                if res.ok:
                    for line in res.stdout.splitlines():
                        for name in line.split(","):
                            name = name.strip()
                            if name:
                                found.setdefault(name.casefold(), name)
            self._families = found
        return self._families

    def has(self, family: str) -> bool:
        return family.casefold() in self.families()

    def match(self, family: str) -> str:
        """The family fontconfig really uses for ``family`` ('' when fc-match is missing or fails)."""
        if self.runner.which("fc-match") is None:
            return ""
        res = self.runner.run(["fc-match", "-f", "%{family}", family], mutating=False)
        if not res.ok:
            return ""
        return res.stdout.strip().split(",")[0].strip()

    def missing_glyphs(self, family: str, chars: str) -> list[str]:
        """Characters of ``chars`` the installed ``family`` cannot draw ([] = full coverage or nothing to check)."""
        chars = "".join(dict.fromkeys(chars))
        if not chars or not self.available() or not self.has(family):
            return []
        if self._covers(family, chars):
            return []
        return [c for c in chars if not self._covers(family, c)]

    def _covers(self, family: str, chars: str) -> bool:
        res = self.runner.run(["fc-list", f"{fc_escape(family)}:charset={charset(chars)}", "family"], mutating=False)
        return res.ok and bool(res.stdout.strip())


# ===================================================================== which fonts the profile needs
def wanted_dotfiles(profile: Profile, data: FontData) -> list[str]:
    """The requirements.toml ``dotfile`` values whose fonts this profile needs (D35, Nerd Font only on demand)."""
    dotfiles = dotfiles_for_profile(profile)
    if ZSH_THEME_DOTFILE in dotfiles and profile.setting("shell", "zsh_theme") not in data.nerd_zsh_themes:
        dotfiles.remove(ZSH_THEME_DOTFILE)
    if profile.module_enabled("terminal.starship") and \
            profile.setting("shell", "starship_preset") in data.nerd_starship_presets:
        dotfiles.append(STARSHIP_DOTFILE)
    return dotfiles


def requested_fonts(profile: Profile, data: FontData, table: RequirementTable | None = None) -> list[Requirement]:
    table = table or RequirementTable.load()
    return [r for r in table.for_dotfiles(wanted_dotfiles(profile, data)) if r.kind == "font"]


def aliases_for(requests: Iterable[Requirement], chains: Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
    """``{requested family: profile chain}`` for the fontconfig file (one alias per family)."""
    out: dict[str, list[str]] = {}
    for req in requests:
        out.setdefault(req.name, list(chains.get(req.fallback, ())))
    return out


def chains_of(profile: Profile) -> dict[str, list[str]]:
    return {chain: list(profile.setting("fonts", chain)) for chain in FONT_CHAINS}


# ===================================================================== module
class FontsModule(Module):
    id = "fonts.manager"
    title = "Fonts"
    ask = "Set up fonts"
    summary = "the fonts your terminal, prompt and desktop use; a fallback when one is missing"
    features = ("TRM-020", "TRM-021", "TRM-022", "CFG-016", "TRM-004")
    reversible = True  # the fontconfig file is restored / removed; font packages are never rolled back (D6)
    order = 200
    menu = "personal"

    @property
    def profile_section(self) -> str:
        return "fonts"

    def detect(self, ctx: Context) -> dict[str, Any]:
        insp = FontInspector(ctx.runner)
        return {"fontconfig": insp.available(), "families": sorted(insp.families().values())}

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        problems = unsupported_family(ctx)
        if not problems and not FontInspector(ctx.runner).available():
            problems.append(Problem("fontconfig (fc-list) is not installed: it is installed first", blocking=False))
        return problems

    def nothing_to_do(self, ctx: Context) -> bool:
        """No questions, so an empty plan stays empty whatever is answered: "Fonts: nothing to do", no yes/no (D37)."""
        if any(p.blocking for p in self.validate(ctx, {})):
            return False
        return self.plan(ctx, {}).empty

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        data = FontData.load()
        insp = FontInspector(ctx.runner)
        pm = package_manager(ctx)
        chains = chains_of(ctx.profile)
        requests = requested_fonts(ctx.profile, data)
        plan = Plan(self.id)
        ids: list[str] = [] if insp.available() else ["fontconfig"]

        resolver = Resolver(pm.column, catalog=pm.catalog, fonts=chains, version=pm.version,
                            flatpak_fallback=pm.flatpak_fallback, probe=lambda req: insp.has(req.name))
        used_chains: list[str] = []
        for row in resolver.resolve_all(requests):
            plan.notes.append(row.note)
            if row.present:
                continue
            if row.path == "native" and row.package is not None:
                ids.append(row.package.id)
            elif row.requirement.fallback not in used_chains:
                used_chains.append(row.requirement.fallback)
        for chain in used_chains:
            if any(insp.has(f) for f in chains[chain]):
                continue
            pick = next((f for f in chains[chain] if data.package_for(f) in pm.catalog), "")
            if pick:
                ids.append(data.package_for(pick))
                plan.notes.append(f"no font of the {chain} chain is installed: {pick} is installed to back it")
            else:
                plan.notes.append(f"no font of the {chain} chain ({', '.join(chains[chain])}) is installed and none "
                                  "is mapped to a package: fontconfig's default font is used (reported, not guessed)")
        if requests:
            plan.notes.append("Nerd Font only where a setting needs it: "
                              + (", ".join(sorted({r.dotfile_name for r in requests if 'Nerd' in r.name})) or "none"))

        pkg = pm.plan_install(list(dict.fromkeys(ids)), module_id=self.id)
        plan.actions += pkg.actions
        plan.notes += pkg.notes
        plan.notes += glyph_report(insp, data, {r.name for r in requests} | {f for c in used_chains for f in chains[c]})

        change = fallback_change(requests, chains)
        if change is not None and change.status != SAME:
            plan.actions.append(file_action(change, f"Write FAI_LinOP's fontconfig fallback file ~/{fallback.TARGET}"))
        elif change is None:
            plan.notes.append("no font is requested by the selected dotfiles: no fontconfig fallback file needed")
        if plan.actions:
            plan.actions.append(Action("fc-cache", "Refresh the font cache (fc-cache -f)", kind="command",
                                       argv=("fc-cache", "-f")))
        return plan

    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        result = apply_actions(ctx, self.id, plan.actions)
        if any(a.kind == "package" for a in plan.actions if a.id in result.done):
            result.messages.append("font packages are not rolled back automatically (D6)")
        return result

    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        data = FontData.load()
        insp = FontInspector(ctx.runner)
        chains = chains_of(ctx.profile)
        requests = requested_fonts(ctx.profile, data)
        checks = verify_files(plan)
        for family, chain in aliases_for(requests, chains).items():
            checks.append(match_check(insp, family, chain))
            used = insp.match(family)
            missing = insp.missing_glyphs(used, data.turkish) if used else []
            checks.append(Check(f"turkish-glyphs:{family}", not missing,
                                f"{used or '?'} lacks {' '.join(missing)}" if missing else f"{used or '?'} covers ç ğ ı İ ö ş ü"))
        return checks

    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        result = rollback_files(ctx, self.id, entries)
        result.messages.append("font packages are not removed by rollback (D6)")
        return result


def fallback_change(requests: Sequence[Requirement], chains: Mapping[str, Sequence[str]]) -> FileChange | None:
    aliases = aliases_for(requests, chains)
    if not aliases:
        return None
    target = home_of() / fallback.TARGET
    return FileChange(fallback.NAME, target, fallback.render(aliases), read_bytes(target), f"live:~/{fallback.TARGET}",
                      "generated:fontconfig fallback (D34e)")


def glyph_report(insp: FontInspector, data: FontData, families: Iterable[str]) -> list[str]:
    """One line per installed font that lacks Turkish / Unicode glyphs (never silently accepted)."""
    if not insp.available():
        return ["glyph check skipped: fontconfig is not installed yet (runs again in verify)"]
    out: list[str] = []
    for family in sorted({f for f in families if insp.has(f)}, key=str.casefold):
        missing = insp.missing_glyphs(family, data.turkish)
        if missing:
            out.append(f"font {family}: no Turkish glyph(s) {' '.join(missing)} — text in Turkish shows boxes")
        missing = insp.missing_glyphs(family, data.unicode)
        if missing:
            out.append(f"font {family}: no Unicode glyph(s) {' '.join(missing)}")
    return out


def match_check(insp: FontInspector, family: str, chain: Sequence[str]) -> Check:
    """fc-match must answer the requested family when installed, else the first installed family of the chain."""
    order = [family, *fallback.chain_without(family, chain)]
    expected = next((f for f in order if insp.has(f)), "")
    got = insp.match(family)
    if not expected:
        return Check(f"fc-match:{family}", False, f"none of {', '.join(order)} is installed (fc-match: {got or '?'})")
    return Check(f"fc-match:{family}", got.casefold() == expected.casefold(), f"{got or '?'} (expected {expected})")


def unsupported_family(ctx: Context) -> list[Problem]:
    dist = distribution(ctx)
    if dist is None or dist.family is None:
        return [Problem("unknown distribution family: no package mapping column (see `linop check`)")]
    return []


# ===================================================================== managed steps (shared with terminal/*)
@dataclass
class FileAction(Action):
    """Write one managed file in $HOME: diff shown in the plan (D10), verified backup + journal (dotfiles.deploy)."""

    change: FileChange | None = None


def file_action(change: FileChange, description: str) -> FileAction:
    lines = len(change.new.splitlines())
    return FileAction(
        id=f"file:{change.name}",
        description=description if change.status == UPDATE else f"{description} (new file, {lines} lines)",
        kind="file",
        details=[change.summary],
        diff=change.diff if change.status == UPDATE else None,  # an overwrite always shows its diff (D10)
        change=change,
    )


@dataclass
class StepOutcome:
    ok: bool
    message: str = ""


Handler = Callable[[Context, str, Action], StepOutcome]  # (ctx, module id, action)


def apply_actions(ctx: Context, module_id: str, actions: Sequence[Action],
                  handlers: Mapping[str, Handler] | None = None) -> ModuleResult:
    """Run a plan in order, journaling each step. Files go through ``dotfiles.deploy.write_changes`` (backup before
    overwrite, read-back check); ``handlers[kind]`` runs module-specific steps (git clones, chsh); everything else
    runs its argv through the runner. A failed step stops the rest (they are reported as not run)."""
    handlers = handlers or {}
    result = ModuleResult(module_id)
    for index, action in enumerate(actions):
        ctx.journal.record(module_id, action.id, STARTED, kind=action.kind, phase="apply",
                           reversible=action.reversible, one_way=action.one_way or None)
        if isinstance(action, FileAction) and action.change is not None:
            outcome = _guarded(lambda: write_file(ctx, module_id, action.change))
        elif action.kind in handlers:
            handler = handlers[action.kind]
            outcome = _guarded(lambda: handler(ctx, module_id, action))
        elif action.argv:
            timeout = INSTALL_TIMEOUT if action.kind == "package" else None
            res = ctx.runner.run(action.argv, sudo=action.sudo, mutating=action.mutating, timeout=timeout)
            outcome = StepOutcome(res.ok, "" if res.ok else failure_reason(
                res, timeout=timeout or ctx.runner.default_timeout))
        else:
            ctx.journal.record(module_id, action.id, SKIPPED, kind=action.kind, phase="apply",
                               message="nothing to execute")
            continue
        ctx.journal.record(module_id, action.id, COMPLETED if outcome.ok else FAILED, kind=action.kind,
                           phase="apply", message=outcome.message or None, dry_run=ctx.dry_run or None)
        if outcome.ok:
            result.done.append(action.id)
            result.needs_reboot = result.needs_reboot or action.needs_reboot
            continue
        result.failed.append(action.id)
        ctx.log.error(f"{action.id}: {outcome.message or 'failed'}")
        result.messages.append(f"{action.id}: {outcome.message or 'failed'}")
        result.messages += [f"{later.id}: not run because {action.id} failed" for later in actions[index + 1:]]
        break
    if result.failed:
        result.status = FAILED if not result.done else "partial"
    return result


def _guarded(step: Callable[[], StepOutcome]) -> StepOutcome:
    """A step that raises (read-only folder, failed backup) fails on its own: its journal entry closes (v4.1.1 303)."""
    try:
        return step()
    except (LinopError, OSError) as exc:
        return StepOutcome(False, os_reason(exc))


def write_file(ctx: Context, module_id: str, change: FileChange) -> StepOutcome:
    """One managed file. The flow already showed its diff (Action.diff), so the deploy plan counts as shown."""
    plan = DeployPlan(module_id, [change], shown=True)
    res = write_changes(plan, journal=ctx.journal, backup=ctx.backup, dry_run=ctx.dry_run)
    return StepOutcome(not res.failed, "; ".join(res.messages))


def verify_files(plan: Plan) -> list[Check]:
    """Every managed file of the plan now holds exactly the planned bytes."""
    checks = []
    for action in plan.actions:
        if isinstance(action, FileAction) and action.change is not None:
            ok = read_bytes(action.change.target) == action.change.new
            checks.append(Check(f"file:{action.change.name}", ok, str(action.change.target)))
    return checks


def rollback_files(ctx: Context, module_id: str, entries: Iterable[dict[str, Any]]) -> ModuleResult:
    """Undo this module's managed files from journal entries (newest first): restore the verified backup of an
    overwritten file; remove a file it created, unless it changed since (then it is kept and reported)."""
    result = ModuleResult(module_id)
    for entry in reversed(list(entries)):
        if entry.get("kind") != "file" or entry.get("status") != STARTED or \
                not str(entry.get("action", "")).startswith(f"{module_id}:"):
            continue
        path = Path(str(entry.get("path", "")))
        step = f"restore:{path.name}"
        if entry.get("created"):
            current = read_bytes(path)
            if current is None:
                continue
            if sha256(current) != entry.get("after"):
                result.messages.append(f"{path}: changed after FAI_LinOP wrote it — kept")
                continue
            if not ctx.dry_run:
                path.unlink()
            result.done.append(step)
            continue
        record = ctx.backup.get(path)
        if record is None:
            result.failed.append(step)
            result.messages.append(f"{path}: no backup recorded — not restored")
            continue
        ctx.backup.restore(record)
        result.done.append(step)
    if result.failed:
        result.status = FAILED if not result.done else "partial"
    elif not result.done:
        result.status = SKIPPED
    return result


# ===================================================================== package manager for a module
def distribution(ctx: Context) -> Any:
    """The detected Distribution (M2) or None."""
    return getattr(ctx.facts.get("system"), "distribution", None)


def package_manager(ctx: Context) -> PackageManager:
    """The run's PackageManager (M3), built once from the detected distribution and the profile."""
    pm = ctx.facts.get("package_manager")
    if pm is None:
        dist = distribution(ctx)
        if dist is None or dist.family is None:
            raise UnsupportedSystem("unknown distribution family: no package mapping column")
        profile = ctx.profile
        pm = PackageManager(ctx.runner, dist.family, distro_id=getattr(dist, "package_id", dist.id) or None,
                            version=getattr(dist, "package_version", dist.version_id) or None,
                            aur_helper=profile.setting("packages", "aur_helper"),
                            flatpak_fallback=profile.setting("packages", "flatpak_fallback"),
                            state_dir=ctx.paths.state_dir,
                            approvals=lambda: approved_repos(ctx.profile))  # D38 g: one Flathub yes, every module
        ctx.facts["package_manager"] = pm
    return pm
