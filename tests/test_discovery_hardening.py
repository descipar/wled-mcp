"""Issue #287: mDNS interface selection (#222, DISC-15), host-name inventory entries
(#264, DISC-17) and the configured-only run (#265, DISC-16).

Fakes only: the simulated multicast network of tests/test_discovery.py, scripted
``GET /json/info`` and an injected name resolver. No socket, no DNS. Addresses are
synthetic, names use ``.invalid`` and MACs are from the RFC 7042 documentation block.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from mcp.client import Client

from tests.discovery_support import FakeEngine, make_resources
from tests.test_discovery import (
    DEFAULT_INTERFACE,
    SOURCE,
    AutoTransport,
    FakeNetwork,
    FakeSocket,
    answer_first,
    device,
    install,
    run,
    run_json,
)
from tests.test_discovery_engine import MAC_A, MAC_B, MAC_C, FakeTransport, wled
from wled_mcp import discovery, discovery_engine, discovery_tools, setup
from wled_mcp.config import ConfigurationError, Device, load_config, validate_document
from wled_mcp.discovery_config_tools import _candidate_edit
from wled_mcp.discovery_engine import (
    LIMIT_CONFIGURED_ONLY,
    LIMIT_NOT_EXHAUSTIVE,
    LIMIT_ONE_INTERFACE,
    KnownDevice,
    run_discovery,
)
from wled_mcp.discovery_tools import propose_ranges
from wled_mcp.resources import Resources
from wled_mcp.server import create_server

_REAL_RESOLVE = discovery_engine.resolve_ipv4  # before the autouse fixture replaces it
TOOL = "wled_discover_devices"
RANGE = "10.0.2.0/28"


class Names:
    """Injected resolver: a fixed table; records every call."""

    def __init__(self, table: dict[str, list[str]] | None = None) -> None:
        self.table = table or {}
        self.calls: list[str] = []

    def __call__(self, host: str) -> list[str]:
        self.calls.append(host)
        if host not in self.table:
            raise OSError("name not known")
        return self.table[host]


def discover(
    network: FakeNetwork, transport: FakeTransport, *known: KnownDevice, **kwargs: Any
) -> discovery_engine.DiscoveryResult:
    return run_discovery(
        known=known,
        transport=transport,
        opener=network.opener,
        clock=network.clock,
        **kwargs,
    )


def mdns_state(result: discovery_engine.DiscoveryResult) -> dict[str, Any]:
    return result.coverage["methods"][0]


def statuses(result: discovery_engine.DiscoveryResult) -> dict[str, tuple[str, str | None]]:
    return {c.address: (c.status, c.known_device_id) for c in result.candidates}


# ------------------------------------------------------------------ interface (DISC-T09)


def test_coverage_names_the_one_interface_used_and_says_no_other_was_searched():
    network = FakeNetwork()
    result = discover(network, FakeTransport())
    assert network.interfaces == [None]  # the OS default
    assert result.coverage["mdns"]["interface"] == DEFAULT_INTERFACE
    assert LIMIT_ONE_INTERFACE in result.coverage["limits"]
    network = FakeNetwork()
    result = discover(network, FakeTransport(), interface="10.0.2.31")
    assert network.interfaces == ["10.0.2.31"]
    assert result.coverage["mdns"]["interface"] == "10.0.2.31"
    assert all(sock.closed for sock in network.sockets)


def test_an_unusable_selection_fails_mdns_without_fallback_and_unicast_still_runs():
    network = FakeNetwork(fail_open=True)
    network.open_error = discovery.InterfaceUnavailable
    result = discover(network, FakeTransport({"10.0.2.3": wled(MAC_A)}), ranges=[RANGE])
    assert mdns_state(result) == {
        "method": "mdns",
        "requested": True,
        "status": "failed",
        "reason": "interface_unavailable",
    }
    assert network.interfaces == [None] and "mdns" not in result.coverage
    assert LIMIT_ONE_INTERFACE not in result.coverage["limits"]
    assert [c.address for c in result.candidates] == ["10.0.2.3"]
    assert result.coverage["complete"] is False


@pytest.mark.parametrize("fail_open", [True, False])
def test_no_route_and_send_failure_stay_multicast_unavailable(fail_open):
    network = FakeNetwork(fail_open=fail_open)
    network.fail_send = not fail_open
    result = discover(network, FakeTransport())
    assert mdns_state(result)["reason"] == "multicast_unavailable"
    assert all(sock.closed for sock in network.sockets)


def toml(discovery_table: str = "", devices: tuple[tuple[str, str], ...] = ()) -> str:
    text = "schema_version = 1\n"
    if not devices:
        text += "devices = []\n"
    text += discovery_table
    for name, url in devices:
        text += f'\n[[devices]]\nid = "{name}"\nname = "Example"\nbase_url = "{url}"\n'
    return text


@pytest.mark.parametrize(
    "value", ['"93.184.216.34"', '"127.0.0.1"', '"eth0"', '"0.0.0.0"', '"10.0.2.0/28"', "7", "[]"]
)
def test_a_configured_interface_outside_rfc_1918_stops_startup_without_echo(value):
    with pytest.raises(ConfigurationError) as caught:
        validate_document(toml(f"[discovery]\ninterface = {value}\n").encode())
    message = str(caught.value)
    assert "discovery.interface: invalid" in message
    assert value.strip('"') not in message.split("(", 1)[1].split(")", 1)[0]


def test_the_configured_interface_reaches_the_cli_and_the_reason_is_shown(
    monkeypatch, capsys, tmp_path
):
    config = tmp_path / "devices.toml"
    config.write_text(toml('[discovery]\ninterface = "10.0.2.31"\n'), encoding="utf-8")
    network = install(monkeypatch, FakeNetwork())
    _, document = run_json(capsys, "--config", str(config))
    assert network.interfaces == ["10.0.2.31"]
    assert document["coverage"]["mdns"]["interface"] == "10.0.2.31"
    network = install(monkeypatch, FakeNetwork(fail_open=True))
    network.open_error = discovery.InterfaceUnavailable
    code, out, _ = run(capsys, "--config", str(config))
    assert code == 1 and "mdns failed (interface_unavailable)" in out
    _, document = run_json(capsys, "--config", str(config))
    assert document["problems"][0]["code"] == "MULTICAST_UNAVAILABLE"


@pytest.mark.parametrize("ranges", [["10.0.7.0/24"], []])
def test_a_range_write_keeps_the_interface(ranges):
    current = toml(
        '[discovery]\nranges = ["10.0.2.0/24"]\ninterface = "10.0.2.31"\n',
        (("desk", "http://10.0.2.3"),),
    ).encode()
    candidate = _candidate_edit(ranges, {})(current)
    stored = validate_document(candidate).discovery
    assert (stored.ranges, stored.interface) == (ranges, "10.0.2.31")
    assert "interface" not in setup.set_discovery_ranges(toml(), ranges)


@pytest.mark.anyio
async def test_the_interface_is_fixed_at_startup_and_passed_to_the_tool_run(monkeypatch, tmp_path):
    config = tmp_path / "devices.toml"
    config.write_text(toml('[discovery]\ninterface = "10.0.2.31"\n'), encoding="utf-8")
    resources = Resources(load_config(str(config), str(tmp_path), {}))
    resources.apply_inventory(validate_document(toml().encode()))  # an in-process reload
    assert resources.discovery_interface == "10.0.2.31"
    engine = FakeEngine()
    monkeypatch.setattr(discovery_tools, "run_engine", engine)
    from wled_mcp.operations import build_operations

    async with Client(create_server(build_operations(resources))) as client:
        result = await client.call_tool(TOOL, {})
    assert engine.calls[0]["interface"] == "10.0.2.31"
    assert engine.calls[0]["configured_only"] is False
    assert result.structured_content["data"]["coverage"]["mdns"]["interface"] == "10.0.2.31"


# ------------------------------------------------------------------ host names (DISC-T11)


NAMED = KnownDevice("shelf", "shelf.invalid")  # no stored MAC
NAMED_MAC = KnownDevice("shelf", "shelf.invalid", MAC_A)


def one_announcement() -> tuple[FakeNetwork, FakeTransport]:
    network = FakeNetwork(answer_first(device("desk", "10.0.2.21")))
    return network, FakeTransport({"10.0.2.21": wled(MAC_A)})


def test_a_name_that_resolves_to_the_address_is_known_without_an_extra_read():
    network, transport = one_announcement()
    names = Names({"shelf.invalid": ["10.0.9.9", "10.0.2.21"]})
    result = discover(network, transport, NAMED, resolver=names)
    assert statuses(result) == {"10.0.2.21": ("known", "shelf")}
    assert [address for address, _, _ in transport.calls] == ["10.0.2.21"]
    assert names.calls == ["shelf.invalid"]  # once per run
    assert "unresolved_device_ids" not in result.coverage
    assert result.coverage["known_devices_checked"] == 0


def test_a_name_that_resolves_elsewhere_is_address_changed():
    network, transport = one_announcement()
    names = Names({"shelf.invalid": ["10.0.9.9"]})
    result = discover(network, transport, NAMED_MAC, resolver=names)
    (candidate,) = result.candidates
    assert (candidate.status, candidate.configured_address) == ("address_changed", "shelf.invalid")
    assert "10.0.9.9" not in transport.addresses  # a resolved address is never a target
    assert "unresolved_device_ids" not in result.coverage


def test_a_name_that_does_not_resolve_is_listed_by_id_only():
    network, transport = one_announcement()
    result = discover(network, transport, NAMED_MAC, resolver=Names())
    assert statuses(result) == {"10.0.2.21": ("address_changed", "shelf")}
    assert result.coverage["unresolved_device_ids"] == ["shelf"]
    assert "shelf.invalid" not in json.dumps(result.coverage)


def test_a_hanging_resolver_is_cut_off_and_counts_as_unresolved():
    release = threading.Event()

    def hang(host: str) -> list[str]:
        release.wait(30)
        return ["10.0.2.21"]

    network, transport = one_announcement()
    started = time.monotonic()
    try:
        result = discover(network, transport, NAMED_MAC, resolver=hang)  # 1.5 s bound
        assert time.monotonic() - started < 5
    finally:
        release.set()
    assert result.coverage["unresolved_device_ids"] == ["shelf"]
    assert statuses(result) == {"10.0.2.21": ("address_changed", "shelf")}


def test_a_resolver_answer_after_the_bound_counts_as_unresolved(monkeypatch):
    now = [0.0]
    workers: list[threading.Thread] = []
    started = threading.Event()
    monkeypatch.setattr(discovery_engine, "monotonic", lambda: now[0])

    def late(host: str) -> list[str]:
        workers.append(threading.current_thread())
        started.set()
        now[0] = 10.0  # the answer arrives after the bound
        return ["10.0.2.21"]

    collect = discovery_engine._start_name_lookup([NAMED], late, 1.5)
    assert started.wait(5)
    workers[0].join(5)  # the answer is queued before it is collected
    assert collect() == {}


class RealTimeSocket(FakeSocket):
    """Waits in real time, so that the engine's clock and the resolver bound share a time."""

    def recvfrom(self, size: int, /) -> tuple[bytes, Any]:
        if self.network.queue:
            return self.network.queue.pop(0)[1], SOURCE
        assert self.timeout is not None
        time.sleep(self.timeout)
        raise TimeoutError


@pytest.mark.parametrize("methods", [("mdns",), ("unicast",)])
def test_a_resolver_that_uses_up_its_bound_leaves_time_to_verify(monkeypatch, methods):
    # A deadline that is shorter than the listening window plus the resolver bound.
    monkeypatch.setattr(discovery_engine, "MDNS_WINDOW", 0.8)
    monkeypatch.setattr(discovery_engine, "MDNS_ROUND_GAP", 0.2)
    monkeypatch.setattr(discovery_engine, "HOST_TIMEOUT", 0.6)
    release = threading.Event()

    def hang(host: str) -> list[str]:
        release.wait(30)
        return []

    network, transport = one_announcement()
    try:
        result = run_discovery(
            methods=methods,
            ranges=["10.0.2.0/27"],  # contains the controller
            known=[NAMED_MAC],
            timeout=1.2,
            transport=transport,
            opener=lambda interface: RealTimeSocket(network),
            resolver=hang,
        )
    finally:
        release.set()
    assert "10.0.2.21" in transport.addresses
    assert [c.address for c in result.candidates] == ["10.0.2.21"]
    assert result.coverage["unresolved_device_ids"] == ["shelf"]


def test_at_most_16_names_are_resolved_and_literals_need_no_resolver():
    names = Names({f"c{n}.invalid": ["10.0.9.9"] for n in range(20)})
    known = [KnownDevice(f"c{n}", f"c{n}.invalid") for n in range(20)]
    result = discover(FakeNetwork(), FakeTransport(), *known, resolver=names)
    assert sorted(names.calls) == sorted(f"c{n}.invalid" for n in range(16))
    assert result.coverage["unresolved_device_ids"] == ["c16", "c17", "c18", "c19"]
    names = Names()
    discover(FakeNetwork(), FakeTransport(), KnownDevice("desk", "10.0.2.21"), resolver=names)
    assert names.calls == []


def test_a_literal_entry_wins_over_a_resolved_one_and_then_inventory_order():
    network, transport = one_announcement()
    names = Names({"a.invalid": ["10.0.2.21"], "b.invalid": ["10.0.2.21"]})
    a, b = KnownDevice("a", "a.invalid"), KnownDevice("b", "b.invalid")
    result = discover(network, transport, a, b, resolver=names)
    assert statuses(result) == {"10.0.2.21": ("known", "a")}
    network, transport = one_announcement()
    literal = KnownDevice("literal", "10.0.2.21")
    result = discover(network, transport, a, literal, resolver=names)
    assert statuses(result) == {"10.0.2.21": ("known", "literal")}


def test_the_default_resolver_asks_the_os_for_ipv4_only(monkeypatch):
    asked: list[tuple[Any, ...]] = []

    def getaddrinfo(*args: Any) -> list[tuple[Any, ...]]:
        asked.append(args)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.2.21", 0))] * 2

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    assert _REAL_RESOLVE("shelf.invalid") == ["10.0.2.21"]
    assert asked == [("shelf.invalid", None, socket.AF_INET, socket.SOCK_STREAM)]


def test_range_proposals_use_resolved_private_addresses():
    inventory = [
        Device(id=name, name="Example", base_url=url)
        for name, url in (
            ("home", "http://home.invalid"),
            ("away", "http://away.invalid"),
            ("lost", "http://lost.invalid"),
            ("six", "http://[2001:db8::1]"),
        )
    ]
    resolved = {
        "home.invalid": ("10.0.2.21", "10.0.2.9", "93.184.216.34"),
        "away.invalid": ("93.184.216.34",),
    }
    proposals, omitted, unproposed = propose_ranges(inventory, (), resolved)
    assert proposals == [{"cidr": "10.0.2.0/24", "derived_from_device_ids": ["home"]}]
    assert omitted == 0
    assert unproposed == [
        {"reason": "host_not_ipv4_literal", "count": 2},
        {"reason": "not_private", "count": 1},
    ]


@pytest.mark.anyio
async def test_the_tool_proposes_from_resolved_names_and_probes_nothing_for_them(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(discovery_engine, "resolve_ipv4", Names({"desk.invalid": ["10.0.7.4"]}))
    resources = make_resources(tmp_path)
    engine = FakeEngine()
    monkeypatch.setattr(discovery_tools, "run_engine", engine)
    from wled_mcp.operations import build_operations

    async with Client(create_server(build_operations(resources))) as client:
        result = await client.call_tool(TOOL, {})
    data = result.structured_content["data"]
    assert data["proposed_ranges"] == [{"cidr": "10.0.7.0/24", "derived_from_device_ids": ["desk"]}]
    assert data["coverage"]["unproposed_devices"] == []
    assert engine.transport.calls == []


# ------------------------------------------------------------------ configured only (DISC-T10)

STORED = KnownDevice("desk", "10.0.2.3", None)


def busy_lan(*extra: bytes) -> FakeNetwork:
    return FakeNetwork(
        answer_first(
            device("desk", "10.0.2.3", mac=None),
            device("named", "10.0.2.4", mac=None),
            device("moved", "10.0.2.5", mac=MAC_C),
            device("stranger", "10.0.2.9", mac=MAC_B),
            *extra,
        )
    )


def lan_answers() -> FakeTransport:
    return FakeTransport(
        {
            "10.0.2.3": wled(MAC_A),
            "10.0.2.4": wled(MAC_B),
            "10.0.2.5": wled(MAC_C),
            "10.0.2.9": wled("00005e005309"),
        }
    )


CONFIGURED = (
    STORED,
    KnownDevice("shelf", "shelf.invalid"),
    KnownDevice("porch", "10.0.3.3", MAC_C),  # moved; recognized by its announced MAC
)
SHELF = {"shelf.invalid": ["10.0.2.4"]}


def test_configured_only_reads_only_matches_by_address_name_and_announced_mac():
    transport = lan_answers()
    result = discover(
        busy_lan(),
        transport,
        *CONFIGURED,
        ranges=[RANGE],
        configured_only=True,
        resolver=Names(SHELF),
    )
    assert transport.addresses == {"10.0.2.3", "10.0.2.4", "10.0.2.5"}
    assert statuses(result) == {
        "10.0.2.3": ("known", "desk"),
        "10.0.2.4": ("known", "shelf"),
        "10.0.2.5": ("address_changed", "porch"),
    }
    coverage = result.coverage
    assert coverage["configured_only"] is True and coverage["complete"] is False
    assert coverage["mdns"]["skipped_unconfigured"] == 1
    assert coverage["mdns"]["answers_rejected"] == 0  # a skip is not a rejected answer
    (row,) = coverage["unicast"]["ranges"]
    assert (row["hosts_total"], row["hosts_probed"], row["skipped_unconfigured"]) == (14, 2, 12)
    assert coverage["limits"][-1] == LIMIT_CONFIGURED_ONLY
    assert LIMIT_NOT_EXHAUSTIVE not in coverage["limits"]
    assert result.conclusion == "candidates_found"


def test_configured_only_is_a_subset_of_the_default_run_which_is_unchanged():
    default = lan_answers()
    result = discover(busy_lan(), default, *CONFIGURED, ranges=[RANGE], resolver=Names(SHELF))
    narrowed = lan_answers()
    discover(
        busy_lan(),
        narrowed,
        *CONFIGURED,
        ranges=[RANGE],
        configured_only=True,
        resolver=Names(SHELF),
    )
    assert narrowed.addresses < default.addresses
    assert len(narrowed.calls) < len(default.calls)
    assert [c.status for c in result.candidates].count("new") == 1
    coverage = result.coverage
    assert "configured_only" not in coverage and coverage["complete"] is True
    assert "skipped_unconfigured" not in coverage["mdns"]
    assert "skipped_unconfigured" not in coverage["unicast"]["ranges"][0]


def test_an_empty_intersection_reads_nothing():
    transport = lan_answers()
    far = KnownDevice("far", "10.0.3.3")
    result = discover(busy_lan(), transport, far, ranges=[RANGE], configured_only=True)
    assert transport.calls == [] and result.candidates == []
    assert result.coverage["methods"][1] == {
        "method": "unicast",
        "requested": True,
        "status": "skipped",
        "reason": "no_configured_targets",
    }
    assert "unicast" not in result.coverage
    assert result.coverage["mdns"]["skipped_unconfigured"] == 4
    assert result.conclusion == "none_found_incomplete"


def test_configured_only_makes_no_extra_known_device_reads():
    # The announced MAC is forged, so an answer stays unmatched while an entry without a
    # stored MAC exists: a default run would read that entry, this mode does not.
    network = FakeNetwork(answer_first(device("forged", "10.0.2.9", mac=MAC_A)))
    transport = lan_answers()
    stored = KnownDevice("desk", "10.0.3.3", MAC_A)
    unstored = KnownDevice("shelf", "10.0.2.3")
    result = discover(network, transport, stored, unstored, configured_only=True)
    assert [address for address, _, _ in transport.calls] == ["10.0.2.9"]
    assert result.coverage["known_devices_checked"] == 0


def test_a_forged_txt_mac_costs_one_read_and_lists_nothing():
    forged = device("forged", "10.0.2.9", mac=MAC_A)
    network = FakeNetwork(answer_first(forged))
    transport = lan_answers()  # the controller there reports another MAC
    stored = KnownDevice("desk", "10.0.3.3", MAC_A)
    result = discover(network, transport, stored, configured_only=True)
    assert [address for address, _, _ in transport.calls] == ["10.0.2.9"]
    assert result.candidates == []


def test_an_announced_mac_allows_at_most_four_addresses():
    packets = [device(f"copy{n}", f"10.0.2.{n}", mac=MAC_A) for n in range(2, 11)]
    transport = lan_answers()
    stored = KnownDevice("desk", "10.0.3.3", MAC_A)
    result = discover(FakeNetwork(answer_first(*packets)), transport, stored, configured_only=True)
    assert len(transport.addresses) == 4
    assert result.coverage["mdns"]["skipped_unconfigured"] == 5


@pytest.mark.anyio
async def test_the_tool_parameter_narrows_the_served_run(monkeypatch, tmp_path):
    resources = make_resources(tmp_path, devices=(("desk", "http://10.0.2.3"),))
    engine = FakeEngine(busy_lan(), lan_answers())
    monkeypatch.setattr(discovery_tools, "run_engine", engine)
    from wled_mcp.operations import build_operations

    async with Client(create_server(build_operations(resources))) as client:
        tools = (await client.session.list_tools()).tools
        result = await client.call_tool(TOOL, {"configured_only": True})
    (schema,) = [t.input_schema for t in tools if t.name == TOOL]
    assert schema["properties"]["configured_only"]["type"] == "boolean"
    assert not {"device_id", "host", "interface", "ranges"} & set(schema["properties"])
    data = result.structured_content["data"]
    assert [c["known_device_id"] for c in data["candidates"]] == ["desk"]
    assert data["coverage"]["configured_only"] is True
    assert engine.transport.addresses == {"10.0.2.3"}


def test_the_cli_flag_narrows_the_run(monkeypatch, capsys, tmp_path: Path):
    config = tmp_path / "devices.toml"
    config.write_text(toml(devices=(("desk", "http://10.0.2.3"),)), encoding="utf-8")
    packets = [device("desk", "10.0.2.3"), device("stranger", "10.0.2.9")]
    network = install(monkeypatch, FakeNetwork(answer_first(*packets)), AutoTransport())
    code, out, _ = run(capsys, "--config", str(config), "--configured-only")
    assert code == 0 and "[known]" in out and "[new]" not in out
    assert LIMIT_CONFIGURED_ONLY in out
    assert [address for address, _, _ in network.transport.calls] == ["10.0.2.3"]
    install(monkeypatch, FakeNetwork(), AutoTransport())
    _, document = run_json(capsys, "--config", str(config), "--configured-only")
    assert document["problems"][0]["code"] == "NO_CANDIDATES"
    assert document["problems"][0]["message"].startswith("No configured controller was found")
