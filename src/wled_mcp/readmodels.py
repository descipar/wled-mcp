"""Pure normalization of WLED /json/state and /json/info (issue #5, read-only).

Required fields fail with INVALID_RESPONSE. Optional fields of the wrong type become
null plus a warning. Unreported capabilities are null, never false. Raw device data is
kept next to the normalized view; only the documented info keys are redacted.

WLED 16 segment evidence (ISSUE-19-DEC-003): per-segment color capability and the
matrix size come from ``wled_mcp.capabilities``; the additional segment fields of #19 are
reported from their wire keys when present and well-typed (docs/contract/segments.md).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

from pydantic import JsonValue

# CAP_* moved to capabilities.py; re-exported here so existing imports keep working.
from wled_mcp.capabilities import CAP_CCT as CAP_CCT
from wled_mcp.capabilities import CAP_RGB as CAP_RGB
from wled_mcp.capabilities import CAP_WHITE as CAP_WHITE
from wled_mcp.capabilities import (
    aligned_seglc,
    color_flags,
    derive_capabilities,
    valid_bits,
)
from wled_mcp.client import ClientFailure

# Raw info keys removed from output (runtime privacy default, ISSUE-5-DEC-006).
REDACTED_KEYS = ("mac", "ip", "wifi.bssid")


def invalid(message: str) -> ClientFailure:
    return ClientFailure("INVALID_RESPONSE", message)


def is_int(value: object) -> bool:
    return type(value) is int


def as_dict(value: JsonValue) -> dict[str, JsonValue]:
    return value if isinstance(value, dict) else {}


@dataclass
class Collector:
    """Warnings with a hard bound so hostile payloads cannot inflate the envelope."""

    limit: int = 20
    items: list[str] = field(default_factory=list)
    dropped: int = 0

    def add(self, message: str) -> None:
        if message in self.items:
            return
        if len(self.items) < self.limit:
            self.items.append(message)
        else:
            self.dropped += 1

    def result(self) -> list[str]:
        if self.dropped:
            return [*self.items, f"{self.dropped} further warnings omitted."]
        return list(self.items)


def opt_int(
    source: dict[str, JsonValue],
    key: str,
    context: str,
    warnings: Collector,
    low: int | None = None,
    high: int | None = None,
) -> int | None:
    if key not in source or source[key] is None:
        return None
    value = source[key]
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or (low is not None and value < low)
        or (high is not None and value > high)
    ):
        warnings.add(f"{context}field '{key}' has an unexpected value; reported as null.")
        return None
    return value


def opt_bool(
    source: dict[str, JsonValue], key: str, context: str, warnings: Collector
) -> bool | None:
    if key not in source or source[key] is None:
        return None
    value = source[key]
    if not isinstance(value, bool):
        warnings.add(f"{context}field '{key}' has an unexpected type; reported as null.")
        return None
    return value


def opt_str(
    source: dict[str, JsonValue], key: str, context: str, warnings: Collector
) -> str | None:
    if key not in source or source[key] is None:
        return None
    value = source[key]
    if not isinstance(value, str):
        warnings.add(f"{context}field '{key}' has an unexpected type; reported as null.")
        return None
    return value


@dataclass(frozen=True)
class InfoIdentity:
    version: str
    build_id: int | None

    @property
    def key(self) -> tuple[str, int | None]:
        return (self.version, self.build_id)


def read_identity(info: JsonValue) -> InfoIdentity:
    """Required: info object with string `ver`. `vid` is optional (null if not an int)."""
    if not isinstance(info, dict) or not isinstance(info.get("ver"), str) or not info["ver"]:
        raise invalid("Device info lacks a firmware version string.")
    vid = info.get("vid")
    version = info["ver"]
    assert isinstance(version, str)
    return InfoIdentity(
        version, vid if isinstance(vid, int) and not isinstance(vid, bool) else None
    )


def redact_info(info: dict[str, JsonValue]) -> tuple[dict[str, JsonValue], list[str]]:
    """Return a deep copy without mac, ip and wifi.bssid, plus the keys actually removed."""
    clean: dict[str, JsonValue] = copy.deepcopy(info)
    removed: list[str] = []
    for key in ("mac", "ip"):
        if key in clean:
            del clean[key]
            removed.append(key)
    wifi = clean.get("wifi")
    if isinstance(wifi, dict) and "bssid" in wifi:
        del wifi["bssid"]
        removed.append("wifi.bssid")
    return clean, removed


def _colors(
    raw: JsonValue, rgb_only: bool, context: str, warnings: Collector
) -> tuple[list[JsonValue] | None, int | None]:
    if raw is None:
        return None, None
    ok = isinstance(raw, list) and all(
        isinstance(slot, list)
        and len(slot) in (3, 4)
        and all(isinstance(c, int) and not isinstance(c, bool) and 0 <= c <= 255 for c in slot)
        for slot in raw
    )
    if not ok or not isinstance(raw, list):
        warnings.add(f"{context}field 'col' has an unexpected shape; reported as null.")
        return None, None
    slots: list[list[JsonValue]] = [list(slot) for slot in raw if isinstance(slot, list)]
    # A fourth channel is dropped only if every slot carries 0 there and the segment is
    # proven RGB-only by its reported capability; the raw state keeps the original.
    if rgb_only and slots and all(len(s) == 4 and s[3] == 0 for s in slots):
        slots = [s[:3] for s in slots]
    widths = {len(s) for s in slots}
    channels = widths.pop() if len(widths) == 1 else None
    return [list(s) for s in slots], channels


def _segment_extras(
    raw: dict[str, JsonValue],
    ctx: str,
    warnings: Collector,
    source: str | None,
) -> dict[str, JsonValue]:
    """#19 read fields (AC-19-02): wire value when present and well-typed, else null.

    Read bounds are the firmware storage types of the pinned source (uint8_t, the 5-bit
    ``c3``, uint16_t 2D bounds); write bounds are a separate, stricter contract.
    """
    return {
        "color_capability_source": source,
        "cct": opt_int(raw, "cct", ctx, warnings, 0, 255),
        "custom1": opt_int(raw, "c1", ctx, warnings, 0, 255),
        "custom2": opt_int(raw, "c2", ctx, warnings, 0, 255),
        "custom3": opt_int(raw, "c3", ctx, warnings, 0, 31),
        "check1": opt_bool(raw, "o1", ctx, warnings),
        "check2": opt_bool(raw, "o2", ctx, warnings),
        "check3": opt_bool(raw, "o3", ctx, warnings),
        "sound_simulation": opt_int(raw, "si", ctx, warnings, 0, 255),
        "segment_set": opt_int(raw, "set", ctx, warnings, 0, 255),
        "map_1d_2d": opt_int(raw, "m12", ctx, warnings, 0, 255),
        "freeze": opt_bool(raw, "frz", ctx, warnings),
        "blend_mode": opt_int(raw, "bm", ctx, warnings, 0, 255),
        "start_y": opt_int(raw, "startY", ctx, warnings, 0, 65535),
        "stop_y": opt_int(raw, "stopY", ctx, warnings, 0, 65535),
        "reverse_y": opt_bool(raw, "rY", ctx, warnings),
        "mirror_y": opt_bool(raw, "mY", ctx, warnings),
        "transpose": opt_bool(raw, "tp", ctx, warnings),
    }


def _matrix_view(
    matrix: tuple[int, int] | None, leds: dict[str, JsonValue], warnings: Collector
) -> dict[str, JsonValue] | None:
    if matrix is not None:
        return {"width": matrix[0], "height": matrix[1]}
    if leds.get("matrix") is not None:
        warnings.add("Info: field 'leds.matrix' has an unexpected shape; reported as null.")
    return None


# Plausible seconds left on a nightlight (255 min); shared by the state read and explain.
NIGHTLIGHT_REM_MAX = 255 * 60
NIGHTLIGHT_MODE_NAMES = {0: "instant", 1: "fade", 2: "color_fade", 3: "sunrise"}


def _nightlight_view(raw: JsonValue, warnings: Collector) -> dict[str, JsonValue]:
    """Compact nightlight object; missing or malformed fields are null (never guessed)."""
    base: dict[str, JsonValue] = {
        "active": None,
        "duration_minutes": None,
        "mode": None,
        "target_brightness": None,
        "remaining_seconds": None,
    }
    if raw is None:
        return base
    if not isinstance(raw, dict):
        warnings.add("State: field 'nl' has an unexpected value; nightlight reported as unknown.")
        return base
    active = opt_bool(raw, "on", "Nightlight: ", warnings)
    mode = opt_int(raw, "mode", "Nightlight: ", warnings, 0, 3)
    # rem is -1 while inactive; that is not a malformed value.
    remaining = (
        None
        if raw.get("rem") == -1
        else opt_int(raw, "rem", "Nightlight: ", warnings, 0, NIGHTLIGHT_REM_MAX)
    )
    base["active"] = active
    base["duration_minutes"] = opt_int(raw, "dur", "Nightlight: ", warnings, 1, 255)
    base["mode"] = None if mode is None else NIGHTLIGHT_MODE_NAMES[mode]
    base["target_brightness"] = opt_int(raw, "tbri", "Nightlight: ", warnings, 0, 255)
    # only an active nightlight has seconds left
    base["remaining_seconds"] = remaining if active else None
    return base


def normalize_state(
    state: JsonValue, info: JsonValue, warnings: Collector
) -> tuple[dict[str, JsonValue], dict[str, JsonValue], dict[str, JsonValue], list[str]]:
    """Return (state view, capabilities, firmware, unknown_capabilities)."""
    identity = read_identity(info)
    assert isinstance(info, dict)
    if not isinstance(state, dict):
        raise invalid("Device state is not an object.")
    on = state.get("on")
    bri = state.get("bri")
    segs = state.get("seg")
    if not isinstance(on, bool):
        raise invalid("Device state lacks a boolean 'on'.")
    if not isinstance(bri, int) or isinstance(bri, bool) or not 0 <= bri <= 255:
        raise invalid("Device state lacks an integer 'bri' between 0 and 255.")
    if not isinstance(segs, list) or not all(isinstance(s, dict) for s in segs):
        raise invalid("Device state lacks a segment list.")
    seen: set[int] = set()
    for seg in segs:
        assert isinstance(seg, dict)
        seg_id, start, stop = seg.get("id"), seg.get("start"), seg.get("stop")
        if not isinstance(seg_id, int) or isinstance(seg_id, bool) or seg_id < 0 or seg_id in seen:
            raise invalid("Device state has a segment without a unique non-negative ID.")
        if not is_int(start) or not is_int(stop):
            raise invalid("Device state has a segment without integer bounds.")
        seen.add(seg_id)

    leds = as_dict(info.get("leds"))
    lc = leds.get("lc")
    seglc = leds.get("seglc")
    # Stage-1 color trimming keeps its info.leds.seglc evidence (ISSUE-6-DEC-003); the
    # reported capability itself follows the #19 evidence chain (state_lc -> info_seglc).
    seg_caps = aligned_seglc(info, len(segs))
    if seg_caps is None and isinstance(seglc, list) and all(is_int(v) for v in seglc):
        warnings.add("Per-segment capability list does not match the segment list.")
    device = derive_capabilities(state, info)

    segments: list[JsonValue] = []
    for index, raw in enumerate(segs):
        assert isinstance(raw, dict)
        ctx = f"Segment {raw['id']}: "
        seg_on = opt_bool(raw, "on", ctx, warnings)
        seg_bri = opt_int(raw, "bri", ctx, warnings, 0, 255)
        trim_caps = seg_caps[index] if seg_caps is not None else None
        colors, channels = _colors(
            raw.get("col"), trim_caps is not None and (trim_caps & 7) == CAP_RGB, ctx, warnings
        )
        if "lc" in raw and raw["lc"] is not None and valid_bits(raw["lc"]) is None:
            warnings.add(f"{ctx}field 'lc' has an unexpected value; not used as capability.")
        seg_id = raw["id"]
        assert isinstance(seg_id, int)
        evidence = device.segment(seg_id)
        caps = evidence.bits if evidence is not None else None
        source = evidence.source if evidence is not None else None
        segments.append(
            {
                "id": raw["id"],
                "start": raw["start"],
                "stop": raw["stop"],
                "on": seg_on,
                "brightness": seg_bri,
                "effective_brightness": (
                    None if seg_on is None or seg_bri is None else (seg_bri if seg_on else 0)
                ),
                "colors": colors,
                "color_channels": channels,
                "reported_color_capability": None if caps is None else color_flags(caps),
                "effect_id": opt_int(raw, "fx", ctx, warnings, 0),
                "palette_id": opt_int(raw, "pal", ctx, warnings, 0),
                "speed": opt_int(raw, "sx", ctx, warnings, 0, 255),
                "intensity": opt_int(raw, "ix", ctx, warnings, 0, 255),
                "grouping": opt_int(raw, "grp", ctx, warnings, 0),
                "spacing": opt_int(raw, "spc", ctx, warnings, 0),
                "offset": opt_int(raw, "of", ctx, warnings, 0),
                "reverse": opt_bool(raw, "rev", ctx, warnings),
                "mirror": opt_bool(raw, "mi", ctx, warnings),
                "selected": opt_bool(raw, "sel", ctx, warnings),
                "name": opt_str(raw, "n", ctx, warnings),
                **_segment_extras(raw, ctx, warnings, source),
            }
        )

    transition = opt_int(state, "transition", "State: ", warnings, 0)
    preset = opt_int(state, "ps", "State: ", warnings)
    playlist = opt_int(state, "pl", "State: ", warnings)
    main = opt_int(state, "mainseg", "State: ", warnings, 0)
    nightlight = _nightlight_view(state.get("nl"), warnings)
    state_view: dict[str, JsonValue] = {
        "on": on,
        "brightness": bri,
        "effective_brightness": bri if on else 0,
        "default_transition_ms": None if transition is None else transition * 100,
        "active_preset_id": None if preset is None or preset < 0 else preset,
        "active_playlist_id": None if playlist is None or playlist < 0 else playlist,
        "main_segment": main,
        "nightlight": nightlight,
        "segments": segments,
    }

    led_count = opt_int(leds, "count", "Info: leds.", warnings, 0)
    max_segments = opt_int(leds, "maxseg", "Info: leds.", warnings, 0)
    effect_count = opt_int(info, "fxcount", "Info: ", warnings, 0)
    palette_count = opt_int(info, "palcount", "Info: ", warnings, 0)
    wide: dict[str, JsonValue] | None = None
    if is_int(lc):
        assert isinstance(lc, int)
        wide = {"scope": "aggregate_of_active_segments", **color_flags(lc)}
    capabilities: dict[str, JsonValue] = {
        "led_count": led_count,
        "max_segments": max_segments,
        "effect_count": effect_count,
        "palette_count": palette_count,
        "device_wide_color": wide,
        "segment_color_capability_reported": device.per_segment_reported,
        "matrix": _matrix_view(device.matrix, leds, warnings),
    }
    unknown = [
        name
        for name, value in (
            ("led_count", led_count),
            ("max_segments", max_segments),
            ("effect_count", effect_count),
            ("palette_count", palette_count),
            ("device_wide_color", wide),
            ("segment_color_capability", True if device.per_segment_reported else None),
            ("build_id", identity.build_id),
        )
        if value is None
    ]
    firmware: dict[str, JsonValue] = {
        "version": identity.version,
        "build_id": identity.build_id,
        "product": opt_str(info, "product", "Info: ", warnings),
        "brand": opt_str(info, "brand", "Info: ", warnings),
        "arch": opt_str(info, "arch", "Info: ", warnings),
    }
    return state_view, capabilities, firmware, unknown


def runtime_view(info: dict[str, JsonValue], warnings: Collector) -> dict[str, JsonValue]:
    """Normalized runtime diagnostics from the /json/info already read (READ-DIAG-01..03).

    Built from an explicit allowlist (uptime, heap, wifi signal/rssi/channel, fs used/total),
    so ssid, bssid, mac, ip and network settings cannot appear. Missing fields are null and
    named in ``unavailable``; malformed values are null plus a warning. No verdicts.
    """
    ctx = "Info: "
    unavailable: list[str] = []

    def take(
        source: dict[str, JsonValue], key: str, name: str, low: int, high: int | None = None
    ) -> int | None:
        value = opt_int(
            source,
            key,
            ctx if source is info else f"{ctx}{name.split('.')[0]}.",
            warnings,
            low,
            high,
        )
        if value is None:
            unavailable.append(name)
        return value

    def group(key: str) -> dict[str, JsonValue]:
        raw = info.get(key)
        if raw is not None and not isinstance(raw, dict):
            warnings.add(f"{ctx}field '{key}' has an unexpected type; reported as null.")
        return as_dict(raw)

    uptime = take(info, "uptime", "uptime_seconds", 0)
    heap = take(info, "freeheap", "free_heap_bytes", 0)
    min_heap = take(info, "minfreeheap", "min_free_heap_bytes", 0)
    wifi_raw, fs_raw = group("wifi"), group("fs")
    wifi: dict[str, JsonValue] = {
        "signal_percent": take(wifi_raw, "signal", "wifi.signal_percent", 0, 100),
        "rssi_dbm": take(wifi_raw, "rssi", "wifi.rssi_dbm", -127, 0),
        "channel": take(wifi_raw, "channel", "wifi.channel", 0, 255),
    }
    used = take(fs_raw, "u", "filesystem.used_kb", 0)
    total = take(fs_raw, "t", "filesystem.total_kb", 0)
    percent: float | None = None
    if used is not None and total is not None:
        if total == 0 or used > total:
            warnings.add(f"{ctx}filesystem usage is inconsistent; percentage not derived.")
        else:
            percent = round(used * 100 / total, 1)
    if percent is None:
        unavailable.append("filesystem.used_percent")
    return {
        "uptime_seconds": uptime,
        "free_heap_bytes": heap,
        "min_free_heap_bytes": min_heap,
        "wifi": wifi,
        "filesystem": {"used_kb": used, "total_kb": total, "used_percent": percent},
        "unavailable": list[JsonValue](unavailable),
    }
