"""RunLog + Masker (SYS-022)."""

from __future__ import annotations

from fai_linop.core.log import Masker, RunLog, read_log
from helpers import output


def test_log_file_gets_everything_console_stays_short(tmp_path, console):
    path = tmp_path / "logs" / "run.jsonl"
    with RunLog(console, path, run_id="r1") as log:
        log.info("installing zsh")
        log.debug("package list: zsh zsh-completions")
        log.warning("slow network")
        log.error("failed")
        log.success("done")
    events = read_log(path)
    assert [e["level"] for e in events] == ["info", "debug", "warning", "error", "info"]
    assert all(e["run"] == "r1" and "ts" in e for e in events)
    shown = output(console)
    assert "installing zsh" in shown and "package list" not in shown  # details only with -v (D30)
    assert "! slow network" in shown and "✗ failed" in shown and "✓ done" in shown


def test_verbose_shows_details(tmp_path, console):
    with RunLog(console, tmp_path / "l.jsonl", verbose=True) as log:
        log.debug("package list: zsh")
    assert "package list: zsh" in output(console)


def test_no_file_without_path(console):
    log = RunLog(console)
    log.info("hello")
    log.close()
    assert "hello" in output(console)


def test_masker_values_and_pairs():
    m = Masker(["hunter22"])
    assert m.mask("login hunter22 ok") == "login **** ok"
    assert m.mask("--password=abc token: xyz api_key=k1") == "--password=**** token: **** api_key=****"
    assert m.mask_value({"a": ["hunter22", 3]}) == {"a": ["****", 3]}
    m.add("x")  # too short to mask safely
    assert m.mask("x marks") == "x marks"


def test_console_output_is_masked(tmp_path, console):
    with RunLog(console, tmp_path / "l.jsonl") as log:
        log.masker.add("topsecret")
        log.info("value topsecret", extra="topsecret")
    assert "topsecret" not in output(console)
    assert "topsecret" not in (tmp_path / "l.jsonl").read_text()


def test_rich_markup_in_messages_is_not_interpreted(tmp_path, console):
    with RunLog(console, None) as log:
        log.info("[bold]literal[/bold]")
    assert "[bold]literal[/bold]" in output(console)
