"""BlackArch module ``security.blackarch`` (SEC-014…SEC-018; Arch only; D16 ONE-WAY; never default, D26).

v2.5 menu (status / enable / install / remove) as the module's questions (D30):

- Status (SEC-014): every plan says whether ``[blackarch]`` is active in pacman.conf.
- Enable (SEC-015): ``strap.sh`` is downloaded into the run folder (never the working directory), its checksum is
  compared with the PINNED value BEFORE it runs — a mismatch deletes the file and aborts —, copied into the
  root-only ``/run/linop-blackarch`` and hashed again there as root (the user cannot change that copy during the
  sudo prompt; a mismatch deletes it and aborts), then that copy runs as root and both files are deleted. The pin is the owner's: the sha256 or sha1 published on blackarch.org/downloads.html, saved in the
  profile (``["security.blackarch"] strap_checksum``); without a pin strap.sh is never run. ONE-WAY: strap.sh
  changes pacman.conf, keys and mirrors; rollback does not promise to undo it (pacman.conf is backed up first).
  ``verify`` checks that the BlackArch key ``4345…237B`` is in the pacman keyring.
- Prerequisites (SEC-016): jdk17 / jdk11 / rust / opencl-mesa (they avoid provider prompts) and [multilib] —
  shown as its own plan line; choosing the BlackArch tools is the explicit intent rule 4 asks for.
- Tools (SEC-017): the ``blackarch`` group (full) or webapp + networking + wireless (core), WITHOUT v2.5's
  ``--overwrite '*'``: a file conflict stops pacman instead of replacing files of other packages.
  With "full", the Applications module skips the D28 cyber preset (APP-004, ``cyber_skipped``) — but only when
  BlackArch is really active (``blackarch_active``); otherwise the tools come from the distro repositories.
- Remove (SEC-018), every item listed in the plan: the keyring / mirrorlist packages when installed, the
  ``[blackarch]`` section of pacman.conf (backed up, diff shown), the BlackArch key (when it is in the keyring), a
  database refresh. Installed BlackArch tools are NOT removed (listed as kept).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from fai_linop.core.module import Check, Context, ModuleResult, Plan, Problem, Question
from fai_linop.core.profile import Profile
from fai_linop.core.runner import failure_reason
from fai_linop.core.state import COMPLETED
from fai_linop.fonts.manager import package_manager
from fai_linop.package.base import unified_diff
from fai_linop.package.pacman import BLACKARCH_KEY, blackarch_enabled
from fai_linop.package.repos import BLACKARCH_STRAP, gate
from fai_linop.security.base import Outcome, SecurityModule, Step, family, install_plan

MODULE_ID = "security.blackarch"
ENABLED_NOW = "security.blackarch.enabled"  # ctx.facts: this run enabled BlackArch / installed its tools
PREREQ_IDS = ("jdk17-openjdk", "jdk11-openjdk", "rust", "opencl-mesa")
CORE_GROUPS = ("blackarch-webapp", "blackarch-networking", "blackarch-wireless")
KEYRING_PACKAGES = ("blackarch-keyring", "blackarch-mirrorlist")
ROOT_DIR = "/run/linop-blackarch"  # root-only (0700, root:root); /run is writable by root alone
ROOT_STRAP = f"{ROOT_DIR}/strap.sh"  # the verified copy that runs as root
_HEX = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


def cyber_skipped(profile: Profile) -> bool:
    """APP-004: the saved profile installs BlackArch full, which carries every tool of the D28 cyber preset."""
    return (profile.module_enabled(MODULE_ID) and profile.get(MODULE_ID, "action", "install") == "install"
            and profile.get(MODULE_ID, "tools", "none") == "full")


def blackarch_active(ctx: Context, pacman_conf: Path) -> bool:
    """``[blackarch]`` is active in pacman.conf, or this module set it up successfully earlier in this run."""
    if ctx.facts.get(ENABLED_NOW):
        return True
    return pacman_conf.is_file() and blackarch_enabled(pacman_conf.read_text(encoding="utf-8"))


def normalise_checksum(value: Any) -> str:
    text = str(value or "").strip().lower()
    return text if _HEX.match(text) else ""


def checksum(path: Path, length: int) -> str:
    algo = hashlib.sha256() if length == 64 else hashlib.sha1()  # noqa: S324 - comparison with the published sum
    algo.update(path.read_bytes())
    return algo.hexdigest()


def remove_section(conf_text: str) -> str:
    """Drop the ``[blackarch]`` header and its option lines (v2.5: header + 1 line); stops at the first blank line,
    comment or header, so a following commented ``#[multilib]`` is never touched."""
    out: list[str] = []
    inside = False
    for line in conf_text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped == "[blackarch]":
            inside = True
            continue
        if inside and stripped and not stripped.startswith(("#", "[")):
            continue
        inside = False
        out.append(line)
    return "".join(out)


class BlackArchModule(SecurityModule):
    id = MODULE_ID
    title = "BlackArch"
    order = 140  # before Applications: its answer decides whether the cyber preset is skipped (APP-004)
    reversible = False  # D16
    features = ("SEC-014", "SEC-015", "SEC-016", "SEC-017", "SEC-018")
    ask = "Set up BlackArch"
    summary = "the BlackArch repository of security tools: add it or take it away"

    def questions(self, ctx: Context) -> list[Question]:
        def installing(answers: dict[str, Any]) -> bool:  # remove needs neither (D37)
            return answers.get("action") != "remove"

        return [
            Question("action", "Add or remove BlackArch?", kind="choice", default="install",
                     choices=("install", "remove"),
                     hints={"install": "add the BlackArch repository", "remove": "take the repository away again"}),
            Question("tools", "Which BlackArch tools?", kind="choice", default="none", choices=("none", "core", "full"),
                     hints={"none": "repository only", "core": "webapp, networking, wireless", "full": "every tool, 20 GB+"},
                     when=installing),
            Question("strap_checksum", "Paste the BlackArch installer checksum", kind="text", default="",
                     when=installing,
                     detail="strap.sh sha256 or sha1 from blackarch.org/downloads.html; empty = do not enable"),
        ]

    def skip_reason(self, ctx: Context) -> str:
        return "" if family(ctx) == "arch" else "Arch only (pacman repository)"

    def validate(self, ctx: Context, answers: dict[str, Any]) -> list[Problem]:
        if family(ctx) != "arch":
            return [Problem("BlackArch is Arch only (pacman repository)")]
        return []

    # ---------------------------------------------------------------- plan
    def plan(self, ctx: Context, answers: dict[str, Any]) -> Plan:
        pm = package_manager(ctx)
        conf_path = pm.repos.pacman_conf
        conf = conf_path.read_text(encoding="utf-8") if conf_path.is_file() else ""
        enabled = blackarch_enabled(conf)
        plan = Plan(self.id, notes=[f"BlackArch repository: {'ACTIVE' if enabled else 'not enabled'}"])
        if answers.get("action") == "remove":
            self._remove(ctx, plan, conf_path, conf, enabled)
            return plan
        tools = answers.get("tools") if answers.get("tools") in ("core", "full") else "none"
        if not enabled:
            pin = normalise_checksum(answers.get("strap_checksum"))
            if not pin:
                plan.notes.append("BlackArch NOT enabled: no pinned strap.sh checksum (copy it from "
                                  "blackarch.org/downloads.html after checking it; strap.sh never runs unverified)")
                return plan
            self._enable(ctx, plan, conf_path, pin)
        if tools != "none":
            self._tools(ctx, plan, tools, will_enable=not enabled)
        return plan

    def _enable(self, ctx: Context, plan: Plan, conf_path: Path, pin: str) -> None:
        strap = ctx.paths.run_dir(ctx.journal.run_id or "blackarch") / "blackarch" / "strap.sh"
        tag = "ONE-WAY (D16)"
        plan.actions += [
            Step("blackarch.backup", f"Back up {conf_path} before BlackArch", kind="backup", path=str(conf_path)),
            Step("blackarch.download", f"Download strap.sh from {BLACKARCH_STRAP} into the run folder", kind="repo",
                 needs_network=True, reversible=False, path=str(strap), run=self._download),
            Step("blackarch.checksum", f"Verify strap.sh against the pinned checksum {pin[:12]}… BEFORE it runs",
                 kind="check", reversible=False, path=str(strap), content=pin, run=self._verify_checksum),
            Step("blackarch.secure", f"Copy strap.sh into the root-only {ROOT_DIR} and verify that copy again",
                 kind="check", reversible=False, path=str(strap), content=pin, run=self._secure_copy,
                 details=["the copy that runs is root's: the user cannot change it after the check"]),
            Step("blackarch.strap", f"{tag}: run strap.sh as root (adds the BlackArch repository, keyring, mirrors)",
                 kind="repo", reversible=False, one_way=True, argv=("bash", ROOT_STRAP), sudo=True,
                 details=["excluded from rollback promises (D16); pacman.conf was backed up first"]),
            Step("blackarch.cleanup", "Delete the downloaded strap.sh and its root copy", kind="command",
                 reversible=False, path=str(strap), run=self._cleanup),
        ]
        plan.notes.append(f"{tag}: strap.sh changes pacman.conf, keys and mirrors; rollback does not undo it")

    def _tools(self, ctx: Context, plan: Plan, tools: str, *, will_enable: bool) -> None:
        pm = package_manager(ctx)
        multilib = gate(["multilib"], {"multilib"}, pm.repos, distro="arch", state_dir=pm.state_dir)
        if multilib.actions:
            plan.notes.append("[multilib] is enabled for BlackArch (its own plan line; pacman.conf backed up)")
        plan.actions += multilib.actions
        prereq = install_plan(ctx, self.id, PREREQ_IDS)
        plan.actions += prereq.actions
        plan.notes += prereq.notes
        groups = ("blackarch",) if tools == "full" else CORE_GROUPS
        if not will_enable and self._groups_installed(ctx, groups):
            plan.notes.append(f"BlackArch {tools}: every package of {', '.join(groups)} is installed — nothing to do")
            return
        plan.actions.append(Step(
            "blackarch.tools", f"Install BlackArch {tools} ({', '.join(groups)})", kind="package", reversible=False,
            needs_network=True, argv=pm.native.install_argv(list(groups)), sudo=True,
            details=["no --overwrite '*': a file conflict stops pacman instead of replacing other packages' files"]))
        if tools == "full":
            plan.notes.append("BlackArch full carries every cyber-preset tool: Applications skips that preset (APP-004)")

    @staticmethod
    def _groups_installed(ctx: Context, groups: tuple[str, ...]) -> bool:
        offered = ctx.runner.run(["pacman", "-Sgq", *groups], mutating=False)
        have = ctx.runner.run(["pacman", "-Qgq", *groups], mutating=False)
        wanted = set(offered.stdout.split())
        return bool(wanted) and wanted <= set(have.stdout.split())

    def _remove(self, ctx: Context, plan: Plan, conf_path: Path, conf: str, enabled: bool) -> None:
        if not enabled:
            plan.notes.append("BlackArch is not present — nothing to remove")
            return
        pm = package_manager(ctx)
        remove = pm.native.remove_action(list(KEYRING_PACKAGES))
        if remove is not None:
            remove.id = "blackarch.remove-keyring"
            plan.actions.append(remove)
        new = remove_section(conf)
        plan.actions.append(
            Step("blackarch.conf", f"Remove the [blackarch] section from {conf_path}", kind="file", path=str(conf_path),
                 content=new, mode="0644", diff=unified_diff(conf, new, str(conf_path))))
        if ctx.runner.run(["pacman-key", "--list-keys", BLACKARCH_KEY], mutating=False).ok:
            plan.actions.append(Step(
                "blackarch.key", f"Delete the BlackArch key {BLACKARCH_KEY} from the pacman keyring", kind="repo",
                reversible=False, argv=("pacman-key", "--delete", BLACKARCH_KEY), sudo=True))
        else:
            plan.notes.append("the BlackArch key is not in the pacman keyring — nothing to delete")
        plan.actions.append(Step("blackarch.refresh", "Refresh the package databases", kind="repo", reversible=False,
                                 needs_network=True, argv=("pacman", "-Syy"), sudo=True))
        plan.notes.append("kept: installed BlackArch tools (remove them yourself; `pacman -Sl blackarch` lists them "
                          "before this step) and /etc/pacman.d/blackarch-mirrorlist if no package owns it")

    # --------------------------------------------------------- apply steps
    def apply(self, ctx: Context, plan: Plan) -> ModuleResult:
        result = super().apply(ctx, plan)
        cleanup = next((a for a in plan.actions if a.id == "blackarch.cleanup"), None)
        if cleanup is not None and cleanup.id not in result.done + result.failed:
            # the strap failed: the downloaded script and its root copy must not stay behind
            out = self._cleanup(ctx, cleanup)
            result.messages.append("blackarch.cleanup: " + (out.message or "removed the downloaded strap.sh"))
        if result.status == COMPLETED and {"blackarch.strap", "blackarch.tools"} & set(result.done):
            ctx.facts[ENABLED_NOW] = True
        return result

    def _download(self, ctx: Context, step: Step) -> Outcome:
        strap = Path(step.path)
        if not ctx.dry_run:
            strap.parent.mkdir(parents=True, exist_ok=True)
        res = ctx.runner.run(["curl", "-fsSL", "--proto", "=https", "--tlsv1.2", "-o", str(strap), BLACKARCH_STRAP],
                             timeout=300)
        return Outcome(res.ok, "" if res.ok else f"download failed (exit code {res.returncode})", {"rc": res.returncode})

    def _verify_checksum(self, ctx: Context, step: Step) -> Outcome:
        if ctx.dry_run:
            return Outcome(True, "dry run: nothing downloaded")
        strap, pin = Path(step.path), str(step.content)
        if not strap.is_file():
            return Outcome(False, "strap.sh not found after the download")
        got = checksum(strap, len(pin))
        if got != pin:
            strap.unlink(missing_ok=True)
            return Outcome(False, f"strap.sh checksum MISMATCH (pinned {pin}, got {got}): file deleted, NOT run; "
                                  "check blackarch.org/downloads.html and update the pin only if the new value is "
                                  "published there")
        ctx.log.info("strap.sh checksum matches the pinned value")
        return Outcome(True, extra={"checksum": got})

    def _secure_copy(self, ctx: Context, step: Step) -> Outcome:
        """Root's own copy of the verified strap.sh, hashed again as root: that copy is the one that runs.

        The download sits in the user's run folder, which the user can change while sudo asks for the password;
        the copy in the root-only directory cannot be, so its checksum is the one that decides (v4.1.1 301).
        """
        if ctx.dry_run:
            return Outcome(True, "dry run: nothing downloaded")
        strap, pin = Path(step.path), str(step.content)
        for argv in (["install", "-d", "-m", "0700", "-o", "root", "-g", "root", ROOT_DIR],
                     ["install", "-m", "0700", "-o", "root", "-g", "root", str(strap), ROOT_STRAP]):
            res = ctx.runner.run(argv, sudo=True)
            if not res.ok:
                ctx.runner.run(["rm", "-rf", ROOT_DIR], sudo=True)
                return Outcome(False, f"copying strap.sh to {ROOT_DIR} failed ({failure_reason(res)}); NOT run")
        res = ctx.runner.run(["sha256sum" if len(pin) == 64 else "sha1sum", ROOT_STRAP], sudo=True, mutating=False)
        fields = res.stdout.split() if res.ok else []
        got = fields[0].lower() if fields else ""
        if got != pin:
            ctx.runner.run(["rm", "-rf", ROOT_DIR], sudo=True)
            strap.unlink(missing_ok=True)
            return Outcome(False, f"root copy of strap.sh checksum MISMATCH (pinned {pin}, got {got or 'nothing'}): "
                                  "deleted, NOT run")
        ctx.log.info("root copy of strap.sh matches the pinned checksum")
        return Outcome(True, extra={"checksum": got, "copy": ROOT_STRAP})

    def _cleanup(self, ctx: Context, step: Step) -> Outcome:
        if not ctx.dry_run:
            Path(step.path).unlink(missing_ok=True)
        res = ctx.runner.run(["rm", "-rf", ROOT_DIR], sudo=True)
        return Outcome(res.ok, "" if res.ok else f"removing {ROOT_DIR} failed ({failure_reason(res)})")

    # -------------------------------------------------------------- verify
    def verify(self, ctx: Context, plan: Plan) -> list[Check]:
        if ctx.dry_run:
            return []
        if any(a.id == "blackarch.strap" for a in plan.actions):
            res = ctx.runner.run(["pacman-key", "--finger", BLACKARCH_KEY], sudo=True, mutating=False)
            return [Check("blackarch:key", res.ok, BLACKARCH_KEY)]
        return []
