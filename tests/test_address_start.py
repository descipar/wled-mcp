"""Issue #307 Part 1: start without an inventory file (ADDR-01 to ADDR-08, ADDR-14/15/16).

Contract: docs/contract/address-start.md. Mocked evidence only: pure parsers and resolvers,
in-process resource graphs on ``httpx.MockTransport`` and the installed console in
subprocesses that read no device (stdin at EOF or a loopback-only HTTP service). Every test
runs with an isolated home (tests/conftest.py) so no default data directory is created in the
real one. Synthetic addresses only: documentation ranges, ``.invalid`` names, and private
literals written with ``~`` for the dots (DEC-005).
"""

import hashlib
import json
import os
import queue
import re
import stat
import subprocess
import sys
import threading
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import anyio
import httpx2 as httpx
import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client

from tests.discovery_support import FakeEngine
from tests.test_discovery import FakeNetwork, answer_first, device
from tests.test_discovery_engine import MAC_A, FakeTransport, wled
from tests.test_http_cli import CONSOLE, TOKEN, clean_env, free_port, listening, wait_ready
from tests.tool_contract import expected_names
from wled_mcp import address_start, discovery_tools, enroll_tools
from wled_mcp.access import AccessPolicy
from wled_mcp.address_start import (
    ADDRESS_ENV,
    BARE_ADVISORY,
    CONFLICT_MESSAGE,
    EXPOSED_DIR_ADVISORY,
    default_data_dir,
    device_id_for,
    ensure_data_dir,
    load_startup,
    parse_controller_address,
)
from wled_mcp.client import ClientFailure
from wled_mcp.config import ConfigurationError, Device, StartupConfig
from wled_mcp.inventory_writer import InventoryWriteError
from wled_mcp.operations import build_operations
from wled_mcp.resources import Resources

CONFIG_TEXT = "schema_version = 1\ndevices = []\n"
POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")


def d(text: str) -> str:
    return text.replace("~", ".")


def tool(resources: Resources, name: str):
    return {op.name: op for op in build_operations(resources)}[name]


async def run_tool(resources: Resources, name: str, **arguments: Any):
    operation = tool(resources, name)
    return await operation.execute(operation.request_model.model_validate(arguments).model_dump())


def start(tmp_path: Path, address: str | None, **options: Any) -> StartupConfig:
    """A start-without-file config with an explicit (existing) data directory."""
    return load_startup(None, str(tmp_path), address, {}, **options)


# ----------------------------------------------------------- ADDR-03, ADDR-04: the address

VALID = [
    ("192.0.2.10", "wled-192-0-2-10", "http://192.0.2.10"),
    ("192.0.2.10:8080", "wled-192-0-2-10-8080", "http://192.0.2.10:8080"),
    ("192.0.2.10:80", "wled-192-0-2-10", "http://192.0.2.10:80"),
    ("127.0.0.1", "wled-127-0-0-1", "http://127.0.0.1"),
    ("203.0.113.7", "wled-203-0-113-7", "http://203.0.113.7"),  # public: no RFC 1918 cap (D2)
    ("Strip.Synthetic.INVALID", "wled-strip-synthetic-invalid", "http://Strip.Synthetic.INVALID"),
    ("wled_desk.invalid:81", "wled-wled-desk-invalid-81", "http://wled_desk.invalid:81"),
    ("localhost", "wled-localhost", "http://localhost"),
]


@pytest.mark.parametrize(("value", "expected_id", "base_url"), VALID)
def test_valid_address_derives_id_and_name_without_network(
    no_network, value, expected_id, base_url
):
    entry = parse_controller_address(value, "--controller-address")
    assert (entry.id, entry.name, entry.base_url) == (expected_id, "WLED controller", base_url)
    assert entry.mac is None and entry.max_class is None


def test_long_host_gets_a_hashed_id_of_64_characters():
    labels = ".".join(["a" * 60] * 3)
    first = device_id_for(labels, None)
    second = device_id_for(labels + "b", None)
    assert len(first) == len(second) == 64
    assert re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", first)
    assert re.fullmatch(r"wled-a+-[0-9a-f]{8}", first)
    assert first != second  # a shared long prefix still gives distinct IDs
    assert first == device_id_for(labels, None)
    entry = parse_controller_address(f"{labels}:8080", "--controller-address")
    assert len(entry.id) == 64 and entry.id.endswith(
        hashlib.sha256(f"wled-{'a' * 60}-{'a' * 60}-{'a' * 60}-8080".encode()).hexdigest()[:8]
    )


INVALID = [
    "user@192.0.2.10",
    "192.0.2.10/json",
    "192.0.2.10/",
    "192.0.2.10?x=1",
    "192.0.2.10#frag",
    "http://192.0.2.10",
    "https://192.0.2.10",
    "192.0.2.10:0",
    "192.0.2.10:65536",
    "192.0.2.10:http",
    "192.0.2.10:+80",
    "192.0.2.10:-1",
    "192.0.2.10:",
    "192.0.2.10:80:81",
    "192.0.2.10:080",  # zero-padded: refused rather than stored as an alias of port 80
    "192.0.2.10:00080",
    "192.0.2.10:08080",
    "a.invalid:080",
    ":80",
    "-a.invalid",
    "a..invalid",
    "a-.invalid",
    "_x.invalid",
    "host.invalid.",
    "127.1",
    "0x7f.1",
    "2130706433",
    "1.2.3",
    "192.0.2.256",
    "[::1]",
    "[::1]:80",
    "::1",
    "2001:db8::1",
    "a b.invalid",
    "a\tb.invalid",
    "a\x00b.invalid",
    "a\\b.invalid",
    "a%41.invalid",
    "bücher.invalid",
    "",
    " ",
    "a" * 300,
    "a" * 64 + ".invalid",
]


@pytest.mark.parametrize("value", INVALID)
@pytest.mark.parametrize("source", ["--controller-address", ADDRESS_ENV])
def test_invalid_address_is_refused_naming_only_the_source(no_network, value, source):
    with pytest.raises(ConfigurationError) as caught:
        parse_controller_address(value, source)
    message = str(caught.value)
    assert source in message
    assert value.strip() == "" or value not in message


# ------------------------------------------------------------- ADDR-07: default directory

HOME = "/var/synthetic"


def test_default_directory_on_linux_follows_xdg_when_absolute():
    assert default_data_dir({"XDG_DATA_HOME": "/srv/data"}, "linux", HOME) == PurePosixPath(
        "/srv/data/wled-mcp"
    )
    for xdg in ("", "relative/dir", "~/data"):  # empty or relative: the fallback
        assert default_data_dir({"XDG_DATA_HOME": xdg}, "linux", HOME) == PurePosixPath(
            "/var/synthetic/.local/share/wled-mcp"
        )
    assert default_data_dir({}, "linux", HOME) == PurePosixPath(
        "/var/synthetic/.local/share/wled-mcp"
    )


def test_default_directory_on_macos_ignores_xdg():
    assert default_data_dir({"XDG_DATA_HOME": "/srv/data"}, "darwin", HOME) == PurePosixPath(
        "/var/synthetic/Library/Application Support/wled-mcp"
    )


def test_default_directory_on_windows_uses_local_app_data():
    local = "C:\\Synthetic\\Local"
    assert default_data_dir({"LOCALAPPDATA": local}, "win32", "") == PureWindowsPath(
        "C:\\Synthetic\\Local\\wled-mcp"
    )


@pytest.mark.parametrize(
    ("environ", "platform", "home"),
    [
        ({}, "win32", HOME),  # no LOCALAPPDATA
        ({"LOCALAPPDATA": "relative"}, "win32", HOME),
        ({}, "linux", ""),  # no home
        ({}, "linux", "relative/home"),
        ({}, "darwin", ""),
    ],
)
def test_default_directory_is_none_when_it_cannot_be_determined(environ, platform, home):
    assert default_data_dir(environ, platform, home) is None


def test_default_directory_failure_is_a_startup_error_pointing_to_data_dir(monkeypatch):
    monkeypatch.setattr(address_start, "default_data_dir", lambda *args: None)
    with pytest.raises(ConfigurationError, match="--data-dir"):
        load_startup(None, None, None, {})


def test_ensure_data_dir_creates_the_leaf_with_private_mode(tmp_path):
    target = tmp_path / "parent" / "wled-mcp"
    config = StartupConfig(None, target, inventory_source="none", create_data_dir=True)
    ready = ensure_data_dir(config)
    assert target.is_dir() and ready.data_dir == target.resolve() and not ready.create_data_dir
    if os.name != "nt":
        assert stat.S_IMODE(target.stat().st_mode) == 0o700
    assert ensure_data_dir(ready) is ready  # nothing more to do


@POSIX_ONLY
def test_ensure_data_dir_keeps_an_existing_directory_as_it_is_and_flags_exposure(tmp_path):
    target = tmp_path / "wled-mcp"
    target.mkdir(mode=0o750)
    target.chmod(0o750)
    ready = ensure_data_dir(StartupConfig(None, target, create_data_dir=True))
    assert stat.S_IMODE(target.stat().st_mode) == 0o750  # never tightened behind the user's back
    assert ready.data_dir_exposed is True  # but the caller is told, once


@POSIX_ONLY
@pytest.mark.parametrize(("mode", "exposed"), [(0o700, False), (0o710, True), (0o705, True)])
def test_only_group_or_other_bits_flag_an_existing_directory(tmp_path, mode, exposed):
    target = tmp_path / "wled-mcp"
    target.mkdir()
    target.chmod(mode)
    ready = ensure_data_dir(StartupConfig(None, target, create_data_dir=True))
    assert ready.data_dir_exposed is exposed


def test_a_directory_created_now_and_an_explicit_one_are_never_flagged(tmp_path):
    created = ensure_data_dir(StartupConfig(None, tmp_path / "new", create_data_dir=True))
    assert created.data_dir_exposed is False
    explicit = StartupConfig(None, tmp_path)
    assert ensure_data_dir(explicit).data_dir_exposed is False


def test_ensure_data_dir_is_a_no_op_for_an_explicit_directory(tmp_path):
    config = StartupConfig(None, tmp_path / "absent")
    assert ensure_data_dir(config) is config
    assert not (tmp_path / "absent").exists()


def test_ensure_data_dir_refuses_a_non_directory_and_a_failed_creation(tmp_path, monkeypatch):
    blocker = tmp_path / "wled-mcp"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="--data-dir"):
        ensure_data_dir(StartupConfig(None, blocker, create_data_dir=True))
    monkeypatch.setattr(Path, "mkdir", lambda self, *a, **k: (_ for _ in ()).throw(OSError("x")))
    with pytest.raises(ConfigurationError) as caught:
        ensure_data_dir(StartupConfig(None, tmp_path / "other" / "wled-mcp", create_data_dir=True))
    assert str(tmp_path) not in str(caught.value)


# ---------------------------------------------------- ADDR-01, ADDR-02, ADDR-06: start forms


def test_address_start_serves_one_startup_device(tmp_path, no_network):
    config = start(tmp_path, "192.0.2.10:8080", profile="control", tool_groups="presets")
    assert config.inventory_source == "address" and config.config_path is None
    assert config.config_sha256 is None and config.discovery_ranges == ()
    assert [(x.id, x.name, x.base_url) for x in config.devices] == [
        ("wled-192-0-2-10-8080", "WLED controller", "http://192.0.2.10:8080")
    ]
    assert config.access.profile == "control" and config.access.groups == frozenset(
        {"core", "presets"}
    )
    assert not config.create_data_dir and config.data_dir == tmp_path.resolve()
    assert list(tmp_path.iterdir()) == []  # nothing created


def test_bare_start_is_an_empty_inventory(tmp_path):
    config = start(tmp_path, None)
    assert (config.inventory_source, config.devices, config.config_path) == ("none", (), None)
    assert config.access == AccessPolicy()


def test_option_wins_over_the_environment_variable(tmp_path):
    env = {ADDRESS_ENV: "env.invalid"}
    assert load_startup(None, str(tmp_path), "opt.invalid", env).devices[0].id == "wled-opt-invalid"
    assert load_startup(None, str(tmp_path), None, env).devices[0].id == "wled-env-invalid"
    assert load_startup(None, str(tmp_path), None, {ADDRESS_ENV: ""}).inventory_source == "none"
    with pytest.raises(ConfigurationError) as caught:  # an empty option is not "unset"
        load_startup(None, str(tmp_path), "", env)
    assert "--controller-address" in str(caught.value)


def test_an_invalid_environment_address_names_only_the_variable(tmp_path):
    with pytest.raises(ConfigurationError) as caught:
        load_startup(None, str(tmp_path), None, {ADDRESS_ENV: "user@secret.invalid"})
    assert ADDRESS_ENV in str(caught.value) and "secret" not in str(caught.value)


@pytest.mark.parametrize(
    ("option", "environ"),
    [
        ("192.0.2.10", {}),  # option plus option (--config below)
        ("192.0.2.10", {"WLED_MCP_CONFIG": "{config}"}),
        (None, {ADDRESS_ENV: "192.0.2.10"}),  # variable plus option / variable
        (None, {ADDRESS_ENV: "192.0.2.10", "WLED_MCP_CONFIG": "{config}"}),
    ],
)
def test_a_file_together_with_an_address_is_a_usage_error(tmp_path, option, environ):
    config = tmp_path / "inventory.toml"
    config.write_text(CONFIG_TEXT, encoding="utf-8")
    environ = {k: v.format(config=config) for k, v in environ.items()}
    use_option = "WLED_MCP_CONFIG" not in environ
    with pytest.raises(ConfigurationError) as caught:
        load_startup(str(config) if use_option else None, str(tmp_path), option, environ)
    assert str(caught.value) == CONFLICT_MESSAGE
    assert config.read_text(encoding="utf-8") == CONFIG_TEXT


@pytest.mark.parametrize("address", [None, "192.0.2.10"])
def test_an_explicit_empty_config_option_is_still_refused(tmp_path, address):
    """A set --config is validated as before (D1): an empty one never becomes a bare or
    address start; an empty WLED_MCP_CONFIG variable stays "unset"."""
    with pytest.raises(ConfigurationError):
        load_startup("", str(tmp_path), address, {})
    assert load_startup(None, str(tmp_path), address, {"WLED_MCP_CONFIG": ""}).config_path is None


def test_file_start_is_unchanged_and_labelled_file(tmp_path):
    config = tmp_path / "inventory.toml"
    config.write_text(CONFIG_TEXT, encoding="utf-8")
    loaded = load_startup(str(config), str(tmp_path), None, {})
    assert (loaded.inventory_source, loaded.config_path) == ("file", config)
    for data in (None, ""):  # --config keeps requiring an explicit data directory
        with pytest.raises(ConfigurationError, match="--config and --data-dir"):
            load_startup(str(config), data, None, {})
    assert (
        load_startup(
            None, None, None, {"WLED_MCP_CONFIG": str(config), "WLED_MCP_DATA_DIR": str(tmp_path)}
        ).config_path
        == config
    )


def test_explicit_data_dir_must_be_absolute_and_exist_without_a_file(tmp_path):
    for data in ("relative", "", str(tmp_path / "absent"), str(tmp_path / "file")):
        (tmp_path / "file").write_text("x", encoding="utf-8")
        with pytest.raises(ConfigurationError):
            load_startup(None, data, None, {})
    assert not (tmp_path / "absent").exists()
    env = {"WLED_MCP_DATA_DIR": str(tmp_path)}
    config = load_startup(None, None, None, env)
    assert config.data_dir == tmp_path.resolve() and not config.create_data_dir


@POSIX_ONLY
def test_default_directory_is_resolved_but_not_created_by_the_loader(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    config = load_startup(None, None, "192.0.2.10", {"HOME": str(tmp_path / "h")})
    assert config.create_data_dir
    assert config.data_dir == tmp_path / "h" / ".local" / "share" / "wled-mcp"
    assert not (tmp_path / "h").exists()


def test_tool_groups_validation_applies_without_a_file(tmp_path):
    with pytest.raises(ConfigurationError, match="--tool-groups"):
        start(tmp_path, None, tool_groups="nonsense")


# -------------------------------------------- ADDR-14, ADDR-05: status, list, no startup I/O


def mock_resources(config: StartupConfig, handler) -> Resources:
    return Resources(config, httpx.MockTransport(handler))


@pytest.mark.anyio
async def test_list_and_status_label_origin_and_inventory_source(tmp_path, no_network):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request without probe=true")

    address = mock_resources(start(tmp_path, "192.0.2.10"), refuse)
    listed = await run_tool(address, "wled_list_devices")
    (entry,) = listed.data["devices"]
    assert (entry["id"], entry["origin"], entry["probe_status"]) == (
        "wled-192-0-2-10",
        "startup",
        "untested",
    )
    status = (await run_tool(address, "wled_get_service_status")).data
    assert status["service"]["inventory_source"] == "address"
    assert status["access"]["devices"][0]["origin"] == "startup"
    assert status["readiness"]["devices"][0]["state"] == "unknown"

    bare = mock_resources(start(tmp_path, None), refuse)
    assert (await run_tool(bare, "wled_list_devices")).data["devices"] == []
    assert (await run_tool(bare, "wled_get_service_status")).data["service"][
        "inventory_source"
    ] == "none"


@pytest.mark.anyio
async def test_a_file_entry_is_labelled_file(tmp_path):
    config = StartupConfig(
        tmp_path / "inventory.toml",
        tmp_path,
        (Device(id="desk", name="Desk", base_url="http://desk.invalid"),),
    )
    resources = Resources(config)
    (entry,) = (await run_tool(resources, "wled_list_devices")).data["devices"]
    assert entry["origin"] == "file"
    status = (await run_tool(resources, "wled_get_service_status")).data
    assert status["service"]["inventory_source"] == "file"
    assert status["access"]["devices"][0]["origin"] == "file"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("handler", "code"),
    [
        (lambda request: httpx.Response(200, json={"hello": "not wled"}), "INVALID_RESPONSE"),
        (lambda request: httpx.Response(200, text="<html>router</html>"), None),
        (lambda request: (_ for _ in ()).throw(httpx.ConnectError("synthetic")), None),
    ],
)
async def test_an_unreachable_or_non_wled_address_is_never_reported_healthy(
    tmp_path, no_network, handler, code
):
    resources = mock_resources(start(tmp_path, "192.0.2.10"), handler)
    listed = await run_tool(resources, "wled_list_devices", probe=True)
    (entry,) = listed.data["devices"]
    assert entry["probe_status"] == "failed" and entry["origin"] == "startup"
    if code is not None:
        assert entry["error"]["code"] == code
    assert entry["error"]["code"]


@pytest.mark.anyio
async def test_a_wled_answer_makes_the_startup_device_reachable(tmp_path, no_network):
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET" and request.url.path == "/json/info"
        return httpx.Response(200, json={"ver": "0.15.0"})

    resources = mock_resources(start(tmp_path, "192.0.2.10"), answer)
    (entry,) = (await run_tool(resources, "wled_list_devices", probe=True)).data["devices"]
    assert (entry["probe_status"], entry["origin"]) == ("reachable", "startup")


# ---------------------------------------------------------- ADDR-15: no file, no write


@pytest.mark.anyio
@pytest.mark.parametrize("source", [None, "192.0.2.10"])
async def test_set_discovery_ranges_is_refused_without_a_file(tmp_path, source):
    resources = Resources(start(tmp_path, source))
    for dry_run in (False, True):
        outcome = await run_tool(
            resources, "wled_set_discovery_ranges", ranges=[d("10~0~1~0/24")], dry_run=dry_run
        )
        assert outcome.ok is False and outcome.error.code == "STORAGE_FAILED"
        assert outcome.data == {"reason": "no_inventory_file"}
        assert outcome.application == "not_attempted"
        assert "--config" in outcome.error.reconciliation
    assert resources.discovery_ranges == () and list(tmp_path.iterdir()) == []


@pytest.mark.anyio
async def test_add_device_is_refused_before_any_read_without_a_file(tmp_path, monkeypatch):
    def forbidden(address: str, port: int):
        raise AssertionError("no read without an inventory file")

    monkeypatch.setattr(enroll_tools, "fetch_info", forbidden)
    resources = Resources(start(tmp_path, None))
    for dry_run in (False, True):
        outcome = await run_tool(
            resources, "wled_add_device", base_url=d("http://10~0~1~5"), dry_run=dry_run
        )
        assert outcome.ok is False and outcome.error.code == "STORAGE_FAILED"
        assert outcome.data == {"reason": "no_inventory_file"}
    assert list(tmp_path.iterdir()) == []


def test_the_writer_itself_refuses_without_a_file(tmp_path):
    with pytest.raises(InventoryWriteError) as caught:
        Resources(start(tmp_path, None)).inventory_writer()
    assert caught.value.code == "STORAGE_FAILED"
    assert caught.value.data == {"reason": "no_inventory_file"}


# ------------------------------------------------- ADDR-14: discovery treats entries as known


@pytest.mark.anyio
async def test_discovery_without_a_file_and_ranges_runs_mdns_only(tmp_path, monkeypatch):
    engine = FakeEngine(FakeNetwork(), FakeTransport())
    monkeypatch.setattr(discovery_tools, "run_engine", engine)
    resources = Resources(start(tmp_path, None))
    outcome = await run_tool(resources, "wled_discover_devices")
    unicast = next(m for m in outcome.data["coverage"]["methods"] if m["method"] == "unicast")
    assert (unicast["status"], unicast["reason"]) == ("skipped", "no_ranges_configured")
    assert engine.calls[0]["ranges"] == () and engine.calls[0]["known"] == []


@pytest.mark.anyio
async def test_a_startup_entry_is_known_to_discovery_and_its_network_is_only_proposed(
    tmp_path, monkeypatch
):
    ip = d("10~0~2~21")
    network = FakeNetwork(answer_first(device("living", ip, MAC_A)))
    transport = FakeTransport({ip: wled(MAC_A, "Living")})
    monkeypatch.setattr(discovery_tools, "run_engine", FakeEngine(network, transport))
    resources = Resources(start(tmp_path, ip))
    outcome = await run_tool(resources, "wled_discover_devices", methods=["mdns"])
    (candidate,) = outcome.data["candidates"]
    assert candidate["status"] == "known"
    assert candidate["known_device_id"] == device_id_for(ip, None)
    assert outcome.data["proposed_ranges"][0]["cidr"] == d("10~0~2~0/24")
    assert transport.addresses <= {ip}  # the proposed /24 is never swept


# ----------------------------------------------- ADDR-02, ADDR-16: nothing is a parameter


def _property_names(schema: Any) -> set[str]:
    names: set[str] = set()
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == "properties" and isinstance(value, dict):
                names |= set(value)
            names |= _property_names(value)
    elif isinstance(schema, list):
        for item in schema:
            names |= _property_names(item)
    return names


def test_no_tool_takes_a_host_url_address_or_endpoint_parameter(tmp_path):
    resources = Resources(start(tmp_path, "192.0.2.10"))
    pattern = re.compile(r"host|url|addr|endpoint|^ip$", re.IGNORECASE)
    offenders = {
        (op.name, name)
        for op in build_operations(resources)
        for name in _property_names(op.request_model.model_json_schema())
        if pattern.search(name)
    }
    # The one client-confirmed enrollment call of M8 (DEC-035); never a device tool parameter.
    assert offenders == {("wled_add_device", "base_url")}


@pytest.mark.anyio
async def test_no_operation_changes_or_removes_the_startup_entry(tmp_path, monkeypatch):
    monkeypatch.setattr(discovery_tools, "run_engine", FakeEngine(FakeNetwork(), FakeTransport()))
    resources = Resources(start(tmp_path, "192.0.2.10"))
    before = (resources.inventory, resources.locks["wled-192-0-2-10"])
    for name, arguments in (
        ("wled_discover_devices", {}),
        ("wled_set_discovery_ranges", {"ranges": []}),
        ("wled_add_device", {"base_url": d("http://10~0~1~5")}),
        ("wled_list_devices", {"probe": False}),
    ):
        await run_tool(resources, name, **arguments)
    assert resources.inventory == before[0]
    assert resources.locks["wled-192-0-2-10"] is before[1]
    with pytest.raises(ClientFailure):
        resources.resolve("wled-203-0-113-7")


# ======================================================================== the installed console


def console_env(**extra: str) -> dict[str, str]:
    env = clean_env(**extra)
    for key in ("WLED_MCP_CONFIG", "WLED_MCP_DATA_DIR", ADDRESS_ENV):
        env.pop(key, None)
    env.update(extra)
    return env


def default_dir() -> Path:
    """The default data directory under the isolated home of tests/conftest.py."""
    environ = dict(os.environ)
    path = default_data_dir(environ, sys.platform, environ["HOME"])
    assert path is not None
    return Path(str(path))


def run_console(*args: str, env: dict[str, str] | None = None, cwd: Path) -> Any:
    return subprocess.run(
        [str(CONSOLE), *args],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=cwd,
        env=env if env is not None else console_env(),
        stdin=subprocess.DEVNULL,
    )


def test_bare_console_start_prints_one_advisory_and_creates_the_default_directory(tmp_path):
    assert not default_dir().exists()
    result = run_console(cwd=tmp_path)
    assert result.returncode == 0  # stdin at EOF is a clean stdio shutdown
    assert result.stdout == ""
    assert result.stderr.strip() == BARE_ADVISORY
    assert default_dir().is_dir()
    if os.name != "nt":
        assert stat.S_IMODE(default_dir().stat().st_mode) == 0o700
    assert list(tmp_path.iterdir()) == []  # no inventory file anywhere


def test_address_console_start_is_silent_and_never_echoes_the_address(tmp_path):
    result = run_console("--controller-address", "secret-host.invalid:8123", cwd=tmp_path)
    assert result.returncode == 0 and result.stdout == ""
    assert result.stderr == ""
    assert default_dir().is_dir() and list(tmp_path.iterdir()) == []


@POSIX_ONLY
def test_console_start_with_an_open_existing_default_directory_prints_one_advisory(tmp_path):
    default_dir().mkdir(parents=True)
    default_dir().chmod(0o755)
    result = run_console("--controller-address", "a.invalid", cwd=tmp_path)
    assert result.returncode == 0 and result.stdout == ""
    assert result.stderr.strip() == EXPOSED_DIR_ADVISORY
    assert str(default_dir()) not in result.stderr
    assert stat.S_IMODE(default_dir().stat().st_mode) == 0o755  # the mode is left alone


@pytest.mark.parametrize(
    "value", ["user@secret-host.invalid", "http://secret-host.invalid", "127.1"]
)
def test_invalid_console_address_exits_2_without_echo_and_creates_nothing(tmp_path, value):
    for args, extra, named in (
        (("--controller-address", value), {}, "--controller-address"),
        ((), {ADDRESS_ENV: value}, ADDRESS_ENV),
    ):
        result = run_console(*args, env=console_env(**extra), cwd=tmp_path)
        assert result.returncode == 2 and result.stdout == ""
        assert "Startup configuration error" in result.stderr and named in result.stderr
        assert "secret-host" not in result.stderr and "127.1" not in result.stderr
        assert not default_dir().exists()


def test_console_conflicts_and_data_dir_errors_exit_2(tmp_path):
    config = tmp_path / "inventory.toml"
    config.write_text(CONFIG_TEXT, encoding="utf-8")
    cases = [
        (
            [
                "--config",
                str(config),
                "--data-dir",
                str(tmp_path),
                "--controller-address",
                "a.invalid",
            ],
            {},
        ),
        (
            ["--data-dir", str(tmp_path), "--controller-address", "a.invalid"],
            {"WLED_MCP_CONFIG": str(config)},
        ),
        (["--config", str(config), "--data-dir", str(tmp_path)], {ADDRESS_ENV: "a.invalid"}),
        (["--config", str(config)], {}),  # --config still needs --data-dir
        (["--config", "", "--data-dir", str(tmp_path)], {}),  # an empty --config is not "absent"
        (["--config", "", "--data-dir", str(tmp_path), "--controller-address", "a.invalid"], {}),
        (["--data-dir", str(tmp_path / "absent")], {}),  # explicit directory must exist
        (["--controller-address", "a.invalid", "--data-dir", "relative"], {}),
        (["--controller-address", "a.invalid", "doctor"], {}),  # serve option before a subcommand
    ]
    for args, extra in cases:
        result = run_console(*args, env=console_env(**extra), cwd=tmp_path)
        assert result.returncode == 2, args
        assert result.stdout == "", args
        assert result.stderr.strip(), args
        assert not default_dir().exists(), args
    assert not (tmp_path / "absent").exists()
    assert config.read_text(encoding="utf-8") == CONFIG_TEXT


async def _list_and_status(client: Client) -> tuple[list[Any], dict[str, Any], dict[str, Any]]:
    tools = (await client.list_tools()).tools
    listed = await client.call_tool("wled_list_devices", {})
    status = await client.call_tool("wled_get_service_status", {})
    return tools, listed.structured_content["data"], status.structured_content["data"]


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], []),
        (["--controller-address", "192.0.2.10:8080"], [("wled-192-0-2-10-8080", "startup")]),
        (["--controller-address", "Strip.invalid"], [("wled-strip-invalid", "startup")]),
    ],
)
def test_stdio_handshake_serves_the_start_form_with_the_full_tool_contract(
    tmp_path, args, expected
):
    async def exercise():
        with anyio.fail_after(30):
            params = StdioServerParameters(
                command=str(CONSOLE), cwd=tmp_path, args=args, env=console_env()
            )
            async with Client(params, mode="legacy", read_timeout_seconds=10) as client:
                return await _list_and_status(client)

    tools, listed, status = anyio.run(exercise)
    assert [tool.name for tool in tools] == expected_names()
    assert [(e["id"], e["origin"]) for e in listed["devices"]] == expected
    assert all(
        e["probe_status"] == "untested" and e["name"] == "WLED controller"
        for e in listed["devices"]
    )
    assert status["service"]["inventory_source"] == ("address" if expected else "none")
    assert [e["origin"] for e in status["access"]["devices"]] == [o for _, o in expected]
    assert "192.0.2" not in json.dumps([listed, status]).replace("wled-192-0-2", "")
    assert default_dir().is_dir()


@pytest.mark.parametrize("args", [[], ["--controller-address", "192.0.2.10:8080"]])
def test_http_and_stdio_expose_identical_descriptors_without_a_file(tmp_path, args):
    port = free_port()
    http_args = [
        *args,
        "--transport",
        "streamable-http",
        "--port",
        str(port),
        "--allowed-host",
        f"127.0.0.1:{port}",
    ]
    process = subprocess.Popen(
        [str(CONSOLE), *http_args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=console_env(WLED_MCP_HTTP_TOKEN=TOKEN),
        cwd=tmp_path,
    )
    lines: queue.Queue[str] = queue.Queue()
    threading.Thread(
        target=lambda: [lines.put(line) for line in process.stderr], daemon=True
    ).start()

    async def exercise():
        with anyio.fail_after(60):
            params = StdioServerParameters(
                command=str(CONSOLE), cwd=tmp_path, args=args, env=console_env()
            )
            async with Client(params, mode="legacy", read_timeout_seconds=10) as over_stdio:
                stdio = await _list_and_status(over_stdio)
            async with httpx.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"}) as http:
                transport = streamable_http_client(
                    f"http://127.0.0.1:{port}/mcp", http_client=http, terminate_on_close=False
                )
                async with Client(transport, mode="legacy", read_timeout_seconds=10) as over_http:
                    return stdio, await _list_and_status(over_http)

    try:
        wait_ready(lines, port)
        stdio, over_http = anyio.run(exercise)
    finally:
        process.kill()
        process.wait(timeout=10)
        process.stdout.close()
        process.stderr.close()

    def dump(tools: list[Any]) -> str:
        return json.dumps([t.model_dump(mode="json") for t in tools], sort_keys=True)

    assert dump(over_http[0]) == dump(stdio[0])
    assert over_http[1] == stdio[1]
    assert over_http[2]["service"]["inventory_source"] == stdio[2]["service"]["inventory_source"]
    assert not listening(port)


@pytest.mark.parametrize("args", [[], ["--controller-address", "192.0.2.10"]])
def test_http_without_a_file_still_requires_the_credential_and_creates_nothing(tmp_path, args):
    result = run_console("--transport", "streamable-http", *args, cwd=tmp_path)
    assert result.returncode == 2 and result.stdout == ""
    assert "192.0.2" not in result.stderr
    assert not default_dir().exists()
