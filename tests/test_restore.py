"""Restore of one snapshot entry (A18-03, A18-04) and snapshot listing (A18-06), issue #18.

Explicit snapshot deletion (issue #138, 138-A1 to 138-A5) is at the end of this module.

Mock transport and ``tmp_path`` only. Snapshots are created through the real store with
an explicit firmware identity; the fake device models the WLED v16.0.1 routes of
docs/SOURCES.md "Issue-18 WLED 16 preset write evidence".
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import anyio
import anyio.from_thread
import anyio.lowlevel
import pytest
from pydantic import ValidationError

from tests.preset_support import PresetDevice, playlist_entry, state_entry
from tests.state_catalog_support import FakeClock, make_info, make_state
from tests.symlink_support import symlink_or_skip
from tests.test_inventory_client import config, device
from tests.test_presets import call, fleet_of, snapshot_files
from wled_mcp.backups import Firmware
from wled_mcp.resources import Resources

FIRMWARE = "16.0.1"
# A stored state entry with firmware-written segment fields the tools do not expose.
STORED = {
    "on": True,
    "bri": 140,
    "transition": 7,
    "bs": 0,
    "mainseg": 0,
    "seg": [
        {"id": 0, "start": 0, "stop": 45, "cct": 127, "c1": 128, "col": [[0, 80, 255]], "fx": 2},
        {"stop": 0},
    ],
    "n": "Saved scene",
}


def wled16(store: dict[str, Any] | None = None, version: str = FIRMWARE) -> PresetDevice:
    return PresetDevice(
        store={"0": {}, **(store or {})},
        state=make_state(bs=0),
        info=make_info(ver=version),
    )


def open_resources(tmp_path, fleet, devices=None) -> tuple[Resources, FakeClock]:
    clock = FakeClock()
    resources = Resources(
        config(tmp_path, devices=devices, operation_timeout_seconds=1.0),
        fleet.transport(),
        clock=clock.clock(),
    )
    resources.poll_interval_seconds = 0.005
    return resources, clock


def snapshot(
    resources: Resources,
    preset: dict[str, Any],
    preset_id: int = 5,
    version: str = FIRMWARE,
    device_id: str = "desk",
) -> str:
    record = resources.backups.backup_preset(
        device_id, preset_id, copy.deepcopy(preset), Firmware(version, None)
    )
    return record.backup_id


# ================================================================ A18-03 state restore


@pytest.mark.anyio
async def test_state_snapshot_restores_verbatim_to_its_own_free_id(tmp_path):
    desk = wled16()
    fleet = fleet_of(desk)
    resources, _clock = open_resources(tmp_path, fleet)
    async with resources:
        source = snapshot(resources, STORED)
        outcome = await call(resources, "wled_restore_preset", backup_id=source)
    assert outcome.ok and (outcome.application, outcome.verification) == ("applied", "verified")
    assert desk.posts == [{**STORED, "psave": 5, "o": True}]
    assert desk.store["5"] == STORED  # exact, firmware-written segment fields included
    data = outcome.data
    assert data["preset_id"] == 5 and data["source_backup_id"] == source
    assert data["route"] == "state" and data["snapshot_type"] == "state"
    assert "Applies the supplied state to the lights" in str(data["live_effect"])
    assert data["previous_lighting_restored"] is False and data["overwrote"] is False
    assert "backup_id" not in data  # a free destination needs no new snapshot
    assert snapshot_files(tmp_path) == [f"{source}.json"]
    assert desk.state["bri"] == 140  # applied live (ISSUE-18-DEC-001)


@pytest.mark.anyio
async def test_state_snapshot_restores_to_an_explicit_different_free_id(tmp_path):
    desk = wled16({"5": state_entry("Unrelated")})
    resources, _clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, STORED)
        outcome = await call(resources, "wled_restore_preset", backup_id=source, preset_id=9)
    assert outcome.ok and outcome.data["preset_id"] == 9
    assert desk.store["9"] == STORED and desk.store["5"] == state_entry("Unrelated")
    assert outcome.data["source_preset_id"] == 5


@pytest.mark.anyio
async def test_occupied_destination_needs_overwrite_and_takes_a_new_snapshot_first(tmp_path):
    current = state_entry("Current")
    desk = wled16({"5": current})
    fleet = fleet_of(desk)
    resources, clock = open_resources(tmp_path, fleet)
    async with resources:
        source = snapshot(resources, STORED)
        clock.advance(5)
        refused = await call(resources, "wled_restore_preset", backup_id=source)
        assert refused.error.code == "PRESET_CONFLICT" and fleet.post_count() == 0
        seen: list[list[str]] = []
        desk.on_post = lambda body: seen.append(snapshot_files(tmp_path))
        outcome = await call(resources, "wled_restore_preset", backup_id=source, overwrite=True)
    assert outcome.ok and len(desk.posts) == 1 and desk.store["5"] == STORED
    prior = outcome.data["backup_id"]
    assert prior != source and outcome.data["source_backup_id"] == source
    assert seen == [sorted([f"{source}.json", f"{prior}.json"])]  # snapshot before the POST
    stored = json.loads((tmp_path / "backups/desk" / f"{prior}.json").read_text("utf-8"))
    assert stored["preset"] == current and stored["preset_id"] == 5
    assert outcome.data["overwrote"] is True


@pytest.mark.anyio
async def test_firmware_version_mismatch_is_refused(tmp_path):
    desk = wled16(version="16.0.1")
    fleet = fleet_of(desk)
    resources, _clock = open_resources(tmp_path, fleet)
    async with resources:
        source = snapshot(resources, STORED, version="16.0.0")
        for dry_run in (True, False):
            outcome = await call(
                resources, "wled_restore_preset", backup_id=source, dry_run=dry_run
            )
            assert outcome.error.code == "UNSUPPORTED_CAPABILITY"
            assert "exact version" in outcome.error.message
    assert fleet.post_count() == 0 and snapshot_files(tmp_path) == [f"{source}.json"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("preset", "kind"),
    [
        ({"win": "T=1", "n": "Command"}, "api-command"),
        ({"vendor_extension": {"x": 1}, "on": True}, "unknown"),
        ({"on": True, "nl": {"on": True}}, "unknown"),
    ],
)
async def test_api_command_and_unknown_snapshots_are_refused_without_device_io(
    tmp_path, preset, kind
):
    fleet = fleet_of(wled16())
    resources, _clock = open_resources(tmp_path, fleet)
    async with resources:
        source = snapshot(resources, preset)
        outcome = await call(resources, "wled_restore_preset", backup_id=source)
    assert outcome.error.code == "UNSUPPORTED_CAPABILITY"
    assert f"type '{kind}'" in outcome.error.message
    assert fleet.calls == []


@pytest.mark.anyio
async def test_destination_changed_after_planning_is_a_conflict(tmp_path):
    desk = wled16({"5": state_entry("Current")})

    def change_on_recheck(device: PresetDevice) -> None:
        if device.get_counts["presets.json"] == 2:
            device.store["5"] = state_entry("Changed by another client")

    desk.before_presets_get = change_on_recheck
    resources, clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, STORED)
        clock.advance(5)
        outcome = await call(resources, "wled_restore_preset", backup_id=source, overwrite=True)
    assert outcome.error.code == "PRESET_CONFLICT" and desk.posts == []
    assert desk.store["5"] == state_entry("Changed by another client")
    assert len(snapshot_files(tmp_path)) == 2  # the snapshot of the earlier state is kept


@pytest.mark.anyio
async def test_dry_run_sends_nothing_and_creates_no_file(tmp_path):
    desk = wled16({"5": state_entry("Current")})
    fleet = fleet_of(desk)
    resources, _clock = open_resources(tmp_path, fleet)
    async with resources:
        source = snapshot(resources, STORED)
        outcome = await call(
            resources, "wled_restore_preset", backup_id=source, overwrite=True, dry_run=True
        )
    assert outcome.ok and outcome.dry_run and fleet.post_count() == 0
    assert snapshot_files(tmp_path) == [f"{source}.json"]
    plan = outcome.data["plan"]
    assert plan["will_overwrite"] is True and plan["backup_required"] is True
    assert plan["source_backup_id"] == source and plan["firmware_version"] == FIRMWARE
    assert outcome.data["payload"] == {**STORED, "psave": 5, "o": True}


@pytest.mark.anyio
async def test_missing_malformed_and_foreign_backup_ids(tmp_path):
    lamp = wled16()
    fleet = fleet_of(wled16(), lamp__invalid=lamp)
    resources, _clock = open_resources(tmp_path, fleet, devices=[device(), device("lamp")])
    async with resources:
        foreign = snapshot(resources, STORED, device_id="lamp")
        missing = await call(resources, "wled_restore_preset", backup_id=foreign)
        malformed = await call(resources, "wled_restore_preset", backup_id="../lamp/x")
        unknown = await call(
            resources, "wled_restore_preset", device_id="absent", backup_id=foreign
        )
    assert missing.error.code == "PRESET_NOT_FOUND"
    assert malformed.error.code == "VALIDATION_ERROR"
    assert unknown.error.code == "UNKNOWN_DEVICE" and unknown.device_id is None
    assert fleet.post_count() == 0


@pytest.mark.anyio
async def test_timeout_with_unreadable_readback_is_unknown_and_not_resent(tmp_path):
    import httpx2 as httpx

    desk = wled16()
    desk.post_mode = "timeout_no_apply"
    desk.presets_get_failure = lambda _count: (
        httpx.ConnectError("synthetic") if desk.posts else None
    )
    resources, _clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, STORED)
        outcome = await call(resources, "wled_restore_preset", backup_id=source)
    assert outcome.error.code == "WRITE_OUTCOME_UNKNOWN" and outcome.data["no_replay"] is True
    assert len(desk.posts) == 1


# ============================================================= A18-04 playlist restore

PLAYLIST = playlist_entry([1, 2], name="Cycle")  # dur [100, 100], transition [7]


@pytest.mark.anyio
async def test_playlist_snapshot_restores_through_the_playlist_route(tmp_path):
    desk = wled16({"1": state_entry("A"), "2": state_entry("B")})
    desk.state.update(pl=-1, ps=1)
    resources, _clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, PLAYLIST, preset_id=7)
        outcome = await call(resources, "wled_restore_preset", backup_id=source)
    assert outcome.ok and outcome.data["route"] == "playlist"
    assert desk.posts == [{"playlist": PLAYLIST["playlist"], "n": "Cycle", "psave": 7, "o": True}]
    # Stored re-serialized: full per-entry arrays; verified semantically.
    assert desk.store["7"]["playlist"]["transition"] == [7, 7]
    assert outcome.data["type"] == "playlist"
    assert "Starts the playlist" in str(outcome.data["live_effect"])
    assert desk.state["pl"] == 7  # the playlist started
    assert outcome.data["live_before"] == {"active_preset_id": 1, "active_playlist_id": None}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("preset", "fragment"),
    [
        (playlist_entry([1], bri=40), "drop these fields"),
        ({**PLAYLIST, "playlist": {**PLAYLIST["playlist"], "vendor": 1}}, "playlist.vendor"),
        (playlist_entry([1], on=False), "on=true"),
        ({**PLAYLIST, "playlist": {**PLAYLIST["playlist"], "end": 255}}, "255"),
        ({**PLAYLIST, "playlist": {**PLAYLIST["playlist"], "repeat": -1}}, "repeat"),
        ({**PLAYLIST, "playlist": {**PLAYLIST["playlist"], "dur": []}}, "dur"),
        ({**PLAYLIST, "playlist": {**PLAYLIST["playlist"], "dur": [1.5, 2]}}, "dur"),
        (playlist_entry([3]), "IDs [3]"),  # missing member
        (playlist_entry([1, 9]), "IDs [9]"),  # member 9 is an API command
        (playlist_entry([1, 7]), "IDs [7]"),  # the destination itself
        (playlist_entry(list(range(1, 102))), "1-100"),
        (playlist_entry([1], name="x" * 33), "32 UTF-8 bytes"),
        (playlist_entry([1], ql=""), "quick-load"),
    ],
)
async def test_unreproducible_or_unsafe_playlist_blocks_in_preview_and_write(
    tmp_path, preset, fragment
):
    desk = wled16({"1": state_entry("A"), "2": state_entry("B"), "9": {"win": "T=1"}})
    fleet = fleet_of(desk)
    resources, _clock = open_resources(tmp_path, fleet)
    async with resources:
        source = snapshot(resources, preset, preset_id=7)
        for dry_run in (True, False):
            outcome = await call(
                resources, "wled_restore_preset", backup_id=source, dry_run=dry_run
            )
            assert outcome.error.code == "UNSUPPORTED_CAPABILITY", outcome.error
            assert fragment in outcome.error.message
    assert fleet.post_count() == 0 and "7" not in desk.store


@pytest.mark.anyio
async def test_playlist_semantic_difference_is_a_mismatch(tmp_path):
    desk = wled16({"1": state_entry("A"), "2": state_entry("B")})
    desk.entry_mutator = lambda entry: entry["playlist"].update(repeat=3)
    resources, _clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, PLAYLIST, preset_id=7)
        outcome = await call(resources, "wled_restore_preset", backup_id=source)
    assert outcome.error.code == "VERIFICATION_MISMATCH"
    assert outcome.data["differences"] == ["playlist.repeat"] and len(desk.posts) == 1


@pytest.mark.anyio
async def test_playlist_dry_run_names_the_playback_effect(tmp_path):
    desk = wled16({"1": state_entry("A"), "2": state_entry("B")})
    fleet = fleet_of(desk)
    resources, _clock = open_resources(tmp_path, fleet)
    async with resources:
        source = snapshot(resources, PLAYLIST, preset_id=7)
        outcome = await call(resources, "wled_restore_preset", backup_id=source, dry_run=True)
    assert outcome.ok and fleet.post_count() == 0
    assert outcome.data["plan"]["route"] == "playlist"
    assert "Starts the playlist" in outcome.data["plan"]["live_effect"]
    assert any("semantic" in str(p) for p in outcome.data["postconditions"])


# ============================================================== A18-06 list snapshots


@pytest.mark.anyio
async def test_list_snapshots_newest_first_counts_invalid_and_reads_no_device(tmp_path):
    fleet = fleet_of(wled16())
    resources, clock = open_resources(tmp_path, fleet)
    async with resources:
        first = snapshot(resources, STORED, preset_id=5)
        clock.advance(10)
        second = snapshot(resources, PLAYLIST, preset_id=7)
        clock.advance(10)
        third = snapshot(resources, {"win": "T=1", "n": "Command"}, preset_id=5)
        bad = tmp_path / "backups/desk/b-20260101T000000Z-000000000000.json"
        bad.write_text("{not json", encoding="utf-8")
        listing = await call(resources, "wled_list_snapshots")
        only_five = await call(resources, "wled_list_snapshots", preset_id=5)
    assert fleet.calls == []
    assert listing.ok and (listing.application, listing.verification) == (
        "not_attempted",
        "not_requested",
    )
    items = listing.data["snapshots"]
    assert [item["backup_id"] for item in items] == [third, second, first]
    assert items[0] == {
        "backup_id": third,
        "preset_id": 5,
        "created_at": items[0]["created_at"],
        "firmware_version": FIRMWARE,
        "type": "api-command",
        "name": "Command",
        "restorable": False,
    }
    assert items[1]["type"] == "playlist" and items[1]["restorable"] is True
    assert listing.data["invalid_count"] == 1 and listing.data["count"] == 3
    assert any("1 invalid snapshot file" in w for w in listing.warnings)
    assert "b-20260101T000000Z" not in json.dumps(listing.model_dump(mode="json"))
    assert [item["backup_id"] for item in only_five.data["snapshots"]] == [third, first]


@pytest.mark.anyio
async def test_list_snapshots_empty_and_unknown_device(tmp_path):
    fleet = fleet_of(wled16())
    resources, _clock = open_resources(tmp_path, fleet)
    async with resources:
        empty = await call(resources, "wled_list_snapshots")
        unknown = await call(resources, "wled_list_snapshots", device_id="absent")
    assert empty.ok and empty.data["snapshots"] == [] and empty.data["invalid_count"] == 0
    assert unknown.error.code == "UNKNOWN_DEVICE" and unknown.device_id is None
    assert not (tmp_path / "backups").exists() and fleet.calls == []


@pytest.mark.anyio
async def test_nameless_state_snapshot_expects_the_firmware_default_name(tmp_path):
    nameless = {key: value for key, value in STORED.items() if key != "n"}
    desk = wled16()
    resources, _clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, nameless)
        outcome = await call(resources, "wled_restore_preset", backup_id=source)
    assert desk.posts == [{**nameless, "psave": 5, "o": True}]
    assert outcome.ok and desk.store["5"] == {**nameless, "n": "Preset 5"}


@pytest.mark.anyio
async def test_playlist_quick_load_label_is_sent_and_verified(tmp_path):
    labelled = playlist_entry([1, 2], name="Cycle", ql="C1")
    desk = wled16({"1": state_entry("A"), "2": state_entry("B")})
    resources, _clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, labelled, preset_id=7)
        outcome = await call(resources, "wled_restore_preset", backup_id=source)
    assert outcome.ok and desk.posts[0]["ql"] == "C1" and desk.store["7"]["ql"] == "C1"


@pytest.mark.anyio
@pytest.mark.parametrize("stored_dur", [["x", "y"], [], "100", None])
async def test_unusable_stored_playlist_values_are_a_mismatch_not_a_crash(tmp_path, stored_dur):
    desk = wled16({"1": state_entry("A"), "2": state_entry("B")})
    desk.entry_mutator = lambda entry: entry["playlist"].update(dur=stored_dur)
    resources, _clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, PLAYLIST, preset_id=7)
        outcome = await call(resources, "wled_restore_preset", backup_id=source)
    assert outcome.error.code == "VERIFICATION_MISMATCH"
    assert outcome.data["differences"] == ["playlist.dur"] and len(desk.posts) == 1


# ================================================= correction round 1 (review of 01d0c81)


@pytest.mark.anyio
async def test_restore_at_the_retention_limit_keeps_its_source_snapshot(tmp_path, monkeypatch):
    # M-1: the prior snapshot of the occupied destination must not prune the source.
    # 138-A4: nor may a concurrent delete remove it while the restore runs.
    desk = wled16({"5": state_entry("Current")})
    resources, clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        retain = resources.backups.retain_per_device
        source = snapshot(resources, STORED)  # the oldest snapshot
        others = []
        for index in range(retain - 1):
            clock.advance(1)
            others.append(snapshot(resources, state_entry(f"Other {index}"), preset_id=7))
        clock.advance(1)
        assert len(snapshot_files(tmp_path)) == retain
        entered, release = gate(monkeypatch, resources.client, "post_state")
        done: list[Any] = []

        async def restore() -> None:
            done.append(
                await call(resources, "wled_restore_preset", backup_id=source, overwrite=True)
            )

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(restore)
            await entered.wait()
            await assert_delete_refused(resources, tmp_path, source)
            release.set()
        [outcome] = done
        assert resources.held_backups("desk") == frozenset()
        files = snapshot_files(tmp_path)
    assert outcome.ok and (outcome.application, outcome.verification) == ("applied", "verified")
    assert len(desk.posts) == 1 and desk.store["5"] == STORED
    assert f"{source}.json" in files and f"{outcome.data['backup_id']}.json" in files
    assert f"{others[0]}.json" not in files  # the oldest unprotected snapshot went instead
    assert len(files) == retain


@pytest.mark.anyio
@pytest.mark.parametrize("changes", [{"repeat": 2}, {"r": True}, {"repeat": 3, "r": 1}])
async def test_finite_repeat_and_shuffle_restore_and_verify_semantically(tmp_path, changes):
    # S1 (coordinator decision): accepted; the semantic readback compares repeat, r, ps.
    preset = {**PLAYLIST, "playlist": {**PLAYLIST["playlist"], **changes}}
    desk = wled16({"1": state_entry("A"), "2": state_entry("B")})
    resources, _clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, preset, preset_id=7)
        outcome = await call(resources, "wled_restore_preset", backup_id=source)
    assert outcome.ok and len(desk.posts) == 1
    stored = desk.store["7"]["playlist"]
    assert stored["repeat"] == changes.get("repeat", 0)
    assert stored["r"] == int(bool(changes.get("r", False)))  # firmware stores an integer


@pytest.mark.anyio
async def test_shuffled_member_order_in_readback_is_a_mismatch(tmp_path):
    preset = {**PLAYLIST, "playlist": {**PLAYLIST["playlist"], "r": True}}
    desk = wled16({"1": state_entry("A"), "2": state_entry("B")})
    desk.entry_mutator = lambda entry: entry["playlist"]["ps"].reverse()
    resources, _clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, preset, preset_id=7)
        outcome = await call(resources, "wled_restore_preset", backup_id=source)
    assert outcome.error.code == "VERIFICATION_MISMATCH"
    assert outcome.data["differences"] == ["playlist.ps"] and len(desk.posts) == 1


@pytest.mark.anyio
async def test_running_playlist_blocks_the_playlist_route_before_any_write(tmp_path):
    desk = wled16({"1": state_entry("A"), "2": state_entry("B"), "5": state_entry("Old")})
    desk.state.update(pl=4, ps=1)
    fleet = fleet_of(desk)
    resources, _clock = open_resources(tmp_path, fleet)
    async with resources:
        source = snapshot(resources, PLAYLIST, preset_id=5)
        for dry_run in (True, False):
            outcome = await call(
                resources, "wled_restore_preset", backup_id=source, overwrite=True, dry_run=dry_run
            )
            assert outcome.error.code == "PRESET_CONFLICT"
            assert "Playlist 4 is running" in outcome.error.message
    assert fleet.post_count() == 0
    assert snapshot_files(tmp_path) == [f"{source}.json"]  # no prior snapshot either


@pytest.mark.anyio
async def test_playlist_started_after_the_snapshot_is_a_conflict(tmp_path):
    desk = wled16({"1": state_entry("A"), "2": state_entry("B"), "5": state_entry("Old")})

    def start_on_recheck(device: PresetDevice) -> None:
        if device.get_counts["presets.json"] == 2:
            device.state["pl"] = 9

    desk.before_presets_get = start_on_recheck
    resources, clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, PLAYLIST, preset_id=5)
        clock.advance(5)
        outcome = await call(resources, "wled_restore_preset", backup_id=source, overwrite=True)
    assert outcome.error.code == "PRESET_CONFLICT" and "Playlist 9" in outcome.error.message
    assert desk.posts == [] and len(snapshot_files(tmp_path)) == 2


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["delete", "api-command"])
async def test_playlist_member_changed_after_the_snapshot_is_a_conflict(tmp_path, change):
    # S3: the member recheck after the snapshot (planning saw valid members).
    desk = wled16({"1": state_entry("A"), "2": state_entry("B"), "5": state_entry("Old")})

    def change_member(device: PresetDevice) -> None:
        if device.get_counts["presets.json"] == 2:
            if change == "delete":
                device.store.pop("2")
            else:
                device.store["2"] = {"win": "T=1", "n": "B"}

    desk.before_presets_get = change_member
    resources, clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, PLAYLIST, preset_id=5)
        clock.advance(5)
        outcome = await call(resources, "wled_restore_preset", backup_id=source, overwrite=True)
    assert outcome.error.code == "PRESET_CONFLICT" and "member" in outcome.error.message
    assert desk.posts == [] and outcome.application == "not_attempted"
    assert len(snapshot_files(tmp_path)) == 2  # the destination snapshot is kept


@pytest.mark.anyio
async def test_unrelated_entry_changed_during_the_write_is_reported_as_interference(tmp_path):
    # N2: reported, never corrected.
    desk = wled16({"9": state_entry("Unrelated")})
    desk.on_post = lambda body: desk.store.update({"9": state_entry("Changed elsewhere")})
    resources, _clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, STORED)
        outcome = await call(resources, "wled_restore_preset", backup_id=source)
    assert outcome.ok and outcome.data["interference"] == [9]
    assert any("Unrelated preset entries changed" in w for w in outcome.warnings)
    assert len(desk.posts) == 1


@pytest.mark.anyio
async def test_overwriting_a_playlist_member_names_the_referencing_playlists(tmp_path):
    # N6: like delete, the referencing playlists are named and not edited.
    desk = wled16({"1": state_entry("A"), "2": state_entry("B"), "7": PLAYLIST})
    resources, clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        source = snapshot(resources, STORED, preset_id=2)
        clock.advance(5)
        outcome = await call(
            resources, "wled_restore_preset", backup_id=source, overwrite=True, dry_run=True
        )
    assert any("Playlist(s) [7] reference this preset" in w for w in outcome.warnings)


# ====================================================== #138 explicit snapshot deletion

DELETE = "wled_delete_snapshots"


def gate(monkeypatch, target: Any, name: str) -> tuple[anyio.Event, anyio.Event]:
    """Block ``target.name`` until released; ``entered`` is set once a call reaches it."""
    entered, release = anyio.Event(), anyio.Event()
    real = getattr(target, name)

    async def blocked(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        await release.wait()
        return await real(*args, **kwargs)

    monkeypatch.setattr(target, name, blocked)
    return entered, release


async def assert_delete_refused(resources: Resources, tmp_path, held: str) -> None:
    """A held ID and every bulk selector are refused whole, dry run included."""
    before = snapshot_files(tmp_path)
    for arguments in ({"backup_id": held}, {"preset_id": 250}, {"all_snapshots": True}):
        for dry_run in (False, True):
            with anyio.fail_after(0.9):  # refused at once, not after the lock wait
                refused = await call(resources, DELETE, dry_run=dry_run, **arguments)
            assert refused.error.code == "PRESET_CONFLICT", (arguments, dry_run)
            assert (refused.application, refused.dry_run) == ("not_attempted", dry_run)
            assert "Retry after the running call" in refused.error.reconciliation
    assert snapshot_files(tmp_path) == before


def stock(tmp_path, resources: Resources, clock: FakeClock) -> dict[str, str]:
    """Three valid desk snapshots, another device's one and three files never deleted."""
    ids = {}
    for key, preset_id in (("first", 5), ("second", 7), ("third", 5)):
        ids[key] = snapshot(resources, state_entry(key), preset_id=preset_id)
        clock.advance(1)
    ids["lamp"] = snapshot(resources, state_entry("lamp"), device_id="lamp")
    directory = tmp_path / "backups/desk"
    ids["invalid"] = "b-20260101T000000Z-000000000000"
    (directory / f"{ids['invalid']}.json").write_text("{not json", encoding="utf-8")
    (directory / ".b-20260101T000000Z-111111111111.tmp").write_text("x", encoding="utf-8")
    (directory / "notes.txt").write_text("foreign", encoding="utf-8")
    return ids


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("selector", "expected"),
    [
        ({"backup_id": "first"}, ["first"]),
        ({"preset_id": 5}, ["third", "first"]),
        ({"all_snapshots": True}, ["third", "second", "first"]),
        ({"preset_id": 99}, []),
    ],
)
async def test_delete_removes_exactly_what_its_dry_run_names(tmp_path, selector, expected):
    fleet = fleet_of(wled16())
    resources, clock = open_resources(tmp_path, fleet)
    async with resources:
        ids = stock(tmp_path, resources, clock)
        arguments = {
            key: ids[value] if key == "backup_id" else value for key, value in selector.items()
        }
        before, lamp = snapshot_files(tmp_path), snapshot_files(tmp_path, "lamp")
        preview = await call(resources, DELETE, dry_run=True, **arguments)
        assert snapshot_files(tmp_path) == before
        outcome = await call(resources, DELETE, **arguments)
    removed = [ids[key] for key in expected]
    assert preview.ok and preview.dry_run and "removed" not in preview.data
    assert (preview.data["removed_count"], preview.data["remaining_count"]) == (0, 3)
    assert outcome.ok and (outcome.application, outcome.verification) == (
        "not_attempted",
        "not_requested",
    )
    assert preview.data["would_remove"] == outcome.data["removed"]
    assert [item["backup_id"] for item in outcome.data["removed"]] == removed
    for item, key in zip(outcome.data["removed"], expected, strict=True):
        assert set(item) == {"backup_id", "preset_id", "created_at", "name"}
        assert (item["name"], item["preset_id"]) == (key, 7 if key == "second" else 5)
    assert outcome.data["removed_count"] == len(removed)
    assert outcome.data["remaining_count"] == 3 - len(removed)
    assert outcome.data["invalid_count"] == 1
    assert any("invalid snapshot file" in warning for warning in outcome.warnings)
    assert snapshot_files(tmp_path) == sorted(set(before) - {f"{i}.json" for i in removed})
    assert snapshot_files(tmp_path, "lamp") == lamp and fleet.calls == []


@pytest.mark.anyio
async def test_delete_refusals_remove_nothing(tmp_path):
    fleet = fleet_of(wled16())
    resources, clock = open_resources(tmp_path, fleet)
    async with resources:
        ids = stock(tmp_path, resources, clock)
        before = snapshot_files(tmp_path)
        for backup_id, code in (
            ("b-20260101T000000Z-ffffffffffff", "PRESET_NOT_FOUND"),
            (ids["lamp"], "PRESET_NOT_FOUND"),
            ("../lamp/x", "VALIDATION_ERROR"),
            (ids["invalid"], "VALIDATION_ERROR"),
        ):
            for dry_run in (False, True):
                refused = await call(resources, DELETE, backup_id=backup_id, dry_run=dry_run)
                assert refused.error.code == code, (backup_id, dry_run)
        unknown = await call(resources, DELETE, device_id="absent", all_snapshots=True)
        assert unknown.error.code == "UNKNOWN_DEVICE" and unknown.device_id is None
        for arguments in (
            {},
            {"all_snapshots": False},
            {"backup_id": ids["first"], "preset_id": 5},
            {"preset_id": 5, "all_snapshots": True},
        ):
            with pytest.raises(ValidationError, match="exactly one"):
                await call(resources, DELETE, **arguments)
    assert snapshot_files(tmp_path) == before and fleet.calls == []


@pytest.mark.anyio
async def test_delete_never_removes_a_symlinked_file(tmp_path):
    resources, _clock = open_resources(tmp_path, fleet_of(wled16()))
    async with resources:
        target_id = snapshot(resources, state_entry("lamp"), device_id="lamp")
        (tmp_path / "backups/desk").mkdir()
        link = tmp_path / "backups/desk" / f"{target_id}.json"
        symlink_or_skip(link, tmp_path / "backups/lamp" / f"{target_id}.json")
        outcome = await call(resources, DELETE, all_snapshots=True)
    assert outcome.ok and outcome.data["removed"] == [] and outcome.data["invalid_count"] == 1
    assert link.is_symlink() and snapshot_files(tmp_path, "lamp") == [f"{target_id}.json"]


@pytest.mark.anyio
async def test_delete_reports_partial_failure_and_vanished_files_honestly(tmp_path, monkeypatch):
    resources, clock = open_resources(tmp_path, fleet_of(wled16()))
    async with resources:
        ids = stock(tmp_path, resources, clock)
        real = Path.unlink

        def flaky(path: Path, missing_ok: bool = False) -> None:
            if path.name == f"{ids['second']}.json":
                raise PermissionError(13, "synthetic-os-text", str(path))
            real(path, missing_ok=missing_ok)
            if path.name == f"{ids['third']}.json":
                raise FileNotFoundError(2, "synthetic-os-text", str(path))

        monkeypatch.setattr(Path, "unlink", flaky)
        outcome = await call(resources, DELETE, all_snapshots=True)
        monkeypatch.undo()
    assert not outcome.ok and outcome.error.code == "STORAGE_FAILED"
    assert [item["backup_id"] for item in outcome.data["removed"]] == [ids["first"]]
    assert outcome.data["failed"] == [ids["second"]]
    assert outcome.data["already_absent"] == [ids["third"]]
    assert (outcome.data["removed_count"], outcome.data["remaining_count"]) == (1, 1)
    assert f"{ids['second']}.json" in snapshot_files(tmp_path)
    dumped = json.dumps(outcome.model_dump(mode="json"))
    assert "synthetic-os-text" not in dumped and tmp_path.name not in dumped


@pytest.mark.anyio
@pytest.mark.parametrize("blocked_at", ["read", "post_state"])
async def test_delete_is_serialized_with_a_write_that_prunes(tmp_path, monkeypatch, blocked_at):
    # 138-A5. Blocked before its snapshot the write holds nothing: the delete waits for the
    # lock and lists afterwards. Blocked after it, the delete is refused.
    desk = wled16({"5": state_entry("Current")})
    resources, clock = open_resources(tmp_path, fleet_of(desk))
    async with resources:
        resources.backups.retain_per_device = 1
        old = snapshot(resources, STORED)
        clock.advance(1)
        entered, release = gate(monkeypatch, resources.client, blocked_at)
        done: dict[str, Any] = {}

        async def run(key: str, tool: str, **arguments: Any) -> None:
            done[key] = await call(resources, tool, **arguments)

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(lambda: run("write", "wled_delete_preset", preset_id=5))
            await entered.wait()
            tasks.start_soon(lambda: run("delete", DELETE, all_snapshots=True))
            await anyio.wait_all_tasks_blocked()
            release.set()
        files = snapshot_files(tmp_path)
    assert done["write"].ok
    taken = done["write"].data["backup_id"]
    assert taken != old
    if blocked_at == "read":
        assert done["delete"].ok and files == []
        assert [item["backup_id"] for item in done["delete"].data["removed"]] == [taken]
        assert "already_absent" not in done["delete"].data
    else:
        assert done["delete"].error.code == "PRESET_CONFLICT" and files == [f"{taken}.json"]


@pytest.mark.anyio
async def test_delete_before_a_queued_restore_leaves_the_restore_nothing_to_send(tmp_path):
    fleet = fleet_of(wled16())
    resources, _clock = open_resources(tmp_path, fleet)
    async with resources:
        source = snapshot(resources, STORED)
        done: dict[str, Any] = {}

        async def run(tool: str, **arguments: Any) -> None:
            done[tool] = await call(resources, tool, **arguments)

        async with anyio.create_task_group() as tasks:
            async with resources.locks["desk"]:
                for tool in (DELETE, "wled_restore_preset"):
                    tasks.start_soon(lambda tool=tool: run(tool, backup_id=source))
                    await anyio.wait_all_tasks_blocked()
        assert resources.held_backups("desk") == frozenset()  # released after the failure
    assert done[DELETE].ok and done[DELETE].data["removed_count"] == 1
    assert done["wled_restore_preset"].error.code == "PRESET_NOT_FOUND"
    assert fleet.post_count() == 0


@pytest.mark.anyio
async def test_restore_holds_its_source_before_loading_it(tmp_path, monkeypatch):
    resources, _clock = open_resources(tmp_path, fleet_of(wled16()))
    seen: list[frozenset[str]] = []
    async with resources:
        source = snapshot(resources, STORED)
        real = resources.backups.load

        def load(device_id: str, backup_id: str):
            seen.append(resources.held_backups(device_id))
            return real(device_id, backup_id)

        monkeypatch.setattr(resources.backups, "load", load)
        await call(resources, "wled_restore_preset", backup_id=source, dry_run=True)
        assert resources.held_backups("desk") == frozenset()
    assert seen[0] == {source}


@pytest.mark.anyio
async def test_delete_that_waits_past_the_deadline_removes_nothing(tmp_path):
    resources = Resources(
        config(tmp_path, operation_timeout_seconds=0.05), fleet_of(wled16()).transport()
    )
    async with resources:
        snapshot(resources, STORED)
        done: list[Any] = []

        async def delete() -> None:
            done.append(await call(resources, DELETE, all_snapshots=True))

        async with resources.locks["desk"]:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(delete)
    assert done[0].error.code == "TIMEOUT" and len(snapshot_files(tmp_path)) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(("expire_in", "removed"), [("list_snapshots", False), ("delete", True)])
async def test_delete_deadline_never_hides_a_real_removal(
    tmp_path, monkeypatch, expire_in, removed
):
    resources, _clock = open_resources(tmp_path, fleet_of(wled16()))
    async with resources:
        snapshot(resources, STORED)
        scopes: list[Any] = []
        real_fail_after = anyio.fail_after
        real = getattr(resources.backups, expire_in)

        def fail_after(delay, shield=False):
            context = real_fail_after(delay, shield)

            class Recording:
                def __enter__(self):
                    scopes.append(context.__enter__())
                    return scopes[-1]

                def __exit__(self, *exc):
                    return context.__exit__(*exc)

            return Recording()

        def expiring(*args: Any):
            result = real(*args)
            anyio.from_thread.run_sync(setattr, scopes[0], "deadline", 0.0)  # the operation's
            return result

        monkeypatch.setattr(anyio, "fail_after", fail_after)
        monkeypatch.setattr(resources.backups, expire_in, expiring)
        outcome = await call(resources, DELETE, all_snapshots=True)
    if removed:
        assert outcome.ok and outcome.data["removed_count"] == 1
        assert snapshot_files(tmp_path) == []
    else:
        assert outcome.error.code == "TIMEOUT" and len(snapshot_files(tmp_path)) == 1
