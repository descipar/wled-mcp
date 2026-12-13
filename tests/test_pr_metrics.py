"""Issue #280: the per-PR metrics summary (ISSUE-280-DEC-001).

Drives ``scripts/pr_metrics.py`` with synthetic PR bodies and an injected ``gh`` runner; no
network and no GitHub access. The documented example line in ``docs/AGENT-WORKFLOW.md`` must
parse (drift guard).
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "pr_metrics.py"


def load_module() -> Any:
    spec = importlib.util.spec_from_file_location("pr_metrics", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


pr_metrics = load_module()


def pr(number: int, body: str | None, merged: str = "2026-12-14T10:00:00Z") -> dict[str, Any]:
    return {"number": number, "mergedAt": merged, "body": body}


def line(**overrides: str) -> str:
    fields = {"rounds": "0", "findings": "0", "model": "opus", "cost": "n/a", **overrides}
    return "wled-metrics: " + " ".join(f"{k}={v}" for k, v in fields.items())


def test_documented_example_line_parses() -> None:
    text = (ROOT / "docs" / "AGENT-WORKFLOW.md").read_text(encoding="utf-8")
    section = text.split("## Per-PR metrics", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"```text\n(.*?)\n```", section, re.DOTALL)
    assert len(blocks) == 1
    status, record, _ = pr_metrics.parse_body(blocks[0])
    assert status == "valid" and record is not None
    assert record["cost_k"] == 420 and record["depth"] == "full"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("rounds=1 findings=2 model=opus cost=420k", {"cost_k": 420, "models": ["opus"]}),
        ("rounds=0 findings=0 model=opus+gpt-5.1 cost=n/a", {"cost_k": None, "cost_unit": None}),
        ("rounds=0 findings=0 model=opus cost=12calls", {"cost_k": None, "cost_unit": "calls"}),
        ("rounds=0 findings=0 model=unknown cost=1k future=x", {"depth": None}),
        ("cost=1k MODEL=Opus Rounds=2 findings=3", {"rounds": 2, "models": ["opus"]}),
        ("rounds=0 findings=0 model=opus cost=420K", {"cost_k": 420}),
    ],
)
def test_valid_lines(text: str, expected: dict[str, Any]) -> None:
    record, reason = pr_metrics.parse_line(text)
    assert reason == "" and record is not None
    for key, value in expected.items():
        assert record[key] == value


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("rounds=1 findings=2 model=opus", "missing key cost"),
        ("rounds=x findings=2 model=opus cost=n/a", "invalid rounds"),
        ("rounds=-1 findings=2 model=opus cost=n/a", "invalid rounds"),
        ("rounds=1 findings=2 model=op us cost=n/a", "token is not key=value"),
        ("rounds=1 findings=2 model=a++b cost=n/a", "invalid model"),
        ("rounds=1 findings=2 model=opus cost=$5", "invalid cost"),
        ("rounds=1 findings=2 model=opus cost=420", "invalid cost"),
        ("rounds=1 findings=2 model=opus cost=n/a depth=deep", "invalid depth"),
        ("rounds=\u0661 findings=2 model=opus cost=n/a", "invalid rounds"),
        ("rounds=1 findings=2 model=opus cost=\u0663k", "invalid cost"),
        ("rounds=1\u00a0findings=2 model=opus cost=n/a", "missing key findings"),
        ("rounds=1 findings=2 findings=3 model=opus cost=n/a", "repeated key"),
        ("rounds=1 rounds=2 findings=2 model=opus cost=n/a", "repeated key"),
        ("rounds=<n> findings=<n> model=<id> cost=<k>k|n/a", "invalid rounds"),
    ],
)
def test_invalid_lines(text: str, reason: str) -> None:
    record, got = pr_metrics.parse_line(text)
    assert record is None and got == reason


def test_body_statuses() -> None:
    assert pr_metrics.parse_body(None)[0] == "missing"
    assert pr_metrics.parse_body("text only\n\nno metrics")[0] == "missing"
    assert pr_metrics.parse_body("intro\r\n" + line(rounds="1") + "\r\n")[0] == "valid"
    assert pr_metrics.parse_body(line() + "\n" + line(rounds="2"))[0] == "duplicate"
    assert pr_metrics.parse_body(line(cost="x"))[0] == "malformed"


def test_quoted_example_in_code_fence_is_not_a_metric() -> None:
    body = "Format:\n```text\n" + line(rounds="9") + "\n```\n" + line(rounds="1")
    status, record, _ = pr_metrics.parse_body(body)
    assert status == "valid" and record["rounds"] == 1


def test_summary_aggregation() -> None:
    prs = [
        pr(10, "x\n" + line(rounds="0", findings="1", cost="100k", depth="light")),
        pr(11, line(rounds="2", findings="4", model="opus+other", cost="300k", depth="full")),
        pr(12, line(rounds="0", findings="0", cost="n/a")),
        pr(13, line(rounds="1", findings="1", cost="7calls")),
        pr(14, "no line"),
        pr(15, None),
        pr(16, line() + "\n" + line()),
        pr(17, "wled-metrics: rounds=1"),
    ]
    summary = pr_metrics.summarize(prs)
    assert summary["prs"] == 8
    assert (summary["with_metrics"], summary["without_metrics"]) == (4, 2)
    assert summary["malformed_or_duplicate"] == 2
    assert summary["missing"] == [14, 15]
    assert summary["rounds_distribution"] == {"0": 2, "1": 1, "2": 1}
    assert summary["rounds_mean"] == 0.75
    assert summary["findings_total"] == 6
    assert summary["models"] == {"opus": 4, "other": 1}
    assert summary["depths"] == {"full": 1, "light": 1}
    assert (summary["cost_k_total"], summary["cost_k_reported"], summary["cost_n_a"]) == (400, 2, 1)
    assert summary["cost_other_unit"] == {"calls": 1}
    assert [(p["number"], p["status"]) for p in summary["problems"]] == [
        (16, "duplicate"),
        (17, "malformed"),
    ]


def test_empty_selection_has_no_mean() -> None:
    summary = pr_metrics.summarize([])
    assert summary["with_metrics"] == 0 and summary["rounds_mean"] is None
    assert "PRs considered: 0" in pr_metrics.render(summary)


def test_since_pr_number_and_date() -> None:
    prs = [
        pr(5, None, "2026-12-01T00:00:00Z"),
        pr(6, None, "2026-12-13T23:59:59Z"),
        pr(7, None, "2026-12-14T00:00:00Z"),
        pr(8, None, "not a date"),
    ]
    by_number = pr_metrics.select(prs, pr_metrics.parse_since("7"))
    assert [p["number"] for p in by_number] == [7, 8]
    by_date = pr_metrics.select(prs, pr_metrics.parse_since("2026-12-14"))
    assert [p["number"] for p in by_date] == [7]
    assert pr_metrics.select(prs, None) == prs
    with pytest.raises(ValueError, match="--since"):
        pr_metrics.parse_since("yesterday")


class FakeGh:
    def __init__(self, payload: Any) -> None:
        self.payload = payload
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        return self.payload if isinstance(self.payload, str) else json.dumps(self.payload)


def test_main_uses_one_read_only_gh_call(capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGh([pr(20, line(rounds="1", findings="2", cost="50k")), pr(21, "none")])
    assert pr_metrics.main(["--since", "20", "--limit", "50"], runner=gh) == 0
    assert len(gh.calls) == 1
    assert gh.calls[0][:2] == ["pr", "list"] and "--state" in gh.calls[0]
    assert not {"edit", "comment", "api", "-X", "--method"} & set(gh.calls[0])
    out = capsys.readouterr().out
    assert "with a valid metrics line: 1" in out and "missing: #21" in out
    assert "cost: 50k over 1 PR(s)" in out


def test_main_json_input_file_and_no_body_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = "private-note-" + "xyz"
    path = tmp_path / "prs.json"
    path.write_text(json.dumps([pr(1, secret + "\n" + line(cost="x"))]), encoding="utf-8")
    assert pr_metrics.main(["--input", str(path), "--json"], runner=FakeGh("unused")) == 0
    out = capsys.readouterr().out
    assert secret not in out
    data = json.loads(out)
    assert data["problems"] == [{"number": 1, "status": "malformed", "reason": "invalid cost"}]
    assert data["truncated"] is False


def test_main_flags_a_list_that_reached_the_limit(capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGh([pr(1, None), pr(2, None)])
    assert pr_metrics.main(["--limit", "2"], runner=gh) == 0
    assert "reached --limit" in capsys.readouterr().out


@pytest.mark.parametrize("payload", ["not json", "{}", '[{"number": "x"}]', "[1]"])
def test_unreadable_input_exits_two(payload: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert pr_metrics.main([], runner=FakeGh(payload)) == 2
    assert capsys.readouterr().err.startswith("error:")


def test_gh_failure_and_bad_options_exit_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def failing(args: list[str]) -> str:
        raise pr_metrics.Unreadable("gh exited with 1")

    assert pr_metrics.main([], runner=failing) == 2
    assert pr_metrics.main(["--since", "soon"], runner=FakeGh([])) == 2
    assert pr_metrics.main(["--input", str(tmp_path / "missing.json")], runner=FakeGh([])) == 2
    assert capsys.readouterr().err.count("error:") == 3


def test_text_output_truncates_a_long_missing_list_json_keeps_it() -> None:
    summary = pr_metrics.summarize([pr(n, None) for n in range(1, 31)])
    text = pr_metrics.render(summary)
    assert "newest 20 of 30" in text and "#30" in text and "#10," not in text
    assert len(summary["missing"]) == 30


def test_run_gh_decodes_utf8_and_reports_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class Done:
        returncode = 0
        stdout = "[]"

    def fake_run(cmd: list[str], **kwargs: Any) -> Any:
        seen.update(kwargs, cmd=cmd)
        return Done()

    monkeypatch.setattr(pr_metrics.subprocess, "run", fake_run)
    assert pr_metrics.run_gh(["pr", "list"]) == "[]"
    assert seen["encoding"] == "utf-8" and seen["cmd"][0] == "gh"
    Done.returncode = 1
    with pytest.raises(pr_metrics.Unreadable):
        pr_metrics.run_gh(["pr", "list"])
