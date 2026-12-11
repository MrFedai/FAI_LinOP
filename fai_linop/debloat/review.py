"""Package / service / startup review ``debloat.review`` (DBL-002; brief phase 9 "Allow users to inspect").

Read-only: nothing is removed, disabled or changed. Each review prints one line and writes the full list to the log
file (``-v`` shows it on screen too); protected packages and essential services are marked so the list is not read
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
from fai_linop.require.resolver import home_of
from fai_linop.security.base import Outcome, SecurityModule, Step

HOME = "debloat.home"  # ctx.facts: the user's home (default $HOME)
MANUAL_QUERY: dict[str, tuple[str, ...]] = {
    "arch": ("pacman", "-Qqett"),
    "debian": ("apt-mark", "showmanual"),
    "fedora": ("dnf", "repoquery", "-q", "--userinstalled", "--qf", "%{name}\\n"),
}
ESSENTIAL_SERVICES = ("systemd-", "dbus", "NetworkManager", "network", "wpa_supplicant", "iwd", "gdm", "sddm",
                      "lightdm", "display-manager", "polkit", "getty@", "bluetooth", "cups", "fstrim", "sshd",
                      "ssh", "udisks2", "upower", "power-profiles-daemon", "tuned", "firewalld", "ufw", "apparmor")

Review = Callable[[Context], tuple[str, list[str]]]


def lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def review_step(step_id: str, description: str, review: Review) -> Step:
    """A read-only step: one summary line on screen, the full list in the log; a failed query is reported, not fatal."""

    def run(ctx: Context, step: Step) -> Outcome:
        summary, listing = review(ctx)
        ctx.log.record("info", f"{step_id} review", items=listing[:2000])
        (ctx.log.info if listing or summary else ctx.log.warning)(f"{description}: {summary}")
        if ctx.verbose:
            for item in listing:
                ctx.log.info(f"  {item}")
        return Outcome(True, summary, {"findings": summary})

    return Step(step_id, description, kind="report", reversible=True, mutating=False, run=run,
                details=["read-only: nothing is removed or disabled; full list in the log file (-v: on screen)"])


# ------------------------------------------------------------------ the reviews
def review_packages(ctx: Context) -> tuple[str, list[str]]:
    query = MANUAL_QUERY.get(family_of(ctx))
    if query is None:
        return "unsupported on this distribution", []
    res = ctx.runner.run(list(query), mutating=False, env=C_ENV)
    if not res.ok:
        return f"query failed ({' '.join(query)}: exit code {res.returncode})", []
    names = lines(res.stdout)
    protected = protected_set(ctx)
    marked = [f"{n}  [protected: {protected.why(n)}]" if protected.why(n) else n for n in names]
    free = [n for n in names if not protected.why(n)]
    return (f"{len(names)} explicitly installed package(s) nothing else needs; {len(names) - len(free)} protected, "
            f"{len(free)} you may review"), marked


def review_optional(ctx: Context) -> tuple[str, list[str]]:
    pm = package_manager(ctx)
    ids = [pid for pid, pkg in pm.catalog.packages.items() if GROUP in pkg.groups or pkg.optional]
    names = {r.name: r.id for r in pm.resolve(ids) if r.method in ("repo", "ppa", "copr", "aur")}
    present = pm.native.present_of(list(names)) if names else []
    listing = [f"{name}  ({pm.catalog.packages[names[name]].description})" for name in present]
    return f"{len(present)} optional / debloat-catalogue package(s) installed", listing


def review_services(ctx: Context) -> tuple[str, list[str]]:
    res = ctx.runner.run(["systemctl", "list-unit-files", "--type=service", "--state=enabled", "--no-legend",
                          "--no-pager"], mutating=False)
    if not res.ok:
        return f"systemctl failed (exit code {res.returncode}; no systemd here?)", []
    units = [line.split()[0] for line in lines(res.stdout)]
    failed = lines(ctx.runner.run(["systemctl", "--failed", "--no-legend", "--plain", "--no-pager"],
                                  mutating=False).stdout)
    listing = [f"{u}  [essential]" if u.startswith(ESSENTIAL_SERVICES) else u for u in units]
    listing += [f"FAILED: {line.split()[0]}" for line in failed]
    essential = sum(1 for u in units if u.startswith(ESSENTIAL_SERVICES))
    return f"{len(units)} enabled service(s) ({essential} essential), {len(failed)} failed unit(s)", listing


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


def review_startup(ctx: Context) -> tuple[str, list[str]]:
    home = Path(ctx.facts.get(HOME) or home_of())
    user = [f"~/.config/autostart/{e}" for e in autostart_entries(home / ".config" / "autostart")]
    system = [f"/etc/xdg/autostart/{e}" for e in autostart_entries(sys_path(ctx, "/etc/xdg/autostart"))]
    res = ctx.runner.run(["systemctl", "--user", "list-unit-files", "--state=enabled", "--no-legend", "--no-pager"],
                         mutating=False)
    units = [f"user unit: {line.split()[0]}" for line in lines(res.stdout)] if res.ok else []
    listing = user + system + units
    return (f"{len(user)} personal + {len(system)} system autostart entr{'y' if len(listing) == 1 else 'ies'}, "
            f"{len(units)} enabled user unit(s)"), listing


REVIEWS: tuple[tuple[str, str, str, Review], ...] = (
    ("packages", "Review packages nothing else needs?", "Installed packages", review_packages),
    ("optional", "Review optional packages?", "Optional packages", review_optional),
    ("services", "Review services and failed units?", "Services", review_services),
    ("startup", "Review startup programs?", "Startup programs", review_startup),
)
REVIEW_DETAILS = {  # the dim line before each question (D37)
    "packages": "explicitly installed packages that nothing else depends on",
    "optional": "installed packages from the optional / debloat catalogue",
    "services": "enabled system services",
    "startup": "autostart entries and user units",
}


class ReviewModule(SecurityModule):
    id = "debloat.review"
    title = "Package / service / startup review (read-only)"
    ask = "Review packages and services"
    summary = "lists what is installed, enabled and started; read-only"
    order = 740
    menu = "debloat"
    features = ("DBL-002",)

    def questions(self, ctx: Context) -> list[Question]:
        return [Question(key, prompt, default=True, detail=REVIEW_DETAILS[key]) for key, prompt, _, _ in REVIEWS]

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        return unsupported_family(ctx)

    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        plan = Plan(self.id)
        for key, _, title, review in REVIEWS:
            if answers.get(key):
                plan.actions.append(review_step(f"review.{key}", f"{title} (read-only)", review))
        if plan.actions:
            plan.notes.append("review only: nothing is removed or disabled; remove with the GNOME debloat catalogue "
                              "or your package manager after reading the list")
        return plan
