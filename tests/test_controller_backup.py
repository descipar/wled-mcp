"""Issue #347: controller backups and preset restore (BAK-T01 to BAK-T06), mock only."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2 as httpx
import pytest
from pydantic import ValidationError

from tests.bundle_support import (
    EFFECTS,
    BundleDevice,
    state_preset,
    stored_playlist,
)
from tests.config_support import make_config
from tests.preset_support import PresetFleet
from tests.symlink_support import symlink_or_skip
from tests.test_inventory_client import config, device
from wled_mcp.access import AccessPolicy, ToolClass
from wled_mcp.catalogs import Clock
from wled_mcp.config import BackupSettings
from wled_mcp.operations import build_operations
from wled_mcp.resources import Resources

FAKE_ID = "c-20260101T000000Z-aaaaaaaaaaaa"


class Down(BundleDevice):
    def handle(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("synthetic")


class Rig:
    """Several synthetic controllers and one registry over one Resources."""

    def __init__(
        self,
        tmp_path,
        devices: dict[str, BundleDevice],
        *,
        retain: int = 20,
        access: AccessPolicy | None = None,
    ) -> None:
        self.tmp_path = tmp_path
        self.devices = devices
        self.fleet = PresetFleet()
        for name, fake in devices.items():
            self.fleet.add(f"{name}.invalid", fake)
        startup = config(
            tmp_path, devices=[device(name) for name in devices], operation_timeout_seconds=2.0
        )
        changes: dict[str, Any] = {"backups": BackupSettings(retain_per_device=retain)}
        if access is not None:
            changes["access"] = access
        startup = type(startup)(**{**vars(startup), **changes})
        self.instant = datetime(2026, 1, 1, tzinfo=UTC)

        def now() -> datetime:
            self.instant += timedelta(seconds=1)
            return self.instant

        self.resources = Resources(startup, self.fleet.transport(), clock=Clock(now=now))
        self.resources.poll_interval_seconds = 0.005
        self.operations = {op.name: op for op in build_operations(self.resources)}

    async def call(self, tool: str, **arguments: Any) -> Any:
        operation = self.operations[tool]
        validated = operation.request_model.model_validate(arguments).model_dump()
        return await operation.execute(validated)

    async def backup(self, device_id: str) -> str:
        result = await self.call("wled_create_backup", device_ids=[device_id])
        assert result.ok, result.error
        return result.data["devices"][0]["backup_id"]

    def files(self, device_id: str) -> list[str]:
        directory = self.tmp_path / "controller-backups" / device_id
        return sorted(p.name for p in directory.glob("*.json")) if directory.exists() else []

    def path(self, device_id: str, backup_id: str):
        return self.tmp_path / "controller-backups" / device_id / f"{backup_id}.json"

    def posts(self) -> int:
        return self.fleet.post_count()


def source_store() -> dict[str, Any]:
    return {
        "1": state_preset("Alpha"),
        "2": state_preset("Beta", fx=1),
        "3": state_preset("Gamma", fx=2),
        "4": {"win": "&A=10", "n": "Macro"},
        "5": state_preset("Wide", stop=120),
        "7": stored_playlist([1, 2], name="Cycle"),
        "8": stored_playlist([2], name="Second"),
    }


def pair(tmp_path, target: dict[str, Any] | None = None, **kwargs: Any) -> Rig:
    return Rig(
        tmp_path,
        {
            "desk": BundleDevice(source_store(), led_count=200),
            "shelf": BundleDevice(target or {}, **kwargs),
        },
    )


def outcomes(result: Any) -> dict[int, tuple[str, str | None]]:
    return {e["source_id"]: (e["outcome"], e["reason"]) for e in result.data["entries"]}


async def restore(rig: Rig, backup_id: str, **arguments: Any) -> Any:
    arguments.setdefault("device_id", "shelf")
    arguments.setdefault("source_device_id", "desk")
    return await rig.call("wled_restore_backup_presets", backup_id=backup_id, **arguments)


# ------------------------------------------------------------------ BAK-T01


@pytest.mark.anyio
async def test_one_unreachable_controller_does_not_fail_the_others(tmp_path):
    rig = Rig(
        tmp_path,
        {
            "desk": BundleDevice(source_store()),
            "gone": Down(),
            "shelf": BundleDevice(),
        },
    )
    result = await rig.call("wled_create_backup", all_devices=True)
    assert not result.ok and result.device_id is None
    assert result.application == "not_attempted" and result.verification == "not_requested"
    statuses = [(d["device_id"], d["status"]) for d in result.data["devices"]]
    assert statuses == [("desk", "saved"), ("gone", "failed"), ("shelf", "saved")]
    assert result.data["summary"] == {"total": 3, "succeeded": 2, "failed": 1}
    assert result.error.model_dump(mode="json") == result.data["devices"][1]["error"]
    assert len(rig.files("desk")) == 1 and not rig.files("gone") and len(rig.files("shelf")) == 1
    assert result.data["devices"][2]["preset_count"] == 0
    assert {method for method, _, _ in rig.fleet.calls} == {"GET"}


@pytest.mark.anyio
async def test_create_dry_run_reads_only_and_selection_is_checked_before_io(tmp_path):
    rig = pair(tmp_path)
    result = await rig.call("wled_create_backup", device_ids=["desk"], dry_run=True)
    assert result.ok and result.data["devices"][0]["status"] == "would_save"
    assert result.data["devices"][0]["preset_count"] == 7
    assert not (tmp_path / "controller-backups").exists()
    rig.fleet.calls.clear()
    result = await rig.call("wled_create_backup", device_ids=["desk", "nowhere"])
    assert result.error.code == "UNKNOWN_DEVICE" and rig.fleet.calls == []
    for bad in ({}, {"device_ids": ["desk"], "all_devices": True}, {"device_ids": []}):
        with pytest.raises(ValidationError):
            await rig.call("wled_create_backup", **bad)


@pytest.mark.anyio
async def test_invalid_preset_file_creates_no_backup(tmp_path):
    rig = Rig(tmp_path, {"desk": BundleDevice({"abc": {"on": True}})})
    result = await rig.call("wled_create_backup", all_devices=True)
    assert result.error.code == "INVALID_RESPONSE" and not rig.files("desk")


# ------------------------------------------------------------------ BAK-T02


@pytest.mark.anyio
async def test_file_keeps_every_entry_and_results_carry_no_content(tmp_path):
    rig = pair(tmp_path)
    backup_id = await rig.backup("desk")
    document = json.loads(rig.path("desk", backup_id).read_text("utf-8"))
    assert document["format"] == "wled-mcp.controller-backup" and document["format_version"] == 1
    assert document["configuration"] == make_config()
    assert {str(e["source_id"]): e["preset"] for e in document["presets"]} == source_store()
    assert document["catalog"]["effects"]["1"] == EFFECTS[1]
    listed = await rig.call("wled_list_backups")
    assert listed.data["count"] == 1 and listed.data["backups"][0]["preset_count"] == 7
    assert listed.data["backups"][0]["has_configuration"] is True
    dry = await restore(rig, backup_id, device_id="desk", dry_run=True)
    for result in (listed, dry):
        text = result.model_dump_json()
        assert "&A=10" not in text and '"seg"' not in text and '"playlist":{' not in text
        assert "synthetic-ssid" not in text and "synthetic-token" not in text


@pytest.mark.anyio
async def test_retention_removes_only_the_oldest_of_the_same_device(tmp_path):
    rig = Rig(tmp_path, {"desk": BundleDevice(), "shelf": BundleDevice()}, retain=2)
    other = await rig.backup("shelf")
    ids = [await rig.backup("desk") for _ in range(3)]
    assert rig.files("desk") == sorted(f"{i}.json" for i in ids[1:])
    assert rig.files("shelf") == [f"{other}.json"]
    listed = await rig.call("wled_list_backups", device_id="desk")
    assert [b["backup_id"] for b in listed.data["backups"]] == [ids[2], ids[1]]


@pytest.mark.anyio
async def test_damaged_symlinked_and_bad_ids_are_refused_without_device_io(tmp_path):
    rig = pair(tmp_path)
    good = await rig.backup("desk")
    directory = tmp_path / "controller-backups" / "desk"
    raw = rig.path("desk", good).read_text("utf-8")
    variants = {
        "c-20260101T000010Z-aaaaaaaaaaaa": "not json",
        "c-20260101T000011Z-aaaaaaaaaaaa": raw.replace('"format_version":1', '"format_version":2'),
        "c-20260101T000012Z-aaaaaaaaaaaa": raw.replace('{"format":', '{"extra":1,"format":'),
        "c-20260101T000013Z-aaaaaaaaaaaa": raw.replace(
            '"configuration":null', '"configuration":1e999'
        ),
    }
    for name, text in variants.items():
        (directory / f"{name}.json").write_text(text, "utf-8")
    listed = await rig.call("wled_list_backups")
    assert listed.data["count"] == 1 and listed.data["invalid_count"] == 4
    rig.fleet.calls.clear()
    for backup_id in [*variants, FAKE_ID, "../../x", "b-20260101T000000Z-aaaaaaaaaaaa"]:
        result = await restore(rig, backup_id)
        assert result.error.code == "VALIDATION_ERROR", backup_id
    result = await restore(rig, good, source_device_id="../desk")
    assert result.error.code == "VALIDATION_ERROR"
    result = await restore(rig, good, preset_ids=[1, 200])
    assert result.error.code == "VALIDATION_ERROR"
    assert rig.fleet.calls == []


@pytest.mark.anyio
async def test_symlinked_file_and_root_are_not_followed(tmp_path):
    rig = pair(tmp_path)
    good = await rig.backup("desk")
    link_id = "c-20260101T000020Z-aaaaaaaaaaaa"
    symlink_or_skip(rig.path("desk", link_id), rig.path("desk", good))
    assert (await restore(rig, link_id)).error.code == "VALIDATION_ERROR"
    root = tmp_path / "controller-backups"
    root.rename(tmp_path / "moved")
    symlink_or_skip(root, tmp_path / "moved", target_is_directory=True)
    listed = await rig.call("wled_list_backups")
    assert listed.data["count"] == 0 and "symbolic link" in listed.warnings[0]
    result = await rig.call("wled_create_backup", device_ids=["desk"])
    assert result.error.code == "BACKUP_FAILED"


# ------------------------------------------------------------------ BAK-T03


@pytest.mark.anyio
async def test_dry_run_lists_every_outcome_without_writes(tmp_path):
    target = {"1": state_preset("Alpha"), "3": state_preset("Other")}
    rig = pair(tmp_path, target)
    backup_id = await rig.backup("desk")
    before = sorted(p for p in tmp_path.rglob("*"))
    result = await restore(rig, backup_id, overwrite=True, dry_run=True)
    assert result.ok and result.dry_run and result.application == "not_attempted"
    assert outcomes(result) == {
        1: ("skip", "identical"),
        2: ("create", None),
        3: ("overwrite", None),
        4: ("not_restorable", "A 'api-command' entry is never restored."),
        5: outcomes(result)[5],
        7: ("create", None),
        8: ("deferred", "one_playlist"),
    }
    assert outcomes(result)[5][0] == "not_restorable" and "stop 120" in outcomes(result)[5][1]
    assert result.data["counts"] == {
        "create": 2,
        "overwrite": 1,
        "skip": 1,
        "not_restorable": 2,
        "deferred": 1,
    }
    assert result.data["write_order"] == [2, 3, 7]
    assert sum("not restorable" in w or "deferred" in w for w in result.warnings) == 3
    assert rig.posts() == 0 and sorted(p for p in tmp_path.rglob("*")) == before
    skipped = await restore(rig, backup_id, dry_run=True)
    assert outcomes(skipped)[3] == ("skip", "occupied")


@pytest.mark.anyio
async def test_effect_palette_running_playlist_and_member_rules(tmp_path):
    store = {
        "1": state_preset("Fire", fx=4),
        "2": state_preset("Custom", pal=255),
        "3": state_preset("Plain"),
        "4": stored_playlist([1, 3], name="Needs fire"),
        "5": stored_playlist([3], name="Fine"),
    }
    rig = Rig(
        tmp_path,
        {"desk": BundleDevice(store), "shelf": BundleDevice(effects=["Solid", "Fire 2012"])},
    )
    backup_id = await rig.backup("desk")
    result = await restore(rig, backup_id, palette_map={"255": 0}, dry_run=True)
    got = outcomes(result)
    assert got[1][0] == "not_restorable" and "effect_map" in got[1][1]
    assert got[2][0] == "not_restorable" and "Custom palette" in got[2][1]
    assert got[4][0] == "not_restorable" and "[1]" in got[4][1]
    assert got[5] == ("create", None)
    assert result.data["required_mappings"][0]["proposed_target_id"] == 1
    mapped = await restore(rig, backup_id, effect_map={"4": 1}, dry_run=True)
    assert outcomes(mapped)[1] == ("create", None) and outcomes(mapped)[4] == ("create", None)
    # An unselected member that is not on the target blocks its playlist.
    partial = await restore(rig, backup_id, preset_ids=[5], dry_run=True)
    assert outcomes(partial)[5][0] == "not_restorable"
    rig.devices["shelf"].state["pl"] = 9
    running = await restore(rig, backup_id, preset_ids=[3, 5], dry_run=True)
    assert outcomes(running) == {3: ("create", None), 5: ("deferred", "playlist_running")}


@pytest.mark.anyio
async def test_at_most_fifty_writes_per_call(tmp_path):
    store = {str(i): state_preset(f"P{i}") for i in range(1, 53)}
    store["60"] = stored_playlist([52], name="Late")
    rig = Rig(tmp_path, {"desk": BundleDevice(store), "shelf": BundleDevice()})
    backup_id = await rig.backup("desk")
    result = await restore(rig, backup_id, dry_run=True)
    assert result.data["counts"]["create"] == 50 and result.data["counts"]["deferred"] == 3
    assert {outcomes(result)[i] for i in (51, 52, 60)} == {("deferred", "call_limit")}


# ------------------------------------------------------------------ BAK-T04 / T05


@pytest.mark.anyio
async def test_overwrite_false_keeps_occupied_presets(tmp_path):
    keep = {"3": state_preset("Keep"), "99": state_preset("Extra")}
    rig = pair(tmp_path, keep)
    backup_id = await rig.backup("desk")
    result = await restore(rig, backup_id, preset_ids=[1, 3])
    assert result.ok and result.application == "applied" and result.verification == "verified"
    shelf = rig.devices["shelf"].store
    assert shelf["3"] == keep["3"] and shelf["99"] == keep["99"]
    assert shelf["1"] == source_store()["1"]
    assert result.data["snapshot_ids"] == [] and result.data["no_replay"] is True


@pytest.mark.anyio
async def test_overwrite_snapshots_first_and_writes_states_then_one_playlist(tmp_path):
    target = {"3": state_preset("Old"), "99": state_preset("Extra")}
    rig = pair(tmp_path, target)
    backup_id = await rig.backup("desk")
    shelf = rig.devices["shelf"]
    snapshots: list[int] = []
    shelf.on_post = lambda _body: snapshots.append(
        len(list((tmp_path / "backups" / "shelf").glob("*.json")))
    )
    result = await restore(rig, backup_id, overwrite=True)
    assert result.ok, result.error
    assert snapshots and snapshots[0] == 1
    assert [body["psave"] for body in shelf.posts] == [1, 2, 3, 7]
    assert shelf.store["3"] == source_store()["3"] and shelf.store["99"] == target["99"]
    assert len(result.data["snapshot_ids"]) == 1
    assert result.data["previous_lighting_restored"] is False
    statuses = {e["source_id"]: e["status"] for e in result.data["entries"]}
    assert statuses == {
        1: "verified",
        2: "verified",
        3: "verified",
        4: "skipped",
        5: "skipped",
        7: "verified",
        8: "skipped",
    }
    # A repeated call after stopping the playlist restores the rest.
    shelf.state["pl"] = -1
    again = await restore(rig, backup_id, overwrite=True)
    assert again.ok and outcomes(again)[8] == ("create", None)
    assert [body["psave"] for body in shelf.posts][4:] == [8]
    shelf.state["pl"] = -1
    done = await restore(rig, backup_id, overwrite=True)
    assert done.ok and done.application == "not_attempted"
    assert done.verification == "not_requested" and "no_replay" not in done.data


@pytest.mark.anyio
async def test_uncertain_write_stops_without_replay_and_a_repeat_continues(tmp_path):
    rig = pair(tmp_path)
    backup_id = await rig.backup("desk")
    shelf = rig.devices["shelf"]

    def fail_second(_body: dict[str, Any]) -> None:
        if len(shelf.posts) == 2:
            shelf.post_mode = "timeout_no_apply"

    shelf.on_post = fail_second
    result = await restore(rig, backup_id, preset_ids=[1, 2, 3])
    assert not result.ok and result.error.code == "WRITE_OUTCOME_UNKNOWN"
    assert (result.application, result.verification) == ("applied", "mismatch")
    assert [e["status"] for e in result.data["entries"]] == [
        "verified",
        "unknown",
        "not_attempted",
    ]
    assert [body["psave"] for body in shelf.posts] == [1, 2]
    shelf.on_post, shelf.post_mode = None, "ok"
    again = await restore(rig, backup_id, preset_ids=[1, 2, 3])
    assert again.ok and outcomes(again)[1] == ("skip", "identical")
    assert [body["psave"] for body in shelf.posts] == [1, 2, 2, 3]


@pytest.mark.anyio
async def test_mismatch_and_snapshot_failure(tmp_path, monkeypatch):
    rig = pair(tmp_path, {"3": state_preset("Old")})
    backup_id = await rig.backup("desk")
    shelf = rig.devices["shelf"]
    shelf.persist = False
    result = await restore(rig, backup_id, preset_ids=[1, 2])
    assert result.error.code == "VERIFICATION_MISMATCH" and len(shelf.posts) == 1
    failed = result.data["entries"][0]
    assert failed["status"] == "mismatch" and failed["differences"] == ["entry"]
    assert "observed" not in failed
    shelf.persist = True
    shelf.on_post = lambda body: body.update(bri=1)  # stored, but reads back differently
    result = await restore(rig, backup_id, preset_ids=[2])
    failed = result.data["entries"][0]
    assert failed["differences"] == ["bri"] and "observed" not in failed
    assert '"seg"' not in result.model_dump_json()
    shelf.on_post = None
    shelf.posts.clear()
    (tmp_path / "backups").write_text("not a directory")
    result = await restore(rig, backup_id, preset_ids=[3], overwrite=True)
    assert result.error.code == "BACKUP_FAILED" and shelf.posts == []
    assert result.application == "not_attempted"


@pytest.mark.anyio
async def test_a_changed_destination_or_relied_member_sends_nothing(tmp_path):
    rig = pair(tmp_path, {"1": state_preset("Alpha"), "2": state_preset("Beta", fx=1)})
    backup_id = await rig.backup("desk")
    shelf = rig.devices["shelf"]

    def change(fake: Any) -> None:
        if fake.get_counts["presets.json"] == 2:
            fake.store["1"] = state_preset("Changed")

    shelf.before_presets_get = change
    result = await restore(rig, backup_id, preset_ids=[7])
    assert result.error.code == "PRESET_CONFLICT" and shelf.posts == []


@pytest.mark.anyio
async def test_type_change_warning_and_backup_reason_texts(tmp_path):
    rig = pair(tmp_path, {"1": {"win": "&A=1", "n": "Macro"}}, led_count=90)
    backup_id = await rig.backup("desk")
    result = await restore(rig, backup_id, preset_ids=[1, 5], overwrite=True, dry_run=True)
    assert any("'api-command' entry is replaced by a state" in w for w in result.warnings)
    assert "nothing is rescaled" in outcomes(result)[5][1]
    assert "bundle" not in result.model_dump_json()


@pytest.mark.anyio
async def test_a_deferred_playlist_relies_on_no_member(tmp_path):
    rig = pair(tmp_path, {"2": state_preset("Beta", fx=1)})
    backup_id = await rig.backup("desk")
    shelf = rig.devices["shelf"]
    shelf.state["pl"] = 9

    def change(fake: Any) -> None:
        if fake.get_counts["presets.json"] == 2:
            fake.store["2"] = state_preset("Changed")

    shelf.before_presets_get = change
    result = await restore(rig, backup_id, preset_ids=[3, 8])
    assert result.ok, result.error
    assert outcomes(result) == {3: ("create", None), 8: ("deferred", "playlist_running")}


# ------------------------------------------------------------------ BAK-T06


@pytest.mark.anyio
async def test_access_refusals_send_nothing(tmp_path):
    rig = Rig(
        tmp_path,
        {"desk": BundleDevice(source_store()), "shelf": BundleDevice()},
        access=AccessPolicy(caps={"shelf": ToolClass.CONTROL}),
    )
    result = await rig.call("wled_create_backup", all_devices=True)
    assert result.error.code == "ACCESS_DENIED"
    assert [d["status"] for d in result.data["devices"]] == ["saved", "failed"]
    assert not any(host == "shelf.invalid" for _, host, _ in rig.fleet.calls)
    backup_id = result.data["devices"][0]["backup_id"]
    rig.fleet.calls.clear()
    refused = await restore(rig, backup_id)
    assert refused.error.code == "ACCESS_DENIED" and rig.fleet.calls == []


@pytest.mark.anyio
async def test_backup_without_presets_is_refused_and_source_may_be_unconfigured(tmp_path):
    rig = pair(tmp_path)
    backup_id = await rig.backup("desk")
    moved = tmp_path / "controller-backups" / "retired"
    moved.mkdir()
    raw = rig.path("desk", backup_id).read_text("utf-8")
    (moved / f"{backup_id}.json").write_text(
        raw.replace('"device_id":"desk"', '"device_id":"retired"'), "utf-8"
    )
    result = await restore(rig, backup_id, source_device_id="retired", preset_ids=[1])
    assert result.ok and rig.devices["shelf"].store["1"] == source_store()["1"]
    document = json.loads(raw)
    document["presets"] = None
    rig.path("desk", backup_id).write_text(json.dumps(document), "utf-8")
    rig.fleet.calls.clear()
    result = await restore(rig, backup_id)
    assert result.error.code == "VALIDATION_ERROR" and rig.fleet.calls == []
