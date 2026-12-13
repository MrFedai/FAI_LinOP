"""M11 container run contract (UNIT, FakeRunner + tmp HOME — no container, no package manager, no sudo here).

* tests/integration/container.toml is a valid profile and enables only the container-safe module set;
* planning it per family produces only container-safe actions (official packages, files under $HOME, pinned
  clones, chsh, fc-cache) — never a removal, a repository change or a file outside $HOME;
* after one apply the same plan is empty (what the CI `again` stage asserts on the real distro);
* tests/integration/container_check.py refuses to run outside a container / without LINOP_REAL_RUN=1 / as root,
  and its journal / baseline helpers behave.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from fai_linop.core.profile import Profile
from fai_linop.core.registry import default_registry
from fai_linop.package.base import PathAction
from fai_linop.package.mapping import Catalog
from fai_linop.terminal import CloneAction
from m5kit import USER, context, offered_names, runner_for

REPO = Path(__file__).resolve().parents[2]
PROFILE = REPO / "tests" / "integration" / "container.toml"
HELPER = REPO / "tests" / "integration" / "container_check.py"
CI = REPO / ".github" / "workflows" / "ci.yml"
SAFE_MODULES = {"apps.install", "terminal.terminator", "terminal.zsh"}  # fonts.manager: not in `apply` (K-2)
SAFE_KINDS = {"package", "file", "git", "chsh", "command"}
SAFE_COMMANDS = {"fc-cache", "pacman.refresh", "apt.refresh", "dnf.refresh"}


@pytest.fixture(autouse=True)
def system(monkeypatch, tmp_path):
    monkeypatch.setenv("LOGNAME", USER)
    shells = tmp_path / "shells"
    shells.write_text("/bin/sh\n/bin/bash\n/usr/bin/zsh\n")
    monkeypatch.setattr("fai_linop.terminal.ETC_SHELLS", shells)


@pytest.fixture(scope="module")
def helper():
    spec = importlib.util.spec_from_file_location("container_check", HELPER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


def enabled_modules():
    profile = Profile.load(PROFILE)
    return [m for m in default_registry().flow() if profile.module_enabled(m.id)]  # what `linop apply` runs


# ------------------------------------------------------------------ profile
def test_container_profile_is_valid_and_names_every_module():
    profile = Profile.load(PROFILE)
    registry = default_registry()
    assert profile.validate(known_modules=[m.id for m in registry.all_modules()],
                            known_packages=Catalog.load().packages) == []
    # deferred modules (D38 e) keep their explicit key: read and ignored, never deleted
    assert set(profile.data["modules"]) == {m.id for m in registry.all_modules()}, "every module explicit on / off"


def test_container_profile_enables_only_the_container_safe_set():
    assert {m.id for m in enabled_modules()} == SAFE_MODULES
    profile = Profile.load(PROFILE)
    assert profile.setting("packages", "groups") == ["base"]
    assert profile.setting("packages", "flatpak_fallback") is False


def plan_all(make_ctx, tmp_path, family, runner):
    ctx = context(make_ctx, tmp_path, family=family, runner=runner, profile=PROFILE.read_text(encoding="utf-8"))
    plans = {}
    for module in enabled_modules():
        answers = module.default_answers(ctx)
        assert not [p for p in module.validate(ctx, answers) if p.blocking], module.id
        plans[module.id] = (module, module.plan(ctx, answers))
    return ctx, plans


@pytest.mark.parametrize("family", ["arch", "debian", "fedora"])
def test_planned_actions_are_container_safe(make_ctx, tmp_path, family):
    home = Path.home()
    runner = runner_for(family, programs={"git": None, "fc-list": None, "fc-match": None, "fc-cache": None})
    _, plans = plan_all(make_ctx, tmp_path, family, runner)
    kinds = set()
    for module_id, (_, plan) in plans.items():
        for action in plan.actions:
            kinds.add(action.kind)
            assert action.kind in SAFE_KINDS, f"{module_id}: {action.id} is {action.kind}"
            assert not action.id.endswith((".remove", ".clean-cache", ".upgrade")), f"{module_id}: {action.id}"
            assert not action.id.startswith("repo."), f"{module_id}: {action.id} changes a repository"
            if action.kind == "command":
                assert action.id in SAFE_COMMANDS, f"{module_id}: {action.id}"
            if isinstance(action, PathAction):
                assert Path(action.path).is_relative_to(home), f"{module_id}: {action.path} outside $HOME"
                assert not action.sudo
            if isinstance(action, CloneAction):
                # ONE-WAY except Oh-My-Zsh and the plugins fetched into the ~/.oh-my-zsh this run creates:
                # rollback removes that folder with everything in it (K-6)
                omz = Path(action.dest).is_relative_to(home / ".oh-my-zsh")
                assert Path(action.dest).is_relative_to(home) and (action.one_way or omz) and not action.sudo
    assert {"package", "file", "git", "chsh"} <= kinds  # the run exercises every kind it claims to
    assert all(not c.executed or not c.mutating for c in runner.calls), "planning changed something"


def fake_clones(home: Path) -> None:
    """What the pinned clones leave behind (the FakeRunner does not create files)."""
    omz = home / ".oh-my-zsh"
    (omz / "plugins" / "git").mkdir(parents=True, exist_ok=True)
    (omz / "oh-my-zsh.sh").write_text("# omz\n")
    for name in ("zsh-autosuggestions", "zsh-syntax-highlighting"):
        (omz / "custom" / "plugins" / name).mkdir(parents=True, exist_ok=True)
        (omz / "custom" / "plugins" / name / f"{name}.zsh").write_text("#\n")


@pytest.mark.parametrize("family", ["arch", "debian", "fedora"])
def test_second_run_of_the_container_profile_plans_nothing(make_ctx, tmp_path, family):
    """The CI `again` stage on a real distro; here with FakeRunner: apply once, then the same plan is empty."""
    first = runner_for(family)
    ctx, plans = plan_all(make_ctx, tmp_path, family, first)
    for module_id, (module, plan) in plans.items():
        result = module.apply(ctx, plan)
        assert not result.failed, f"{module_id}: {result.failed} {result.messages}"
    fake_clones(Path.home())
    programs = {"zsh": "/usr/bin/zsh", "terminator": "/usr/bin/terminator"}
    again = runner_for(family, installed=offered_names(family), programs=programs, login="/usr/bin/zsh")
    (tmp_path / "again").mkdir()
    _, plans = plan_all(make_ctx, tmp_path / "again", family, again)
    leftovers = {mid: [a.id for a in plan.actions] for mid, (_, plan) in plans.items() if plan.actions}
    assert leftovers == {}


def test_deployed_terminator_config_is_byte_identical(make_ctx, tmp_path):
    ctx, plans = plan_all(make_ctx, tmp_path, "debian", runner_for("debian"))
    module, plan = plans["terminal.terminator"]
    module.apply(ctx, plan)
    deployed = Path.home() / ".config" / "terminator" / "config"
    assert deployed.read_bytes() == (REPO / "configs" / "terminator" / "config").read_bytes()  # D8


# ------------------------------------------------------------------ helper guards
def test_helper_refuses_without_real_run_flag(helper):
    assert "LINOP_REAL_RUN" in helper.refusal({}, "/.dockerenv", 1000)
    assert "LINOP_REAL_RUN" in helper.refusal({"LINOP_REAL_RUN": "yes"}, "/.dockerenv", 1000)


def test_helper_refuses_outside_a_container_and_as_root(helper):
    env = {"LINOP_REAL_RUN": "1"}
    assert "not inside a container" in helper.refusal(env, "", 1000)
    assert "not as root" in helper.refusal(env, "/.dockerenv", 0)
    assert helper.refusal(env, "/.dockerenv", 1000) == ""


@pytest.mark.parametrize("marker", ["/.dockerenv", "/run/.containerenv", "/run/systemd/container"])
def test_helper_container_markers(helper, tmp_path, marker):
    assert helper.in_container(tmp_path, {}) == ""
    target = tmp_path / marker.lstrip("/")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("")
    assert helper.in_container(tmp_path, {}) == marker


def test_helper_container_env_variable(helper, tmp_path):
    assert helper.in_container(tmp_path, {"container": "podman"}) == "$container=podman"


def test_helper_main_refuses_on_this_machine(helper, monkeypatch, capsys):
    monkeypatch.delenv("LINOP_REAL_RUN", raising=False)
    assert helper.main(["apply"]) == 2
    assert "refused" in capsys.readouterr().err


def test_helper_rejects_unknown_stage(helper):
    with pytest.raises(SystemExit):
        helper.main(["deploy-everything"])


def test_helper_journal_reading_and_applied_steps(helper, tmp_path):
    run = tmp_path / "runs" / "20261129-120000-abcd"
    run.mkdir(parents=True)
    entries = [
        {"module": "", "action": "run", "status": "started", "phase": "start"},
        {"module": "terminal.zsh", "action": "zsh.pkg", "status": "completed", "phase": "apply"},
        {"module": "terminal.zsh", "action": "x", "status": "completed", "phase": "apply", "dry_run": True},
        {"module": "fonts.manager", "action": "fc-cache", "status": "failed", "phase": "apply"},
    ]
    (run / "journal.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
    (tmp_path / "runs" / "empty").mkdir()
    found = helper.runs(tmp_path)
    assert [r for r, _ in found] == ["20261129-120000-abcd"]
    assert helper.applied_steps(found[0][1]) == ["terminal.zsh:zsh.pkg"]


def test_helper_baseline_compare(helper, tmp_path):
    (tmp_path / ".zshrc").write_text("# mine\n")
    before = helper.snapshot(tmp_path, "/bin/bash")
    assert helper.compare(before, helper.snapshot(tmp_path, "/bin/bash")) == []
    (tmp_path / ".config" / "terminator").mkdir(parents=True)
    (tmp_path / ".config" / "terminator" / "config").write_text("x")
    (tmp_path / ".zshrc").write_text("# changed\n")
    problems = helper.compare(before, helper.snapshot(tmp_path, "/usr/bin/zsh"))
    assert len(problems) == 3
    assert any("terminator/config: expected absent" in p for p in problems)
    assert any("login shell" in p for p in problems)


# ------------------------------------------------------------------ CI workflow
IMAGES = ("archlinux:latest", "debian:13", "ubuntu:24.04", "ubuntu:26.04", "fedora:latest")


def test_ci_container_matrix_runs_every_stage(helper):
    """Text checks always (the dev environment has no YAML parser); the CI lint job parses the YAML itself."""
    text = CI.read_text(encoding="utf-8")
    for job in ("  lint:", "  unit:", "  containers:"):
        assert f"\n{job}\n" in text, job
    for image in IMAGES:
        assert f"image: {image}\n" in text, image
    for stage in helper.STAGES:
        assert f"container_check.py {stage}" in text, stage
    assert "LINOP_REAL_RUN=1" in text and "--user arcontest" in text  # normal user with sudo (D15)
    assert "yaml.safe_load" in text  # the lint job proves the workflow parses
    assert ". /etc/os-release" in text and "it-distribution.txt" in text  # latest tags: the release is recorded


def test_ci_matrix_allows_failure_only_with_a_reason():
    """Text based (no YAML dependency): one block per matrix entry, from its ``- name:`` line to the next one."""
    text = CI.read_text(encoding="utf-8")
    include = text[text.index("        include:\n"):text.index("\n    env:\n")]
    entries = re.split(r"^          - name: ", include, flags=re.M)[1:]
    images = [re.search(r"^            image: (\S+)$", e, re.M).group(1) for e in entries]
    assert tuple(images) == IMAGES
    flags = [re.search(r"^            allow_failure: (true|false)$", e, re.M).group(1) for e in entries]
    assert [image for image, flag in zip(images, flags) if flag == "true"] == []  # 26.04 is a D34j target, released
    for entry, flag in zip(entries, flags):
        if flag == "true":
            assert re.search(r"^            reason: >-\n              \S", entry, re.M)
