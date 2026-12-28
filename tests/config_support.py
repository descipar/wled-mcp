"""Synthetic ``/json/cfg`` and the firmware's partial-write behavior (issue #348). No network.

Models only the facts of docs/SOURCES.md "Issue #348 WLED configuration evidence": the
merge of present keys, the resets of absent ``rgbwm``, ``fps`` and gamma values, the
appended color order map, the cleared linked remotes, lists replaced as a whole, the panel
list cleared by a matrix without panels, cleared I2C and incomplete SPI pins, and buttons
without a pin dropped. It is not evidence about real hardware.
"""

from __future__ import annotations

import copy
from typing import Any


def make_config(**sections: Any) -> dict[str, Any]:
    """A complete synthetic configuration; all addresses and names are made up."""
    config: dict[str, Any] = {
        "rev": [1, 0],
        "vid": 2605010,
        "id": {"mdns": "synthetic", "name": "Synthetic", "inv": "Light", "sui": False},
        "nw": {
            "espnow": False,
            "linked_remote": [],
            "ins": [{"ssid": "synthetic-ssid", "pskl": 8, "bssid": "", "ip": [192, 0, 2, 10]}],
            "dns": [192, 0, 2, 1],
        },
        "ap": {"ssid": "synthetic-ap", "pskl": 8, "chan": 1, "hide": 0, "behav": 0},
        "wifi": {"sleep": False, "phy": False, "txpwr": 78},
        "hw": {
            "led": {
                "total": 30,
                "maxpwr": 850,
                "cct": False,
                "cr": False,
                "ic": False,
                "cb": 0,
                "fps": 42,
                "rgbwm": 255,
                "ins": [bus(0, 30)],
            },
            "com": [],
            "btn": {
                "max": 4,
                "pull": True,
                "ins": [{"type": 2, "pin": [0], "macros": [0, 0, 0]}],
                "tt": 32,
                "mqtt": False,
            },
            "ir": {"pin": -1, "type": 0, "sel": True},
            "relay": {"pin": -1, "rev": False, "odrain": False},
            "baud": 1152,
            "if": {"i2c-pin": [-1, -1], "spi-pin": [-1, -1, -1]},
        },
        "light": {
            "scale-bri": 100,
            "pal-mode": 0,
            "aseg": False,
            "gc": {"bri": 1.0, "col": 2.2, "val": 2.2},
            "tr": {"dur": 7, "rpc": 5, "hrp": False},
            "nl": {"mode": 1, "dur": 60, "tbri": 0, "macro": 0},
        },
        "def": {"ps": 0, "on": True, "bri": 128},
        "if": {
            "sync": {
                "port0": 21324,
                "port1": 65506,
                "espnow": False,
                "recv": {
                    "bri": True,
                    "col": True,
                    "fx": True,
                    "pal": True,
                    "grp": 1,
                    "seg": False,
                    "sb": False,
                },
                "send": {
                    "en": False,
                    "dir": True,
                    "btn": False,
                    "va": False,
                    "hue": True,
                    "grp": 1,
                    "ret": 0,
                },
            },
            "nodes": {"list": True, "bcast": True},
            "live": {"en": True, "port": 5568, "timeout": 25},
            "va": {"alexa": False, "macros": [0, 0], "p": 0},
            "mqtt": {"en": False, "broker": "broker.invalid", "user": "synthetic-user"},
            "hue": {"en": False, "ip": [192, 0, 2, 2]},
            "ntp": {
                "en": False,
                "host": "0.wled.pool.ntp.org",
                "tz": 0,
                "offset": 0,
                "ampm": False,
                "ln": 0.0,
                "lt": 0.0,
            },
        },
        "ol": {
            "clock": 0,
            "cntdwn": False,
            "min": 0,
            "max": 29,
            "o12pix": 0,
            "o5m": False,
            "osec": False,
            "osb": False,
        },
        "timers": {"cntdwn": {"goal": [20, 1, 1, 0, 0, 0], "macro": 0}, "ins": []},
        "ota": {"lock": False, "lock-wifi": False, "pskl": 8, "aota": False},
        "um": {"synthetic_usermod": {"token": "synthetic-token"}},
    }
    config.update(copy.deepcopy(sections))
    return config


def bus(start: int, length: int, pin: int = 16, **extra: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "start": start,
        "len": length,
        "pin": [pin],
        "order": 0,
        "rev": False,
        "skip": 0,
        "type": 22,
        "ref": False,
        "rgbwm": 0,
        "freq": 0,
        "maxpwr": 850,
        "ledma": 55,
        "drv": 0,
        "text": "",
    }
    entry.update(extra)
    return entry


def panel(**extra: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "b": False,
        "r": False,
        "v": False,
        "s": False,
        "x": 0,
        "y": 0,
        "h": 8,
        "w": 8,
    }
    entry.update(extra)
    return entry


def _merge(target: dict[str, Any], patch: dict[str, Any]) -> None:
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = copy.deepcopy(value)


def drop_unused_buttons(config: dict[str, Any]) -> None:
    """Done when a button list is loaded: from a POST that carries one, or at boot."""
    buttons = config["hw"]["btn"]
    buttons["ins"] = [entry for entry in buttons["ins"] if entry["pin"][0] >= 0]


def apply_config(config: dict[str, Any], document: dict[str, Any]) -> None:
    """What one ``POST /json/cfg`` does to the running configuration."""
    led_patch = document.get("hw", {}).get("led", {})
    hw = config["hw"]
    matrix = led_patch.get("matrix")
    if matrix is not None:  # present: 2D on, the panel list is rebuilt from the request
        hw["led"]["matrix"] = {"mpc": matrix.get("mpc", 1), "panels": matrix.get("panels", [])}
    color_map = document.get("hw", {}).get("com")
    rest = copy.deepcopy(document)
    rest.get("hw", {}).pop("com", None)
    rest.get("hw", {}).get("led", {}).pop("matrix", None)
    for key in ("rb", "sv", "pin"):
        rest.pop(key, None)
    _merge(config, rest)
    if color_map is not None:
        hw["com"] = hw["com"] + copy.deepcopy(color_map)  # appended, never replaced
    # Reset when absent.
    hw["led"]["rgbwm"] = led_patch.get("rgbwm", 255)
    hw["led"]["fps"] = led_patch.get("fps", 42)
    gamma = config["light"]["gc"]
    sent = document.get("light", {}).get("gc", {})
    gamma["bri"] = sent.get("bri", 1.0)
    gamma["col"] = sent.get("col", gamma["val"])
    # Cleared by every configuration document.
    config["nw"]["linked_remote"] = copy.deepcopy(document.get("nw", {}).get("linked_remote", []))
    if any(pin >= 0 for pin in hw["if"]["i2c-pin"]) and "i2c-pin" not in document.get("hw", {}).get(
        "if", {}
    ):
        hw["if"]["i2c-pin"] = [-1, -1]
    mosi, sclk, _miso = hw["if"]["spi-pin"]
    if not (mosi >= 0 and sclk >= 0):
        hw["if"]["spi-pin"] = [-1, -1, -1]
    if "ins" in document.get("hw", {}).get("btn", {}):
        drop_unused_buttons(config)
    if "ins" in led_patch:
        hw["led"]["total"] = sum(entry["len"] for entry in hw["led"]["ins"])
