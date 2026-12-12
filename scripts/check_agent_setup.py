"""Validate repository agent definitions without launching models or network calls."""

import re
import sys
import tomllib
from pathlib import Path

from sync_agents import SOURCE_STEMS, sync

# Guidance files must not cite a superseded decision as active (issue #281). History
# (the decision log, issue records, stage and validation documents) is not scanned.
GUIDANCE_FILES = (
    "AGENTS.md",
    "agents/*.md",
    "docs/AGENT-WORKFLOW.md",
    "docs/STAGE-2-PARALLEL-PLAN.md",
    "docs/agent-workflow/*.md",
    "docs/ROADMAP.md",
    "docs/DEVELOPMENT.md",
    "CONTRIBUTING.md",
)
REGISTRY_HEADING = "## Superseded decisions"
DECISION_ID = r"(?:ISSUE-\d+-)?(?:DEC|OPEN)-\d+"


def _decision_headings(root: Path) -> set[str]:
    files = [root / "docs/DECISIONS.md", *sorted((root / "docs/decisions").glob("*.md"))]
    found: set[str] = set()
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        found.update(re.findall(rf"^#{{2,4}} ({DECISION_ID})\b", text, re.MULTILINE))
    return found


def _registry(root: Path) -> tuple[dict[str, str], list[str]]:
    """Parse the `Superseded decisions` table of the decision log (ID -> replacement)."""
    errors: list[str] = []
    try:
        lines = (root / "docs/DECISIONS.md").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        return {}, [f"docs/DECISIONS.md: {exc}"]
    if REGISTRY_HEADING not in lines:
        return {}, [f"docs/DECISIONS.md: missing section '{REGISTRY_HEADING}'"]
    registry: dict[str, str] = {}
    rows = 0
    for line in lines[lines.index(REGISTRY_HEADING) + 1 :]:
        if line.startswith("## "):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not line.startswith("|") or len(cells) < 3 or not re.fullmatch(DECISION_ID, cells[0]):
            continue
        rows += 1
        if not re.fullmatch(DECISION_ID, cells[1]):
            errors.append(f"docs/DECISIONS.md: superseded {cells[0]} has no replacing decision ID")
            continue
        registry[cells[0]] = cells[1]
    if not rows:
        errors.append(f"docs/DECISIONS.md: '{REGISTRY_HEADING}' lists no decisions")
    return registry, errors


def check_superseded(root: Path) -> list[str]:
    """Flag a registered superseded decision cited as active in guidance files."""
    registry, errors = _registry(root)
    headings = _decision_headings(root)
    for old, new in registry.items():
        for decision in (old, new):
            if decision not in headings:
                errors.append(f"superseded registry: {decision} has no decision heading")
    paths: set[Path] = set()
    for pattern in GUIDANCE_FILES:
        paths.update(path for path in root.glob(pattern) if path.is_file())
    for path in sorted(paths):
        relative = path.relative_to(root).as_posix()
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError) as exc:
            errors.append(f"{relative}: {exc}")
            continue
        for number, line in enumerate(lines, start=1):
            for old, new in registry.items():
                # A lookbehind keeps DEC-010 from matching inside ISSUE-12-DEC-010.
                if not re.search(rf"(?<![A-Za-z0-9-]){re.escape(old)}(?![A-Za-z0-9-])", line):
                    continue
                if "supersed" in line.lower() or new in line:
                    continue
                errors.append(
                    f"{relative}:{number}: superseded decision {old} cited as active "
                    f"(replaced by {new})"
                )
    return errors


def check(root: Path) -> list[str]:
    errors: list[str] = check_superseded(root)
    try:
        for relative in sync(root, check=True):
            errors.append(f"generated adapter drift: {relative}; run python scripts/sync_agents.py")
    except (OSError, ValueError, UnicodeError) as exc:
        errors.append(f"shared role sources: {exc}")
    expected = {
        "wled_coordinator",
        "wled_requirements",
        "wled_implementer",
        "wled_reviewer",
        "wled_completion",
        "wled_researcher",
    }
    found: set[str] = set()
    agent_dir = root / ".codex" / "agents"
    for path in sorted(agent_dir.glob("*.toml")):
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if set(data) != {"name", "description", "developer_instructions"}:
            errors.append(f"{path.name}: use only the three supported identity/instruction fields")
        for key in ("name", "description", "developer_instructions"):
            if not isinstance(data.get(key), str) or not data[key].strip():
                errors.append(f"{path.name}: missing nonempty {key}")
        name = data.get("name")
        if isinstance(name, str):
            if name in found:
                errors.append(f"{path.name}: duplicate role {name}")
            found.add(name)
            if path.stem != name:
                errors.append(f"{path.name}: filename must match role name")
        instructions = data.get("developer_instructions")
        for token in ("AGENTS.md", "docs/AGENT-WORKFLOW.md", "docs/DECISIONS.md"):
            if not isinstance(instructions, str) or token not in instructions:
                errors.append(f"{path.name}: missing workflow reference {token}")
    if found != expected:
        errors.append("agent role set does not match the six documented roles")
    try:
        config = tomllib.loads((root / ".codex/config.toml").read_text(encoding="utf-8"))
        agents = config.get("agents")
        if (
            config != {"agents": {"enabled": True, "max_concurrent_threads_per_session": 3}}
            or not isinstance(agents, dict)
            or type(agents.get("enabled")) is not bool
            or type(agents.get("max_concurrent_threads_per_session")) is not int
        ):
            errors.append(
                "project config must only enable agents and cap child concurrency at three"
            )
    except (OSError, tomllib.TOMLDecodeError) as exc:
        errors.append(f"project config: {exc}")
    required = [
        root / "AGENTS.md",
        root / "CLAUDE.md",
        root / "README.md",
        root / "docs/PROJECT.md",
        root / "agents/README.md",
        root / "docs/AGENT-WORKFLOW.md",
        root / "docs/RESEARCH.md",
        root / "docs/DECISIONS.md",
        root / "docs/decisions/README.md",
        root / "docs/agent-workflow/decision.template.md",
        root / "docs/agent-workflow/packet.template.md",
        root / "docs/agent-workflow/implementation.template.md",
        root / "docs/agent-workflow/review.template.md",
        root / "docs/agent-workflow/completion.template.md",
    ]
    required.extend(root / "agents" / f"{stem}.md" for stem in SOURCE_STEMS)
    required.extend(root / ".claude/agents" / f"wled_{stem}.md" for stem in SOURCE_STEMS)
    for path in required:
        if not path.is_file():
            errors.append(f"missing {path.relative_to(root)}")
            continue
        for target in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
            if "://" in target or target.startswith("#"):
                continue
            local = target.split("#", 1)[0]
            if local and not (path.parent / local).is_file():
                errors.append(f"{path.name}: missing local reference {local}")
    try:
        if (root / "CLAUDE.md").read_text(encoding="utf-8").strip() != "@AGENTS.md":
            errors.append("CLAUDE.md must import the shared AGENTS.md without duplicated rules")
    except OSError as exc:
        errors.append(f"Claude entrypoint: {exc}")
    return errors


if __name__ == "__main__":
    failures = check(Path(__file__).resolve().parents[1])
    for failure in failures:
        print(f"ERROR: {failure}", file=sys.stderr)
    if failures:
        raise SystemExit(1)
    print("Agent setup valid: six shared roles, synchronized adapters, inherited settings.")
    print("Static validation only; no model, network, product or hardware run performed.")
