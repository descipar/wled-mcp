"""Advisory write warnings (#335). Fixed texts, built only from data the caller already read.

They never refuse, confirm or change a write and echo no device-supplied value. See
docs/contract/write-warnings.md (WARN-01 to WARN-05).
"""

from typing import Final

from pydantic import JsonValue

SYNC_SEND_WARNING: Final = (
    "UDP sync send is enabled on this device, so this change may also be applied to other "
    "WLED controllers."
)
BOOT_PRESET_WARNING: Final = (
    "This preset is the configured boot preset. After the delete it cannot be applied at boot "
    "(depending on the firmware release, the setting stays pointing at the empty ID or is "
    "cleared). Restoring the snapshot writes only the preset, never the boot setting."
)


def sync_send_enabled(state: JsonValue) -> bool:
    """``udpn.send`` is boolean true and ``udpn.sgrp`` is not the integer 0 (no send group)."""
    udpn = state.get("udpn") if isinstance(state, dict) else None
    if not isinstance(udpn, dict) or udpn.get("send") is not True:
        return False
    group = udpn.get("sgrp")
    return not (type(group) is int and group == 0)


def is_boot_preset(info: JsonValue, preset_id: int) -> bool:
    """``leds.bootps`` is an integer equal to ``preset_id`` (0 means no boot preset)."""
    leds = info.get("leds") if isinstance(info, dict) else None
    boot = leds.get("bootps") if isinstance(leds, dict) else None
    return type(boot) is int and boot == preset_id
