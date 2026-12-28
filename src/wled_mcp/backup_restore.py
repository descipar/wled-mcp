"""Restore planning for controller backups (issue #347). Pure; no I/O.

Each selected entry keeps its preset ID and gets exactly one outcome. Capability, effect
and palette rules are those of the bundle import, applied per entry, so one unwritable
entry does not block the others. Contract: docs/contract/controller-backup.md, "Restore".
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from pydantic import JsonValue

from wled_mcp.bundles import (
    MAX_IMPORT_ENTRIES,
    Bundle,
    BundleEntry,
    Mappings,
    PlannedEntry,
    Target,
    plan_state,
    referenced_catalog_ids,
    segments_of,
)
from wled_mcp.client import ClientFailure
from wled_mcp.controller_backups import BackupContent
from wled_mcp.preset_writes import (
    Route,
    check_playlist_entry,
    expected_entry,
    playlist_differences,
    state_differences,
)
from wled_mcp.presets import classify, playlist_members, referencing_playlists

OUTCOMES: Final = ("create", "overwrite", "skip", "not_restorable", "deferred")
WRITES: Final = ("create", "overwrite")

#: Raises ClientFailure when one POST body cannot be sent (size or shape).
Sendable = Callable[[Route, dict[str, JsonValue], int], None]


@dataclass
class Decision:
    planned: PlannedEntry
    outcome: str = "not_restorable"
    reason: str | None = None


@dataclass
class RestorePlan:
    decisions: list[Decision]
    required_mappings: list[JsonValue]
    warnings: list[str] = field(default_factory=list)
    # Identical entries a planned playlist relies on: ID -> content seen at planning.
    relied: dict[int, JsonValue] = field(default_factory=dict)

    def write_order(self) -> list[PlannedEntry]:
        ordered = [d.planned for d in self.decisions if d.planned.position is not None]
        return sorted(ordered, key=lambda entry: entry.position or 0)


def selection(content: BackupContent, preset_ids: list[int] | None) -> list[BundleEntry]:
    """The selected backup entries in ID order; an ID not in the backup is refused."""
    entries = {entry.source_id: entry for entry in content.presets or ()}
    missing = sorted(set(preset_ids or ()) - set(entries))
    if missing:
        raise ClientFailure(
            "VALIDATION_ERROR",
            f"Preset(s) {missing[:20]} are not in the backup.",
            reconciliation="Select IDs the backup holds; nothing was read or written.",
        )
    chosen = sorted(set(preset_ids) if preset_ids is not None else entries)
    return [entries[identifier] for identifier in chosen]


def catalog_entries(content: BackupContent, selected: list[BundleEntry]) -> list[BundleEntry]:
    """Entries whose effect and palette IDs matter: the selected ones and playlist members."""
    members = {
        member
        for entry in selected
        if entry.type == "playlist"
        for member in playlist_members(entry.preset)
    }
    ids = members | {entry.source_id for entry in selected}
    return [entry for entry in content.presets or () if entry.source_id in ids]


def needed_catalogs(content: BackupContent, selected: list[BundleEntry]) -> tuple[bool, bool]:
    effects, palettes = referenced_catalog_ids(catalog_entries(content, selected))
    return bool(effects), bool(palettes)


def _bundle(content: BackupContent) -> Bundle:
    return Bundle(
        "",
        content.firmware_version,
        content.led_count,
        content.max_segments,
        content.matrix,
        content.effects,
        content.palettes,
        content.presets or (),
        origin="backup",
    )


def _custom_palettes(content: BackupContent, entry: BundleEntry) -> list[int]:
    """Palette IDs beyond the source's built-in catalog: custom palettes, never mapped."""
    length = max(content.palettes, default=-1) + 1
    found = {
        pal
        for segment in segments_of(entry.preset) or []
        if type(pal := segment.get("pal")) is int and pal >= length
    }
    return sorted(found)


def _plan_entry(
    content: BackupContent,
    entry: BundleEntry,
    target: Target,
    mappings: Mappings,
    required: dict[tuple[str, int], dict[str, JsonValue]],
) -> tuple[PlannedEntry, str | None]:
    """The object one entry would write, or the reason it cannot be written."""
    identifier = entry.source_id
    planned = PlannedEntry(source=entry, destination=identifier)
    _, malformed = classify(entry.preset)
    if malformed or entry.type not in ("state", "playlist"):
        kind = "malformed" if malformed else f"'{entry.type}'"
        return planned, f"A {kind} entry is never restored."
    if entry.type == "state":
        custom = _custom_palettes(content, entry) if content.palettes else []
        if custom:
            return planned, f"Custom palette(s) {custom[:20]} cannot be restored or mapped."
        plan_state(planned, _bundle(content), target, mappings, required)
        if planned.findings:
            return planned, " ".join(finding.message for finding in planned.findings[:3])
        return planned, None
    assert isinstance(entry.preset, dict)
    try:
        planned.members = check_playlist_entry(entry.preset)
    except ClientFailure as failure:
        return planned, failure.error.message
    if identifier in planned.members:
        return planned, "The playlist references its own ID."
    planned.route, planned.entry = "playlist", dict(entry.preset)
    return planned, None


def _identical(planned: PlannedEntry, current: JsonValue) -> bool:
    assert planned.route is not None and planned.entry is not None
    assert planned.destination is not None
    expected = expected_entry(planned.route, planned.entry, planned.destination)
    differences = playlist_differences if planned.route == "playlist" else state_differences
    return current is not None and not differences(current, expected)


def plan_restore(
    content: BackupContent,
    selected: list[BundleEntry],
    target: Target,
    mappings: Mappings,
    overwrite: bool,
    sendable: Sendable,
) -> RestorePlan:
    """Complete, deterministic plan: states in ID order, then at most one playlist."""
    required: dict[tuple[str, int], dict[str, JsonValue]] = {}
    plan = RestorePlan([], [])
    by_id = {entry.source_id: entry for entry in content.presets or ()}
    active_preset = target.before.get("active_preset_id")
    running = target.before.get("active_playlist_id")
    written: dict[int, Decision] = {}
    writes = 0
    playlist_chosen = False

    def occupancy(decision: Decision) -> bool:
        """Settle identical and occupied destinations; True when a write remains."""
        planned = decision.planned
        assert planned.destination is not None
        current = target.store.entries.get(planned.destination)
        if current is None:
            return True
        planned.existing_type = classify(current)[0]
        if _identical(planned, current):
            decision.outcome, decision.reason = "skip", "identical"
        elif not overwrite:
            decision.outcome, decision.reason = "skip", "occupied"
        elif not isinstance(current, dict):
            decision.reason = "The existing entry is not a JSON object and cannot be snapshotted."
        else:
            planned.existing = current
            return True
        return False

    def schedule(decision: Decision) -> None:
        nonlocal writes
        planned = decision.planned
        assert planned.destination is not None
        decision.outcome = "create" if planned.existing is None else "overwrite"
        planned.position = writes
        writes += 1
        written[planned.destination] = decision
        if planned.existing is not None and planned.existing_type != planned.source.type:
            plan.warnings.append(
                f"Preset {planned.destination}: the existing '{planned.existing_type}' entry is "
                f"replaced by a {planned.source.type} entry."
            )
        if planned.existing is not None:
            users = referencing_playlists(target.store, planned.destination)
            if users:
                plan.warnings.append(
                    f"Playlist(s) {users[:20]} reference preset {planned.destination}; they "
                    "are not edited and will use the written entry."
                )
        if planned.destination == active_preset:
            plan.warnings.append(
                f"Preset {planned.destination} is the active preset marker (state.ps); it is "
                "replaced."
            )

    def member_status(member: int, relied: dict[int, JsonValue]) -> str | None:
        """None when ``member`` will be the backed-up preset; else why it will not."""
        if member in written:
            return None
        source = by_id.get(member)
        if source is None or source.type != "state":
            return "not_restorable"
        planned, reason = _plan_entry(content, source, target, mappings, {})
        current = target.store.entries.get(member)
        if reason is None and _identical(planned, current):
            relied[member] = current
            return None
        deferred = any(
            d.planned.destination == member and d.outcome == "deferred" for d in plan.decisions
        )
        return "call_limit" if deferred else "not_restorable"

    def decide(decision: Decision) -> None:
        planned = decision.planned
        assert planned.route is not None and planned.entry is not None
        assert planned.destination is not None
        try:
            sendable(planned.route, planned.entry, planned.destination)
        except ClientFailure:
            decision.reason = "The entry is too large or too deeply nested to be written."
            return
        if not occupancy(decision):
            return
        relied: dict[int, JsonValue] = {}
        if planned.route == "playlist":
            states = {member: member_status(member, relied) for member in planned.members}
            bad = [member for member, state in states.items() if state == "not_restorable"]
            if bad:
                decision.reason = (
                    f"Member or end preset(s) {bad[:20]} will not be the backed-up preset on "
                    "the target."
                )
                return
            if "call_limit" in states.values():
                decision.outcome, decision.reason = "deferred", "call_limit"
                return
            if isinstance(running, int):
                decision.outcome, decision.reason = "deferred", "playlist_running"
                return
            if playlist_chosen:
                decision.outcome, decision.reason = "deferred", "one_playlist"
                return
        if writes >= MAX_IMPORT_ENTRIES:
            decision.outcome, decision.reason = "deferred", "call_limit"
            return
        schedule(decision)
        plan.relied.update(relied)  # only a playlist that is written depends on them

    ordered = sorted(selected, key=lambda entry: (entry.type == "playlist", entry.source_id))
    for source in ordered:
        planned, reason = _plan_entry(content, source, target, mappings, required)
        decision = Decision(planned, reason=reason)
        plan.decisions.append(decision)
        if reason is None:
            decide(decision)
            if decision.outcome in WRITES and planned.route == "playlist":
                playlist_chosen = True
    plan.decisions.sort(key=lambda item: item.planned.source.source_id)
    plan.required_mappings = list(required.values())

    for decision in plan.decisions:
        identifier = decision.planned.source.source_id
        if decision.outcome == "not_restorable":
            plan.warnings.append(f"Preset {identifier} is not restorable: {decision.reason}")
        elif decision.outcome == "deferred":
            plan.warnings.append(f"Preset {identifier} is deferred ({decision.reason}).")
        elif decision.outcome in WRITES:
            plan.warnings.extend(
                f"Preset {identifier}: {warning}" for warning in decision.planned.warnings
            )
    if content.firmware_version != target.firmware_version:
        plan.warnings.append(
            "The backup was taken from a different firmware version than the target reports; "
            "nothing is converted."
        )
    if isinstance(running, int) and writes and not playlist_chosen:
        plan.warnings.append(
            f"Playlist {running} is running; each state entry is applied to the lights as it "
            "is written and may interrupt it."
        )
    return plan
