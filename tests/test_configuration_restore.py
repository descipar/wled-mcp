"""Issue #348: configuration backup and restore (CFGR-T01 to CFGR-T07), mock only."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx2 as httpx
import pytest

from tests.bundle_support import BundleDevice, state_preset
from tests.config_support import bus, make_config, panel
from tests.test_controller_backup import Rig
from wled_mcp import config_restore, config_restore_tools
from wled_mcp.access import AccessPolicy, ToolClass

TOOL = "wled_restore_backup_configuration"
ALLOWED = {setting.path for setting in config_restore.ALLOWLIST}
COMPENSATION = set(config_restore.COMPENSATION)
FORBIDDEN_TOP = {"nw", "ap", "wifi", "eth", "ota", "um", "dmx", "rb", "sv", "pin", "rev", "vid"}
FORBIDDEN_PATHS = ("id.mdns", "id.inv", "if.mqtt", "if.hue", "if.va", "if.live", "if.nodes")


def fake(config: dict[str, Any] | None = None, *, uptime: int = 1000, **kwargs: Any) -> Any:
    device = BundleDevice({"5": state_preset("Five")}, **kwargs)
    device.config = make_config() if config is None else config
    device.saved_config = json.loads(json.dumps(device.config))
    device.info["uptime"] = uptime
    return device


def changed() -> dict[str, Any]:
    """A source configuration that differs in allowed, hardware and forbidden settings."""
    config = make_config()
    config["id"] = {"mdns": "other", "name": "Source", "inv": "Other", "sui": True}
    config["light"]["scale-bri"] = 80
    config["light"]["gc"] = {"bri": 2.4, "col": 2.4, "val": 2.4}
    config["def"] = {"ps": 5, "on": False, "bri": 60}
    config["ol"]["clock"] = 1
    config["timers"]["ins"] = [
        {
            "en": 1,
            "hour": 7,
            "min": 30,
            "macro": 5,
            "dow": 127,
            "start": {"mon": 1, "day": 1},
            "end": {"mon": 12, "day": 31},
        }
    ]
    config["if"]["sync"]["send"]["grp"] = 3
    config["if"]["sync"]["port0"] = 9999
    config["if"]["ntp"]["en"] = True
    config["if"]["mqtt"]["broker"] = "other-broker.invalid"
    config["nw"]["ins"][0]["ssid"] = "other-ssid"
    config["ap"]["ssid"] = "other-ap"
    config["wifi"]["phy"] = True
    config["ota"]["lock"] = True
    config["um"] = {"other_usermod": {"token": "other-token"}}
    config["hw"]["led"]["fps"] = 60
    config["hw"]["led"]["rgbwm"] = 1
    config["hw"]["led"]["total"] = 50
    config["hw"]["led"]["ins"] = [bus(0, 50, order=1)]
    return config


def rig_of(tmp_path, source: Any = None, target: Any = None, **kwargs: Any) -> Rig:
    tmp_path.mkdir(exist_ok=True)
    return Rig(
        tmp_path,
        {"desk": source or fake(changed()), "shelf": target or fake()},
        **kwargs,
    )


async def restore(rig: Rig, backup_id: str, **arguments: Any) -> Any:
    arguments.setdefault("device_id", "shelf")
    arguments.setdefault("source_device_id", "desk")
    return await rig.call(TOOL, backup_id=backup_id, **arguments)


async def prepared(rig: Rig) -> str:
    backup_id = await rig.backup("desk")
    rig.fleet.calls.clear()
    return backup_id


def leaves(document: Any, prefix: str = "") -> set[str]:
    if isinstance(document, dict):
        return {p for k, v in document.items() for p in leaves(v, f"{prefix}.{k}" if prefix else k)}
    return {prefix}


def assert_allowed(payload: dict[str, Any]) -> None:
    assert not set(payload) & FORBIDDEN_TOP, payload
    for path in leaves(payload):
        assert path in ALLOWED, path
        assert not path.startswith(FORBIDDEN_PATHS), path
        assert not path.startswith(("if.sync.port", "if.sync.espnow", "hw.btn.mqtt")), path


def paths(result: Any) -> list[str]:
    return [change["path"] for change in result.data["changes"]]


def reasons(result: Any) -> dict[str, str]:
    return {item["path"]: item["reason"] for item in result.data["not_restored"]}


@pytest.fixture(autouse=True)
def fast_reboot(monkeypatch):
    monkeypatch.setattr(config_restore_tools, "REBOOT_WAIT_SECONDS", 0.6)
    monkeypatch.setattr(config_restore_tools, "REBOOT_POLL_SECONDS", 0.005)


# ------------------------------------------------------------------ CFGR-T01


@pytest.mark.anyio
async def test_cfgr_t01_backup_stores_the_response_verbatim_and_returns_nothing(tmp_path, caplog):
    rig = rig_of(tmp_path)
    with caplog.at_level(logging.DEBUG):
        result = await rig.call("wled_create_backup", device_ids=["desk"])
        listed = await rig.call("wled_list_backups")
    assert result.ok, result.error
    backup_id = result.data["devices"][0]["backup_id"]
    stored = json.loads(rig.path("desk", backup_id).read_text("utf-8"))
    assert stored["configuration"] == changed()
    assert listed.data["backups"][0]["has_configuration"] is True
    for text in (result.model_dump_json(), listed.model_dump_json(), caplog.text):
        for secret in ("other-ssid", "other-token", "other-broker", "other-ap"):
            assert secret not in text
    assert rig.posts() == 0


def _no_um(device: Any) -> None:
    device.config.pop("um", None)


@pytest.mark.anyio
@pytest.mark.parametrize("fault", ["missing_um", "unreachable", "timeout"])
async def test_cfgr_t01_incomplete_configuration_keeps_the_presets(tmp_path, fault):
    rig = rig_of(tmp_path)
    desk = rig.devices["desk"]
    if fault == "missing_um":
        desk.before_config_get = _no_um
    else:
        error = httpx.ConnectError if fault == "unreachable" else httpx.ReadTimeout
        desk.config_get_failure = lambda _count: error("synthetic")
    result = await rig.call("wled_create_backup", all_devices=True)
    assert not result.ok
    entry, other = result.data["devices"]
    assert entry["status"] == "failed" and entry["preset_count"] == 1
    assert other["status"] == "saved"
    stored = json.loads(rig.path("desk", entry["backup_id"]).read_text("utf-8"))
    assert stored["configuration"] is None and len(stored["presets"]) == 1
    refused = await restore(rig, entry["backup_id"])
    assert refused.error.code == "VALIDATION_ERROR" and rig.devices["shelf"].config_posts == []


# ------------------------------------------------------------------ CFGR-T02


def hostile() -> dict[str, Any]:
    config = changed()
    config["hw"]["led"]["ins"] = [bus(0, 50, psk="x", nw={"ssid": "evil"})]
    config["hw"]["btn"]["ins"] = [{"type": 2, "pin": [0], "macros": [0, 0, 0], "psk": "x"}]
    config["timers"]["ins"][0]["ota"] = {"psk": "x"}
    config["id"]["psk"] = "x"
    config["light"]["nw"] = {"ssid": "evil"}
    config["def"]["pin"] = "1234"
    config["if"]["sync"]["recv"]["evil"] = True
    config["if"]["ntp"]["host"] = {"nw": "evil"}  # wrong shape
    config["ol"]["min"] = "evil"
    config["rb"] = True
    config["evil-key"] = "evil-value"
    return config


@pytest.mark.anyio
@pytest.mark.parametrize("hardware", [False, True])
@pytest.mark.parametrize("source", [changed, hostile])
async def test_cfgr_t02_payload_holds_allowlisted_keys_only(tmp_path, source, hardware):
    rig = rig_of(tmp_path, source=fake(source()))
    backup_id = await prepared(rig)
    result = await restore(rig, backup_id, hardware=hardware)
    (payload,) = rig.devices["shelf"].config_posts
    assert_allowed(payload)
    text = json.dumps(payload)
    assert "evil" not in text and "other-" not in text and "psk" not in text
    assert "evil" not in result.model_dump_json()
    target = rig.devices["shelf"].config
    assert target["nw"] == make_config()["nw"] and target["ap"] == make_config()["ap"]
    assert (
        target["um"] == make_config()["um"] and target["if"]["mqtt"] == make_config()["if"]["mqtt"]
    )
    assert result.ok, result.error


@pytest.mark.anyio
async def test_cfgr_t02_not_restored_names_excluded_settings_without_values(tmp_path):
    rig = rig_of(tmp_path)
    result = await restore(rig, await prepared(rig), dry_run=True)
    found = reasons(result)
    for path in ("nw", "ap", "wifi", "ota", "um", "if.mqtt", "id.mdns", "id.inv", "if.sync.port0"):
        assert found[path] == "never_written", path
    assert found["hw.led.fps"] == "hardware_not_requested"
    assert "other-" not in result.model_dump_json()


# ------------------------------------------------------------------ CFGR-T03


@pytest.mark.anyio
async def test_cfgr_t03_compensation_values_keep_what_the_firmware_would_reset(tmp_path):
    target = make_config()
    target["hw"]["led"]["fps"] = 0  # unlimited
    target["hw"]["led"]["rgbwm"] = 2
    target["light"]["gc"] = {"bri": 2.2, "col": 1.0, "val": 2.2}
    source = json.loads(json.dumps(target))
    source["id"]["name"] = "Renamed"
    rig = rig_of(tmp_path, source=fake(source), target=fake(target))
    result = await restore(rig, await prepared(rig))
    assert result.ok, result.error
    (payload,) = rig.devices["shelf"].config_posts
    assert payload["hw"] == {"led": {"rgbwm": 2, "fps": 0}}
    assert payload["light"] == {"gc": {"bri": 2.2, "col": 1.0, "val": 2.2}}
    expected = json.loads(json.dumps(target))
    expected["id"]["name"] = "Renamed"
    assert rig.devices["shelf"].config == expected
    assert result.data["unexpected_changes"] == []


@pytest.mark.anyio
async def test_cfgr_t03_color_map_is_written_only_into_an_empty_one(tmp_path):
    source = make_config()
    source["hw"]["com"] = [{"start": 0, "len": 10, "order": 1}]
    in_use = make_config()
    in_use["hw"]["com"] = [{"start": 10, "len": 5, "order": 2}]
    rig = rig_of(tmp_path, source=fake(source), target=fake(in_use))
    backup_id = await prepared(rig)
    result = await restore(rig, backup_id, hardware=True)
    assert result.ok and reasons(result)["hw.com"] == "cannot_replace"
    assert rig.devices["shelf"].config_posts == [] and result.application == "not_attempted"

    rig.devices["shelf"].config = make_config()
    result = await restore(rig, backup_id, hardware=True)
    assert result.ok, result.error
    assert rig.devices["shelf"].config["hw"]["com"] == source["hw"]["com"]


@pytest.mark.anyio
async def test_cfgr_t03_matrix_is_sent_whole_and_cannot_be_switched_off(tmp_path):
    matrix = make_config()
    matrix["hw"]["led"]["matrix"] = {"mpc": 1, "panels": [panel()]}
    rig = rig_of(tmp_path, source=fake(matrix), target=fake())
    result = await restore(rig, await prepared(rig), hardware=True)
    assert result.ok, result.error
    assert rig.devices["shelf"].config["hw"]["led"]["matrix"] == matrix["hw"]["led"]["matrix"]

    other = json.loads(json.dumps(matrix))
    other["hw"]["led"]["matrix"]["panels"] = [panel(s=True)]
    rig.devices["shelf"].config = other
    result = await restore(rig, await prepared(rig), hardware=True)
    assert result.ok, result.error
    sent = rig.devices["shelf"].config_posts[-1]["hw"]["led"]["matrix"]
    assert sent == matrix["hw"]["led"]["matrix"]

    rig = rig_of(tmp_path / "off", source=fake(), target=fake(matrix))
    result = await restore(rig, await prepared(rig), hardware=True)
    assert result.ok and reasons(result)["hw.led.matrix"] == "cannot_replace"
    assert rig.devices["shelf"].config_posts == []


@pytest.mark.anyio
async def test_cfgr_t03_an_unplanned_change_fails_the_verification(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    shelf = rig.devices["shelf"]
    shelf.config_mutator = lambda config: config["nw"].update(dns=[198, 51, 100, 1])
    result = await restore(rig, backup_id, reboot=True)
    assert result.error.code == "VERIFICATION_MISMATCH"
    assert (result.application, result.verification) == ("applied", "mismatch")
    assert result.data["unexpected_changes"] == ["nw"] and result.data["mismatch"] == []
    assert len(shelf.config_posts) == 1 and shelf.reboot_requests == 0


@pytest.mark.anyio
async def test_cfgr_t03_long_timer_list_is_not_cut_on_a_small_chip(tmp_path):
    source = make_config()
    timer = {"en": 1, "hour": 1, "min": 0, "macro": 1, "dow": 127}
    source["timers"]["ins"] = [dict(timer, min=index) for index in range(17)]
    source_fake, target_fake = fake(source), fake()
    source_fake.info["arch"] = target_fake.info["arch"] = "esp8266"
    rig = rig_of(tmp_path, source=source_fake, target=target_fake)
    result = await restore(rig, await prepared(rig), dry_run=True)
    assert "timers.ins" not in paths(result)
    assert reasons(result)["timers.ins"] == "not_supported"


# ------------------------------------------------------------------ CFGR-T04


@pytest.mark.anyio
async def test_cfgr_t04_dry_run_lists_every_change_without_post_or_file(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    files = rig.files("shelf")
    result = await restore(rig, backup_id, dry_run=True)
    assert result.ok and result.application == "not_attempted"
    assert paths(result) == [
        "id.name",
        "id.sui",
        "light.scale-bri",
        "light.gc.val",
        "light.gc.bri",
        "light.gc.col",
        "def.ps",
        "def.on",
        "def.bri",
        "ol.clock",
        "timers.ins",
        "if.sync.send.grp",
        "if.ntp.en",
    ]
    first = result.data["changes"][0]
    assert first == {
        "path": "id.name",
        "from": "Synthetic",
        "to": "Source",
        "section": "identity",
        "needs_reboot": False,
    }
    assert result.data["reboot_required"] is False and "prior_backup_id" not in result.data
    assert rig.files("shelf") == files and rig.posts() == 0
    assert [path for _m, _h, path in rig.fleet.calls] == [
        "/json/info",
        "/json/cfg",
        "/presets.json",
    ]
    assert any("sync send" in warning for warning in result.warnings)


@pytest.mark.anyio
async def test_cfgr_t04_missing_preset_references_are_named(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    del rig.devices["shelf"].store["5"]
    result = await restore(rig, backup_id, dry_run=True)
    assert any("absent on it: 5." in warning for warning in result.warnings)


@pytest.mark.anyio
async def test_cfgr_t04_no_difference_sends_nothing(tmp_path):
    rig = rig_of(tmp_path, source=fake(), target=fake())
    backup_id = await prepared(rig)
    files = rig.files("shelf")
    result = await restore(rig, backup_id, reboot=True)
    assert result.ok and result.application == "not_attempted"
    assert result.data["changes"] == [] and result.data["reboot"] == "not_needed"
    assert rig.posts() == 0 and rig.files("shelf") == files


# ------------------------------------------------------------------ CFGR-T05


@pytest.mark.anyio
async def test_cfgr_t05_hardware_settings_only_on_request(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    plain = await restore(rig, backup_id, dry_run=True)
    assert not any(path.startswith("hw.") for path in paths(plain))
    result = await restore(rig, backup_id, hardware=True)
    assert result.ok, result.error
    assert {"hw.led.ins", "hw.led.fps", "hw.led.rgbwm"} <= set(paths(result))
    led = rig.devices["shelf"].config["hw"]["led"]
    assert led["fps"] == 60 and led["ins"] == changed()["hw"]["led"]["ins"]
    assert result.data["reboot"] == "not_requested" and result.data["reboot_required"] is True
    assert any("strip dark" in warning for warning in result.warnings)
    assert rig.devices["shelf"].reboot_requests == 0


@pytest.mark.anyio
@pytest.mark.parametrize("arch", ["esp8266", None])
async def test_cfgr_t05_hardware_needs_the_same_chip_type(tmp_path, arch):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    if arch is None:
        del rig.devices["shelf"].info["arch"]
    else:
        rig.devices["shelf"].info["arch"] = arch
    result = await restore(rig, backup_id, hardware=True)
    assert result.error.code == "UNSUPPORTED_CAPABILITY"
    assert rig.posts() == 0 and rig.files("shelf") == []
    assert (await restore(rig, backup_id, dry_run=True)).ok


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("hw", "if", "i2c-pin"), [21, 22]),
        (("hw", "if", "i2c-pin"), [21, -1]),
        (("hw", "if", "spi-pin"), [-1, -1, 19]),
        (("nw", "linked_remote"), ["00005e005301"]),
    ],
)
async def test_cfgr_t05_post_side_effects_refuse_the_whole_request(tmp_path, path, value):
    target = make_config()
    node = target
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    rig = rig_of(tmp_path, target=fake(target))
    result = await restore(rig, await prepared(rig))
    assert result.error.code == "UNSUPPORTED_CAPABILITY"
    assert rig.posts() == 0 and rig.files("shelf") == []


@pytest.mark.anyio
@pytest.mark.parametrize("side", ["desk", "shelf"])
async def test_cfgr_t05_unreviewed_versions_are_refused(tmp_path, side):
    rig = rig_of(tmp_path)
    rig.devices[side].info["ver"] = "16.2.0"
    backup_id = await prepared(rig)
    result = await restore(rig, backup_id)
    assert result.error.code == "UNSUPPORTED_CAPABILITY" and rig.posts() == 0
    if side == "desk":
        assert rig.fleet.calls == []


@pytest.mark.anyio
async def test_cfgr_t05_incomplete_target_and_oversized_payload_are_refused(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    del rig.devices["shelf"].config["hw"]["led"]["fps"]
    result = await restore(rig, backup_id)
    assert result.error.code == "INVALID_RESPONSE" and rig.posts() == 0

    source = make_config()
    timer = {"en": 1, "hour": 1, "min": 0, "macro": 1, "dow": 127}
    date = {"mon": 1, "day": 1}
    source["timers"]["ins"] = [dict(timer, start=date, end=date) for _ in range(64)]
    source["hw"]["led"]["ins"] = [bus(i, 1, text="t" * 64) for i in range(20)]
    rig = rig_of(tmp_path / "big", source=fake(source))
    result = await restore(rig, await prepared(rig), hardware=True)
    assert result.error.code == "VALIDATION_ERROR" and rig.posts() == 0


@pytest.mark.anyio
async def test_cfgr_t05_access_ceiling_and_bad_ids_send_nothing(tmp_path):
    rig = rig_of(tmp_path, access=AccessPolicy(caps={"shelf": ToolClass.CONTROL}))
    backup_id = await prepared(rig)
    result = await restore(rig, backup_id)
    assert result.error.code == "ACCESS_DENIED" and rig.fleet.calls == []
    result = await restore(rig, "../x", device_id="desk")
    assert result.error.code == "VALIDATION_ERROR" and rig.fleet.calls == []


# ------------------------------------------------------------------ CFGR-T06


@pytest.mark.anyio
async def test_cfgr_t06_prior_configuration_is_stored_before_the_one_write(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    shelf = rig.devices["shelf"]
    before = json.loads(json.dumps(shelf.config))
    seen: list[list[str]] = []
    shelf.config_mutator = lambda _config: seen.append(rig.files("shelf"))
    result = await restore(rig, backup_id)
    assert result.ok, result.error
    assert (result.application, result.verification) == ("applied", "verified")
    prior = result.data["prior_backup_id"]
    assert seen == [[f"{prior}.json"]] and len(shelf.config_posts) == 1
    stored = json.loads(rig.path("shelf", prior).read_text("utf-8"))
    assert stored["configuration"] == before and stored["presets"] is None
    assert result.data["persistence"] == "unverified" and result.data["no_replay"] is True
    # Recovery is a new explicit call with the stored backup.
    undo = await restore(rig, prior, source_device_id="shelf")
    assert undo.ok, undo.error
    assert shelf.config["id"] == before["id"] and shelf.config["def"] == before["def"]


@pytest.mark.anyio
async def test_cfgr_t06_storage_failure_sends_nothing(tmp_path, monkeypatch):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    directory = tmp_path / "controller-backups" / "shelf"
    directory.write_text("not a directory", "utf-8")
    result = await restore(rig, backup_id)
    assert result.error.code == "BACKUP_FAILED" and rig.posts() == 0


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["planned_value", "new_refusal"])
async def test_cfgr_t06_concurrent_change_stops_before_the_write(tmp_path, change):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    shelf = rig.devices["shelf"]

    def mutate(device: Any) -> None:
        if device.get_counts["cfg"] == 2:
            if change == "planned_value":
                device.config["id"]["name"] = "Someone else"
            else:
                device.config["nw"]["linked_remote"] = ["00005e005301"]

    shelf.before_config_get = mutate
    result = await restore(rig, backup_id)
    assert result.error.code == "PRESET_CONFLICT" and shelf.config_posts == []
    assert result.data["prior_backup_id"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("mode", "ok", "code", "application"),
    [
        ("timeout_after_apply", True, None, "applied"),
        ("timeout_no_apply", False, "WRITE_OUTCOME_UNKNOWN", "unknown"),
        ("pin_locked", False, "ACCESS_DENIED", "not_applied"),
    ],
)
async def test_cfgr_t06_failed_answers_are_never_retried(tmp_path, mode, ok, code, application):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    shelf = rig.devices["shelf"]
    shelf.config_post_mode = mode
    result = await restore(rig, backup_id, reboot=True)
    assert result.ok is ok and result.application == application
    assert (result.error.code if result.error else None) == code
    assert len(shelf.config_posts) == 1 and shelf.reboot_requests == 0
    assert all("pin" not in body for body in shelf.config_posts)


@pytest.mark.anyio
async def test_cfgr_t06_readback_mismatch_is_reported_not_corrected(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    shelf = rig.devices["shelf"]
    shelf.config_mutator = lambda config: config["def"].update(bri=61)
    result = await restore(rig, backup_id)
    assert result.error.code == "VERIFICATION_MISMATCH"
    assert result.data["mismatch"] == ["def.bri"] and len(shelf.config_posts) == 1


@pytest.mark.anyio
async def test_cfgr_t06_unreadable_readback_is_unknown(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    shelf = rig.devices["shelf"]

    def failure(count: int) -> BaseException | None:
        return httpx.ConnectError("synthetic") if shelf.config_posts else None

    shelf.config_get_failure = failure
    result = await restore(rig, backup_id)
    assert result.error.code == "WRITE_OUTCOME_UNKNOWN"
    assert (result.application, result.verification) == ("unknown", "unknown")
    assert len(shelf.config_posts) == 1


# ------------------------------------------------------------------ CFGR-T07


@pytest.mark.anyio
async def test_cfgr_t07_reboot_on_request_is_sent_once_and_verified(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    shelf = rig.devices["shelf"]
    result = await restore(rig, backup_id, hardware=True, reboot=True)
    assert result.ok, result.error
    assert result.data["reboot"] == "verified" and result.data["persistence"] == "verified"
    assert result.data["reboot_required"] is False and shelf.reboot_requests == 1
    order = [(method, path) for method, host, path in rig.fleet.calls if method == "POST"]
    assert order == [("POST", "/json/cfg"), ("POST", "/json/state")]
    assert shelf.posts == [] and "rb" not in shelf.config_posts[0]


@pytest.mark.anyio
async def test_cfgr_t07_no_reboot_without_need(tmp_path):
    rig = rig_of(tmp_path)
    result = await restore(rig, await prepared(rig), reboot=True)
    assert result.ok and result.data["reboot"] == "not_needed"
    assert rig.devices["shelf"].reboot_requests == 0


@pytest.mark.anyio
async def test_cfgr_t07_lost_configuration_after_reboot_is_a_mismatch(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    shelf = rig.devices["shelf"]
    shelf.config_saves = False
    result = await restore(rig, backup_id, hardware=True, reboot=True)
    assert result.error.code == "VERIFICATION_MISMATCH" and result.data["reboot"] == "mismatch"
    assert result.data["persistence"] == "unverified" and shelf.reboot_requests == 1


@pytest.mark.anyio
async def test_cfgr_t07_controller_that_stays_away_is_unconfirmed(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    shelf = rig.devices["shelf"]
    shelf.reboot_polls = None
    result = await restore(rig, backup_id, hardware=True, reboot=True)
    assert result.error.code == "WRITE_OUTCOME_UNKNOWN" and result.data["reboot"] == "unconfirmed"
    assert shelf.reboot_requests == 1 and len(shelf.config_posts) == 1


@pytest.mark.anyio
async def test_cfgr_t07_reboot_without_an_uptime_is_refused_before_any_write(tmp_path):
    rig = rig_of(tmp_path)
    backup_id = await prepared(rig)
    del rig.devices["shelf"].info["uptime"]
    result = await restore(rig, backup_id, hardware=True, reboot=True)
    assert result.error.code == "INVALID_RESPONSE" and rig.posts() == 0


# ------------------------------------------------------------------ review findings


@pytest.mark.anyio
@pytest.mark.parametrize("uptime", [1_000_001, 2_600_000, 10**10])
async def test_cfgr_t07_reboot_works_after_a_long_uptime(tmp_path, uptime):
    rig = rig_of(tmp_path, target=fake(uptime=uptime))
    result = await restore(rig, await prepared(rig), hardware=True, reboot=True)
    assert result.ok, result.error
    assert result.data["reboot"] == "verified" and rig.devices["shelf"].reboot_requests == 1


@pytest.mark.anyio
async def test_cfgr_t05_i2c_pins_are_never_written_so_recovery_stays_possible(tmp_path):
    source = changed()
    source["hw"]["if"]["i2c-pin"] = [21, 22]
    rig = rig_of(tmp_path, source=fake(source))
    result = await restore(rig, await prepared(rig), hardware=True)
    assert result.ok, result.error
    shelf = rig.devices["shelf"]
    assert "i2c-pin" not in json.dumps(shelf.config_posts)
    assert shelf.config["hw"]["if"]["i2c-pin"] == [-1, -1]
    assert reasons(result)["hw.if.i2c-pin"] == "never_written"
    assert any("I2C pins are not restored" in warning for warning in result.warnings)
    undo = await restore(
        rig, result.data["prior_backup_id"], source_device_id="shelf", hardware=True
    )
    assert undo.ok, undo.error


@pytest.mark.anyio
@pytest.mark.parametrize(("pins", "sent"), [([-1, -1, 19], False), ([23, 18, -1], True)])
async def test_cfgr_t05_only_a_usable_spi_set_is_written(tmp_path, pins, sent):
    source = make_config()
    source["hw"]["if"]["spi-pin"] = pins
    rig = rig_of(tmp_path, source=fake(source), target=fake())
    result = await restore(rig, await prepared(rig), hardware=True)
    assert result.ok, result.error
    assert ("hw.if.spi-pin" in paths(result)) is sent
    if sent:
        undo = await restore(
            rig, result.data["prior_backup_id"], source_device_id="shelf", hardware=True
        )
        assert undo.ok, undo.error


@pytest.mark.anyio
async def test_cfgr_t05_restore_that_could_not_be_undone_is_refused(tmp_path):
    target = make_config()
    timer = {"en": 1, "hour": 1, "min": 0, "macro": 1, "dow": 127}
    date = {"mon": 1, "day": 1}
    target["timers"]["ins"] = [dict(timer, start=date, end=date) for _ in range(64)]
    target["hw"]["led"]["ins"] = [bus(i, 1, text="t" * 64) for i in range(20)]
    rig = rig_of(tmp_path, source=fake(), target=fake(target))
    result = await restore(rig, await prepared(rig), hardware=True)
    assert result.error.code == "VALIDATION_ERROR" and "undone" in result.error.message
    assert rig.posts() == 0 and rig.files("shelf") == []


@pytest.mark.anyio
async def test_cfgr_t05_empty_linked_remote_entries_are_no_remote(tmp_path):
    target = make_config()
    target["nw"]["linked_remote"] = [""]
    rig = rig_of(tmp_path, target=fake(target))
    result = await restore(rig, await prepared(rig), hardware=True, reboot=True)
    assert result.ok, result.error
    assert result.data["unexpected_changes"] == [] and result.data["reboot"] == "verified"
    assert rig.devices["shelf"].config["nw"]["linked_remote"] == []


@pytest.mark.anyio
@pytest.mark.parametrize("remotes", [["", "00005e005301"], ["short"], ""])
async def test_cfgr_t05_other_linked_remote_values_refuse_with_a_workaround(tmp_path, remotes):
    target = make_config()
    target["nw"]["linked_remote"] = remotes
    rig = rig_of(tmp_path, target=fake(target))
    result = await restore(rig, await prepared(rig))
    assert result.error.code == "UNSUPPORTED_CAPABILITY" and rig.posts() == 0
    assert "Wi-Fi settings page" in result.error.message


@pytest.mark.anyio
async def test_cfgr_t06_pruned_backups_are_reported(tmp_path):
    rig = rig_of(tmp_path, retain=1)
    older = await rig.backup("shelf")
    result = await restore(rig, await prepared(rig))
    assert result.ok, result.error
    assert result.data["pruned"] == 1 and f"{older}.json" not in rig.files("shelf")
    assert any("removed 1 older backup" in warning for warning in result.warnings)


@pytest.mark.anyio
async def test_cfgr_t07_unused_button_entry_dropped_at_boot_is_no_mismatch(tmp_path):
    target = make_config()
    target["hw"]["btn"]["ins"] = [{"type": 0, "pin": [-1], "macros": [0, 0, 0]}]
    source = changed()
    source["hw"]["btn"]["ins"] = []
    rig = rig_of(tmp_path, source=fake(source), target=fake(target))
    result = await restore(rig, await prepared(rig), hardware=True, reboot=True)
    assert result.ok, result.error
    assert result.data["reboot"] == "verified" and result.data["unexpected_changes"] == []
    assert rig.devices["shelf"].config["hw"]["btn"]["ins"] == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("arch", "planned"),
    [("ESP32-S3", True), ("ESP32-C3", True), ("ESP32-S2", True), ("esp8266", False)],
)
async def test_cfgr_t03_timer_limit_follows_the_chip(tmp_path, arch, planned):
    source = make_config()
    timer = {"en": 1, "hour": 1, "min": 0, "macro": 1, "dow": 127}
    source["timers"]["ins"] = [dict(timer, min=index) for index in range(17)]
    source_fake, target_fake = fake(source), fake()
    source_fake.info["arch"] = target_fake.info["arch"] = arch
    rig = rig_of(tmp_path, source=source_fake, target=target_fake)
    result = await restore(rig, await prepared(rig), dry_run=True)
    assert ("timers.ins" in paths(result)) is planned


@pytest.mark.anyio
async def test_cfgr_t05_restored_buttons_warn_about_the_factory_reset(tmp_path):
    source = make_config()
    source["hw"]["btn"]["ins"] = [{"type": 2, "pin": [4], "macros": [0, 0, 0]}]
    rig = rig_of(tmp_path, source=fake(source), target=fake())
    backup_id = await prepared(rig)
    result = await restore(rig, backup_id, hardware=True, dry_run=True)
    assert any("factory reset" in warning for warning in result.warnings)
    plain = await restore(rig, backup_id, dry_run=True)
    assert not any("factory reset" in warning for warning in plain.warnings)


@pytest.mark.anyio
async def test_cfgr_t05_any_button_setting_warns_about_the_factory_reset(tmp_path):
    source = make_config()
    source["hw"]["btn"]["pull"] = not source["hw"]["btn"]["pull"]
    rig = rig_of(tmp_path, source=fake(source), target=fake())
    result = await restore(rig, await prepared(rig), hardware=True, dry_run=True)
    assert paths(result) == ["hw.btn.pull"]
    assert any("Wi-Fi are erased" in warning for warning in result.warnings)
