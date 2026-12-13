"""Summarize the per-PR workflow metrics line of merged pull requests (issue #280).

Every PR body carries one line ``wled-metrics: rounds=<n> findings=<n> model=<id> cost=<v>
[depth=light|full]`` (docs/AGENT-WORKFLOW.md, "Per-PR metrics"; ISSUE-280-DEC-001).
``python scripts/pr_metrics.py [--since DATE|PR_NUMBER] [--json]`` reads merged PRs through
``gh pr list`` (or ``--input FILE``, a JSON list of ``{number, mergedAt, body}``) and prints
counts with, without and with a malformed or duplicate line, the rounds distribution, total
findings, per-model counts, the summed cost and the PRs missing a line.

Read-only: one ``gh pr list`` call, no write to GitHub, no body text in the output (only PR
numbers and short reasons). Exit 0 on success, 2 when the input is unreadable. Standard
library only; the tests inject the ``gh`` runner and never touch the network.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

MARKER = "wled-metrics:"
GH_TIMEOUT = 120
DEFAULT_LIMIT = 300
MISSING_SHOWN = 20
DEPTHS = ("light", "full")
_LINE = re.compile(r"^[ \t]*wled-metrics:(.*)$", re.IGNORECASE)
_INT = re.compile(r"^[0-9]{1,6}$")
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\+[A-Za-z0-9][A-Za-z0-9._-]*)*$")
_COST = re.compile(r"^([0-9]{1,9})([a-z]{1,8})$")

Runner = Callable[[list[str]], str]


class Unreadable(Exception):
    """The PR list could not be read or has an unexpected shape."""


def run_gh(args: list[str]) -> str:
    """Run ``gh`` and return stdout; raise ``Unreadable`` on any failure."""
    try:
        done = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=GH_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Unreadable(f"gh failed: {type(exc).__name__}") from exc
    if done.returncode != 0:
        raise Unreadable(f"gh exited with {done.returncode}")
    return done.stdout or ""


def _metric_lines(body: str) -> list[str]:
    """Candidate lines outside fenced code blocks (a quoted example is not a metric)."""
    lines: list[str] = []
    fenced = False
    for raw in body.replace("\r\n", "\n").split("\n"):
        if raw.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if not fenced:
            match = _LINE.match(raw)
            if match:
                lines.append(match.group(1))
    return lines


def parse_line(text: str) -> tuple[dict[str, Any] | None, str]:
    """Parse the part after ``wled-metrics:``; return (record, "") or (None, reason).

    Required keys are rounds, findings, model and cost; ``depth`` is optional; unknown keys
    are ignored (forward compatible). The cost is ``n/a`` or ``<int><unit>``, case-insensitive,
    where ``k`` means thousand tokens; another unit label is accepted but not summed.
    """
    pairs: dict[str, str] = {}
    for token in re.split(r"[ \t]+", text.strip(" \t")):
        if not token:
            continue
        key, sep, value = token.partition("=")
        if not sep or not key or not value:
            return None, "token is not key=value"
        key = key.lower()
        if key in pairs:
            return None, "repeated key"
        pairs[key] = value
    for key in ("rounds", "findings", "model", "cost"):
        if key not in pairs:
            return None, f"missing key {key}"
    for key in ("rounds", "findings"):
        if not _INT.match(pairs[key]):
            return None, f"invalid {key}"
    if not _MODEL.match(pairs["model"]):
        return None, "invalid model"
    cost = pairs["cost"]
    cost_k: int | None = None
    cost_unit: str | None = None
    if cost.lower() != "n/a":
        match = _COST.match(cost.lower())
        if not match:
            return None, "invalid cost"
        cost_unit = match.group(2)
        cost_k = int(match.group(1)) if cost_unit == "k" else None
    depth = pairs.get("depth")
    if depth is not None and depth.lower() not in DEPTHS:
        return None, "invalid depth"
    return {
        "rounds": int(pairs["rounds"]),
        "findings": int(pairs["findings"]),
        "models": pairs["model"].lower().split("+"),
        "cost_k": cost_k,
        "cost_unit": cost_unit,
        "depth": depth.lower() if depth else None,
    }, ""


def parse_body(body: str | None) -> tuple[str, dict[str, Any] | None, str]:
    """Return (status, record, reason); status is valid, missing, duplicate or malformed."""
    lines = _metric_lines(body or "")
    if not lines:
        return "missing", None, ""
    if len(lines) > 1:
        return "duplicate", None, f"{len(lines)} metrics lines"
    record, reason = parse_line(lines[0])
    if record is None:
        return "malformed", None, reason
    return "valid", record, ""


def parse_since(value: str) -> tuple[str, Any]:
    """A PR number (digits) or an ISO date or datetime (UTC when no offset is given)."""
    if re.fullmatch(r"[0-9]+", value):
        return "number", int(value)
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"--since is neither a PR number nor an ISO date: {value!r}") from exc
    return "date", moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _merged_at(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def select(prs: Sequence[dict[str, Any]], since: tuple[str, Any] | None) -> list[dict[str, Any]]:
    if since is None:
        return list(prs)
    kind, bound = since
    chosen: list[dict[str, Any]] = []
    for pr in prs:
        if kind == "number":
            keep = pr["number"] >= bound
        else:
            merged = _merged_at(pr.get("mergedAt"))
            keep = merged is not None and merged >= bound
        if keep:
            chosen.append(pr)
    return chosen


def summarize(prs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate the metrics lines of ``prs``; the result contains numbers only."""
    valid: list[tuple[int, dict[str, Any]]] = []
    missing: list[int] = []
    problems: list[dict[str, Any]] = []
    for pr in sorted(prs, key=lambda item: item["number"]):
        status, record, reason = parse_body(pr.get("body"))
        if status == "valid" and record is not None:
            valid.append((pr["number"], record))
        elif status == "missing":
            missing.append(pr["number"])
        else:
            problems.append({"number": pr["number"], "status": status, "reason": reason})
    rounds = Counter(r["rounds"] for _, r in valid)
    models = Counter(m for _, r in valid for m in r["models"])
    depths = Counter(r["depth"] for _, r in valid if r["depth"])
    units = Counter(r["cost_unit"] for _, r in valid if r["cost_unit"] not in (None, "k"))
    count = len(valid)
    return {
        "prs": len(prs),
        "with_metrics": count,
        "without_metrics": len(missing),
        "malformed_or_duplicate": len(problems),
        "rounds_distribution": {str(k): rounds[k] for k in sorted(rounds)},
        "rounds_mean": round(sum(r["rounds"] for _, r in valid) / count, 2) if count else None,
        "findings_total": sum(r["findings"] for _, r in valid),
        "models": dict(sorted(models.items())),
        "depths": dict(sorted(depths.items())),
        "cost_k_total": sum(r["cost_k"] for _, r in valid if r["cost_k"] is not None),
        "cost_k_reported": sum(1 for _, r in valid if r["cost_k"] is not None),
        "cost_n_a": sum(1 for _, r in valid if r["cost_unit"] is None),
        "cost_other_unit": dict(sorted(units.items())),
        "missing": missing,
        "problems": problems,
    }


def render(summary: dict[str, Any]) -> str:
    out = [
        f"PRs considered: {summary['prs']}",
        f"  with a valid metrics line: {summary['with_metrics']}",
        f"  without metrics: {summary['without_metrics']}",
        f"  malformed or duplicate: {summary['malformed_or_duplicate']}",
    ]
    if summary["with_metrics"]:
        dist = ", ".join(f"{k}: {v}" for k, v in summary["rounds_distribution"].items())
        out += [
            f"rounds: mean {summary['rounds_mean']}; distribution {dist}",
            f"findings (must-fix + should-fix): {summary['findings_total']}",
            "models: " + ", ".join(f"{k}: {v}" for k, v in summary["models"].items()),
            f"cost: {summary['cost_k_total']}k over {summary['cost_k_reported']} PR(s), "
            f"{summary['cost_n_a']} n/a",
        ]
        if summary["depths"]:
            out.append("depth: " + ", ".join(f"{k}: {v}" for k, v in summary["depths"].items()))
        if summary["cost_other_unit"]:
            other = ", ".join(f"{k}: {v}" for k, v in summary["cost_other_unit"].items())
            out.append(f"cost in another unit (not summed): {other}")
    missing = summary["missing"]
    if missing:
        shown = ", ".join(f"#{n}" for n in missing[-MISSING_SHOWN:])
        more = f" (newest {MISSING_SHOWN} of {len(missing)}; all in --json)"
        out.append("missing: " + shown + (more if len(missing) > MISSING_SHOWN else ""))
    for item in summary["problems"]:
        out.append(f"problem: #{item['number']} {item['status']} ({item['reason']})")
    if summary.get("truncated"):
        out.append("warning: the list reached --limit; older PRs may be missing")
    return "\n".join(out)


def load_prs(
    input_file: str | None, state: str, limit: int, repo: str | None, runner: Runner
) -> list[dict[str, Any]]:
    try:
        if input_file:
            with open(input_file, encoding="utf-8") as handle:
                data = json.load(handle)
        else:
            args = ["pr", "list", "--state", state, "--limit", str(limit)]
            args += ["--json", "number,mergedAt,body"]
            if repo:
                args += ["--repo", repo]
            data = json.loads(runner(args))
    except (OSError, ValueError) as exc:
        raise Unreadable(f"input unreadable: {type(exc).__name__}") from exc
    if not isinstance(data, list) or not all(
        isinstance(p, dict) and isinstance(p.get("number"), int) for p in data
    ):
        raise Unreadable("input is not a list of PR objects with a number")
    return data


def main(argv: Sequence[str] | None = None, runner: Runner = run_gh) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--input", help="JSON list of {number, mergedAt, body}; skips gh")
    parser.add_argument("--since", help="ISO date or datetime (mergedAt) or a PR number (minimum)")
    parser.add_argument("--state", choices=("merged", "open", "all"), default="merged")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--repo", help="OWNER/NAME; default is the repository of the checkout")
    parser.add_argument("--json", action="store_true", dest="as_json", help="print JSON")
    args = parser.parse_args(argv)
    try:
        since = parse_since(args.since) if args.since else None
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        prs = load_prs(args.input, args.state, args.limit, args.repo, runner)
    except Unreadable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    summary = summarize(select(prs, since))
    summary["truncated"] = not args.input and len(prs) >= args.limit
    print(json.dumps(summary, indent=2) if args.as_json else render(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
