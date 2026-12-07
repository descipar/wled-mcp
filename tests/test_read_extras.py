"""#238: normalized runtime diagnostics (READ-DIAG) and opt-in palette colours (READ-PAL).

Mock transport only; every address is a reserved example host (docs/contract/read-extras.md).
"""

import copy
import json

import httpx2 as httpx
import pytest

from tests.state_catalog_support import (
    PALETTES,
    FakeClock,
    Router,
    make_info,
)
from tests.test_state_catalogs import DESK, call, open_resources
from wled_mcp.readmodels import Collector, runtime_view

FULL = {
    "uptime": 3700,
    "freeheap": 150000,
    "minfreeheap": 120000,
    "wifi": {"bssid": "00:00:5E:00:53:01", "rssi": -60, "signal": 80, "channel": 6},
    "fs": {"u": 200, "t": 1000, "pmt": 1.0},
    "ssid": "synthetic-network",
}


def view(**overrides):
    info = make_info(**FULL)
    info.update(overrides)
    warnings = Collector()
    return runtime_view(info, warnings), warnings.result()


# ------------------------------------------------------------------------- diagnostics


def test_full_info_gives_every_field_with_units_and_derived_percent():
    runtime, warnings = view()
    assert runtime == {
        "uptime_seconds": 3700,
        "free_heap_bytes": 150000,
        "min_free_heap_bytes": 120000,
        "wifi": {"signal_percent": 80, "rssi_dbm": -60, "channel": 6},
        "filesystem": {"used_kb": 200, "total_kb": 1000, "used_percent": 20.0},
        "unavailable": [],
    }
    assert warnings == []


@pytest.mark.parametrize(
    ("drop", "unavailable"),
    [
        ("uptime", ["uptime_seconds"]),
        ("freeheap", ["free_heap_bytes"]),
        ("minfreeheap", ["min_free_heap_bytes"]),
        (
            "wifi",
            ["wifi.signal_percent", "wifi.rssi_dbm", "wifi.channel"],
        ),
        ("fs", ["filesystem.used_kb", "filesystem.total_kb", "filesystem.used_percent"]),
    ],
)
def test_a_missing_field_is_null_and_listed_without_a_warning(drop, unavailable):
    info = make_info(**FULL)
    del info[drop]
    warnings = Collector()
    runtime = runtime_view(info, warnings)
    assert runtime["unavailable"] == unavailable
    assert warnings.result() == []


def test_minimal_firmware_info_is_a_partial_view_without_warnings():
    warnings = Collector()
    runtime = runtime_view({"ver": "16.0.0", "uptime": 5}, warnings)
    assert runtime["uptime_seconds"] == 5
    assert runtime["free_heap_bytes"] is None
    assert len(runtime["unavailable"]) == 8
    assert warnings.result() == []


@pytest.mark.parametrize(
    "bad",
    [
        {"uptime": "7"},
        {"uptime": True},
        {"uptime": -1},
        {"freeheap": 1.5},
        {"wifi": {"signal": 150}},
        {"wifi": {"rssi": 10}},
        {"wifi": ["x"]},
        {"fs": [1, 2]},
        {"fs": {"u": 10, "t": 0}},
        {"fs": {"u": 2000, "t": 1000}},
    ],
)
def test_malformed_values_become_null_with_a_warning_and_never_raise(bad):
    runtime, warnings = view(**bad)
    assert warnings, bad
    key = next(iter(bad))
    if key == "uptime":
        assert runtime["uptime_seconds"] is None
    if key == "fs":
        assert runtime["filesystem"]["used_percent"] is None
    if key == "wifi" and isinstance(bad["wifi"], dict):
        assert None in runtime["wifi"].values()


def test_runtime_contains_no_identifiers_from_the_raw_info():
    info = make_info(**FULL)
    info["wifi"]["bssid"] = "00:00:5E:00:53:02"
    runtime = runtime_view(info, Collector())
    text = json.dumps(runtime)
    for secret in ("00:00:5E:00:53:02", "00005e005301", "192.0.2.10", "synthetic-network"):
        assert secret not in text


@pytest.mark.anyio
async def test_get_state_adds_runtime_with_the_same_two_reads_and_unchanged_raw(tmp_path):
    router = Router()
    router.device(DESK, info=make_info(**FULL))
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_get_state")
    assert result.ok
    assert router.count(DESK) == 2  # state and info only, no extra request
    assert result.data["runtime"]["free_heap_bytes"] == 150000
    assert result.data["raw"]["redacted_info_keys"] == ["mac", "ip", "wifi.bssid"]
    assert "ssid" in result.data["raw"]["info"]  # raw keeps non-listed keys, as before
    assert "ssid" not in json.dumps(result.data["runtime"])


# --------------------------------------------------------------------------- palettes

STOPS = [[0, 255, 0, 0], [255, 0, 0, 255]]


class PalxRouter(Router):
    """Router whose /json/palx answers per page; pages is {index: palette dict or Response}."""

    def __init__(self, pages, highest=None):
        super().__init__()
        self.pages = pages
        self.highest = max(pages) if highest is None and pages else highest
        self.methods: list[str] = []
        self.palx_pages: list[str] = []

    async def __call__(self, request):
        if request.url.path != "/json/palx":
            self.methods.append(request.method)
            return await super().__call__(request)
        self.calls.append((request.url.host, request.url.path))
        self.methods.append(request.method)
        self.palx_pages.append(request.url.query.decode())
        page = int(request.url.params["page"])
        value = self.pages[page]
        if isinstance(value, BaseException):
            raise value
        if isinstance(value, httpx.Response):
            return value
        return httpx.Response(200, json={"m": self.highest, "p": copy.deepcopy(value)})


def palx_router(pages, names=None, **kwargs):
    router = PalxRouter(pages, **kwargs)
    router.device(DESK, pal=names if names is not None else list(PALETTES))
    return router


@pytest.mark.anyio
async def test_default_call_never_touches_palx_and_has_no_colour_fields(tmp_path):
    router = palx_router({0: {"0": STOPS}})
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_get_palettes")
    assert router.count(DESK, "/json/palx") == 0
    assert "colors_status" not in result.data
    assert all("colors" not in item for item in result.data["palettes"])


@pytest.mark.anyio
async def test_colors_are_parsed_per_id_with_slot_entries_over_pages(tmp_path):
    names = [f"P{i}" for i in range(20)]
    pages = {
        0: {"0": STOPS, "1": ["r", "c1", "c2", "c3"]},
        1: {"8": [[0, 1, 2, 3]]},
        2: {"19": [[128, 9, 8, 7]]},
    }
    router = palx_router(pages, names)
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_get_palettes", include_colors=True)
    by_id = {p["id"]: p for p in result.data["palettes"]}
    assert by_id[0]["colors"] == [
        {"position": 0, "rgb": [255, 0, 0]},
        {"position": 255, "rgb": [0, 0, 255]},
    ]
    assert by_id[1]["colors"] == [{"slot": s} for s in ("r", "c1", "c2", "c3")]
    assert by_id[19]["colors"] == [{"position": 128, "rgb": [9, 8, 7]}]
    assert "colors" not in by_id[5]  # no data stays without colours
    assert result.data["colors_status"] == "available"
    assert router.palx_pages == ["page=0", "page=1", "page=2"]
    assert set(router.methods) == {"GET"}
    assert result.ok


@pytest.mark.anyio
async def test_stop_and_page_caps(tmp_path):
    names = [f"P{i}" for i in range(400)]  # would need 50 pages
    many = [[i, 0, 0, 0] for i in range(20)]
    pages = {i: ({"0": many} if i == 0 else {}) for i in range(40)}
    router = palx_router(pages, names, highest=39)
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_get_palettes", include_colors=True)
    assert router.count(DESK, "/json/palx") == 32
    first = result.data["palettes"][0]["colors"]
    assert len(first) == 18
    assert any("18 stops" in w for w in result.warnings)
    assert any("first 32 pages" in w for w in result.warnings)
    assert result.data["colors_status"] == "available"


@pytest.mark.anyio
async def test_busy_controller_is_a_retry_reason(tmp_path):
    router = palx_router({0: httpx.Response(503, text="busy")})
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_get_palettes", include_colors=True)
    assert result.ok
    assert result.data["colors_reason"] == "palx_busy"
    assert any("retry" in w for w in result.warnings)


@pytest.mark.anyio
async def test_reads_only_the_pages_the_catalog_needs(tmp_path):
    router = palx_router({0: {"0": STOPS}, 1: {}, 2: {}}, highest=2)
    async with open_resources(tmp_path, router) as resources:
        await call(resources, "wled_get_palettes", include_colors=True)
    assert router.palx_pages == ["page=0"]  # 3 names fit on one page


@pytest.mark.anyio
async def test_unsupported_firmware_keeps_names_and_explains(tmp_path):
    router = palx_router({0: httpx.Response(404, text="Not found")})
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_get_palettes", include_colors=True)
    assert result.ok
    assert [p["name"] for p in result.data["palettes"]] == list(PALETTES)
    assert result.data["colors_status"] == "unavailable"
    assert result.data["colors_reason"] == "palx_unsupported"
    assert any("16.0.0" in w and "names remain available" in w.lower() for w in result.warnings)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, text="garbage", headers={"content-type": "application/json"}),
        httpx.Response(200, json={"m": 0}),
        httpx.Response(200, json=["x"]),
        {"0": [[0, 300, 0, 0]]},  # channel out of range
        {"0": [[0, 1, 2]]},  # stop without full rgb
        {"0": ["zz"]},  # unknown slot reference
        {"x": STOPS},  # non-numeric palette key
    ],
)
async def test_malformed_palx_is_unavailable_without_partial_colours(tmp_path, answer):
    router = palx_router({0: answer})
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_get_palettes", include_colors=True)
    assert result.ok
    assert result.data["colors_reason"] == "palx_malformed"
    assert all("colors" not in item for item in result.data["palettes"])


@pytest.mark.anyio
async def test_timeout_on_a_later_page_discards_the_earlier_pages(tmp_path):
    names = [f"P{i}" for i in range(12)]
    pages = {0: {"0": STOPS}, 1: httpx.ReadTimeout("slow")}
    router = palx_router(pages, names)
    async with open_resources(tmp_path, router, read_retries=0) as resources:
        result = await call(resources, "wled_get_palettes", include_colors=True)
    assert result.ok
    assert result.data["colors_status"] == "unavailable"
    assert result.data["colors_reason"] == "timeout"
    assert all("colors" not in item for item in result.data["palettes"])


@pytest.mark.anyio
async def test_colours_are_cached_refreshable_and_invalidated_by_version(tmp_path):
    router, clock = palx_router({0: {"0": STOPS}}), FakeClock()
    async with open_resources(tmp_path, router, clock, catalog_cache_seconds=60) as resources:
        first = await call(resources, "wled_get_palettes", include_colors=True)
        second = await call(resources, "wled_get_palettes", include_colors=True)
        assert router.count(DESK, "/json/palx") == 1
        assert second.data["colors_source"] == "cache"
        assert second.data["palettes"] == first.data["palettes"]
        await call(resources, "wled_get_palettes", include_colors=True, refresh=True)
        assert router.count(DESK, "/json/palx") == 2
        router.set(DESK, "/json/info", make_info(ver="16.0.2", vid=2610010))
        await call(resources, "wled_get_palettes", include_colors=True)
        assert router.count(DESK, "/json/palx") == 3
        clock.advance(60)
        await call(resources, "wled_get_palettes", include_colors=True)
        assert router.count(DESK, "/json/palx") == 4


@pytest.mark.anyio
async def test_ttl_zero_stores_nothing_and_failures_are_not_cached(tmp_path):
    router = palx_router({0: {"0": STOPS}})
    async with open_resources(tmp_path, router, catalog_cache_seconds=0) as resources:
        for _ in range(2):
            await call(resources, "wled_get_palettes", include_colors=True)
    assert router.count(DESK, "/json/palx") == 2
    router = palx_router({0: httpx.Response(404)})
    async with open_resources(tmp_path, router, catalog_cache_seconds=60) as resources:
        for _ in range(2):
            await call(resources, "wled_get_palettes", include_colors=True)
    assert router.count(DESK, "/json/palx") == 2


@pytest.mark.anyio
async def test_ids_outside_the_palette_list_are_ignored_with_one_warning(tmp_path):
    router = palx_router({0: {"0": STOPS, "7": STOPS}})
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_get_palettes", include_colors=True)
    assert [p["id"] for p in result.data["palettes"] if "colors" in p] == [0]
    assert sum("outside the palette list" in w for w in result.warnings) == 1
    assert any("have no colour data" in w for w in result.warnings)


@pytest.mark.anyio
async def test_palette_output_contains_no_identifiers(tmp_path):
    router = palx_router({0: {"0": STOPS}})
    router.set(DESK, "/json/info", make_info(**FULL))
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_get_palettes", include_colors=True)
    text = json.dumps(result.data)
    for secret in ("00:00:5E:00:53:01", "00005e005301", "192.0.2.10", "synthetic-network"):
        assert secret not in text


@pytest.mark.anyio
async def test_palx_is_reachable_only_with_a_server_built_page_index():
    from wled_mcp.client import ClientFailure, Endpoint, WLEDClient

    for endpoint, page in (
        (Endpoint.PALX, None),
        (Endpoint.PALX, 32),
        (Endpoint.PALX, True),
        (Endpoint.PALETTES, 0),
    ):
        with pytest.raises(ClientFailure) as caught:
            await WLEDClient.read(object(), None, endpoint, None, page)  # type: ignore[arg-type]
        assert caught.value.error.code == "VALIDATION_ERROR"
