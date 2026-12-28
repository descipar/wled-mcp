"""Expected MCP tool contract: the one hand-maintained list of tools (ISSUE-98-DEC-001).

Standard library only, so it stays an expectation and never a copy of the registry.
Tests compare the real registry and every served ``tools/list`` with it, and
``scripts/check_distribution.py`` loads it by path from the source checkout.

A pull request that adds a tool adds one ``ExpectedTool`` entry here at its registry
position, with its class (ISSUE-20-DEC-001 vocabulary) and its destructive flag.
"""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType


class ToolClass(StrEnum):
    """Tool classes of ISSUE-20-DEC-001; profiles include whole classes."""

    READ = "read"
    CONTROL = "control"
    MANAGE = "manage"


@dataclass(frozen=True)
class ExpectedTool:
    name: str
    tool_class: ToolClass
    destructive: bool
    group: str  # ISSUE-236-DEC-001; the tool-group expectation, independent of production


READ = ToolClass.READ
CONTROL = ToolClass.CONTROL
MANAGE = ToolClass.MANAGE

# Registry order; the only tool list in the test suite.
EXPECTED_TOOLS: tuple[ExpectedTool, ...] = (
    ExpectedTool("wled_list_devices", READ, destructive=False, group="core"),
    ExpectedTool("wled_get_service_status", READ, destructive=False, group="core"),
    ExpectedTool("wled_get_state", READ, destructive=False, group="core"),
    ExpectedTool("wled_get_effects", READ, destructive=False, group="core"),
    ExpectedTool("wled_get_palettes", READ, destructive=False, group="core"),
    ExpectedTool("wled_search_effects", READ, destructive=False, group="core"),
    ExpectedTool("wled_get_live_snapshot", READ, destructive=False, group="diagnostics"),
    ExpectedTool("wled_explain_lighting", READ, destructive=False, group="diagnostics"),
    ExpectedTool("wled_set_state", CONTROL, destructive=False, group="core"),
    ExpectedTool("wled_patch_segments", CONTROL, destructive=False, group="core"),
    ExpectedTool("wled_replace_layout", CONTROL, destructive=True, group="layout"),
    ExpectedTool("wled_list_presets", READ, destructive=False, group="presets"),
    ExpectedTool("wled_get_preset", READ, destructive=False, group="presets"),
    ExpectedTool("wled_activate_preset", CONTROL, destructive=False, group="presets"),
    ExpectedTool("wled_save_preset", MANAGE, destructive=True, group="presets"),
    ExpectedTool("wled_delete_preset", MANAGE, destructive=True, group="presets"),
    ExpectedTool("wled_list_snapshots", READ, destructive=False, group="presets"),
    ExpectedTool("wled_delete_snapshots", MANAGE, destructive=True, group="presets"),
    ExpectedTool("wled_restore_preset", MANAGE, destructive=True, group="presets"),
    ExpectedTool("wled_store_preset", MANAGE, destructive=True, group="presets"),
    ExpectedTool("wled_save_playlist", MANAGE, destructive=True, group="presets"),
    ExpectedTool("wled_export_presets", READ, destructive=False, group="presets"),
    ExpectedTool("wled_import_presets", MANAGE, destructive=True, group="presets"),
    ExpectedTool("wled_list_groups", READ, destructive=False, group="scenes"),
    ExpectedTool("wled_save_group", MANAGE, destructive=True, group="scenes"),
    ExpectedTool("wled_delete_group", MANAGE, destructive=True, group="scenes"),
    ExpectedTool("wled_list_scenes", READ, destructive=False, group="scenes"),
    ExpectedTool("wled_save_scene", MANAGE, destructive=True, group="scenes"),
    ExpectedTool("wled_delete_scene", MANAGE, destructive=True, group="scenes"),
    ExpectedTool("wled_plan_scene", READ, destructive=False, group="scenes"),
    ExpectedTool("wled_apply_scene", CONTROL, destructive=False, group="scenes"),
    ExpectedTool("wled_list_zones", READ, destructive=False, group="scenes"),
    ExpectedTool("wled_plan_zone", READ, destructive=False, group="scenes"),
    ExpectedTool("wled_apply_zone", CONTROL, destructive=False, group="scenes"),
    ExpectedTool("wled_apply_room", CONTROL, destructive=False, group="scenes"),
    ExpectedTool("wled_preview_layout", READ, destructive=False, group="layout"),
    ExpectedTool("wled_start_signal", CONTROL, destructive=False, group="signals"),
    ExpectedTool("wled_get_signal_status", READ, destructive=False, group="signals"),
    ExpectedTool("wled_cancel_signal", CONTROL, destructive=False, group="signals"),
    ExpectedTool("wled_create_backup", MANAGE, destructive=True, group="backup"),
    ExpectedTool("wled_list_backups", READ, destructive=False, group="backup"),
    ExpectedTool("wled_restore_backup_presets", MANAGE, destructive=True, group="backup"),
    ExpectedTool("wled_restore_backup_configuration", MANAGE, destructive=True, group="backup"),
    ExpectedTool("wled_discover_devices", READ, destructive=False, group="discovery"),
    ExpectedTool("wled_set_discovery_ranges", MANAGE, destructive=True, group="discovery"),
    ExpectedTool("wled_add_device", MANAGE, destructive=False, group="discovery"),
)

# A non-read tool whose repeated call changes nothing more (ISSUE-28-DEC-002): cancelling an
# ended signal is a no-op, so it hints idempotent although it is not read-only.
# Replacing the discovery range list with the same list changes nothing more (#202).
IDEMPOTENT_CONTROL_TOOLS: frozenset[str] = frozenset(
    {"wled_cancel_signal", "wled_set_discovery_ranges"}
)
# The only tools that reach beyond the inventory (openWorldHint true; ISSUE-200-DEC-001, #203).
OPEN_WORLD_TOOLS: frozenset[str] = frozenset({"wled_discover_devices", "wled_add_device"})

# Cumulative profiles (ISSUE-20-DEC-001); expectation data only, enforcement is #20.
PROFILE_CLASSES: Mapping[str, frozenset[ToolClass]] = MappingProxyType(
    {
        "read-only": frozenset({READ}),
        "control": frozenset({READ, CONTROL}),
        "full": frozenset({READ, CONTROL, MANAGE}),
    }
)
DEFAULT_PROFILE = "full"

# Tool groups (#236): the expectation data; ``core`` is always registered, ``all`` is the default.
TOOL_GROUPS: tuple[str, ...] = (
    "core",
    "presets",
    "scenes",
    "layout",
    "signals",
    "diagnostics",
    "discovery",
    "backup",
)


def group_names(*groups: str) -> frozenset[str]:
    """Names of the expected tools in any of ``groups``."""
    return frozenset(tool.name for tool in EXPECTED_TOOLS if tool.group in groups)


def expected_names_in(profile: str, groups: Sequence[str]) -> list[str]:
    """Ordered tool names a server with ``profile`` and the selected ``groups`` registers.

    ``core`` is always served and ``all`` selects every group.
    """
    selected = set(TOOL_GROUPS) if "all" in groups else {*groups, "core"}
    classes = PROFILE_CLASSES[profile]
    return [
        tool.name
        for tool in EXPECTED_TOOLS
        if tool.tool_class in classes and tool.group in selected
    ]


NAME_PATTERN = re.compile(r"^wled_[a-z0-9_]+$")


def expected_tool(name: str) -> ExpectedTool:
    """The entry for one expected tool; KeyError names an unknown tool."""
    for tool in EXPECTED_TOOLS:
        if tool.name == name:
            return tool
    raise KeyError(name)


def expected_names(profile: str = DEFAULT_PROFILE) -> list[str]:
    """Ordered tool names a server with ``profile`` registers and serves."""
    classes = PROFILE_CLASSES[profile]
    return [tool.name for tool in EXPECTED_TOOLS if tool.tool_class in classes]


def names_of(*classes: ToolClass) -> frozenset[str]:
    """Names of the expected tools in any of ``classes``."""
    return frozenset(tool.name for tool in EXPECTED_TOOLS if tool.tool_class in classes)


def destructive_names() -> frozenset[str]:
    return frozenset(tool.name for tool in EXPECTED_TOOLS if tool.destructive)


def contract_problems(actual: Sequence[str], profile: str = DEFAULT_PROFILE) -> list[str]:
    """Differences between actual ordered tool names and the expectation, both directions.

    Reports tools that are present but not expected, expected but missing, listed more
    than once, and a different order of the common tools. An empty list means equal.
    """
    expected = expected_names(profile)
    counts = Counter(actual)
    seen = set(counts)
    problems = [
        f"duplicate: {name} is listed {count} times" for name, count in counts.items() if count > 1
    ]
    problems += [
        f"unexpected: {name} is present but not expected for profile {profile}"
        for name in dict.fromkeys(actual)
        if name not in expected
    ]
    problems += [
        f"missing: {name} is expected for profile {profile} but not present"
        for name in expected
        if name not in seen
    ]
    common_actual = [name for name in dict.fromkeys(actual) if name in expected]
    common_expected = [name for name in expected if name in seen]
    if common_actual != common_expected:
        problems.append(f"order: {common_actual} differs from expected {common_expected}")
    return problems


def contract_invariant_problems() -> list[str]:
    """Self-consistency of the expectation data (unique, well-formed names)."""
    names = [tool.name for tool in EXPECTED_TOOLS]
    problems = [f"duplicate expected tool: {name}" for name in names if names.count(name) > 1]
    problems += [f"malformed tool name: {name}" for name in names if not NAME_PATTERN.match(name)]
    if DEFAULT_PROFILE not in PROFILE_CLASSES:
        problems.append(f"default profile {DEFAULT_PROFILE} is not defined")
    return problems
