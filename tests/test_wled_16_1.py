"""Issue #334: mocks of the WLED 16.1.0 firmware changes that the server relies on.

Each test models one changed fact of the review in docs/SOURCES.md (commit 3104d5c). Mock
transports only; no device is contacted and none of this is hardware evidence.
"""

from __future__ import annotations

import httpx2 as httpx
import pytest

from tests.layout_support import FakeWLED
from tests.preset_support import PresetDevice, state_entry
from tests.state_catalog_support import Router, make_info, make_segment
from tests.test_layouts import fixture_segments
from tests.test_presets import call as preset_call
from tests.test_presets import desk_with, fleet_of
from tests.test_presets import open_resources as open_presets
from tests.test_read_extras import STOPS, palx_router
from tests.test_segment_capabilities import matrix_fake, open_resources, patch, replace
from tests.test_state_catalogs import DESK, call
from tests.test_state_catalogs import open_resources as open_catalogs
from wled_mcp.effect_metadata import parse_fxdata

BLUE = [[0, 0, 255]]


def info_16_1(**overrides):
    return make_info(ver="16.1.0", vid=2612240, **overrides)


@pytest.mark.anyio
async def test_state_reports_16_1_0_as_expected_without_a_warning(tmp_path):
    router = Router()
    router.device(DESK, info=info_16_1())
    async with open_catalogs(tmp_path, router) as resources:
        result = await call(resources, "wled_get_state", device_id="desk")
    assert result.ok
    assert result.data["diagnostics"]["firmware_support"]["tier"] == "expected"
    assert not any("firmware" in w.lower() for w in result.warnings)


@pytest.mark.anyio
async def test_deleting_the_boot_preset_also_clears_the_boot_setting(tmp_path):
    info = info_16_1()
    info["leds"] = {**info["leds"], "bootps": 5}
    desk = desk_with({"5": state_entry("Boot")}, info=info)
    desk.clears_boot_preset = True
    async with open_presets(tmp_path, fleet_of(desk)) as resources:
        outcome = await preset_call(resources, "wled_delete_preset", preset_id=5)
        snapshot = await resources.load_snapshot("desk", outcome.data["backup_id"])
    assert outcome.ok and (outcome.application, outcome.verification) == ("applied", "verified")
    assert desk.posts == [{"pdel": 5}]  # no extra write; the setting is changed by firmware
    assert "5" not in desk.store and desk.info["leds"]["bootps"] == 0
    assert snapshot.preset["n"] == "Boot"


@pytest.mark.anyio
async def test_activation_over_an_unparsable_preset_file_is_refused_before_any_write(tmp_path):
    # 16.1.0 no longer loads a malformed entry; the server refuses the file before that matters.
    desk = desk_with({"5": state_entry()}, info=info_16_1())
    desk.raw_presets = b'{"0":{},"5":{"on":true,"bri":}}'
    async with open_presets(tmp_path, fleet_of(desk)) as resources:
        outcome = await preset_call(resources, "wled_activate_preset", preset_id=5)
    assert not outcome.ok
    assert (outcome.error.code, outcome.application) == ("INVALID_RESPONSE", "not_attempted")
    assert "invalid JSON" in outcome.error.message
    assert desk.posts == []


def test_preset_fake_keeps_the_boot_setting_for_other_presets():
    desk = PresetDevice(info={"leds": {"bootps": 2}})
    desk.clears_boot_preset = True
    desk._apply("pdel", {"pdel": 3})
    assert desk.info["leds"]["bootps"] == 2


@pytest.mark.anyio
async def test_the_added_built_in_palette_is_listed_with_its_colours(tmp_path):
    # 16.1.0 appends gradient palette "Fireworks" at ID 72 (73 built-in palettes).
    names = [f"Palette {i}" for i in range(72)] + ["Fireworks"]
    pages = {i: {} for i in range(10)}
    pages[9] = {"72": STOPS}
    router = palx_router(pages, names, highest=9)
    router.set(DESK, "/json/info", info_16_1(palcount=73))
    async with open_catalogs(tmp_path, router) as resources:
        result = await call(resources, "wled_get_palettes", device_id="desk", include_colors=True)
    assert result.ok, result.error
    fireworks = result.data["palettes"][72]
    assert (fireworks["id"], fireworks["name"]) == (72, "Fireworks")
    assert fireworks["colors"]
    assert router.palx_pages == [f"page={i}" for i in range(10)]


@pytest.mark.anyio
async def test_the_three_new_effects_keep_their_array_index_as_id(tmp_path):
    names = [f"Effect {i}" for i in range(220)] + ["Analog Clock 2D", "Morse Code", "Xmas Twinkle"]
    router = Router()
    router.device(DESK, info=info_16_1(fxcount=223), eff=names, fxdata=[""] * 223)
    async with open_catalogs(tmp_path, router) as resources:
        result = await call(resources, "wled_get_effects", device_id="desk")
    assert result.ok, result.error
    by_id = {item["id"]: item["name"] for item in result.data["effects"]}
    assert (by_id[220], by_id[221], by_id[222]) == (
        "Analog Clock 2D",
        "Morse Code",
        "Xmas Twinkle",
    )


def test_the_changed_meteor_metadata_is_parsed():
    parsed, warnings = parse_fxdata("!,Trail,# of Meteors,,,Gradient,Slow,Smooth;;!;1;c1=0,c3=1")
    assert warnings == []
    assert parsed["sliders"]["custom1"] == "# of Meteors"
    assert parsed["options"] == {"check1": "Gradient", "check2": "Slow", "check3": "Smooth"}
    assert parsed["defaults"] == {"custom1": 0, "custom3": 1}


@pytest.mark.anyio
async def test_replace_that_removes_the_main_segment_ends_on_the_requested_main(tmp_path):
    # Removing main ID 0 leaves the last active segment as main, not ID 0 (16.x).
    fake = FakeWLED(fixture_segments(), slot_count=6, v161=True)
    async with open_resources(tmp_path, fake) as resources:
        result = await replace(resources, [{"id": 6, "start": 30, "stop": 60, "colors": BLUE}])
    assert result.ok and result.verification == "verified", result.error
    assert fake.posts[-1] == {"mainseg": 6} and fake.mainseg == 6


def test_fake_16_x_main_falls_back_to_the_last_active_segment():
    fake = FakeWLED([make_segment(0, 0, 10), make_segment(2, 10, 20)], v161=True)
    fake.apply({"seg": {"id": 0, "stop": 0}})
    assert fake.mainseg == 2
    fake.apply({"mainseg": 1})  # an inactive slot is not accepted
    assert fake.mainseg == 2


@pytest.mark.anyio
async def test_trailing_strip_rows_are_forced_and_writes_still_verify(tmp_path):
    fake = matrix_fake(v161=True)
    async with open_resources(tmp_path, fake) as resources:
        patched = await patch(resources, [{"id": 2, "grouping": 2}])
        replaced = await replace(
            resources,
            [
                {"id": 0, "start": 0, "stop": 16, "start_y": 0, "stop_y": 4},
                {"id": 1, "start": 0, "stop": 16, "start_y": 4, "stop_y": 7},
                {"id": 2, "start": 128, "stop": 136},
            ],
        )
    for result in (patched, replaced):
        assert result.ok and result.verification == "verified", result.error
    assert (fake.slots[2]["startY"], fake.slots[2]["stopY"]) == (0, 1)
    assert fake.slots[2]["grp"] == 2


class HeaderSpy(FakeWLED):
    """Records the headers of every POST."""

    post_headers: list[dict[str, str]]

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            self.post_headers.append(dict(request.headers))
        return await super().__call__(request)


@pytest.mark.anyio
async def test_state_writes_send_no_origin_headers(tmp_path):
    # 16.1.0 refuses cross-site requests on configuration, upload and settings; a request
    # without Origin, Referer or Sec-Fetch-Site counts as a non-browser client.
    fake = HeaderSpy([make_segment(0, 0, 30)], led_count=30, v16=True, v161=True)
    fake.post_headers = []
    async with open_resources(tmp_path, fake) as resources:
        result = await patch(resources, [{"id": 0, "brightness": 40}])
    assert result.ok, result.error
    assert fake.post_headers
    for headers in fake.post_headers:
        assert headers["content-type"] == "application/json"
        assert not {"origin", "referer", "sec-fetch-site"} & set(headers)
