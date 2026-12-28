"""Issue #335: advisory warnings for the boot preset delete and for UDP sync send (WARN-01..05).

Mock devices and ``tmp_path`` only; nothing contacts a network or a LAN device.
"""

from __future__ import annotations

from typing import Any

import anyio
import pytest

from tests import bundle_support
from tests.bundle_support import BundleDevice, fleet_of, open_resources, state_preset
from tests.scene_support import (
    SceneFleet,
    call,
    device_target,
    entry,
    open_fleet,
    scene_document,
    strip,
    target_of,
    write_scene_file,
)
from tests.signal_support import FakeController, signal_env
from tests.test_room_tools import whole, write_room
from tests.test_zone_tools import part, put_zone, span, zone_doc
from wled_mcp.write_warnings import (
    BOOT_PRESET_WARNING,
    SYNC_SEND_WARNING,
    sync_send_enabled,
)

pytestmark = pytest.mark.anyio

ON = {"send": True, "sgrp": 1}
# Every value that must stay silent; ``None`` leaves the key out.
SILENT: list[Any] = [
    None,
    {},
    {"send": False, "sgrp": 1},
    {"send": 1, "sgrp": 1},
    {"send": "true"},
    {"send": True, "sgrp": 0},
    "send",
]


def syncs(outcome: Any) -> int:
    return outcome.warnings.count(SYNC_SEND_WARNING)


@pytest.mark.parametrize(
    ("udpn", "expected"),
    [
        (ON, True),
        ({"send": True}, True),
        ({"send": True, "sgrp": False}, True),
        *[(value, False) for value in SILENT],
    ],
)
def test_sync_send_needs_a_boolean_true_and_a_send_group(udpn, expected):
    assert sync_send_enabled({} if udpn is None else {"udpn": udpn}) is expected


# -------------------------------------------------------------------- state tools


def with_udpn(fake: Any, udpn: Any) -> Any:
    if udpn is not None:
        original = fake.state
        fake.state = lambda: {**original(), "udpn": udpn}
    return fake


STATE_CALLS: dict[str, dict[str, Any]] = {
    "wled_set_state": {"brightness": 40},
    "wled_patch_segments": {"segments": [{"id": 0, "brightness": 40}]},
    "wled_replace_layout": {"segments": [{"id": 0, "start": 0, "stop": 15}]},
}


async def state_call(tmp_path, tool: str, udpn: Any, *, dry_run: bool, **fault: Any):
    fleet = SceneFleet(a=with_udpn(strip(), udpn))
    for name, value in fault.items():
        setattr(fleet.devices["a.invalid"], name, value)
    async with open_fleet(tmp_path, fleet) as resources:
        outcome = await call(resources, tool, device_id="a", dry_run=dry_run, **STATE_CALLS[tool])
    return outcome, fleet


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize("tool", STATE_CALLS)
async def test_state_tools_warn_once_and_change_no_request(tmp_path, tool, dry_run):
    warned, fleet = await state_call(tmp_path / "on", tool, ON, dry_run=dry_run)
    quiet, plain = await state_call(tmp_path / "off", tool, None, dry_run=dry_run)
    assert warned.ok and quiet.ok, (warned.error, quiet.error)
    assert syncs(warned) == 1 and syncs(quiet) == 0
    assert fleet.calls == plain.calls
    assert fleet.devices["a.invalid"].posts == plain.devices["a.invalid"].posts
    assert warned.warnings == [*quiet.warnings, SYNC_SEND_WARNING]
    assert (warned.application, warned.verification) == (quiet.application, quiet.verification)


@pytest.mark.parametrize("udpn", SILENT)
@pytest.mark.parametrize("tool", STATE_CALLS)
async def test_state_tools_stay_silent_without_a_proven_sync(tmp_path, tool, udpn):
    outcome, _fleet = await state_call(tmp_path, tool, udpn, dry_run=False)
    assert outcome.ok and syncs(outcome) == 0


@pytest.mark.parametrize("tool", STATE_CALLS)
async def test_an_uncertain_write_keeps_the_warning_and_is_not_replayed(tmp_path, tool):
    outcome, fleet = await state_call(tmp_path, tool, ON, dry_run=False, fail_reads_from_post=1)
    assert not outcome.ok and outcome.application == "unknown"
    assert syncs(outcome) == 1
    assert fleet.post_count() == 1


async def test_a_layout_that_needs_no_write_gives_no_warning(tmp_path):
    fleet = SceneFleet(a=with_udpn(strip(), ON))
    current = [{"id": i, "start": s, "stop": s + 10} for i, s in ((0, 0), (2, 10), (5, 20))]
    async with open_fleet(tmp_path, fleet) as resources:
        for dry_run in (True, False):
            outcome = await call(
                resources,
                "wled_replace_layout",
                device_id="a",
                segments=current,
                dry_run=dry_run,
            )
            assert outcome.ok and syncs(outcome) == 0
    assert fleet.post_count() == 0


# ---------------------------------------------------------- scenes, rooms, zones


def two(a: Any = ON, b: Any = None) -> SceneFleet:
    return SceneFleet(a=with_udpn(strip(), a), b=with_udpn(strip(), b))


def evening(tmp_path) -> None:
    fields = {"master": {"brightness": 90}, "segments": [{"ids": [0], "brightness": 60}]}
    write_scene_file(
        tmp_path, scene_document(device_target("a", **fields), device_target("b", **fields))
    )


def counts(items: list[dict[str, Any]]) -> dict[str, int]:
    return {item["device_id"]: item["warnings"].count(SYNC_SEND_WARNING) for item in items}


async def test_scene_plan_and_apply_attribute_the_warning_to_the_device(tmp_path):
    evening(tmp_path)
    fleet = two()
    async with open_fleet(tmp_path, fleet) as resources:
        planned = await call(resources, "wled_plan_scene", scene_id="evening")
        preview = await call(resources, "wled_apply_scene", scene_id="evening", dry_run=True)
        applied = await call(resources, "wled_apply_scene", scene_id="evening")
    assert counts(planned.data["targets"]) == {"a": 1, "b": 0}
    assert preview.data == planned.data and preview.warnings == planned.warnings
    # Master and segment steps of one device add up to one warning.
    assert applied.ok, applied.error
    assert len(entry(applied, "a")["steps"]) == 2
    assert counts(applied.data["devices"]) == {"a": 1, "b": 0}
    assert syncs(applied) == 0 and syncs(planned) == 0


async def test_scene_requests_do_not_depend_on_the_condition(tmp_path):
    logs = []
    for name, value in (("on", ON), ("off", None)):
        root = tmp_path / name
        evening(root)
        fleet = two(value, value)
        async with open_fleet(root, fleet) as resources:
            await call(resources, "wled_apply_scene", scene_id="evening")
        logs.append(sorted(fleet.calls))
    assert logs[0] == logs[1]


async def test_a_blocked_or_skipped_device_gets_no_warning(tmp_path):
    evening(tmp_path)
    fleet = two()
    fleet.devices["b.invalid"].unreachable = True
    async with open_fleet(tmp_path, fleet) as resources:
        blocked = await call(resources, "wled_plan_scene", scene_id="evening")
        refused = await call(resources, "wled_apply_scene", scene_id="evening")
    assert counts(blocked.data["targets"]) == {"a": 0, "b": 0}
    assert counts(refused.data["devices"]) == {"a": 0, "b": 0}
    assert target_of(blocked, "a")["preflight"] == "ok"


async def test_a_master_step_that_stays_uncertain_keeps_the_warning(tmp_path):
    evening(tmp_path)
    fleet = two()
    fleet.devices["a.invalid"].fail_reads_from_post = 1
    async with open_fleet(tmp_path, fleet) as resources:
        outcome = await call(resources, "wled_apply_scene", scene_id="evening")
    assert entry(outcome, "a")["application"] == "unknown"
    assert counts(outcome.data["devices"]) == {"a": 1, "b": 0}
    assert len(fleet.devices["a.invalid"].posts) == 1


async def test_a_segment_gone_after_preflight_sends_nothing_and_warns_nothing(tmp_path):
    write_scene_file(
        tmp_path,
        scene_document(device_target("a", segments=[{"ids": [0], "brightness": 60}])),
    )
    fake = with_udpn(strip(), ON)
    original, reads = fake.state, []

    def state() -> dict[str, Any]:
        reads.append(None)
        if len(reads) == 2:  # the apply step's own read, after the preflight
            fake.slots[0]["stop"] = fake.slots[0]["start"]
        return original()

    fake.state = state
    async with open_fleet(tmp_path, SceneFleet(a=fake)) as resources:
        outcome = await call(resources, "wled_apply_scene", scene_id="evening")
    assert len(reads) == 2 and fake.posts == []
    assert entry(outcome, "a")["application"] == "not_attempted"
    assert counts(outcome.data["devices"]) == {"a": 0}


async def test_the_room_action_warns_per_device(tmp_path):
    write_room(tmp_path, "living", *whole("a", "b"))
    fleet = two()
    state = {"brightness": 50}
    async with open_fleet(tmp_path, fleet) as resources:
        preview = await call(resources, "wled_apply_room", room="living", state=state, dry_run=True)
        applied = await call(resources, "wled_apply_room", room="living", state=state)
    assert counts(preview.data["targets"]) == {"a": 1, "b": 0}
    assert applied.ok, applied.error
    assert counts(applied.data["devices"]) == {"a": 1, "b": 0}


async def test_zone_plan_and_apply_warn_only_with_segment_fields(tmp_path):
    put_zone(tmp_path, zone_doc("left", [part("a", 60, span(0, 10))]))
    fleet = SceneFleet(a=with_udpn(strip(), ON))
    fields = [{"brightness": 60}]
    async with open_fleet(tmp_path, fleet) as resources:
        topology = await call(resources, "wled_plan_zone", zone="left")
        planned = await call(resources, "wled_plan_zone", zone="left", segments=fields)
        preview = await call(
            resources, "wled_apply_zone", zone="left", segments=fields, dry_run=True
        )
        applied = await call(resources, "wled_apply_zone", zone="left", segments=fields)
    assert topology.ok and counts(topology.data["targets"]) == {"a": 0}
    assert counts(planned.data["targets"]) == {"a": 1}
    assert preview.data == planned.data and preview.warnings == planned.warnings
    assert applied.ok, applied.error
    assert counts(applied.data["devices"]) == {"a": 1}


# ------------------------------------------------------------------------ presets


def preset_desk(udpn: Any, bootps: Any = None) -> BundleDevice:
    desk = BundleDevice({"1": state_preset("One"), "2": state_preset("Two")})
    if udpn is not None:
        desk.state["udpn"] = udpn
    if bootps is not None:
        desk.info["leds"]["bootps"] = bootps
    return desk


async def preset_call(resources: Any, tool: str, **arguments: Any) -> Any:
    return await bundle_support.call(resources, tool, **arguments)


STORE = {"name": "Stored", "state": {"on": True, "bri": 40}}
PLAYLIST = {
    "name": "Cycle",
    "entries": [{"preset_id": 1, "duration_s": 10, "transition_s": 0.7}],
    "repeat": 0,
    "shuffle": False,
}


async def arguments_of(resources: Any, tool: str) -> dict[str, Any]:
    if tool == "wled_activate_preset":
        return {"preset_id": 1}
    if tool == "wled_store_preset":
        return STORE
    if tool == "wled_save_playlist":
        return PLAYLIST
    if tool == "wled_import_presets":
        exported = await preset_call(resources, "wled_export_presets", preset_ids=[1])
        return {"bundle": exported.data["bundle"], "id_map": {"1": 9}}
    deleted = await preset_call(resources, "wled_delete_preset", preset_id=2)
    return {"backup_id": deleted.data["backup_id"]}


LIVE_PRESET_TOOLS = [
    "wled_activate_preset",
    "wled_store_preset",
    "wled_restore_preset",
    "wled_save_playlist",
    "wled_import_presets",
]


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize("tool", LIVE_PRESET_TOOLS)
async def test_live_preset_writes_warn_once_and_change_no_request(tmp_path, tool, dry_run):
    seen = {}
    for name, udpn in (("on", ON), ("off", {"send": False, "sgrp": 1})):
        desk = preset_desk(udpn)
        fleet = fleet_of(desk)
        (tmp_path / name).mkdir()
        async with open_resources(tmp_path / name, fleet) as resources:
            arguments = await arguments_of(resources, tool)
            outcome = await preset_call(resources, tool, dry_run=dry_run, **arguments)
        assert outcome.ok, outcome.error
        seen[name] = (outcome, [(m, p) for m, _h, p in fleet.calls], len(desk.posts))
    assert syncs(seen["on"][0]) == 1 and syncs(seen["off"][0]) == 0
    assert seen["on"][1:] == seen["off"][1:]


@pytest.mark.parametrize("tool", LIVE_PRESET_TOOLS)
async def test_an_uncertain_preset_write_keeps_the_warning(tmp_path, tool):
    desk = preset_desk(ON)
    fleet = fleet_of(desk)
    async with open_resources(tmp_path, fleet, operation_timeout_seconds=0.2) as resources:
        arguments = await arguments_of(resources, tool)
        before = len(desk.posts)
        desk.persist = False
        desk.apply_delay = 10_000
        outcome = await preset_call(resources, tool, **arguments)
    assert not outcome.ok and outcome.application == "unknown", outcome.error
    assert syncs(outcome) == 1
    assert len(desk.posts) == before + 1


async def test_a_blocked_import_gives_no_sync_warning(tmp_path):
    desk = preset_desk(ON)
    async with open_resources(tmp_path, fleet_of(desk)) as resources:
        exported = await preset_call(resources, "wled_export_presets", preset_ids=[1])
        for dry_run in (True, False):
            outcome = await preset_call(
                resources,
                "wled_import_presets",
                bundle=exported.data["bundle"],
                id_map={"1": 2},  # occupied and not listed in overwrite_ids
                dry_run=dry_run,
            )
            assert not outcome.ok and syncs(outcome) == 0
    assert desk.posts == []


async def test_an_import_destination_taken_before_the_post_gives_no_sync_warning(tmp_path):
    desk = preset_desk(ON)
    async with open_resources(tmp_path, fleet_of(desk)) as resources:
        exported = await preset_call(resources, "wled_export_presets", preset_ids=[1])
        start = desk.get_counts["presets.json"]

        def occupy(device: Any) -> None:
            if device.get_counts["presets.json"] == start + 3:  # the entry's own check
                device.store["9"] = state_preset("Other")

        desk.before_presets_get = occupy
        outcome = await preset_call(
            resources, "wled_import_presets", bundle=exported.data["bundle"], id_map={"1": 9}
        )
    assert desk.get_counts["presets.json"] == start + 3 and desk.posts == []
    assert not outcome.ok and outcome.application == "not_attempted"
    assert syncs(outcome) == 0


@pytest.mark.parametrize("dry_run", [True, False])
async def test_save_and_delete_preset_carry_no_sync_warning(tmp_path, dry_run):
    desk = preset_desk(ON)
    async with open_resources(tmp_path, fleet_of(desk)) as resources:
        saved = await preset_call(resources, "wled_save_preset", name="Now", dry_run=dry_run)
        deleted = await preset_call(resources, "wled_delete_preset", preset_id=2, dry_run=dry_run)
    assert saved.ok and deleted.ok
    assert syncs(saved) == 0 and syncs(deleted) == 0


# ----------------------------------------------------------------- boot preset delete


async def delete_two(tmp_path, bootps: Any):
    desk = preset_desk(None, bootps)
    fleet = fleet_of(desk)
    tmp_path.mkdir(exist_ok=True)
    async with open_resources(tmp_path, fleet) as resources:
        preview = await preset_call(resources, "wled_delete_preset", preset_id=2, dry_run=True)
        assert desk.posts == []
        done = await preset_call(resources, "wled_delete_preset", preset_id=2)
    return preview, done, fleet, desk


async def test_deleting_the_boot_preset_warns_and_changes_nothing_else(tmp_path):
    preview, done, fleet, desk = await delete_two(tmp_path / "boot", 2)
    other_preview, other, plain, other_desk = await delete_two(tmp_path / "other", 1)
    assert preview.warnings == [*other_preview.warnings, BOOT_PRESET_WARNING]
    assert done.warnings == [*other.warnings, BOOT_PRESET_WARNING]
    assert done.ok and done.verification == "verified"
    assert fleet.calls == plain.calls and desk.posts == other_desk.posts == [{"pdel": 2}]
    assert preview.data["payload"] == other_preview.data["payload"]
    assert done.data.keys() == other.data.keys() and "backup_id" in done.data


@pytest.mark.parametrize("bootps", [None, 0, 1, "2", 2.0, True, [2]])
async def test_any_other_boot_setting_gives_no_warning(tmp_path, bootps):
    preview, done, _fleet, _desk = await delete_two(tmp_path, bootps)
    assert preview.ok and done.ok
    assert BOOT_PRESET_WARNING not in [*preview.warnings, *done.warnings]


async def test_an_uncertain_delete_of_the_boot_preset_keeps_the_warning(tmp_path):
    desk = preset_desk(None, 2)
    desk.persist = False
    async with open_resources(tmp_path, fleet_of(desk), operation_timeout_seconds=0.2) as resources:
        outcome = await preset_call(resources, "wled_delete_preset", preset_id=2)
    assert not outcome.ok and outcome.application == "unknown"
    assert outcome.warnings.count(BOOT_PRESET_WARNING) == 1
    assert desk.posts == [{"pdel": 2}]


# ------------------------------------------------------------------------ signals


def signalling(udpn: Any) -> dict[str, FakeController]:
    controller = FakeController()
    if udpn is not None:
        controller.state["udpn"] = udpn
    return {"desk.invalid": controller}


@pytest.mark.parametrize(("udpn", "expected"), [(ON, 1), ({"send": True, "sgrp": 0}, 0)])
async def test_signal_start_and_cancel_warn(tmp_path, udpn, expected):
    async with signal_env(tmp_path, signalling(udpn)) as env:
        preview = await env.start(dry_run=True)
        started = await env.start()
        cancelled = await env.call("wled_cancel_signal", operation_id=started.data["operation_id"])
        ended = await env.call("wled_cancel_signal", operation_id=started.data["operation_id"])
    assert preview.ok and started.ok and cancelled.ok
    assert [syncs(preview), syncs(started), syncs(cancelled)] == [expected] * 3
    assert syncs(ended) == 0


async def test_an_unverified_signal_start_keeps_the_warning(tmp_path):
    controllers = signalling(ON)
    controllers["desk.invalid"].next_posts("apply_unreadable")
    async with signal_env(tmp_path, controllers) as env:
        started = await env.start()
    assert not started.ok and syncs(started) == 1
    assert len(controllers["desk.invalid"].posts) == 1


async def test_a_cancel_after_expiry_carries_no_warning(tmp_path):
    async with signal_env(tmp_path, signalling(ON)) as env:
        started = await env.start()
        identifier = started.data["operation_id"]
        await env.advance_until_ended(11, identifier)
        ended = await env.call("wled_cancel_signal", operation_id=identifier)
        status = await env.call("wled_get_signal_status", operation_id=identifier)
    assert ended.ok and syncs(ended) == 0 and syncs(status) == 0


async def test_a_cancel_that_joins_an_expiry_restore_carries_no_warning(tmp_path):
    async with signal_env(tmp_path, signalling(ON)) as env:
        started = await env.start()
        identifier = started.data["operation_id"]
        results: list[Any] = []

        async def cancel() -> None:
            results.append(await env.call("wled_cancel_signal", operation_id=identifier))

        async with anyio.create_task_group() as group:
            async with env.resources.locks["desk"]:  # holds the expiry restore back
                await env.advance(11, lambda: env.signals.get(identifier).status == "restoring")
                group.start_soon(cancel)
                await anyio.wait_all_tasks_blocked()
        record = env.signals.get(identifier)
    assert record.ended_by == "expired" and record.restore_sync
    (joined,) = results
    assert joined.ok and joined.application == "applied"
    assert syncs(joined) == 0
