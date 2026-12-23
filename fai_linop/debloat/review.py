"""Package / service / startup review ``debloat.review`` (DBL-002; brief phase 9 "Allow users to inspect").

Since v4.2.0 (K-8) the reviews run as report steps of ``optimize.steps`` (``review_steps``); this module is no
longer asked in the full run (``in_flow = False``) and stays for ``linop -m review`` and the "debloat" menu entry.

Read-only: nothing is removed, disabled or changed. All reviews run unless the profile turns one off
(``["debloat.review"] services = false``; no question per review, v4.1.1 405).
Each review prints one row (label + value, ``Services  67 enabled · 16 essential · 0 failed``; owner 2026-12-13)
and writes the full sentence and the full list to the log file (``-v`` shows them on screen too); after the last
one a row names the log file; protected packages and essential services are marked so the list is not read
as a removal suggestion. Removing something stays an explicit choice (GNOME debloat catalogue or the package
manager); disabling a service is not offered here ("do not disable services without understanding their purpose").

- packages: explicitly installed packages nothing else needs (``pacman -Qqett``, ``apt-mark showmanual``,
  ``dnf repoquery --userinstalled``);
- optional: installed entries of the debloat catalogue and of the optional packages of ``data/packages.toml``;
- services: enabled system services (``systemctl list-unit-files --state=enabled``) and failed units;
- startup: XDG autostart entries (``~/.config/autostart``, ``/etc/xdg/autostart``) and enabled user units.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fai_linop.core.module import Context, Plan, Problem, Question
from fai_linop.debloat.gnome import GROUP
from fai_linop.debloat.protected import family_of, protected_set, sys_path
from fai_linop.fonts.manager import package_manager, unsupported_family
from fai_linop.package.base import C_ENV
from fai_linop.core.paths import user_home
from fai_linop.core.runner import failure_reason
from fai_linop.optimize.reports import ReportGroup
from fai_linop.security.base import Outcome, SecurityModule, Step

MANUAL_QUERY: dict[str, tuple[str, ...]] = {
    "arch": ("pacman", "-Qqett"),
    "debian": ("apt-mark", "showmanual"),
    "fedora": ("dnf", "repoquery", "-q", "--userinstalled", "--qf", "%{name}\\n"),
}
ESSENTIAL_SERVICES = ("systemd-", "dbus", "NetworkManager", "network", "wpa_supplicant", "iwd", "gdm", "sddm",
                      "lightdm", "display-manager", "polkit", "getty@", "bluetooth", "cups", "fstrim", "sshd",
                      "ssh", "udisks2", "upower", "power-profiles-daemon", "tuned", "firewalld", "ufw", "apparmor")

# (summary: journal + -v + log file, full list: log file + -v, short value: the row on the default screen)
Review = Callable[[Context], tuple[str, list[str], str]]


def lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def review_step(step_id: str, description: str, review: Review, label: str = "",
                group: ReportGroup | None = None) -> Step:
    """A read-only step: one row on screen (``label`` + the short value), the summary and the full list in the log;
    a failed query is reported, not fatal. ``group``: the reports it runs with (the last one names the log file)."""
    group = group if group is not None else ReportGroup()
    group.total += 1

    def run(ctx: Context, step: Step) -> Outcome:
        summary, listing, short = review(ctx)
        ctx.log.record("info", f"{step_id} review", items=listing[:2000])
        ctx.log.row(label or description, short, f"{description}: {summary}")
        if ctx.verbose:
            for item in listing:
                ctx.log.info(f"  {item}")
        group.finished(ctx)
        return Outcome(True, summary, {"findings": summary})

    return Step(step_id, description, kind="report", reversible=True, mutating=False, run=run,
                details=["read-only: nothing is removed or disabled; full list in the log file (-v: on screen)"])


# ------------------------------------------------------------------ the reviews
def review_packages(ctx: Context) -> tuple[str, list[str], str]:
    query = MANUAL_QUERY.get(family_of(ctx))
    if query is None:
        return "unsupported on this distribution", [], "unsupported on this distribution"
    res = ctx.runner.run(list(query), mutating=False, env=C_ENV)
    if not res.ok:
        return (f"query failed ({' '.join(query)}: {failure_reason(res)})", [],
                f"query failed ({failure_reason(res)})")
    names = lines(res.stdout)
    protected = protected_set(ctx)
    marked = [f"{n}  [protected: {protected.why(n)}]" if protected.why(n) else n for n in names]
    free = [n for n in names if not protected.why(n)]
    what = "explicitly installed package(s) nothing else needs" if family_of(ctx) == "arch" \
        else "package(s) installed by hand"  # apt-mark / dnf list every manual install, dependencies of others too
    return (f"{len(names)} {what}; {len(names) - len(free)} protected, {len(free)} you may review", marked,
            f"{len(names)} by hand · {len(names) - len(free)} protected · {len(free)} to review")


def review_optional(ctx: Context) -> tuple[str, list[str], str]:
    pm = package_manager(ctx)
    ids = [pid for pid, pkg in pm.catalog.packages.items() if GROUP in pkg.groups or pkg.optional]
    names = {r.name: r.id for r in pm.resolve(ids) if r.method in ("repo", "ppa", "copr", "aur")}
    present = pm.native.present_of(list(names)) if names else []
    listing = [f"{name}  ({pm.catalog.packages[names[name]].description})" for name in present]
    return f"{len(present)} optional / debloat-catalogue package(s) installed", listing, f"{len(present)} installed"


def review_services(ctx: Context) -> tuple[str, list[str], str]:
    res = ctx.runner.run(["systemctl", "list-unit-files", "--type=service", "--state=enabled", "--no-legend",
                          "--no-pager"], mutating=False)
    if not res.ok:
        return (f"systemctl failed ({failure_reason(res)}; no systemd here?)", [],
                f"systemctl failed ({failure_reason(res)})")
    units = [line.split()[0] for line in lines(res.stdout)]
    failed = lines(ctx.runner.run(["systemctl", "--failed", "--no-legend", "--plain", "--no-pager"],
                                  mutating=False).stdout)
    listing = [f"{u}  [essential]" if u.startswith(ESSENTIAL_SERVICES) else u for u in units]
    listing += [f"FAILED: {line.split()[0]}" for line in failed]
    essential = sum(1 for u in units if u.startswith(ESSENTIAL_SERVICES))
    return (f"{len(units)} enabled service(s) ({essential} essential), {len(failed)} failed unit(s)", listing,
            f"{len(units)} enabled · {essential} essential · {len(failed)} failed")


def autostart_entries(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    found = []
    for entry in sorted(folder.glob("*.desktop")):
        text = entry.read_text(encoding="utf-8", errors="replace")
        hidden = any(line.strip().lower() in ("hidden=true", "x-gnome-autostart-enabled=false")
                     for line in text.splitlines())
        found.append(f"{entry.name}{'  [disabled]' if hidden else ''}")
    return found


def review_startup(ctx: Context) -> tuple[str, list[str], str]:
    home = user_home(ctx)
    user = [f"~/.config/autostart/{e}" for e in autostart_entries(home / ".config" / "autostart")]
    system = [f"/etc/xdg/autostart/{e}" for e in autostart_entries(sys_path(ctx, "/etc/xdg/autostart"))]
    res = ctx.runner.run(["systemctl", "--user", "list-unit-files", "--state=enabled", "--no-legend", "--no-pager"],
                         mutating=False)
    units = [f"user unit: {line.split()[0]}" for line in lines(res.stdout)] if res.ok else []
    listing = user + system + units
    return (f"{len(user)} personal + {len(system)} system autostart entr{'y' if len(user) + len(system) == 1 else 'ies'}, "
            f"{len(units)} enabled user unit(s)"), listing, (
            f"{len(user)} personal · {len(system)} system · {len(units)} user unit{'' if len(units) == 1 else 's'}")


REVIEWS: tuple[tuple[str, str, Review], ...] = (
    ("packages", "Installed packages", review_packages),
    ("optional", "Optional packages", review_optional),
    ("services", "Services", review_services),
    ("startup", "Startup programs", review_startup),
)


SECTION = "debloat.review"  # profile table: ``services = false`` turns that review off (read by optimize.steps too)
REVIEW_NOTE = ("review only: nothing is removed or disabled; remove with the GNOME debloat catalogue or your package "
               "manager after reading the list")


def review_steps(ctx: Context, answers: dict[str, Any] | None = None, group: ReportGroup | None = None) -> list[Step]:
    """The read-only review steps the profile keeps on (``["debloat.review"] <review> = false`` turns one off).
    Row labels: Packages · Optional · Services · Startup. ``group``: the reports of the same plan (one log row)."""
    answers = answers or {}
    saved = ctx.profile.section(SECTION)
    group = group if group is not None else ReportGroup()
    return [review_step(f"review.{key}", f"{title} (read-only)", review, key.capitalize(), group)
            for key, title, review in REVIEWS if answers.get(key, saved.get(key, True))]


class ReviewModule(SecurityModule):
    id = SECTION
    title = "Package / service / startup review (read-only)"
    ask = "Review packages and services"
    summary = "lists what is installed, enabled and started; read-only"
    order = 740
    menu = "debloat"
    features = ("DBL-002",)
    # K-8 (owner 2026-12-12, v4.2.0): not asked in the full run — the four reviews are report steps of
    # optimize.steps; this module stays for `linop -m review` and the menu entry. A saved yes / no is read and ignored.
    in_flow = False

    def questions(self, ctx: Context) -> list[Question]:
        return []  # the module's yes/no is enough: every review is read-only (v4.1.1 405)

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id, list(review_steps(ctx, answers)))
        if plan.actions:
            plan.notes.append(REVIEW_NOTE)
        return plan
