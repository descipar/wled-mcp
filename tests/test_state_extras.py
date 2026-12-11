"""STATEX-01..07 (#239): nightlight, default transition and playlist advance in wled_set_state.

Mock transport only; no LAN device. The firmware facts (mode numbers, ``nl`` echo, ``rem``
semantics) come from the pinned source in docs/SOURCES.md and are not hardware evidence.
"""

from __future__ import annotations

import json

import httpx2 as httpx
import pytest
from pydantic import ValidationError

from tests.patch_support import WriteRouter
from tests.state_catalog_support import make_state
from tests.test_patches import DESK, call_set_state, fleet, open_resources
from tests.test_state_catalogs import call
from wled_mcp.patches import SetStateRequest

NL_ACTIVE = {"on": True, "dur": 5, "mode": 1, "tbri": 10, "rem": 290}
NL_IDLE = {"on": False, "dur": 60, "mode": 1, "tbri": 0, "rem": -1}


def applying(router: WriteRouter):
    """POST handler that merges the runtime fields like the firmware would."""

    def handler(request):
        body = json.loads(request.content)
        state = dict(router.get_routes[(DESK, "/json/state")])
        if "transition" in body:
            state["transition"] = body["transition"]
        if "nl" in body:
            state["nl"] = {**state.get("nl", NL_IDLE), **body["nl"], "rem": 299}
        if "on" in body:
            state["on"] = body["on"]
        if "bri" in body:
            state["bri"] = body["bri"]
        router.set(DESK, "/json/state", state)
        return httpx.Response(200, json={"success": True})

    router.set_post(DESK, "/json/state", handler)


def posts(router):
    return [body for _host, _path, body in router.posts]


# --------------------------------------------------------------------------- validation

REJECTED = [
    ({}, "requires at least one"),
    ({"transition_ms": 500}, "requires at least one"),
    ({"default_transition_ms": 30}, "rounds to zero"),
    ({"nightlight": {"on": True, "target_brightness": 5}}, "duration_minutes"),
    ({"nightlight": {"on": True, "duration_minutes": 5}}, "target_brightness"),
    ({"nightlight": {"on": False, "duration_minutes": 5}}, "cancels"),
    ({"nightlight": {"on": False, "mode": "fade"}}, "cancels"),
    (
        {
            "nightlight": {"on": True, "duration_minutes": 5, "target_brightness": 5},
            "brightness": 9,
        },
        "cannot be combined",
    ),
    (
        {"nightlight": {"on": True, "duration_minutes": 5, "target_brightness": 5}, "on": False},
        "cannot be combined",
    ),
    (
        {
            "nightlight": {
                "on": True,
                "duration_minutes": 61,
                "mode": "sunrise",
                "target_brightness": 5,
            }
        },
        "at most 60",
    ),
    ({"next_playlist_step": True}, "none is running"),
    ({"next_playlist_step": False, "on": True}, "only true"),
]


@pytest.mark.anyio
@pytest.mark.parametrize(("arguments", "fragment"), REJECTED)
async def test_invalid_requests_fail_before_any_write(tmp_path, arguments, fragment):
    router = fleet()
    async with open_resources(tmp_path, router) as resources:
        live = await call_set_state(resources, **arguments)
        dry = await call_set_state(resources, dry_run=True, **arguments)
    for result in (live, dry):  # dry_run applies the same rules (parity)
        assert not result.ok and result.error.code == "VALIDATION_ERROR"
        assert fragment in result.error.message
    assert router.method_counts()["POST"] == 0


@pytest.mark.anyio
async def test_nightlight_start_on_an_off_master_is_rejected(tmp_path):
    router = fleet(state=make_state(on=False))
    start = {"on": True, "duration_minutes": 5, "target_brightness": 5}
    async with open_resources(tmp_path, router) as resources:
        result = await call_set_state(resources, nightlight=start)
    assert result.error.code == "VALIDATION_ERROR" and "master on" in result.error.message
    assert router.method_counts()["POST"] == 0


@pytest.mark.anyio
@pytest.mark.parametrize("mode", [None, "instant", "fade", "color_fade"])
async def test_nightlight_target_equal_to_current_brightness_is_rejected(tmp_path, mode):
    """The firmware ends such a nightlight at once (ISSUE-239-DEC-003): refuse before any write."""
    router = fleet(state=make_state(bri=128))
    start = {"on": True, "duration_minutes": 5, "target_brightness": 128}
    if mode is not None:
        start["mode"] = mode
    async with open_resources(tmp_path, router) as resources:
        live = await call_set_state(resources, nightlight=start)
        dry = await call_set_state(resources, nightlight=start, dry_run=True)
    for result in (live, dry):
        assert result.error.code == "VALIDATION_ERROR" and result.application == "not_attempted"
        assert "equals the current brightness (128)" in result.error.message
        assert "different target_brightness" in result.error.message
    assert router.method_counts()["POST"] == 0


@pytest.mark.anyio
async def test_sunrise_nightlight_may_target_the_current_brightness(tmp_path):
    router = fleet(state=make_state(bri=128))
    applying(router)
    start = {"on": True, "duration_minutes": 5, "mode": "sunrise", "target_brightness": 128}
    async with open_resources(tmp_path, router) as resources:
        result = await call_set_state(resources, nightlight=start)
    assert result.ok and len(posts(router)) == 1


@pytest.mark.anyio
async def test_next_playlist_step_is_exclusive(tmp_path):
    router = fleet(state=make_state(pl=2, ps=4))
    async with open_resources(tmp_path, router) as resources:
        for extra in (
            {"on": True},
            {"brightness": 5},
            {"transition_ms": 500},
            {"default_transition_ms": 500},
            {"nightlight": {"on": False}},
        ):
            result = await call_set_state(resources, next_playlist_step=True, **extra)
            assert result.error.code == "VALIDATION_ERROR"
            assert "cannot be combined" in result.error.message
    assert router.method_counts()["POST"] == 0


@pytest.mark.parametrize(
    "arguments",
    [
        {"nightlight": {"on": True, "duration_minutes": 0, "target_brightness": 1}},
        {"nightlight": {"on": True, "duration_minutes": 256, "target_brightness": 1}},
        {"nightlight": {"on": True, "duration_minutes": 5, "target_brightness": 256}},
        {
            "nightlight": {
                "on": True,
                "duration_minutes": 5,
                "mode": "strobe",
                "target_brightness": 1,
            }
        },
        {"nightlight": {"duration_minutes": 5}},
        {"nightlight": {"on": True, "dur": 5}},
        {"default_transition_ms": 65501},
        {"default_transition_ms": -1},
    ],
)
def test_schema_bounds(arguments):
    with pytest.raises(ValidationError):
        SetStateRequest.model_validate({"device_id": "desk", **arguments})


# ------------------------------------------------------------------------ payload shaping


@pytest.mark.anyio
async def test_nightlight_start_payload_readback_and_dry_run_parity(tmp_path):
    router = fleet()
    applying(router)
    start = {"on": True, "duration_minutes": 5, "target_brightness": 10}
    async with open_resources(tmp_path, router) as resources:
        dry = await call_set_state(resources, nightlight=start, transition_ms=500, dry_run=True)
        assert router.method_counts()["POST"] == 0
        live = await call_set_state(resources, nightlight=start, transition_ms=500)
    wire = {"on": True, "dur": 5, "mode": 1, "tbri": 10}  # mode omitted: fade
    assert dry.data["payload"] == {"tt": 5, "nl": wire} == posts(router)[0]
    assert live.ok and live.application == "applied" and live.verification == "verified"
    assert live.data["plan"] == dry.data["plan"]
    assert live.data["plan"]["nightlight"]["mode"] == "fade"
    assert live.data["plan"]["persistent_transition_touched"] is False
    assert len(posts(router)) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(("mode", "number"), [("instant", 0), ("color_fade", 2), ("sunrise", 3)])
async def test_nightlight_mode_numbers(tmp_path, mode, number):
    router = fleet()
    applying(router)
    start = {"on": True, "duration_minutes": 60, "mode": mode, "target_brightness": 0}
    async with open_resources(tmp_path, router) as resources:
        result = await call_set_state(resources, nightlight=start)
    assert result.ok
    assert posts(router) == [{"nl": {"on": True, "dur": 60, "mode": number, "tbri": 0}}]


@pytest.mark.anyio
async def test_nightlight_cancel_sends_only_on_false(tmp_path):
    router = fleet(state=make_state(nl=NL_ACTIVE))
    applying(router)
    async with open_resources(tmp_path, router) as resources:
        result = await call_set_state(resources, nightlight={"on": False})
    assert result.ok and result.verification == "verified"
    assert posts(router) == [{"nl": {"on": False}}]  # nothing else, no reset of other fields


@pytest.mark.anyio
async def test_omitted_nightlight_is_never_sent(tmp_path):
    router = fleet(state=make_state(nl=NL_ACTIVE))
    applying(router)
    async with open_resources(tmp_path, router) as resources:
        result = await call_set_state(resources, brightness=40)
    assert result.ok
    assert posts(router) == [{"bri": 40}]


@pytest.mark.anyio
async def test_default_transition_is_distinct_from_one_call_tt(tmp_path):
    router = fleet()
    applying(router)
    async with open_resources(tmp_path, router) as resources:
        alone = await call_set_state(resources, default_transition_ms=1000)
        both = await call_set_state(resources, default_transition_ms=250, transition_ms=0, on=True)
    assert posts(router)[0] == {"transition": 10}
    assert posts(router)[1] == {"on": True, "tt": 0, "transition": 3}  # 250 rounds up to 300
    assert alone.data["plan"]["default_transition"]["effective_ms"] == 1000
    assert both.data["plan"]["default_transition"] == {
        "requested_ms": 250,
        "effective_ms": 300,
        "wire_units": 3,
    }
    assert alone.data["plan"]["persistent_transition_touched"] is True
    assert alone.ok and both.ok and alone.verification == "verified"


@pytest.mark.anyio
async def test_default_transition_mismatch_is_reported(tmp_path):
    router = fleet()  # the device keeps transition 7
    async with open_resources(tmp_path, router) as resources:
        result = await call_set_state(resources, default_transition_ms=1000)
    assert result.error.code == "VERIFICATION_MISMATCH" and result.verification == "mismatch"
    assert router.method_counts()["POST"] == 1


@pytest.mark.anyio
async def test_nightlight_start_not_reflected_is_mismatch(tmp_path):
    router = fleet()  # POST acknowledged, readback shows no nightlight
    start = {"on": True, "duration_minutes": 5, "target_brightness": 10}
    async with open_resources(tmp_path, router) as resources:
        result = await call_set_state(resources, nightlight=start)
    assert result.error.code == "VERIFICATION_MISMATCH"
    assert router.method_counts()["POST"] == 1


@pytest.mark.anyio
async def test_next_playlist_step_sends_np_and_labels_limited_verification(tmp_path):
    router = fleet(state=make_state(pl=2, ps=4))
    async with open_resources(tmp_path, router) as resources:
        dry = await call_set_state(resources, next_playlist_step=True, dry_run=True)
        live = await call_set_state(resources, next_playlist_step=True)
    assert dry.data["payload"] == {"np": True} == posts(router)[0]
    assert live.ok and len(posts(router)) == 1
    advance = live.data["plan"]["playlist_advance"]
    assert advance == {
        "playlist_id": 2,
        "preset_before": 4,
        "verification": "applied_step_not_individually_verifiable",
    }
    assert any("not individually verifiable" in text for text in live.data["postconditions"])


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("before", "after"),
    [
        (make_state(pl=2, ps=4, on=True), make_state(pl=2, ps=5, on=False)),
        (make_state(pl=2, ps=4, on=False), make_state(pl=2, ps=5, on=True)),
        (make_state(pl=2, ps=4, on=True), make_state(pl=-1, ps=7, on=False)),
    ],
)
async def test_next_playlist_step_that_changes_master_power_is_ok(tmp_path, before, after):
    router = fleet(state=before)

    def step(request):
        router.set(DESK, "/json/state", after)
        return httpx.Response(200, json={"success": True})

    router.set_post(DESK, "/json/state", step)
    async with open_resources(tmp_path, router) as resources:
        result = await call_set_state(resources, next_playlist_step=True)
    assert result.ok, (result.application, result.error)
    assert len(posts(router)) == 1


@pytest.mark.anyio
async def test_next_playlist_step_with_unreadable_playlist_readback_is_mismatch(tmp_path):
    router = fleet(state=make_state(pl=2))

    def drop_pl(request):
        state = make_state()
        del state["pl"]
        router.set(DESK, "/json/state", state)
        return httpx.Response(200, json={"success": True})

    router.set_post(DESK, "/json/state", drop_pl)
    async with open_resources(tmp_path, router) as resources:
        result = await call_set_state(resources, next_playlist_step=True)
    assert result.error.code == "VERIFICATION_MISMATCH"


# ------------------------------------------------------------------------ uncertain write


@pytest.mark.anyio
async def test_timed_out_nightlight_write_is_unknown_and_not_replayed(tmp_path):
    router = fleet()

    def post_timeout(request):
        router.set(DESK, "/json/state", httpx.ReadError("synthetic"))
        raise httpx.WriteTimeout("synthetic")

    router.set_post(DESK, "/json/state", post_timeout)
    start = {"on": True, "duration_minutes": 5, "target_brightness": 10}
    async with open_resources(
        tmp_path, router, operation_timeout_seconds=0.3, read_retries=0
    ) as resources:
        result = await call_set_state(resources, nightlight=start)
    assert result.application == "unknown" and result.error.code == "WRITE_OUTCOME_UNKNOWN"
    assert router.method_counts()["POST"] == 1


# ------------------------------------------------------------------------------ read model


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("nl", "expected", "warns"),
    [
        (
            NL_ACTIVE,
            {
                "active": True,
                "duration_minutes": 5,
                "mode": "fade",
                "target_brightness": 10,
                "remaining_seconds": 290,
            },
            False,
        ),
        (
            NL_IDLE,
            {
                "active": False,
                "duration_minutes": 60,
                "mode": "fade",
                "target_brightness": 0,
                "remaining_seconds": None,
            },
            False,
        ),
        (
            {"on": True},
            {
                "active": True,
                "duration_minutes": None,
                "mode": None,
                "target_brightness": None,
                "remaining_seconds": None,
            },
            False,
        ),
        (
            {"on": "yes", "dur": 0, "mode": 9, "tbri": "x", "rem": "soon"},
            {
                "active": None,
                "duration_minutes": None,
                "mode": None,
                "target_brightness": None,
                "remaining_seconds": None,
            },
            True,
        ),
        (
            "broken",
            {
                "active": None,
                "duration_minutes": None,
                "mode": None,
                "target_brightness": None,
                "remaining_seconds": None,
            },
            True,
        ),
    ],
)
async def test_get_state_nightlight_view(tmp_path, nl, expected, warns):
    router = fleet(state=make_state(nl=nl))
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_get_state")
    assert result.ok
    assert result.data["state"]["nightlight"] == expected
    assert bool([w for w in result.warnings if "nl'" in w or "Nightlight" in w]) is warns


@pytest.mark.anyio
async def test_get_state_without_nl_reports_unknown_without_warning(tmp_path):
    async with open_resources(tmp_path, fleet()) as resources:
        result = await call(resources, "wled_get_state")
    assert result.data["state"]["nightlight"]["active"] is None
    assert not [w for w in result.warnings if "ightlight" in w]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("nl", "text"),
    [
        (NL_ACTIVE, "toward brightness 10, about 290 s left"),
        ({"on": True}, "reported as active; the brightness change is expected"),
        ({"on": True, "tbri": "x", "rem": 99999999}, "reported as active; the brightness"),
    ],
)
async def test_explain_nightlight_detail_with_missing_values(tmp_path, nl, text):
    router = fleet(state=make_state(nl=nl))
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_explain_lighting")
    cause = {c["code"]: c for c in result.data["inferred_causes"]}["NIGHTLIGHT_ACTIVE"]
    assert text in cause["statement"]
    assert "state.nl.on" in cause["evidence"]


# ------------------------------------------------------------------------------ polish round


@pytest.mark.anyio
async def test_master_power_postcondition_only_when_power_is_verified(tmp_path):
    router = fleet(state=make_state(pl=2, ps=4))
    start = {"on": True, "duration_minutes": 5, "target_brightness": 10}
    async with open_resources(tmp_path, router) as resources:
        step = await call_set_state(resources, next_playlist_step=True, dry_run=True)
        light = await call_set_state(resources, nightlight=start, dry_run=True)
    power = "The readback verifies the resolved master power."
    assert power not in step.data["postconditions"]
    assert power in light.data["postconditions"]


@pytest.mark.anyio
@pytest.mark.parametrize("running", [True, False])
@pytest.mark.parametrize("mode", ["fade", "sunrise"])
async def test_nightlight_start_while_running_warns_without_changing_the_write(
    tmp_path, running, mode
):
    router = fleet(state=make_state(nl=NL_ACTIVE if running else NL_IDLE))
    start = {"on": True, "duration_minutes": 5, "target_brightness": 10, "mode": mode}
    async with open_resources(tmp_path, router) as resources:
        dry = await call_set_state(resources, nightlight=start, dry_run=True)
    warned = [w for w in dry.warnings if "already running" in w]
    assert bool(warned) is running
    assert dry.ok and dry.data["payload"]["nl"]["on"] is True


@pytest.mark.anyio
async def test_live_nightlight_start_while_running_warns_and_still_posts_once(tmp_path):
    router = fleet(state=make_state(nl=NL_ACTIVE))
    applying(router)
    start = {"on": True, "duration_minutes": 5, "target_brightness": 10}
    async with open_resources(tmp_path, router) as resources:
        live = await call_set_state(resources, nightlight=start)
    assert live.ok and len(posts(router)) == 1
    assert any("already running" in w for w in live.warnings)


@pytest.mark.anyio
async def test_cancel_of_a_running_nightlight_does_not_warn(tmp_path):
    router = fleet(state=make_state(nl=NL_ACTIVE))
    async with open_resources(tmp_path, router) as resources:
        dry = await call_set_state(resources, nightlight={"on": False}, dry_run=True)
    assert not [w for w in dry.warnings if "already running" in w]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "arguments",
    [
        {"nightlight": {"on": True, "duration_minutes": 5, "target_brightness": 10}},
        {"default_transition_ms": 1000},
    ],
)
async def test_runtime_only_request_with_a_power_flip_is_a_mismatch(tmp_path, arguments):
    router = fleet()  # master on
    applying(router)

    def flip_off(request):
        body = json.loads(request.content)
        state = dict(router.get_routes[(DESK, "/json/state")])
        state["transition"] = body.get("transition", state.get("transition"))
        if "nl" in body:
            state["nl"] = {**NL_ACTIVE, **body["nl"]}
        state["on"] = False
        router.set(DESK, "/json/state", state)
        return httpx.Response(200, json={"success": True})

    router.set_post(DESK, "/json/state", flip_off)
    async with open_resources(tmp_path, router) as resources:
        result = await call_set_state(resources, **arguments)
    assert result.error.code == "VERIFICATION_MISMATCH" and result.verification == "mismatch"
    assert len(posts(router)) == 1


@pytest.mark.anyio
async def test_explain_ignores_an_implausible_remaining_time(tmp_path):
    nl = {**NL_ACTIVE, "rem": 20000}  # above the 255 minute maximum
    router = fleet(state=make_state(nl=nl))
    async with open_resources(tmp_path, router) as resources:
        result = await call(resources, "wled_explain_lighting")
    cause = {c["code"]: c for c in result.data["inferred_causes"]}["NIGHTLIGHT_ACTIVE"]
    assert "s left" not in cause["statement"] and "state.nl.rem" not in cause["evidence"]
