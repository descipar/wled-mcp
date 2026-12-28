"""Pure planning of a configuration restore (issue #348). No I/O.

The write payload is built from an allowlist, never by removing keys from a backup: every
value is rebuilt from a typed rule, so unknown keys (also inside list entries) cannot reach
the device. Anything without a rule is reported and left alone. Contract:
docs/contract/configuration-restore.md; firmware facts: docs/SOURCES.md (issue #348).
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from pydantic import JsonValue

from wled_mcp.client import ClientFailure
from wled_mcp.models import ErrorCode

# The firmware sources reviewed for the partial-write behavior. Deliberately not derived from
# the support tiers: a newly tested release must not open configuration writes by itself.
REVIEWED_VERSIONS: Final = frozenset({"16.0.1", "16.1.0"})
MAX_PAYLOAD_BYTES: Final = 8 * 1024
# The response is complete only with these top-level objects (a full JSON buffer drops
# trailing members silently).
REQUIRED_SECTIONS: Final = ("hw", "light", "def", "if", "timers", "um")
ESP8266_MAX_TIMERS: Final = 16

_NOTHING_SENT: Final = "Nothing was sent to the device."

Json = dict[str, JsonValue]


class _Missing:
    pass


MISSING: Final = _Missing()


def _refuse(code: ErrorCode, message: str) -> ClientFailure:
    return ClientFailure(code, message, reconciliation=_NOTHING_SENT)


def is_complete(configuration: object) -> bool:
    """Whether a ``/json/cfg`` response holds every required section."""
    return isinstance(configuration, dict) and all(
        isinstance(configuration.get(key), dict) for key in REQUIRED_SECTIONS
    )


# -------------------------------------------------------------------- value rules
# A rule returns the sanitized value, or MISSING when the value does not fit.

Rule = Callable[[object], object]


def _flag(value: object) -> object:
    return value if isinstance(value, bool) or (type(value) is int and value in (0, 1)) else MISSING


def _int(low: int, high: int) -> Rule:
    def rule(value: object) -> object:
        return value if type(value) is int and low <= value <= high else MISSING

    return rule


def _number(low: float, high: float) -> Rule:
    def rule(value: object) -> object:
        if type(value) not in (int, float):
            return MISSING
        number = value
        assert isinstance(number, int | float)
        return number if math.isfinite(number) and low <= number <= high else MISSING

    return rule


def _text(limit: int) -> Rule:
    def rule(value: object) -> object:
        if not isinstance(value, str) or "\0" in value:
            return MISSING
        try:
            return value if len(value.encode("utf-8")) <= limit else MISSING
        except UnicodeError:
            return MISSING

    return rule


def _list(rule: Rule, low: int, high: int) -> Rule:
    def check(value: object) -> object:
        if not isinstance(value, list) or not low <= len(value) <= high:
            return MISSING
        result = [rule(item) for item in value]
        return MISSING if any(item is MISSING for item in result) else result

    return check


def _entry(required: dict[str, Rule], optional: dict[str, Rule] | None = None) -> Rule:
    """A list entry rebuilt from its known keys; unknown keys are dropped."""
    others = optional or {}

    def check(value: object) -> object:
        if not isinstance(value, dict) or not set(required) <= set(value):
            return MISSING
        result: dict[str, object] = {}
        for key, rule in {**required, **others}.items():
            if key in value:
                result[key] = rule(value[key])
                if result[key] is MISSING:
                    return MISSING
        return result

    return check


_BYTE: Final = _int(0, 255)
_WORD: Final = _int(0, 65535)
_PIN: Final = _int(-1, 255)
_PRESET: Final = _int(0, 255)


def _spi_pins(value: object) -> object:
    """[mosi, sclk, miso]: unused, or with both MOSI and clock (else a later POST clears it)."""
    pins = _list(_PIN, 3, 3)(value)
    if not isinstance(pins, list):
        return MISSING
    unused = all(pin < 0 for pin in pins)
    return pins if unused or (pins[0] >= 0 and pins[1] >= 0) else MISSING


_I2C_PINS: Final = _list(_PIN, 2, 2)
_DATE: Final = _entry({"mon": _BYTE, "day": _BYTE})
_TIMER: Final = _entry(
    {
        "en": _flag,
        "hour": _BYTE,
        "min": _int(-128, 127),
        "macro": _PRESET,
        "dow": _BYTE,
    },
    {"start": _DATE, "end": _DATE},
)
_BUS: Final = _entry(
    {
        "start": _WORD,
        "len": _int(1, 65535),
        "pin": _list(_BYTE, 1, 5),
        "order": _BYTE,
        "type": _BYTE,
    },
    {
        "rev": _flag,
        "skip": _BYTE,
        "ref": _flag,
        "rgbwm": _BYTE,
        "freq": _WORD,
        "maxpwr": _WORD,
        "ledma": _BYTE,
        "drv": _BYTE,
        "text": _text(64),
    },
)
_PANEL: Final = _entry(
    {
        "b": _flag,
        "r": _flag,
        "v": _flag,
        "s": _flag,
        "x": _WORD,
        "y": _WORD,
        "h": _BYTE,
        "w": _BYTE,
    }
)
_BUTTON: Final = _entry({"type": _BYTE, "pin": _list(_PIN, 1, 1), "macros": _list(_PRESET, 3, 3)})
_COLOR_ORDER: Final = _entry({"start": _WORD, "len": _int(1, 65535), "order": _BYTE})


# -------------------------------------------------------------------- allowlist


@dataclass(frozen=True)
class Setting:
    path: str
    section: str
    rule: Rule
    hardware: bool = False


def _settings(section: str, hardware: bool = False, /, **rules: Rule) -> list[Setting]:
    return [Setting(path, section, rule, hardware) for path, rule in rules.items()]


def _group(
    section: str, prefix: str, rules: dict[str, Rule], hardware: bool = False
) -> list[Setting]:
    return [Setting(f"{prefix}.{key}", section, rule, hardware) for key, rule in rules.items()]


ALLOWLIST: Final[tuple[Setting, ...]] = tuple(
    [
        *_group("identity", "id", {"name": _text(32), "sui": _flag}),
        *_group(
            "light",
            "light",
            {"scale-bri": _BYTE, "pal-mode": _BYTE, "aseg": _flag},
        ),
        *_group(
            "light",
            "light.gc",
            {"val": _number(0.1, 3), "bri": _number(0, 10), "col": _number(0, 10)},
        ),
        *_group("light", "light.tr", {"dur": _WORD, "rpc": _BYTE, "hrp": _flag}),
        *_group(
            "light",
            "light.nl",
            {"mode": _BYTE, "dur": _BYTE, "tbri": _BYTE, "macro": _PRESET},
        ),
        *_group("boot", "def", {"ps": _PRESET, "on": _flag, "bri": _BYTE}),
        *_group(
            "overlay",
            "ol",
            {
                "clock": _BYTE,
                "cntdwn": _flag,
                "min": _WORD,
                "max": _WORD,
                "o12pix": _WORD,
                "o5m": _flag,
                "osec": _flag,
                "osb": _flag,
            },
        ),
        *_group(
            "timers",
            "timers.cntdwn",
            {"goal": _list(_int(0, 9999), 6, 6), "macro": _PRESET},
        ),
        *_group("timers", "timers", {"ins": _list(_TIMER, 0, 64)}),
        *_group(
            "sync",
            "if.sync.recv",
            {
                "bri": _flag,
                "col": _flag,
                "fx": _flag,
                "pal": _flag,
                "grp": _BYTE,
                "seg": _flag,
                "sb": _flag,
            },
        ),
        *_group(
            "sync",
            "if.sync.send",
            {
                "en": _flag,
                "dir": _flag,
                "btn": _flag,
                "va": _flag,
                "hue": _flag,
                "grp": _BYTE,
                "ret": _BYTE,
            },
        ),
        *_group(
            "time",
            "if.ntp",
            {
                "en": _flag,
                "host": _text(32),
                "tz": _BYTE,
                "offset": _int(-86400, 86400),
                "ampm": _flag,
                "ln": _number(-180, 180),
                "lt": _number(-90, 90),
            },
        ),
        *_group(
            "hardware",
            "hw.led",
            {
                "maxpwr": _WORD,
                "cct": _flag,
                "cr": _flag,
                "ic": _flag,
                "cb": _int(-100, 100),
                "fps": _WORD,
                "rgbwm": _BYTE,
                "ins": _list(_BUS, 1, 64),
            },
            True,
        ),
        *_group(
            "hardware",
            "hw.led.matrix",
            {"mpc": _int(1, 18), "panels": _list(_PANEL, 1, 18)},
            True,
        ),
        Setting("hw.com", "hardware", _list(_COLOR_ORDER, 0, 10), True),
        *_group(
            "hardware",
            "hw.btn",
            {"pull": _flag, "tt": _BYTE, "ins": _list(_BUTTON, 0, 32)},
            True,
        ),
        *_group("hardware", "hw.ir", {"pin": _PIN, "type": _BYTE, "sel": _flag}, True),
        *_group("hardware", "hw.relay", {"pin": _PIN, "rev": _flag, "odrain": _flag}, True),
        Setting("hw.baud", "hardware", _int(96, 15000), True),
        Setting("hw.if.spi-pin", "hardware", _spi_pins, True),
    ]
)
_BY_PATH: Final = {setting.path: setting for setting in ALLOWLIST}
_MATRIX: Final = ("hw.led.matrix.mpc", "hw.led.matrix.panels")

# Sent on every POST, because the firmware resets them when absent.
COMPENSATION: Final = (
    "hw.led.rgbwm",
    "hw.led.fps",
    "light.gc.val",
    "light.gc.bri",
    "light.gc.col",
)

# Never written: confirmed limits (DEC-045), the confirmed exclusions of ISSUE-348-DEC-002
# and technical defaults. I2C pins are left out because a configured pin makes every later
# restore refuse the controller, which would block recovery.
# Reported by these fixed names only, never by a key below them.
NEVER_WRITTEN: Final = (
    "nw",
    "ap",
    "wifi",
    "eth",
    "ota",
    "um",
    "dmx",
    "id.mdns",
    "id.inv",
    "if.mqtt",
    "if.hue",
    "if.va",
    "if.live",
    "if.nodes",
    "if.sync.port0",
    "if.sync.port1",
    "if.sync.espnow",
    "hw.btn.mqtt",
    "hw.if.i2c-pin",
)
_OTHER_NAMES: Final = ("rev", "vid", "sv", "rb", "hw.led.total", "hw.btn.max", "hw.led.matrix")


def _known_parents() -> frozenset[str]:
    parents: set[str] = set()
    for path in [*_BY_PATH, *NEVER_WRITTEN, *_OTHER_NAMES]:
        parts = path.split(".")
        parents.update(".".join(parts[:end]) for end in range(1, len(parts)))
    return frozenset(parents)


_PARENTS: Final = _known_parents()


# -------------------------------------------------------------------- helpers


def get(document: object, path: str) -> object:
    for key in path.split("."):
        if not isinstance(document, dict) or key not in document:
            return MISSING
        document = document[key]
    return document


def _put(document: Json, path: str, value: object) -> None:
    *parents, last = path.split(".")
    for key in parents:
        child = document.setdefault(key, {})
        assert isinstance(child, dict)
        document = child
    document[last] = value  # type: ignore[assignment]


def same(left: object, right: object) -> bool:
    """Exact equality, with tolerance for floating-point round trips."""
    if isinstance(left, dict) or isinstance(right, dict):
        return (
            isinstance(left, dict)
            and isinstance(right, dict)
            and set(left) == set(right)
            and all(same(left[key], right[key]) for key in left)
        )
    if isinstance(left, list) or isinstance(right, list):
        return (
            isinstance(left, list)
            and isinstance(right, list)
            and len(left) == len(right)
            and all(same(a, b) for a, b in zip(left, right, strict=True))
        )
    if isinstance(left, float) or isinstance(right, float):
        return (
            isinstance(left, int | float)
            and isinstance(right, int | float)
            and math.isclose(left, right, rel_tol=1e-5, abs_tol=1e-6)
        )
    if isinstance(left, str) or isinstance(right, str):
        return type(left) is type(right) and left == right
    return left == right


def _buttons(value: object, arch: str | None) -> object:
    """Both reviewed versions drop a button without a valid pin when loading the list."""
    if not isinstance(value, list):
        return value
    kept = []
    for item in value:
        pin = item.get("pin") if isinstance(item, dict) else None
        unused = isinstance(pin, list) and len(pin) == 1 and type(pin[0]) is int and pin[0] < 0
        analog = arch == "esp8266" and isinstance(item, dict) and item.get("type") in (7, 8)
        if not unused or analog:
            kept.append(item)
    return kept


def value_of(configuration: object, setting: Setting, arch: str | None) -> object:
    """The sanitized value of one setting, MISSING when absent or not of the expected shape."""
    raw = get(configuration, setting.path)
    if raw is MISSING:
        return MISSING
    value = setting.rule(raw)
    if setting.path == "hw.btn.ins" and value is not MISSING:
        value = _buttons(value, arch)
    return value


# -------------------------------------------------------------------- refusals


def check_source(version: str, configuration: object) -> Json:
    """Refusals that need the stored backup only (before any device I/O)."""
    if version not in REVIEWED_VERSIONS:
        raise _refuse(
            "UNSUPPORTED_CAPABILITY",
            "The backup is from a firmware version whose configuration behavior was not "
            "reviewed; only 16.0.1 and 16.1.0 are supported.",
        )
    if not isinstance(configuration, dict) or not is_complete(configuration):
        raise _refuse("VALIDATION_ERROR", "This backup holds no complete configuration.")
    return configuration


def check_target(version: str, configuration: object) -> Json:
    """Refusals that depend on the target: version, completeness and POST side effects."""
    if version not in REVIEWED_VERSIONS:
        raise _refuse(
            "UNSUPPORTED_CAPABILITY",
            "The controller runs a firmware version whose configuration behavior was not "
            "reviewed; only 16.0.1 and 16.1.0 are supported.",
        )
    incomplete = _refuse(
        "INVALID_RESPONSE",
        "The controller's configuration was not read completely; nothing can be preserved safely.",
    )
    if not isinstance(configuration, dict) or not is_complete(configuration):
        raise incomplete
    if not isinstance(configuration.get("nw"), dict):
        raise incomplete
    for path in COMPENSATION:
        if value_of(configuration, _BY_PATH[path], None) is MISSING:
            # gc values outside the firmware's range cannot be sent back unchanged.
            raise incomplete
    remotes = get(configuration, "nw.linked_remote")
    # An empty entry (left by an upgrade) is no remote: the firmware only matches entries of
    # 12 characters, so clearing it loses nothing.
    if remotes is not MISSING and (
        not isinstance(remotes, list) or any(entry != "" for entry in remotes)
    ):
        raise _refuse(
            "UNSUPPORTED_CAPABILITY",
            "The controller has linked ESP-NOW remotes, which any configuration write "
            "clears. To restore, remove them on the WLED Wi-Fi settings page and add them "
            "again afterwards.",
        )
    i2c = _I2C_PINS(get(configuration, "hw.if.i2c-pin"))
    spi = _list(_PIN, 3, 3)(get(configuration, "hw.if.spi-pin"))
    if not isinstance(i2c, list) or not isinstance(spi, list):
        raise incomplete
    if any(pin >= 0 for pin in i2c):
        raise _refuse(
            "UNSUPPORTED_CAPABILITY",
            "The controller has I2C pins configured, which a configuration write can clear; "
            "restore is not possible.",
        )
    mosi, sclk, _miso = spi
    if any(pin >= 0 for pin in spi) and not (mosi >= 0 and sclk >= 0):
        raise _refuse(
            "UNSUPPORTED_CAPABILITY",
            "The controller has an incomplete SPI pin set, which a configuration write "
            "clears; restore is not possible.",
        )
    return configuration


def check_chip(source_arch: str | None, target_arch: str | None) -> None:
    if not source_arch or not target_arch or source_arch != target_arch:
        raise _refuse(
            "UNSUPPORTED_CAPABILITY",
            "Hardware settings need the same reported chip type on the backup and the controller.",
        )


# -------------------------------------------------------------------- plan


@dataclass(frozen=True)
class Change:
    path: str
    previous: JsonValue
    value: JsonValue
    section: str

    @property
    def needs_reboot(self) -> bool:
        return self.path.startswith("hw.") or self.path == "if.sync.send.en"

    def data(self) -> Json:
        return {
            "path": self.path,
            "from": self.previous,
            "to": self.value,
            "section": self.section,
            "needs_reboot": self.needs_reboot,
        }


@dataclass(frozen=True)
class ConfigPlan:
    changes: list[Change]
    not_restored: list[dict[str, str]]
    # None when there is nothing to change: then nothing is sent at all.
    payload: Json | None
    warnings: list[str] = field(default_factory=list)

    @property
    def reboot_required(self) -> bool:
        return any(change.needs_reboot for change in self.changes)

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(change.path for change in self.changes)

    def preset_references(self) -> set[int]:
        """Preset IDs the changed settings point at (0 means none)."""
        found: list[object] = []
        for change in self.changes:
            value = change.value
            if change.path in ("def.ps", "light.nl.macro", "timers.cntdwn.macro"):
                found.append(value)
            elif change.path == "timers.ins" and isinstance(value, list):
                found.extend(item.get("macro") for item in value if isinstance(item, dict))
            elif change.path == "hw.btn.ins" and isinstance(value, list):
                for item in value:
                    macros = item.get("macros") if isinstance(item, dict) else None
                    if isinstance(macros, list):
                        found.extend(macros)
        return {item for item in found if type(item) is int and item > 0}


def report_name(path: str) -> str:
    """A fixed name for a differing path; never a key taken from backup or device."""
    for prefix in NEVER_WRITTEN:
        if path == prefix or path.startswith(f"{prefix}."):
            return prefix
    if path in _BY_PATH or path in _OTHER_NAMES:
        return path
    parts = path.split(".")[:-1]
    while parts and ".".join(parts) not in _PARENTS:
        parts.pop()
    return ".".join([*parts, "*"])


def differences(left: object, right: object, prefix: str = "") -> list[str]:
    """Differing paths; objects are compared key by key, lists as a whole."""
    if isinstance(left, dict) and isinstance(right, dict):
        found: list[str] = []
        for key in sorted({*left, *right}):
            found.extend(
                differences(
                    left.get(key, MISSING),
                    right.get(key, MISSING),
                    f"{prefix}.{key}" if prefix else key,
                )
            )
        return found
    return [] if same(left, right) else [prefix]


def _reason(path: str, source: Json, target: Json, hardware: bool) -> str:
    name = report_name(path)
    if name in NEVER_WRITTEN or path.rsplit(".", 1)[-1] in ("psk", "pskl"):
        return "never_written"
    if path == "hw.com":
        if not hardware:
            return "hardware_not_requested"
        return "cannot_replace"
    if path == "hw.led.matrix" or path.startswith("hw.led.matrix."):
        if get(source, "hw.led.matrix") is MISSING:
            return "cannot_replace"
        return "not_supported" if hardware else "hardware_not_requested"
    setting = _BY_PATH.get(path)
    if setting is None:
        return "not_supported"
    if setting.hardware and not hardware:
        return "hardware_not_requested"
    if get(target, path) is MISSING:
        return "absent_on_target"
    return "not_supported"


def _size(payload: Json) -> int:
    return len(json.dumps(payload, separators=(",", ":")).encode("utf-8"))


def has_i2c_pins(configuration: Json) -> bool:
    pins = _I2C_PINS(get(configuration, "hw.if.i2c-pin"))
    return isinstance(pins, list) and any(pin >= 0 for pin in pins)


def plan(source: Json, target: Json, *, hardware: bool, arch: str | None) -> ConfigPlan:
    """Compare backup and target and build the allowlisted payload.

    ``source`` and ``target`` passed ``check_source`` and ``check_target``; with
    ``hardware`` the chip types were already compared.
    """
    changes: list[Change] = []
    values: dict[str, object] = {}  # sanitized backup values that may be written
    for setting in ALLOWLIST:
        if setting.hardware and not hardware:
            continue
        wanted = value_of(source, setting, arch)
        if wanted is MISSING:
            continue
        current = value_of(target, setting, arch)
        if current is MISSING:
            # A matrix may be enabled on a target without one; everything else that the
            # target does not report (or reports in another shape) cannot be verified.
            if not (setting.path in _MATRIX and get(target, "hw.led.matrix") is MISSING):
                continue
            current = None
        if setting.path == "hw.com" and (current != [] or wanted == []):
            continue  # the firmware appends; a list in use cannot be replaced
        if (
            setting.path == "timers.ins"
            and not (arch or "").lower().startswith("esp32")  # also "ESP32-S3", "ESP32-C3"
            and isinstance(wanted, list)
            and len(wanted) > ESP8266_MAX_TIMERS
        ):
            continue  # the firmware would silently drop entries
        values[setting.path] = wanted
        if not same(wanted, current):
            raw = get(target, setting.path)
            changes.append(
                Change(
                    setting.path,
                    None if raw is MISSING else current,  # type: ignore[arg-type]
                    wanted,  # type: ignore[arg-type]
                    setting.section,
                )
            )

    planned = {change.path for change in changes}
    # The matrix is one unit: present without panels, the firmware clears the panel list.
    if planned & set(_MATRIX) and not all(path in values for path in _MATRIX):
        changes = [change for change in changes if change.path not in _MATRIX]
        planned -= set(_MATRIX)

    not_restored: dict[str, str] = {}
    for path in differences(source, target):
        if path in planned or any(item.startswith(f"{path}.") for item in planned):
            continue
        if path == "hw.led.total" and "hw.led.ins" in planned:
            continue  # derived from the LED outputs
        not_restored.setdefault(report_name(path), _reason(path, source, target, hardware))

    payload: Json | None = None
    if changes:
        payload = {}
        for path in COMPENSATION:
            setting = _BY_PATH[path]
            value = values.get(path, MISSING)
            if value is MISSING:
                value = value_of(target, setting, arch)
            _put(payload, path, value)
        for change in changes:
            _put(payload, change.path, change.value)
        if planned & set(_MATRIX):
            for path in _MATRIX:
                _put(payload, path, values[path])
        if _size(payload) > MAX_PAYLOAD_BYTES:
            raise _refuse(
                "VALIDATION_ERROR",
                f"The configuration write would exceed {MAX_PAYLOAD_BYTES} bytes.",
            )
        # The same limit applies to writing the previous values back.
        reverse: Json = dict(json.loads(json.dumps(payload)))
        for change in changes:
            if change.previous is not None:
                _put(reverse, change.path, change.previous)
        if _size(reverse) > MAX_PAYLOAD_BYTES:
            raise _refuse(
                "VALIDATION_ERROR",
                "Writing the controller's current values back would exceed "
                f"{MAX_PAYLOAD_BYTES} bytes, so this restore could not be undone.",
            )
    return ConfigPlan(
        changes,
        [{"path": path, "reason": reason} for path, reason in sorted(not_restored.items())],
        payload,
    )


def _leaves(document: Json, prefix: str = "") -> list[tuple[str, JsonValue]]:
    found: list[tuple[str, JsonValue]] = []
    for key, value in document.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            found.extend(_leaves(value, path))
        else:
            found.append((path, value))
    return found


def _includes(sent: object, observed: object) -> bool:
    """Every sent value is observed; a list entry may carry additional keys."""
    if isinstance(sent, dict):
        return isinstance(observed, dict) and all(
            key in observed and _includes(value, observed[key]) for key, value in sent.items()
        )
    if isinstance(sent, list):
        return (
            isinstance(observed, list)
            and len(sent) == len(observed)
            and all(_includes(a, b) for a, b in zip(sent, observed, strict=True))
        )
    return same(sent, observed)


def mismatches(payload: Json, observed: object, arch: str | None) -> list[str]:
    """Sent paths the readback does not show."""
    found = []
    for path, value in _leaves(payload):
        actual = get(observed, path)
        if path == "hw.btn.ins":
            actual = _buttons(actual, arch)
        if actual is MISSING or not _includes(value, actual):
            found.append(path)
    return found


def _comparable(configuration: object, arch: str | None) -> object:
    """Without the entries the firmware drops by itself: unused buttons, empty remotes."""
    if not isinstance(configuration, dict):
        return configuration
    result = dict(configuration)
    hw, nw = result.get("hw"), result.get("nw")
    if isinstance(hw, dict) and isinstance(hw.get("btn"), dict) and "ins" in hw["btn"]:
        result["hw"] = {**hw, "btn": {**hw["btn"], "ins": _buttons(hw["btn"]["ins"], arch)}}
    if isinstance(nw, dict) and isinstance(nw.get("linked_remote"), list):
        remotes = [entry for entry in nw["linked_remote"] if entry != ""]
        result["nw"] = {**nw, "linked_remote": remotes}
    return result


def unexpected_changes(before: Json, after: object, payload: Json, arch: str | None) -> list[str]:
    """Fixed names of everything outside the payload that differs from ``before``."""
    sent = {path for path, _value in _leaves(payload)}
    found: set[str] = set()
    for path in differences(_comparable(before, arch), _comparable(after, arch)):
        if path in sent or any(item.startswith(f"{path}.") for item in sent):
            continue
        if path == "hw.led.total" and "hw.led.ins" in sent:
            continue
        found.add(report_name(path))
    return sorted(found)


def network_outputs(payload: Json) -> bool:
    """Whether the LED outputs sent include network (virtual) buses."""
    outputs = get(payload, "hw.led.ins")
    return isinstance(outputs, list) and any(
        isinstance(item, dict) and type(item.get("type")) is int and 80 <= item["type"] < 96
        for item in outputs
    )
