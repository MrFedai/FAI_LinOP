"""GNOME adapter (D8, D12 primary, D18 #1, D35; CFG-014…CFG-032, DSK-001, DSK-002, DSK-024).

``configs/gno.conf`` is rendered with the D18 substitutions only (``USER_PLACEHOLDER`` and the wallpaper keys from
the profile, default solid black) and loaded with ``dconf load /`` in the user's D-Bus session — through stdin, no
temporary file. Before that ``dconf dump /`` is saved in the run's backup folder and the previous value of every key
gno.conf sets is journaled, so rollback can put exactly those keys back. The app-folder reset stays scoped to
``/org/gnome/desktop/app-folders/`` (v2.5 behaviour, CFG-031). Dark mode, fonts, keybindings and folders all come from
gno.conf itself; the dotfile is never edited (D8).

Owner decision Q2 (CFG-032): the clipboard-indicator extension is turned on after its install with
``gnome-extensions enable`` (reversible: rollback restores the previous ``enabled-extensions`` list). A newly
installed extension is known to GNOME Shell only after the next login; then the uuid is added to
``org.gnome.shell enabled-extensions`` so it starts at that login.

Ubuntu (owner 2026-11-30, D18 #1): adw-gtk3 is not packaged there, so ``gtk-theme`` / ``icon-theme`` are rendered as the
distribution's dark Yaru for the current accent colour (``Yaru-blue-dark``; ``Yaru-dark`` when that accent has no
variant) — only when both the GTK and the icon theme folders exist. Arch / Fedora / Debian keep gno.conf's values.
Elsewhere (owner 2026-11-30, v4.0.1, D18 #1): when adw-gtk3-dark is neither installed (``/usr/share/themes``,
``~/.themes``, ``~/.local/share/themes``) nor installed by this run (D35 resolver: not packaged here), ``gtk-theme``
alone is rendered as GTK's built-in ``Adwaita-dark``; the plan says so. Yaru wins when both apply.

D18 #1 additions (owner 2026-12-11, v4.1.1), all detected read-only:
  * the ``blackArch`` app folder (its section + the item in ``folder-children``) is written only when BlackArch is
    selected (profile ``security.blackarch`` on with action install) or already active in pacman.conf;
  * ``google-chrome.desktop`` in ``favorite-apps`` -> ``com.google.Chrome.desktop`` when only the Flatpak Chrome is
    installed (its exported .desktop file exists, the native one does not); both or native only: gno.conf's name;
  * no profile picture and the user's own picture set in dconf: the wallpaper keys are left out ("kept (yours)").

What gno.conf references and this distribution lacks (adw-gtk3 theme, Adwaita Sans) is reported by the D35
resolver, never patched into the file. gno.conf's fonts (Adwaita Sans, JetBrains Mono) are installed by this module
itself where packaged, with FAI_LinOP's fontconfig fallback for the rest (``font_steps``, K-2, D34e).
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
from dataclasses import dataclass, field
from getpass import getuser
from pathlib import Path
from typing import Any

from fai_linop.core.errors import UnsupportedSystem
from fai_linop.core.module import Action, Check, Context, ModuleResult, Plan, Problem, Question
from fai_linop.core.runner import failure_reason
from fai_linop.core.state import COMPLETED, FAILED, SKIPPED, private_open
from fai_linop.desktop import nautilus, wallpaper
from fai_linop.desktop.theme import BUILTIN_GTK_DARK
from fai_linop.desktop.base import DesktopModule, running_desktop, session_of
from fai_linop.dotfiles import deploy as dot_deploy
from fai_linop.dotfiles.substitute import CHROME_DESKTOP, Wallpaper
from fai_linop.fonts.manager import (StepOutcome, apply_actions, distribution, font_steps, package_manager,
                                     rollback_files, verify_files)
from fai_linop.package.pacman import PACMAN_CONF
from fai_linop.require.resolver import home_of
from fai_linop.security import blackarch as blackarch_module

GNO_DOTFILE = "configs/gno.conf"
APP_FOLDERS = "org/gnome/desktop/app-folders"
CLIPBOARD_UUID = "clipboard-indicator@tudmotu.com"
CLIPBOARD_PKG = "gnome-shell-extension-clipboard-indicator"
APPEARANCE_PKGS = ("adw-gtk-theme", "wl-clipboard")  # DSK-002 (apps of favorite-apps belong to their own modules)
DUMP = ("dconf", "dump", "/")
EXTENSIONS_GET = ("gsettings", "get", "org.gnome.shell", "enabled-extensions")
GTK_REQUIREMENT = "gno.gtk-theme.adw-gtk3-dark"  # gno.conf's gtk-theme (requirements.toml)
THEME_REQUIREMENTS = (GTK_REQUIREMENT, "gno.icon-theme.adwaita")  # replaced by distro_theme()
WALLPAPER_REQUIREMENT = "gno.path.wallpaper"  # skipped when the user's picture is kept ("wallpaper: kept (yours)")
ACCENT_GET = ("gsettings", "get", "org.gnome.desktop.interface", "accent-color")
CHROME_FLATPAK_DESKTOP = "com.google.Chrome.desktop"
NATIVE_APPLICATIONS = "usr/share/applications"  # under DesktopModule.root
FLATPAK_APPLICATIONS = "var/lib/flatpak/exports/share/applications"  # system installation, under root
USER_FLATPAK_APPLICATIONS = ".local/share/flatpak/exports/share/applications"  # user installation, under $HOME

Keyfile = dict[str, dict[str, str]]


# ===================================================================== dconf keyfile helpers
def parse_keyfile(text: str) -> Keyfile:
    """``[section]`` + ``key=value`` lines (dconf dump / gno.conf); comments and blank lines are skipped."""
    out: Keyfile = {}
    section: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            out.setdefault(section, {})
        elif section is not None and "=" in line:
            key, value = line.split("=", 1)
            out[section][key.strip()] = value.strip()
    return out


def normalize(value: str) -> str:
    """A GVariant text value without the whitespace outside quotes (dconf prints lists with ", ")."""
    out: list[str] = []
    quote = ""
    escaped = False
    for ch in value:
        if quote:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
            out.append(ch)
        elif not ch.isspace():
            out.append(ch)
    return "".join(out)


def is_app_folders(section: str) -> bool:
    return section == APP_FOLDERS or section.startswith(APP_FOLDERS + "/")


@dataclass
class DconfDiff:
    changed: list[tuple[str, str, str | None, str]] = field(default_factory=list)  # section, key, old, new
    removed_folders: list[str] = field(default_factory=list)  # app-folder keys the scoped reset removes
    total: int = 0

    @property
    def empty(self) -> bool:
        return not self.changed and not self.removed_folders

    def text(self) -> str:
        lines = [f"-[{s}] {k}={old}\n+[{s}] {k}={new}\n" if old is not None else f"+[{s}] {k}={new}\n"
                 for s, k, old, new in self.changed]
        lines += [f"-{item} (removed by the scoped app-folders reset)\n" for item in self.removed_folders]
        return "".join(lines)

    def summary(self) -> list[tuple[str, str]]:
        """One (full, compact) line per changed key (owner 2026-12-11): a list shows only the items it gains / loses,
        a scalar ``old → new``; the compact form counts (``+ 7 · − 1``) for a line wider than the terminal."""
        out = []
        for section, key, old, new in self.changed:
            name = f"{short_section(section)} {key}"
            full, compact = value_change(old, new)
            out.append((f"{name}: {full}", f"{name}: {compact}"))
        for item in self.removed_folders:
            section, _, key = item.partition("] ")
            name = f"{short_section(section.lstrip('['))} {key}"
            out.append((f"{name}: removed (scoped app-folders reset)", f"{name}: removed"))
        return out


SECTION_PREFIXES = (APP_FOLDERS + "/", "org/gnome/desktop/", "org/gnome/")


def short_section(section: str) -> str:
    """``org/gnome/desktop/app-folders/folders/devtools`` → ``folders/devtools``; ``org/gnome/desktop/interface``
    → ``interface``."""
    for prefix in SECTION_PREFIXES:
        if section.startswith(prefix):
            return section[len(prefix):]
    return section


def string_list(value: str | None) -> list[str] | None:
    """A GVariant string array as a list; None when the value is not one."""
    if value is None:
        return None
    text = value.strip()
    if not (text.startswith("[") or text.startswith("@as")):
        return None
    try:
        parsed = ast.literal_eval(text[3:].strip() if text.startswith("@as") else text)
    except (ValueError, SyntaxError):
        return None
    return [str(v) for v in parsed] if isinstance(parsed, list) and all(isinstance(v, str) for v in parsed) else None


def value_change(old: str | None, new: str) -> tuple[str, str]:
    """(full, compact) text of one key's change."""
    new_list = string_list(new)
    old_list = [] if old is None else string_list(old)
    if new_list is not None and old_list is not None:
        added = [i for i in new_list if i not in old_list]
        gone = [i for i in old_list if i not in new_list]
        if not added and not gone:
            return "reordered", "reordered"
        full = " · ".join(part for part in (
            f"+ {', '.join(added)}" if added else "", f"− {', '.join(gone)}" if gone else "") if part)
        compact = " · ".join(part for part in (
            f"+ {len(added)}" if added else "", f"− {len(gone)}" if gone else "") if part)
        return full, compact
    full = f"{old if old is not None else '(default)'} → {new}"
    return full, full  # a scalar too wide for the terminal is cut with "…" where it is printed


def dconf_diff(wanted: Keyfile, current: Keyfile) -> DconfDiff:
    diff = DconfDiff(total=sum(len(keys) for keys in wanted.values()))
    for section, keys in wanted.items():
        for key, value in keys.items():
            old = current.get(section, {}).get(key)
            if old is None or normalize(old) != normalize(value):
                diff.changed.append((section, key, old, value))
    for section, keys in current.items():
        if is_app_folders(section):
            diff.removed_folders += [f"[{section}] {k}" for k in keys if k not in wanted.get(section, {})]
    return diff


def render_keyfile(data: Keyfile) -> str:
    parts = [f"[{s}]\n" + "".join(f"{k}={v}\n" for k, v in keys.items()) + "\n" for s, keys in data.items() if keys]
    return "".join(parts)


def gvariant_strings(text: str) -> list[str]:
    """``['a', 'b']`` / ``@as []`` -> list (gsettings output of a string array)."""
    text = text.strip()
    if text.startswith("@as"):
        text = text[3:].strip()
    try:
        value = ast.literal_eval(text) if text else []
    except (ValueError, SyntaxError):
        return []
    return [str(v) for v in value] if isinstance(value, list) else []


def gvariant_list(items: list[str]) -> str:
    return "[" + ", ".join("'" + i.replace("\\", "\\\\").replace("'", "\\'") + "'" for i in items) + "]"


# ===================================================================== actions
@dataclass
class DconfAction(Action):
    rendered: str = ""
    keys: dict[str, list[str]] = field(default_factory=dict)  # section -> keys gno.conf sets


@dataclass
class ExtensionAction(Action):
    uuid: str = ""


class GnomeModule(DesktopModule):
    id = "desktop.gnome"
    title = "GNOME settings"
    ask = "Apply your GNOME settings"
    summary = "dark theme, shortcuts such as Alt+W / Alt+drag, app folders — from configs/gno.conf; Ctrl+D in Files = trash"
    default_on = True  # GNOME is the primary desktop (D12); asked only on a GNOME session
    features = (
        "CFG-014", "CFG-015", "CFG-016", "CFG-017", "CFG-018", "CFG-019", "CFG-020", "CFG-021", "CFG-022", "CFG-023",
        "CFG-024", "CFG-025", "CFG-026", "CFG-027", "CFG-028", "CFG-029", "CFG-030", "CFG-031", "CFG-032",
        "DSK-001", "DSK-002", "DSK-024",
    )
    reversible = True  # dconf keys + extension list restored; packages are not rolled back (D6)
    order = 500
    dotfiles = (GNO_DOTFILE,)
    theme_roots = (Path("/usr/share/themes"), Path("/usr/share/icons"))  # GTK theme, icon theme

    def detect(self, ctx: Context) -> dict[str, Any]:
        return {"desktop": running_desktop(ctx), "dconf": ctx.runner.which("dconf") is not None}

    def clipboard_method(self, ctx: Context) -> str:
        """How this distro installs the clipboard-indicator extension (repo / aur / … / unavailable)."""
        try:
            return package_manager(ctx).resolve([CLIPBOARD_PKG])[0].method
        except UnsupportedSystem:  # unknown distribution: `linop check` lists questions without a package manager
            return "unavailable"

    def questions(self, ctx: Context) -> list[Question]:
        method = self.clipboard_method(ctx)
        if method in ("unavailable", "unknown"):  # nothing to install here: not asked (owner 2026-11-30)
            return []
        how = "; from the AUR: you read its PKGBUILD and say yes before it is built" if method == "aur" else ""
        return [Question("clipboard_indicator", "Add the clipboard history extension?", default=True,
                         detail=f"clipboard-indicator in the top bar, turned on{how}")]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        problems = super().validate(ctx, answers)
        session = session_of(ctx)
        if session is not None and not session.dbus:
            problems.append(Problem("no D-Bus session (DBUS_SESSION_BUS_ADDRESS is not set): dconf needs your desktop "
                                    "session — run linop from a terminal inside GNOME"))
        if ctx.runner.which("dconf") is None:
            problems.append(Problem("the dconf command is not installed (Debian / Ubuntu: dconf-cli; it has no "
                                    "mapping in data/packages.toml yet, so it is not installed automatically)"))
        desktop = running_desktop(ctx)
        if desktop and desktop != "gnome":
            problems.append(Problem(f"GNOME is not the running desktop ({desktop}): the settings are stored with dconf "
                                    "and take effect at the next GNOME login", blocking=False))
        return problems

    # ---------------------------------------------------------------- plan
    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        rows = self.requirements(ctx)
        theme = self.distro_theme(ctx)
        gtk = "" if theme else self.gtk_fallback(rows)
        if theme:  # the theme rows gno.conf names are not used here: say what is used instead (D35: never silent)
            rows = [r for r in rows if r.requirement.id not in THEME_REQUIREMENTS]
            plan.notes.append(f"gno.conf · gtk-theme / icon-theme: {theme} (the distribution's own dark theme; "
                              "gno.conf's adw-gtk3-dark / Adwaita are kept on other distributions)")
        keep = wallpaper.kept(ctx)
        # kept: no image needed, no solid black fallback; no profile picture: solid black is the setting itself.
        # Either way plan_wallpaper's one line is the result, the D35 row would only repeat it (v4.1.1 406)
        if keep or ctx.profile.setting("wallpaper", "mode") != "file":
            rows = [r for r in rows if r.requirement.id != WALLPAPER_REQUIREMENT]
        fonts = font_steps(ctx, self.dotfiles)  # gno.conf's fonts: this module installs them itself (K-2)
        self.report(plan, [r for r in rows if r.requirement.kind != "font"])
        plan.notes += fonts.notes
        if gtk:
            plan.notes.append(f"adw-gtk3-dark not available here: gtk-theme → {gtk}")
        clipboard = bool(answers.get("clipboard_indicator",
                                     self.clipboard_method(ctx) not in ("unavailable", "unknown")))
        ids = self.installable(rows, APPEARANCE_PKGS + ((CLIPBOARD_PKG,) if clipboard else ())) + \
            [p for p in fonts.packages if p not in APPEARANCE_PKGS]
        if ids:
            pkg = package_manager(ctx).plan_install(
                ids, approved=("aur",) if clipboard and CLIPBOARD_PKG in ids else (), module_id=self.id)
            plan.actions += pkg.actions
            plan.notes += pkg.notes  # an AUR build carries its PKGBUILD review (K-201, core/flow.py)

        trash = nautilus.trash_shortcut_actions(home_of())
        if trash:
            plan.actions += trash
            plan.notes.append("Files: Ctrl+D works after Files restarts (close its windows, or nautilus -q)")

        inputs = self._inputs(ctx, theme, gtk, keep)
        if inputs.chrome_desktop:
            plan.notes.append(f"gno.conf · favorite-apps: Chrome from Flatpak ({inputs.chrome_desktop})")
        rendered = dot_deploy.render_dotfile(dot_deploy.get("gno"), inputs).decode("utf-8", "surrogateescape")
        wanted = parse_keyfile(rendered)
        dump = ctx.runner.run(DUMP, mutating=False)
        current = parse_keyfile(dump.stdout) if dump.ok else {}
        if not dump.ok:
            plan.notes.append("dconf dump / failed now: every gno.conf key is treated as changing")
        diff = dconf_diff(wanted, current)
        if not diff.empty:
            extra = f"; {len(diff.removed_folders)} app-folder key(s) not in gno.conf removed (scoped reset of " \
                    f"/{APP_FOLDERS}/)" if diff.removed_folders else ""
            plan.actions.append(DconfAction(
                id="dconf:gno.conf", kind="dconf",
                description=f"Load configs/gno.conf into dconf: {len(diff.changed)} of {diff.total} keys change{extra}"
                            " (dconf dump / backup first)",
                details=[f"[{s}] {k}: {old if old is not None else '(default)'} → {new}"
                         for s, k, old, new in diff.changed],
                diff=diff.text(), diff_short=diff.summary(), rendered=rendered, keys={s: list(k) for s, k in wanted.items()}))

        if clipboard:
            self._plan_extension(ctx, rows, plan)
        action, notes = wallpaper.plan_wallpaper(ctx, keep=inputs.wallpaper_kept)
        plan.notes += notes
        if action is not None:
            plan.actions.append(action)
        plan.actions += fonts.finish(plan.actions)  # fontconfig fallback file + fc-cache (D34e)
        return plan

    def inputs(self, ctx: Context) -> Any:
        theme = self.distro_theme(ctx)
        return self._inputs(ctx, theme, "" if theme else self.gtk_fallback(self.requirements(ctx)))

    def _inputs(self, ctx: Context, theme: str, gtk: str, keep: bool | None = None) -> Any:
        home = home_of()
        if keep is None:
            keep = wallpaper.kept(ctx)
        base = dot_deploy.inputs_from(ctx.profile, user=getuser(), home=home)
        return dataclasses.replace(base, distro_theme=theme, gtk_theme=gtk, blackarch=self.blackarch_selected(ctx),
                                   chrome_desktop=self.chrome_desktop(home),
                                   wallpaper=Wallpaper("keep") if keep else base.wallpaper)

    def blackarch_selected(self, ctx: Context) -> bool:
        """D18 #1: the blackArch app folder belongs in the rendering — BlackArch is chosen in the profile (on, action
        install) or already active in pacman.conf (read-only)."""
        profile = ctx.profile
        if profile.module_enabled(blackarch_module.MODULE_ID) and \
                profile.get(blackarch_module.MODULE_ID, "action", "install") == "install":
            return True
        return blackarch_module.blackarch_active(ctx, self.root / PACMAN_CONF.relative_to("/"))

    def chrome_desktop(self, home: Path) -> str:
        """D18 #1: ``com.google.Chrome.desktop`` when only the Flatpak Chrome is installed; "" = gno.conf's name."""
        native = (self.root / NATIVE_APPLICATIONS / CHROME_DESKTOP).is_file()
        flatpak = any((folder / CHROME_FLATPAK_DESKTOP).is_file()
                      for folder in (self.root / FLATPAK_APPLICATIONS, home / USER_FLATPAK_APPLICATIONS))
        return CHROME_FLATPAK_DESKTOP if flatpak and not native else ""

    @staticmethod
    def gtk_fallback(rows: list[Any]) -> str:
        """GTK's built-in Adwaita-dark when gno.conf's adw-gtk3-dark is neither installed (theme folders) nor
        installed by this run (resolved natively, APPEARANCE_PKGS); "" = gno.conf's value stays (D8)."""
        row = next((r for r in rows if r.requirement.id == GTK_REQUIREMENT), None)
        if row is None or row.present or row.path == "native":
            return ""
        return BUILTIN_GTK_DARK

    def distro_theme(self, ctx: Context) -> str:
        """Ubuntu: the dark Yaru of the current accent colour, when its GTK + icon folders exist; else ""."""
        dist = distribution(ctx)
        if dist is None or getattr(dist, "package_id", "") != "ubuntu":
            return ""
        res = ctx.runner.run(ACCENT_GET, mutating=False)
        accent = res.stdout.strip().strip("'") if res.ok else ""
        for name in ((f"Yaru-{accent}-dark",) if accent.isalpha() else ()) + ("Yaru-dark",):
            if all((root / name).is_dir() for root in self.theme_roots):
                return name
        return ""

    def _plan_extension(self, ctx: Context, rows: list[Any], plan: Plan) -> None:
        row = next((r for r in rows if r.requirement.kind == "extension" and r.requirement.name == CLIPBOARD_UUID),
                   None)
        installable = row is not None and (row.present or row.path == "native")
        if not installable:
            plan.notes.append(f"{CLIPBOARD_UUID}: not installable on this distribution (see the line above) — not "
                              "turned on")
            return
        res = ctx.runner.run(EXTENSIONS_GET, mutating=False)
        if res.ok and CLIPBOARD_UUID in gvariant_strings(res.stdout):
            return
        # built from the AUR in this run: turned on only when that build is approved (K-201 review, same question)
        review = None if row.present else next((a.review for a in plan.actions if a.review is not None), None)
        plan.actions.append(ExtensionAction(
            id="extension:clipboard-indicator", kind="extension",
            description=f"Turn on the {CLIPBOARD_UUID} extension (gnome-extensions enable; after a fresh install it "
                        "starts at the next login)", uuid=CLIPBOARD_UUID, review=review))

    # --------------------------------------------------------------- apply
    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        result = apply_actions(ctx, self.id, plan.actions, {
            "dconf": self._dconf, "extension": self._extension, "wallpaper": wallpaper.handler,
            "chmod": nautilus.make_executable})
        if any(a.kind == "package" for a in plan.actions if a.id in result.done):
            result.messages.append("package installs are not rolled back automatically (D6)")
        return result

    def _dconf(self, ctx: Context, module_id: str, action: Action) -> StepOutcome:
        assert isinstance(action, DconfAction)
        dump = ctx.runner.run(DUMP, mutating=False)
        if not dump.ok:
            return StepOutcome(False, f"dconf dump / failed ({failure_reason(dump)}): no backup, nothing loaded")
        if not dump.stdout.strip():
            return StepOutcome(False, "dconf dump / is empty: no backup of your settings, nothing loaded")
        current = parse_keyfile(dump.stdout)
        previous = {f"{s}/{k}": current.get(s, {}).get(k) for s, keys in action.keys.items() for k in keys}
        folders = {s: keys for s, keys in current.items() if is_app_folders(s)}
        path = ctx.backup.root / "dconf-dump.ini"
        digest = hashlib.sha256(dump.stdout.encode()).hexdigest()
        if not ctx.dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8", opener=private_open) as fh:
                fh.write(dump.stdout)
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:  # V7: no reset / load without a good backup
                return StepOutcome(False, f"{path} does not read back as written: no backup, nothing loaded")
        ctx.journal.record(module_id, "dconf:backup", COMPLETED, kind="dconf", phase="apply", path=str(path),
                           sha256=digest, previous=previous,
                           app_folders=folders, dry_run=ctx.dry_run or None)
        res = ctx.runner.run(["dconf", "reset", "-f", f"/{APP_FOLDERS}/"])
        if not res.ok:
            return StepOutcome(False, f"dconf reset of /{APP_FOLDERS}/ failed ({failure_reason(res)})")
        res = ctx.runner.run(["dconf", "load", "/"], input=action.rendered)
        return StepOutcome(res.ok, "" if res.ok else
                           f"dconf load / failed ({failure_reason(res)}) — app folders "
                           f"were reset first; `linop rollback` restores them from {path}")

    def _extension(self, ctx: Context, module_id: str, action: Action) -> StepOutcome:
        assert isinstance(action, ExtensionAction)
        got = ctx.runner.run(EXTENSIONS_GET, mutating=False)
        previous = gvariant_strings(got.stdout) if got.ok else []
        res = ctx.runner.run(["gnome-extensions", "enable", action.uuid])
        method = "gnome-extensions"
        if not res.ok:  # installed in this run: GNOME Shell knows it only after the next login
            method = "enabled-extensions"
            wanted = previous + [action.uuid] if action.uuid not in previous else previous
            res = ctx.runner.run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", gvariant_list(wanted)])
            if res.ok:
                ctx.log.info(f"{self.title}: {action.uuid} starts at your next GNOME login")
        if res.ok:
            ctx.journal.record(module_id, "extension:enable", COMPLETED, kind="extension", phase="apply",
                               uuid=action.uuid, previous=previous, method=method, dry_run=ctx.dry_run or None)
        return StepOutcome(res.ok, "" if res.ok else f"could not turn on {action.uuid} ({failure_reason(res)})")

    # -------------------------------------------------------------- verify
    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        checks: list[Check] = verify_files(plan)
        for action in plan.actions:
            if isinstance(action, DconfAction):
                dump = ctx.runner.run(DUMP, mutating=False)
                diff = dconf_diff(parse_keyfile(action.rendered), parse_keyfile(dump.stdout) if dump.ok else {})
                left = [f"[{s}] {k}" for s, k, _, _ in diff.changed]
                checks.append(Check("dconf:gno.conf", dump.ok and not left,
                                    f"{len(left)} key(s) differ: {', '.join(left[:5])}" if left else
                                    f"{diff.total} keys read back"))
            elif isinstance(action, ExtensionAction):
                if getattr(action.review, "nothing_built", False):  # its AUR build was left out: already reported (V9)
                    continue
                res = ctx.runner.run(EXTENSIONS_GET, mutating=False)
                checks.append(Check(f"extension:{action.uuid}", res.ok and action.uuid in gvariant_strings(res.stdout),
                                    "in org.gnome.shell enabled-extensions"))
            elif action.kind == "wallpaper":
                image = wallpaper.expand(ctx.profile.setting("wallpaper", "file"), home_of())
                checks.append(Check("wallpaper", image.is_file(), str(image)))
        return checks

    # ------------------------------------------------------------ rollback
    def rollback(self, ctx: Context, entries: list[dict[str, Any]]) -> ModuleResult:
        result = ModuleResult(self.id)
        mine = [e for e in entries if e.get("module") == self.id and e.get("status") == COMPLETED
                and not e.get("dry_run")]
        backup = next((e for e in reversed(mine) if e.get("action") == "dconf:backup"), None)
        if backup is not None:
            self._restore_dconf(ctx, backup, result)
        ext = next((e for e in reversed(mine) if e.get("action") == "extension:enable"), None)
        if ext is not None:
            res = ctx.runner.run(["gsettings", "set", "org.gnome.shell", "enabled-extensions",
                                  gvariant_list(list(ext.get("previous") or []))])
            (result.done if res.ok else result.failed).append("restore:enabled-extensions")
        wallpaper.rollback(ctx, mine, result)
        files = rollback_files(ctx, self.id, entries)  # the Files Ctrl+D script + scripts-accels
        result.done += files.done
        result.failed += files.failed
        result.messages += files.messages
        result.messages.append("package installs are not rolled back (D6)")
        if result.failed:
            result.status = FAILED if not result.done else "partial"
        elif not result.done:
            result.status = SKIPPED
            result.messages.append(f"{self.id}: nothing recorded that can be rolled back")
        return result

    def _restore_dconf(self, ctx: Context, entry: dict[str, Any], result: ModuleResult) -> None:
        """Put back the previous value of every key gno.conf set (reset the ones that were at their default) and the
        previous app folders."""
        restore: Keyfile = {s: dict(keys) for s, keys in (entry.get("app_folders") or {}).items()}
        steps: list[list[str]] = [["dconf", "reset", "-f", f"/{APP_FOLDERS}/"]]
        for path, old in (entry.get("previous") or {}).items():
            section, _, key = path.rpartition("/")
            if is_app_folders(section):
                continue
            if old is None:
                steps.append(["dconf", "reset", f"/{section}/{key}"])
            else:
                restore.setdefault(section, {})[key] = old
        for argv in steps:
            if not ctx.runner.run(argv).ok:
                result.failed.append("restore:dconf")
                return
        res = ctx.runner.run(["dconf", "load", "/"], input=render_keyfile(restore))
        (result.done if res.ok else result.failed).append("restore:dconf")
        if res.ok:
            result.messages.append(f"dconf keys restored; the full dump stays at {entry.get('path')}")
