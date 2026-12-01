"""Issue #307 Part 2: session enrollment and promotion (ADDR-09 to ADDR-15, ADDR-T07 to T16).

Contract: docs/contract/address-start.md. Mocked evidence only: a scripted
``enroll_tools.fetch_info`` (no verification read ever leaves the process), a stateful mock
fleet for the state and preset tools and ``tmp_path`` data directories. Synthetic addresses
only, private literals written with ``~`` for the dots (DEC-005, see ``d``). Nothing here is a
hardware check: no controller is read or written.
"""

import json
import logging
import threading
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import MCPError
from mcp.client import Client

from tests.discovery_support import FakeEngine
from tests.preset_support import PresetDevice, PresetFleet, state_entry
from tests.test_access_profiles import served
from tests.test_add_device import (
    BASE,
    IP1,
    IP2,
    IP3,
    MAC_A,
    MAC_B,
    TOOL,
    URL1,
    URL2,
    call,
    d,
    tables,
    wled,
)
from tests.test_discovery import FakeNetwork, answer_first, device
from tests.test_discovery_engine import MAC_C, FakeTransport
from tests.tool_contract import EXPECTED_TOOLS, expected_names, expected_names_in
from wled_mcp import discovery_tools, enroll_tools, setup
from wled_mcp.access import ToolClass
from wled_mcp.address_start import device_id_for, load_startup
from wled_mcp.config import Device, InventoryConfig, load_config
from wled_mcp.diagnostics import LogSettings, configure_logging
from wled_mcp.discovery_engine import InfoResult
from wled_mcp.filelock import config_backup_path
from wled_mcp.inventory_writer import InventoryWriteError
from wled_mcp.models import Outcome
from wled_mcp.operations import build_operations
from wled_mcp.resources import (
    MAX_SESSION_ENTRIES,
    InventoryMergeError,
    Resources,
    SessionRefused,
)
from wled_mcp.server import create_server

SESSION_ID = f"wled-{MAC_A}"
OLD_BLOCK = f'\n[[devices]]\nid = "old"\nname = "Old"\nbase_url = "{URL2}"\nmac = "{MAC_B}"\n'
IP4 = d("10~0~1~8")


class Table:
    """``enroll_tools.fetch_info`` answering per address; an unknown address times out."""

    def __init__(self, answers: dict[str, InfoResult] | None = None) -> None:
        self.answers = dict(answers or {})
        self.calls: list[tuple[str, int]] = []
        self.lock = threading.Lock()

    def __call__(self, address: str, port: int) -> InfoResult:
        with self.lock:
            self.calls.append((address, port))
            return self.answers.get(address, InfoResult("timeout"))


@pytest.fixture
def table(monkeypatch) -> Table:
    fake = Table({IP1: wled(MAC_A, "Kitchen Strip")})
    monkeypatch.setattr(enroll_tools, "fetch_info", fake)
    return fake


def build(
    tmp_path: Path, mode: str, transport: Any = None, content: str = BASE
) -> tuple[Resources, Path | None]:
    """A resource graph of a ``file`` start (inventory.toml in tmp_path) or a ``bare`` start."""
    if mode == "bare":
        return Resources(load_startup(None, str(tmp_path), None, {}), transport), None
    path = tmp_path / "inventory.toml"
    path.write_bytes(content.encode())
    return Resources(load_config(str(path), str(tmp_path), {}), transport), path


async def run(resources: Resources, tool: str, **arguments: Any) -> Outcome:
    operation = {op.name: op for op in build_operations(resources)}[tool]
    return await operation.execute(operation.request_model.model_validate(arguments).model_dump())


def fleet_with(*hosts: str, store: dict[str, Any] | None = None) -> PresetFleet:
    fleet = PresetFleet()
    for host in hosts:
        fleet.add(host, PresetDevice(store={"0": {}, **(store or {})}))
    return fleet


def tree(directory: Path) -> dict[str, tuple[bytes, int]]:
    return {
        str(p.relative_to(directory)): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def without_ids(outcome: Outcome) -> str:
    """The outcome text without the inventory ID of a session entry: that ID is ``wled-<MAC>``
    by design (D4) and is shown wherever IDs are, so only a separate echo of the MAC counts."""
    return json.dumps(outcome.model_dump()).replace(SESSION_ID, "<session-id>")


async def enroll(resources: Resources, **arguments: Any) -> Outcome:
    outcome = await call(resources, persist=False, **arguments)
    assert outcome.ok, outcome.error
    return outcome


# -------------------------------------------------------- ADDR-T07: the happy path


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["file", "bare"])
async def test_a_session_entry_is_in_effect_at_once_and_writes_nothing(tmp_path, table, mode):
    resources, _ = build(tmp_path, mode, fleet_with(IP1).transport())
    before = tree(tmp_path)
    outcome = await enroll(resources, base_url=f"http://{IP1}:80/")
    assert outcome.dry_run is False and outcome.device_id == SESSION_ID
    entry = {"id": SESSION_ID, "name": "Kitchen Strip", "base_url": URL1, "mac": MAC_A}
    assert outcome.data["entry"] == entry
    assert (outcome.data["persisted"], outcome.data["promoted"]) == (False, False)
    assert (outcome.data["written"], outcome.data["reloaded"]) == (False, False)
    assert outcome.data["inventory_size"] == (2 if mode == "file" else 1)
    assert table.calls == [(IP1, 80)]  # exactly one read, of the parsed address
    # Effective at once, as a full inventory entry with its own lock; no reload happened.
    assert resources.resolve(SESSION_ID).mac == MAC_A
    assert SESSION_ID in resources.locks and resources.origin(SESSION_ID) == "session"
    listed = (await run(resources, "wled_list_devices")).data["devices"]
    assert {e["id"]: e["origin"] for e in listed}[SESSION_ID] == "session"
    state = await run(resources, "wled_get_state", device_id=SESSION_ID)
    assert state.ok, state.error
    assert tree(tmp_path) == before  # file bytes and mtime, no .bak, no .lock, nothing new
    assert not any(tmp_path.glob("*.bak")) and not any(tmp_path.glob("*.lock"))


@pytest.mark.anyio
async def test_a_dry_run_session_enrollment_adds_nothing(tmp_path, table, caplog):
    resources, _ = build(tmp_path, "bare")
    with caplog.at_level(logging.INFO, logger="wled_mcp"):
        outcome = await call(resources, persist=False, dry_run=True)
    assert outcome.ok and outcome.dry_run is True
    assert (outcome.data["persisted"], outcome.data["promoted"]) == (False, False)
    assert outcome.data["entry"]["id"] == SESSION_ID and outcome.data["written"] is False
    assert resources.inventory == () and resources.session_devices == ()
    assert table.calls == [(IP1, 80)]  # the one read still verifies the controller
    assert [r for r in caplog.records if r.name == "wled_mcp.enroll"] == []


@pytest.mark.anyio
async def test_the_default_id_follows_the_mac_and_an_explicit_id_and_name_win(tmp_path, table):
    resources, _ = build(tmp_path, "bare")
    named = await enroll(resources, device_id="strip", name="Kitchen")
    assert named.device_id == "strip" and named.data["entry"]["name"] == "Kitchen"
    table.answers[IP3] = wled(MAC_C, "WLED")  # a generic name: the ID still follows the MAC
    plain = await enroll(resources, base_url=f"http://{IP3}")
    assert plain.device_id == f"wled-{MAC_C}" and plain.data["entry"]["name"] == "wled-005303"


@pytest.mark.anyio
async def test_a_session_entry_needs_a_verified_wled_answer_and_the_expected_mac(tmp_path, table):
    resources, _ = build(tmp_path, "bare")
    table.answers[IP3] = InfoResult("other")
    refused = await call(resources, persist=False, base_url=f"http://{IP3}")
    assert refused.ok is False and refused.error is not None and refused.error.code == "NOT_WLED"
    mismatch = await call(resources, persist=False, expected_mac=MAC_B)
    assert mismatch.data == {"field": "expected_mac", "reason": "mac_mismatch"}
    assert resources.inventory == ()


@pytest.mark.anyio
async def test_an_answer_the_inventory_rules_refuse_adds_nothing(tmp_path, table):
    table.answers[IP3] = wled("not-a-mac", "Odd")
    resources, _ = build(tmp_path, "bare")
    outcome = await call(resources, persist=False, base_url=f"http://{IP3}")
    assert outcome.ok is False and outcome.error.code == "INVALID_RESPONSE"
    assert outcome.application == "not_applied" and resources.inventory == ()
    assert "not-a-mac" not in json.dumps(outcome.model_dump())


@pytest.mark.anyio
async def test_a_session_entry_takes_an_rfc1918_ipv4_literal_only(tmp_path, table):
    resources, _ = build(tmp_path, "bare")
    for value in ("http://desk.example", "http://8.8.8.8", f"https://{IP1}", "http://[::1]"):
        outcome = await call(resources, persist=False, base_url=value)
        assert outcome.ok is False and outcome.error.code == "VALIDATION_ERROR"
    assert table.calls == [] and resources.inventory == ()


# ---------------------------------------------------------- ADDR-T08: gating (G1)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("profile", "groups"),
    [("control", None), ("read-only", None), ("full", ["presets", "scenes", "layout"])],
)
async def test_persist_false_is_not_registered_without_the_full_profile_and_discovery(
    tmp_path, profile, groups
):
    server, _, _ = served(tmp_path, profile, groups)
    async with Client(server) as client:
        names = [t.name for t in (await client.list_tools()).tools]
        assert TOOL not in names
        expected = expected_names_in(profile, groups) if groups else expected_names(profile)
        assert names == expected
        with pytest.raises(MCPError) as caught:
            await client.call_tool(TOOL, {"base_url": URL1, "persist": False})
    assert (caught.value.code, caught.value.message) == (-32602, "Unknown tool")


@pytest.mark.anyio
async def test_the_full_profile_registers_it_as_manage_with_a_defaulted_boolean(tmp_path):
    server, _, _ = served(tmp_path, "full")
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    persist = tools[TOOL].input_schema["properties"]["persist"]
    assert persist["type"] == "boolean" and persist["default"] is True
    expected = next(t for t in EXPECTED_TOOLS if t.name == TOOL)
    assert (expected.tool_class, expected.group) == (ToolClass.MANAGE, "discovery")


@pytest.mark.anyio
async def test_the_served_tool_adds_and_lists_a_session_entry_over_mcp(tmp_path, table):
    resources, _ = build(tmp_path, "bare")
    server = create_server(build_operations(resources), resources.access)
    async with Client(server) as client:
        added = await client.call_tool(TOOL, {"base_url": URL1, "persist": False})
        listed = await client.call_tool("wled_list_devices", {})
        bad = await client.call_tool(TOOL, {"base_url": URL1, "persist": "no"})
    assert added.structured_content is not None and added.structured_content["ok"] is True
    assert added.structured_content["device_id"] == SESSION_ID
    assert listed.structured_content is not None
    (entry,) = listed.structured_content["data"]["devices"]
    assert (entry["id"], entry["origin"]) == (SESSION_ID, "session")
    assert bad.is_error is True or (bad.structured_content or {}).get("ok") is False
    assert table.calls == [(IP1, 80)]  # the invalid call read nothing


# ------------------------------------------------- ADDR-T09: duplicates across the union


async def with_session_and_file(tmp_path, table) -> Resources:
    """A file with ``desk`` and ``old`` (MAC_B) plus one session entry (IP1, MAC_A)."""
    resources, _ = build(tmp_path, "file", content=BASE + OLD_BLOCK)
    await enroll(resources)
    return resources


# (arguments, MAC that IP3 answers with, conflict kind, known entry, reads made by the call)
CONFLICTS = [
    ({"base_url": URL1}, None, "base_url", SESSION_ID, 0),
    ({"base_url": d("http://10~0~1~99"), "device_id": SESSION_ID}, None, "id", SESSION_ID, 0),
    ({"base_url": f"http://{IP3}"}, MAC_A, "mac", SESSION_ID, 1),
    ({"base_url": URL2}, None, "base_url", "old", 0),
    ({"base_url": f"http://{IP3}", "device_id": "old"}, None, "id", "old", 0),
    ({"base_url": f"http://{IP3}"}, MAC_B, "mac", "old", 1),
]


# The address of a session entry is a promotion for a persistent call (below), not a duplicate.
CONFLICT_CASES = [
    (persist, *case)
    for persist in (False, True)
    for case in CONFLICTS
    if not (persist and case[0]["base_url"] == URL1)
]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("persist", "arguments", "answer", "kind", "known", "reads"), CONFLICT_CASES
)
async def test_duplicates_are_refused_across_file_and_session_entries(
    tmp_path, table, persist, arguments, answer, kind, known, reads
):
    resources = await with_session_and_file(tmp_path, table)
    if answer is not None:
        table.answers[IP3] = wled(answer, "Third")
    path = tmp_path / "inventory.toml"
    file_before, session_before = path.read_bytes(), resources.session_devices
    inventory_before, reads_before = resources.inventory, len(table.calls)
    outcome = await call(resources, persist=persist, **arguments)
    assert outcome.ok is False and outcome.error is not None
    assert outcome.error.code == "INVENTORY_CONFLICT"
    assert outcome.data == {"conflict": kind, "known_device_id": known}
    assert outcome.application == ("not_applied" if reads else "not_attempted")
    assert len(table.calls) - reads_before == reads  # ID and address conflicts: before any read
    assert path.read_bytes() == file_before and not config_backup_path(path).exists()
    assert resources.session_devices == session_before and resources.inventory == inventory_before
    text = without_ids(outcome)
    assert IP1 not in text and IP3 not in text and MAC_A not in text and MAC_B not in text


@pytest.mark.anyio
async def test_a_startup_entry_conflicts_with_a_session_entry_by_address_and_id(tmp_path, table):
    resources = Resources(load_startup(None, str(tmp_path), IP2, {}))
    startup_id = device_id_for(IP2, None)
    by_address = await call(resources, persist=False, base_url=f"http://{IP2}")
    assert by_address.data["conflict"] == "base_url"
    assert by_address.data["known_device_id"] == startup_id
    by_id = await call(resources, persist=False, device_id=startup_id)
    assert by_id.data["conflict"] == "id" and by_id.data["known_device_id"] == startup_id
    assert table.calls == [] or table.calls == [(IP1, 80)]
    assert resources.session_devices == () and resources.origin(startup_id) == "startup"
    ok = await enroll(resources)  # a different controller is fine next to the startup entry
    assert ok.data["inventory_size"] == 2 and resources.origin(SESSION_ID) == "session"


@pytest.mark.anyio
async def test_the_same_mac_at_another_address_is_a_mac_conflict_between_session_entries(
    tmp_path, table
):
    resources, _ = build(tmp_path, "bare")
    await enroll(resources)
    table.answers[IP3] = wled(MAC_A, "Kitchen Strip")
    again = await call(resources, persist=False, base_url=f"http://{IP3}")
    assert again.error.code == "INVENTORY_CONFLICT"
    assert again.data["conflict"] == "mac" and again.data["known_device_id"] == SESSION_ID
    assert "session" in again.error.message
    assert len(resources.session_devices) == 1


def private_address(index: int) -> str:
    return d(f"10~0~3~{index}")


@pytest.mark.anyio
async def test_the_seventeenth_session_entry_is_refused_before_any_read(tmp_path, table, caplog):
    for index in range(1, MAX_SESSION_ENTRIES + 2):
        table.answers[private_address(index)] = wled(f"00005e0054{index:02x}", f"Strip {index}")
    resources, _ = build(tmp_path, "bare")
    with caplog.at_level(logging.WARNING, logger="wled_mcp"):
        for index in range(1, MAX_SESSION_ENTRIES + 1):
            await enroll(resources, base_url=f"http://{private_address(index)}")
        reads = len(table.calls)
        refused = await call(
            resources, persist=False, base_url=f"http://{private_address(MAX_SESSION_ENTRIES + 1)}"
        )
    assert refused.ok is False and refused.error.code == "VALIDATION_ERROR"
    assert refused.data == {"field": "persist", "reason": "session_limit"}
    assert len(table.calls) == reads and len(resources.session_devices) == MAX_SESSION_ENTRIES
    assert len([r for r in caplog.records if r.name == "wled_mcp.enroll"]) == MAX_SESSION_ENTRIES


def test_the_limit_check_under_the_lock_is_the_authority(tmp_path):
    resources, _ = build(tmp_path, "bare")
    for index in range(MAX_SESSION_ENTRIES):
        entry = Device(
            id=f"s{index}", name="S", base_url=f"http://{private_address(index + 1)}", mac=None
        )
        resources.add_session_device(entry, lambda devices: None)
    extra = Device(id="extra", name="S", base_url=f"http://{private_address(99)}")
    with pytest.raises(SessionRefused) as caught:
        resources.add_session_device(extra, lambda devices: None)
    assert caught.value.reason == "session_limit" and len(resources.session_devices) == 16


@pytest.mark.anyio
async def test_the_total_of_256_entries_is_enforced_for_session_and_persistent_adds(
    tmp_path, table
):
    blocks = "".join(
        f'[[devices]]\nid = "f{i}"\nname = "F{i}"\nbase_url = "http://f{i}.invalid"\n\n'
        for i in range(250)
    )
    for index in range(1, 8):
        table.answers[private_address(index)] = wled(f"00005e0055{index:02x}", f"Strip {index}")
    resources, _ = build(tmp_path, "file", content="schema_version = 1\n\n" + blocks)
    for index in range(1, 7):
        await enroll(resources, base_url=f"http://{private_address(index)}")
    assert len(resources.inventory) == 256
    reads = len(table.calls)
    over = await call(resources, persist=False, base_url=f"http://{private_address(7)}")
    assert over.data == {"field": "persist", "reason": "session_limit"}
    persistent = await call(resources, persist=True, base_url=f"http://{private_address(7)}")
    assert persistent.data == {"field": "persist", "reason": "inventory_limit"}
    assert len(table.calls) == reads and len(resources.inventory) == 256
    assert len(tables(tmp_path / "inventory.toml")) == 250


# ------------------------------------------------------------ ADDR-T10: promotion


async def enrolled(tmp_path, table, content: str = BASE, transport: Any = None):
    resources, path = build(tmp_path, "file", transport, content)
    await enroll(resources)
    assert path is not None
    return resources, path


@pytest.mark.anyio
async def test_promotion_writes_the_session_id_and_mac_and_keeps_the_lock(tmp_path, table):
    resources, path = await enrolled(tmp_path, table)
    lock = resources.locks[SESSION_ID]
    before = path.read_bytes()
    outcome = await call(resources, persist=True)
    assert outcome.ok and outcome.device_id == SESSION_ID
    entry = {"id": SESSION_ID, "name": "Kitchen Strip", "base_url": URL1, "mac": MAC_A}
    assert outcome.data["entry"] == entry
    assert (outcome.data["persisted"], outcome.data["promoted"]) == (True, True)
    assert (outcome.data["written"], outcome.data["reloaded"]) == (True, True)
    assert outcome.data["inventory_size"] == 2
    assert tables(path)[-1] == entry and len(tables(path)) == 2
    assert path.read_bytes().startswith(before) and config_backup_path(path).read_bytes() == before
    assert resources.session_devices == () and resources.origin(SESSION_ID) == "file"
    assert resources.locks[SESSION_ID] is lock  # the same object: running calls stay serialized
    assert [d.id for d in resources.inventory] == ["desk", SESSION_ID]


@pytest.mark.anyio
async def test_promotion_takes_an_explicit_name_and_an_equal_device_id(tmp_path, table):
    resources, path = await enrolled(tmp_path, table)
    outcome = await call(resources, persist=True, name="Kitchen", device_id=SESSION_ID)
    assert outcome.ok and tables(path)[-1]["name"] == "Kitchen"
    assert resources.resolve(SESSION_ID).name == "Kitchen"


@pytest.mark.anyio
async def test_a_call_holding_the_lock_across_the_promotion_completes(tmp_path, table):
    resources, _ = await enrolled(tmp_path, table)
    lock = resources.locks[SESSION_ID]
    async with resources.operation(SESSION_ID):
        with anyio.fail_after(5):
            outcome = await call(resources, persist=True)
        assert outcome.ok and lock.locked()
        assert resources.locks[SESSION_ID] is lock
    assert not lock.locked()  # released normally after the promotion
    async with resources.operation(SESSION_ID):  # and the entry still works as a file entry
        pass


@pytest.mark.anyio
async def test_snapshots_of_a_session_controller_survive_the_promotion(tmp_path, table):
    fleet = fleet_with(IP1, store={"4": state_entry("Old")})
    resources, _ = await enrolled(tmp_path, table, transport=fleet.transport())
    stored = await run(
        resources,
        "wled_store_preset",
        device_id=SESSION_ID,
        name="New",
        state={"on": True},
        preset_id=4,
        overwrite=True,
    )
    assert stored.ok, stored.error
    listed = (await run(resources, "wled_list_snapshots", device_id=SESSION_ID)).data
    assert len(listed["snapshots"]) == 1
    assert (await call(resources, persist=True)).ok
    after = (await run(resources, "wled_list_snapshots", device_id=SESSION_ID)).data
    assert after["snapshots"] == listed["snapshots"]
    assert (tmp_path / "backups" / SESSION_ID).is_dir()


@pytest.mark.anyio
async def test_a_different_device_id_on_promotion_is_a_session_id_conflict(tmp_path, table):
    resources, path = await enrolled(tmp_path, table)
    before, reads = path.read_bytes(), len(table.calls)
    outcome = await call(resources, persist=True, device_id="other-name")
    assert outcome.ok is False and outcome.error.code == "INVENTORY_CONFLICT"
    assert outcome.data == {"conflict": "session_id", "known_device_id": SESSION_ID}
    assert len(table.calls) == reads and path.read_bytes() == before  # before any read or write
    assert resources.origin(SESSION_ID) == "session"


@pytest.mark.anyio
async def test_a_different_controller_at_the_session_address_is_a_mac_conflict(tmp_path, table):
    resources, path = await enrolled(tmp_path, table)
    table.answers[IP1] = wled(MAC_B, "Someone else")  # the address was reassigned
    before = path.read_bytes()
    outcome = await call(resources, persist=True)
    assert outcome.error.code == "INVENTORY_CONFLICT"
    assert outcome.data == {"conflict": "mac", "known_device_id": SESSION_ID}
    assert path.read_bytes() == before and not config_backup_path(path).exists()
    assert resources.resolve(SESSION_ID).mac == MAC_A and resources.origin(SESSION_ID) == "session"


@pytest.mark.anyio
async def test_the_session_mac_at_another_address_is_a_mac_conflict_never_an_update(
    tmp_path, table
):
    resources, path = await enrolled(tmp_path, table)
    table.answers[IP3] = wled(MAC_A, "Kitchen Strip")  # the controller moved
    before = path.read_bytes()
    outcome = await call(resources, persist=True, base_url=f"http://{IP3}")
    assert outcome.data == {"conflict": "mac", "known_device_id": SESSION_ID}
    assert path.read_bytes() == before
    assert resources.resolve(SESSION_ID).base_url == URL1  # reported, never rewritten


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["storage", "file_changed", "reload"])
async def test_a_failed_promotion_leaves_the_session_entry_in_effect(
    tmp_path, table, monkeypatch, failure
):
    resources, path = await enrolled(tmp_path, table)
    lock = resources.locks[SESSION_ID]
    expected_code = {
        "storage": "STORAGE_FAILED",
        "file_changed": "INVENTORY_CONFLICT",
        "reload": "INVENTORY_RELOAD_FAILED",
    }[failure]
    if failure == "storage":
        from wled_mcp import inventory_writer

        def broken(*args: object, **kwargs: object) -> None:
            raise OSError(5, "synthetic")

        monkeypatch.setattr(inventory_writer, "atomic_write", broken)
    elif failure == "file_changed":
        path.write_bytes(path.read_bytes() + b"# edited by hand\n")
    else:

        def boom(self: Resources, config: InventoryConfig) -> None:
            raise RuntimeError("synthetic reload failure")

        monkeypatch.setattr(Resources, "apply_inventory", boom)
    before = path.read_bytes()
    outcome = await call(resources, persist=True)
    assert outcome.ok is False and outcome.error.code == expected_code
    assert path.read_bytes() == before  # unchanged, or restored by the writer
    assert resources.session_devices[0].id == SESSION_ID
    assert resources.origin(SESSION_ID) == "session" and resources.locks[SESSION_ID] is lock
    assert [d.id for d in resources.inventory] == ["desk", SESSION_ID]


@pytest.mark.anyio
async def test_a_persistent_enrollment_of_a_session_entry_never_creates_a_second_entry(
    tmp_path, table
):
    resources, path = await enrolled(tmp_path, table)
    assert (await call(resources, persist=True)).ok
    again = await call(resources, persist=True)  # now a plain duplicate of a file entry
    assert again.data["conflict"] == "base_url" and len(tables(path)) == 2


# --------------------------------------------- ADDR-T11: session entries across reloads


@pytest.mark.anyio
async def test_a_session_entry_survives_unrelated_reloads_with_its_lock(tmp_path, table):
    resources, path = await enrolled(tmp_path, table)
    lock = resources.locks[SESSION_ID]
    ranges = await run(resources, "wled_set_discovery_ranges", ranges=[d("10~0~1~0/24")])
    assert ranges.ok and ranges.data["reloaded"] is True
    assert resources.discovery_ranges == (d("10~0~1~0/24"),)
    assert resources.origin(SESSION_ID) == "session" and resources.locks[SESSION_ID] is lock
    table.answers[IP3] = wled(MAC_C, "Third")
    added = await call(resources, persist=True, base_url=f"http://{IP3}")
    assert added.ok and added.data["inventory_size"] == 3
    assert {d.id for d in resources.inventory} == {"desk", "third", SESSION_ID}
    assert resources.origin(SESSION_ID) == "session" and resources.locks[SESSION_ID] is lock
    assert len(tables(path)) == 2  # desk and the new persistent entry; the session one is not in it


def collision(entry_id: str, url: str, mac: str | None) -> Any:
    block = setup.device_block(entry_id, "Colliding", url, mac)

    def edit(current: bytes) -> bytes:
        return setup.append_device(current.decode(), block).encode()

    return edit


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("entry_id", "url", "mac"),
    [
        (SESSION_ID, d("http://172~16~9~9"), MAC_C),  # the session ID of a different controller
        ("other", URL1, None),  # the session entry's address under another ID
        ("other", d("http://172~16~9~9"), MAC_A),  # the session entry's MAC under another ID
    ],
)
async def test_a_reload_that_collides_with_a_session_entry_fails_and_restores_the_file(
    tmp_path, table, entry_id, url, mac
):
    resources, path = await enrolled(tmp_path, table)
    lock, before = resources.locks[SESSION_ID], path.read_bytes()
    with pytest.raises(InventoryWriteError) as caught:
        resources.inventory_writer().update(collision(entry_id, url, mac))
    assert caught.value.code == "INVENTORY_RELOAD_FAILED"
    assert caught.value.data == {"stage": "reload"} and caught.value.application == "not_applied"
    assert path.read_bytes() == before  # the writer restored the previous bytes
    assert resources.origin(SESSION_ID) == "session" and resources.locks[SESSION_ID] is lock
    assert [d.id for d in resources.inventory] == ["desk", SESSION_ID]


def test_apply_inventory_changes_nothing_when_it_refuses(tmp_path):
    resources, _ = build(tmp_path, "bare")
    session = Device(id="s", name="S", base_url=URL1, mac=MAC_A)
    resources.add_session_device(session, lambda devices: None)
    view = resources._view
    clash = InventoryConfig(
        schema_version=1,
        devices=[Device(id="s", name="F", base_url=d("http://172~16~9~9"), mac=MAC_B)],
    )
    with pytest.raises(InventoryMergeError):
        resources.apply_inventory(clash)
    assert resources._view is view


# ----------------------------------------------------- ADDR-T12: no file, persist=false works


@pytest.mark.anyio
async def test_without_a_file_persist_true_is_refused_unread_and_persist_false_works(
    tmp_path, table
):
    resources, _ = build(tmp_path, "bare")
    for dry_run in (False, True):
        refused = await call(resources, persist=True, dry_run=dry_run)
        assert refused.error.code == "STORAGE_FAILED"
        assert refused.data == {"reason": "no_inventory_file"}
    assert table.calls == [] and list(tmp_path.iterdir()) == []
    assert (await enroll(resources)).device_id == SESSION_ID
    ranges = await run(resources, "wled_set_discovery_ranges", ranges=[])
    assert ranges.data == {"reason": "no_inventory_file"}
    assert resources.origin(SESSION_ID) == "session"


# ----------------------------------------------------------- ADDR-T13: snapshots


@pytest.mark.anyio
async def test_snapshots_are_on_disk_and_reattach_after_a_restart_by_mac(tmp_path, table):
    fleet = fleet_with(IP1, IP3, store={"4": state_entry("Old")})
    table.answers[IP3] = wled(MAC_A, "Kitchen Strip")  # the same controller, new address
    first, _ = build(tmp_path, "bare", fleet.transport())
    await enroll(first)
    stored = await run(
        first,
        "wled_store_preset",
        device_id=SESSION_ID,
        name="New",
        state={"on": True},
        preset_id=4,
        overwrite=True,
    )
    assert stored.ok, stored.error
    backup_id = stored.data["backup_id"]
    files = sorted(p.name for p in (tmp_path / "backups" / SESSION_ID).iterdir())
    assert files == [f"{backup_id}.json"]  # a normal snapshot in the data directory (ADDR-12)
    restore = await run(
        first,
        "wled_restore_preset",
        device_id=SESSION_ID,
        backup_id=backup_id,
        preset_id=6,
        dry_run=True,
    )
    assert restore.ok, restore.error
    # A restart: a new resource graph has no session entries, the files stay.
    second, _ = build(tmp_path, "bare", fleet.transport())
    gone = await run(second, "wled_get_state", device_id=SESSION_ID)
    assert gone.ok is False and gone.error.code == "UNKNOWN_DEVICE"
    assert sorted(p.name for p in (tmp_path / "backups" / SESSION_ID).iterdir()) == files
    again = await enroll(second, base_url=f"http://{IP3}")
    assert again.device_id == SESSION_ID  # the same MAC gives the same ID
    listed = (await run(second, "wled_list_snapshots", device_id=SESSION_ID)).data["snapshots"]
    assert [s["backup_id"] for s in listed] == [backup_id]


@pytest.mark.anyio
async def test_groups_key_on_the_session_id(tmp_path, table):
    resources, _ = build(tmp_path, "bare")
    unknown = await run(
        resources, "wled_save_group", group_id="g1", name="G", members=[{"device": SESSION_ID}]
    )
    assert unknown.ok is False  # not yet enrolled
    await enroll(resources)
    saved = await run(
        resources, "wled_save_group", group_id="g1", name="G", members=[{"device": SESSION_ID}]
    )
    assert saved.ok, saved.error
    listed = (await run(resources, "wled_list_groups")).data
    assert SESSION_ID in json.dumps(listed)


# --------------------------------------------------------------- ADDR-T14: concurrency


def test_a_reload_and_a_session_add_in_different_threads_lose_nothing(tmp_path):
    resources, _ = build(tmp_path, "file")
    held, release = threading.Event(), threading.Event()
    extend = resources.monitor.extend_ids

    def blocking_extend(ids: Any) -> None:
        extend(ids)
        held.set()  # inside the view lock of the reload
        release.wait(10)

    resources.monitor.extend_ids = blocking_extend  # type: ignore[method-assign]
    new_file = InventoryConfig(
        schema_version=1,
        devices=[
            Device(id="desk", name="Desk", base_url="http://192.0.2.10"),
            Device(id="late", name="Late", base_url=d("http://172~16~9~8")),
        ],
    )
    reload_done, add_done = threading.Event(), threading.Event()

    def reload() -> None:
        resources.apply_inventory(new_file)
        reload_done.set()

    def add() -> None:
        resources.monitor.extend_ids = extend  # type: ignore[method-assign]
        resources.add_session_device(
            Device(id="s", name="S", base_url=URL1, mac=MAC_A), lambda devices: None
        )
        add_done.set()

    reloader = threading.Thread(target=reload)
    reloader.start()
    assert held.wait(10)
    adder = threading.Thread(target=add)
    adder.start()
    assert not add_done.wait(0.3)  # the add waits for the reload's critical section
    release.set()
    reloader.join(10)
    adder.join(10)
    assert reload_done.is_set() and add_done.is_set()
    assert {d.id for d in resources.inventory} == {"desk", "late", "s"}
    assert [d.id for d in resources.session_devices] == ["s"]


@pytest.mark.anyio
async def test_concurrent_persistent_and_session_enrollments_lose_no_entry(tmp_path, table):
    resources, path = build(tmp_path, "file")
    persistent = [private_address(i) for i in range(1, 5)]
    session = [private_address(i) for i in range(5, 9)]
    for index, address in enumerate([*persistent, *session]):
        table.answers[address] = wled(f"00005e0056{index:02x}", f"Strip {index}")
    results: list[Outcome] = []

    async def enroll_one(address: str, persist: bool) -> None:
        results.append(await call(resources, persist=persist, base_url=f"http://{address}"))

    async with anyio.create_task_group() as group:
        for address in persistent:
            group.start_soon(enroll_one, address, True)
        for address in session:
            group.start_soon(enroll_one, address, False)
    assert all(o.ok for o in results), [o.error for o in results if not o.ok]
    assert len(resources.inventory) == 9 and len(resources.session_devices) == 4
    assert len(tables(path)) == 5  # desk plus the four persistent entries
    assert {d.id for d in resources.inventory} == {d.id for d in resources.session_devices} | {
        "desk",
        *(t["id"] for t in tables(path)),
    }


# --------------------------------------------- ADDR-T15, T16: discovery, status, privacy


@pytest.mark.anyio
async def test_a_session_entry_is_known_to_discovery_and_its_network_is_only_proposed(
    tmp_path, table, monkeypatch
):
    ip = IP1
    network = FakeNetwork(answer_first(device("kitchen", ip, MAC_A)))
    transport = FakeTransport({ip: wled(MAC_A, "Kitchen")})
    monkeypatch.setattr(discovery_tools, "run_engine", FakeEngine(network, transport))
    resources, _ = build(tmp_path, "bare")
    await enroll(resources)
    outcome = await run(resources, "wled_discover_devices", methods=["mdns"])
    (candidate,) = outcome.data["candidates"]
    assert candidate["status"] == "known" and candidate["known_device_id"] == SESSION_ID
    assert outcome.data["proposed_ranges"][0]["cidr"] == d("10~0~1~0/24")
    assert transport.addresses <= {ip}  # the proposed /24 is never swept


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["file", "bare"])
async def test_origin_and_inventory_source_carry_no_address_or_url(tmp_path, table, mode):
    resources, _ = build(tmp_path, mode)
    await enroll(resources)
    listed = await run(resources, "wled_list_devices")
    status = await run(resources, "wled_get_service_status")
    origins = {e["id"]: e["origin"] for e in listed.data["devices"]}
    assert origins[SESSION_ID] == "session"
    access = {e["device_id"]: e["origin"] for e in status.data["access"]["devices"]}
    assert access[SESSION_ID] == "session"
    # A session entry never changes where the inventory came from.
    assert status.data["service"]["inventory_source"] == ("file" if mode == "file" else "none")
    text = json.dumps([listed.model_dump(), status.model_dump()])
    assert IP1 not in text and "http://" not in text and "base_url" not in text
    assert (await run(resources, "wled_get_service_status")).data["readiness"]["counts"][
        "unknown"
    ] == len(resources.inventory)


# ------------------------------------------------------ ADDR-16: stderr, stdout, errors


@pytest.mark.anyio
async def test_one_fixed_stderr_line_per_enrollment_with_counts_only(tmp_path, table, capfd):
    handler = configure_logging(LogSettings())
    try:
        resources, _ = build(tmp_path, "bare")
        capfd.readouterr()
        await enroll(resources, name="Private Label")
        captured = capfd.readouterr()
    finally:
        logging.getLogger().removeHandler(handler)
    assert captured.out == ""  # stdout stays reserved for stdio MCP
    lines = [line for line in captured.err.splitlines() if line.strip()]
    assert len(lines) == 1 and "session enrollment" in lines[0]
    assert "1 of 16" in lines[0] and "nothing written" in lines[0]
    for private in (IP1, MAC_A, "Private Label", "Kitchen", SESSION_ID):
        assert private not in lines[0]


@pytest.mark.anyio
async def test_errors_and_data_never_echo_an_address_a_mac_or_a_name(tmp_path, table):
    resources, _ = build(tmp_path, "file", content=BASE + OLD_BLOCK)
    await enroll(resources)
    outcomes = [
        await call(resources, persist=False),  # duplicate address
        await call(resources, persist=False, base_url="http://desk.example"),
        await call(resources, persist=True, device_id="elsewhere"),  # session_id conflict
    ]
    for outcome in outcomes:
        assert outcome.ok is False
        text = without_ids(outcome)
        for private in (IP1, MAC_A, "Kitchen Strip", "desk.example", URL2):
            assert private not in text


# ------------------------------------------------------------------ ADDR-T17: regression


@pytest.mark.anyio
async def test_omitting_persist_is_byte_identical_to_persist_true(tmp_path, table):
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    omitted, path_a = build(first, "file")
    explicit, path_b = build(second, "file")
    one = await call(omitted)
    two = await call(explicit, persist=True)
    assert path_a is not None and path_b is not None
    assert path_a.read_bytes() == path_b.read_bytes() and path_a.read_bytes() != BASE.encode()
    assert one.model_dump(exclude={"correlation_id"}) == two.model_dump(exclude={"correlation_id"})
    assert one.data["persisted"] is True and one.data["promoted"] is False
    assert one.data["written"] is True and omitted.session_devices == ()


@pytest.mark.anyio
async def test_a_persistent_add_without_a_session_entry_is_unchanged_and_labelled_file(
    tmp_path, table
):
    resources, path = build(tmp_path, "file", content=BASE + OLD_BLOCK)
    outcome = await call(resources, persist=True, base_url=f"http://{IP3}")
    assert outcome.ok is False  # IP3 does not answer: a verified read is still required
    answered = await call(resources, base_url=f"http://{IP1}")
    assert answered.ok and resources.origin(answered.device_id) == "file"
    assert resources.session_devices == () and len(tables(path)) == 3
