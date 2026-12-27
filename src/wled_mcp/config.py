"""Validated, immutable inventory; startup never probes configured controllers."""

import hashlib
import ipaddress
import os
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from wled_mcp.access import (
    ALL_GROUPS,
    GROUP_ALL,
    TOOL_GROUPS,
    AccessPolicy,
    ClassName,
    ProfileName,
    ToolClass,
    parse_group_names,
)
from wled_mcp.discovery_caps import MAX_RANGES, address_allowed, check_ranges

# ASCII DNS names; labels may contain interior "_" (DHCP-derived names) or "-", but each
# label is 1-63 characters and starts and ends with a letter or digit (ISSUE-61-DEC-002).
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,251}[A-Za-z0-9])?")
_HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9])?")
# WHATWG "ends in a number": such a host is read as an IPv4 address, so it must be a
# canonical dotted quad; resolvers would otherwise map 1.2.3, 0x7f.1 or 2130706433 to a
# different address (ISSUE-74-DEC-002).
_NUMERIC_LABEL = re.compile(r"[0-9]+|0[xX][0-9a-fA-F]*")
_DEVICE_FIELDS = ("id", "name", "base_url", "mac", "max_class")
_MAX_LOCATORS = 5
_ACCESS_ORDER = 1_000_000  # access locators sort after every device entry
_RANGE_MARK = "ranges rejected at "
_GROUP_MARK = "groups rejected at "
_GROUP_NAMES = ", ".join((*TOOL_GROUPS, GROUP_ALL))
_MAX_GROUP_ITEMS = 16
_DISCOVERY_ORDER = 2_000_000  # discovery locators sort after the access locators
_MAC_PLAIN = re.compile(r"[0-9A-Fa-f]{12}", re.ASCII)
_MAC_COLONS = re.compile(r"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}", re.ASCII)
SCHEMA_VERSION = 1


class ConfigurationError(ValueError):
    """A safe message suitable for startup diagnostics."""


def normalize_mac(value: object) -> str:
    """12 lowercase hex digits from the plain or the colon-separated form (any case).

    The value is never echoed in the error (it is an identifier of a device).
    """
    if isinstance(value, str) and (_MAC_PLAIN.fullmatch(value) or _MAC_COLONS.fullmatch(value)):
        return value.replace(":", "").lower()
    raise ValueError("Invalid MAC address")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Device(StrictModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    name: str = Field(min_length=1, max_length=128)
    base_url: str
    # Optional controller MAC (12 lowercase hex), written by wled_add_device (#203); used
    # to recognize a known controller at a new address. Not unique-checked at startup.
    mac: str | None = Field(default=None, pattern=r"^[0-9a-f]{12}$")
    # Optional ceiling for what may be done to this device (issue #20); absent = no cap.
    max_class: ClassName | None = None

    @field_validator("mac", mode="before")
    @classmethod
    def normalized_mac(cls, value: object) -> object:
        return None if value is None else normalize_mac(value)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        if not value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("Invalid device name")
        return value

    @field_validator("base_url")
    @classmethod
    def valid_root(cls, value: str) -> str:
        if len(value) > 2048 or any(c.isspace() or ord(c) < 32 for c in value):
            raise ValueError("Invalid device URL")
        if any(c in value for c in ("?", "#", "\\", "%")):
            raise ValueError("Invalid device URL")
        parts = urlsplit(value)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.netloc
            or parts.username is not None
            or parts.password is not None
            or parts.path not in {"", "/"}
            or not parts.hostname
            or parts.netloc.endswith(":")
        ):
            raise ValueError("Expected a credential-free HTTP(S) root URL")
        host = parts.hostname
        if ":" in host:
            ipaddress.IPv6Address(host)
        elif _NUMERIC_LABEL.fullmatch(host.rsplit(".", 1)[-1]):
            try:
                ipaddress.IPv4Address(host)
            except ValueError:
                raise ValueError("Invalid host") from None
        elif not _HOST.fullmatch(host) or not all(
            _HOST_LABEL.fullmatch(label) for label in host.split(".")
        ):
            raise ValueError("Invalid host")
        if parts.port is not None and not 1 <= parts.port <= 65535:
            raise ValueError("Invalid port")
        return value.rstrip("/")


class HTTPSettings(StrictModel):
    connect_timeout_seconds: float = Field(default=3, ge=0.05, le=30, allow_inf_nan=False)
    operation_timeout_seconds: float = Field(default=10, ge=0.05, le=120, allow_inf_nan=False)
    read_retries: int = Field(default=1, ge=0, le=1)
    max_request_bytes: int = Field(default=65536, ge=128, le=1048576)
    max_response_bytes: int = Field(default=2097152, ge=128, le=8388608)
    catalog_cache_seconds: int = Field(default=300, ge=0, le=86400)


class BackupSettings(StrictModel):
    retain_per_device: int = Field(default=20, ge=1, le=1000)


class FeatureSettings(StrictModel):
    raw_state_patch: bool = False

    @field_validator("raw_state_patch")
    @classmethod
    def disabled(cls, value: bool) -> bool:
        if value:
            raise ValueError("Raw state patch is not supported")
        return value


class AccessSettings(StrictModel):
    """Deployment access profile (issue #20); the default keeps every tool."""

    profile: ProfileName = "full"
    # Tool groups (#236): None means every group. Names are validated by position only.
    tool_groups: list[str] | None = Field(default=None, max_length=_MAX_GROUP_ITEMS)

    @field_validator("tool_groups")
    @classmethod
    def known_groups(cls, groups: list[str] | None) -> list[str] | None:
        if groups is None:
            return None
        if not groups:
            raise ValueError("Empty tool group list")
        valid = {*TOOL_GROUPS, GROUP_ALL}
        rejected = [str(index) for index, name in enumerate(groups) if name not in valid]
        if rejected:
            # Positions only, never values; _locators turns them into locators.
            raise ValueError(_GROUP_MARK + ",".join(rejected))
        return groups


class DiscoverySettings(StrictModel):
    """Stored discovery ranges (#202): checked against the shared hard caps at startup."""

    ranges: list[str] = Field(default=[], max_length=MAX_RANGES)
    # The local address mDNS listens on (#222); None: the OS multicast source address.
    interface: str | None = None

    @field_validator("interface")
    @classmethod
    def private_interface(cls, value: str | None) -> str | None:
        # The error never carries the value (only its location is reported).
        if value is not None and not address_allowed(ipaddress.IPv4Address(value)):
            raise ValueError("Invalid interface address")
        return value

    @field_validator("ranges")
    @classmethod
    def within_caps(cls, ranges: list[str]) -> list[str]:
        rejected = check_ranges(ranges)
        if rejected:
            # Positions only, never values; _locators turns them into locators.
            raise ValueError(_RANGE_MARK + ",".join(str(index) for index, _ in rejected))
        return ranges


class InventoryConfig(StrictModel):
    schema_version: int
    devices: list[Device] = Field(max_length=256)
    http: HTTPSettings = HTTPSettings()
    backups: BackupSettings = BackupSettings()
    features: FeatureSettings = FeatureSettings()
    access: AccessSettings = AccessSettings()
    discovery: DiscoverySettings = DiscoverySettings()

    @field_validator("schema_version")
    @classmethod
    def version_one(cls, value: int) -> int:
        if value != SCHEMA_VERSION:
            raise ValueError("Unsupported schema version")
        return value

    @field_validator("devices")
    @classmethod
    def unique_ids(cls, devices: list[Device]) -> list[Device]:
        if len({device.id for device in devices}) != len(devices):
            raise ValueError("Duplicate device IDs")
        return devices


InventorySource = Literal["file", "address", "none"]


@dataclass(frozen=True)
class StartupConfig:
    # None: the server started without an inventory file (``inventory_source`` address or
    # none, ISSUE-307-DEC-001); nothing can then be written back to a file.
    config_path: Path | None
    data_dir: Path
    devices: tuple[Device, ...] = ()
    http: HTTPSettings = HTTPSettings()
    backups: BackupSettings = BackupSettings()
    access: AccessPolicy = AccessPolicy()
    # SHA-256 of the file bytes loaded at startup: the inventory writer's baseline for
    # detecting a hand edit (issue #201, TP-201-3). None: no baseline, always a conflict.
    config_sha256: str | None = None
    # Stored ``[discovery].ranges`` (validated against the shared hard caps); the live
    # value is ``Resources.discovery_ranges``.
    discovery_ranges: tuple[str, ...] = ()
    # ``[discovery].interface``; fixed at startup, an in-process reload does not change it.
    discovery_interface: str | None = None
    # Where the inventory came from: the TOML file, one startup address, or nothing.
    inventory_source: InventorySource = "file"
    # True when ``data_dir`` is the per-user default of a start without a file and still has
    # to be created (``address_start.ensure_data_dir``, after all other validation).
    create_data_dir: bool = False
    # True when the per-user default directory pre-existed with group or other permission bits
    # (set by ``ensure_data_dir``; the CLI prints one advisory, permissions stay unchanged).
    data_dir_exposed: bool = False


def parse_tool_groups_option(value: str) -> list[str]:
    """Names of the serve option ``--tool-groups`` (comma list); invalid input is refused.

    Raises ``ConfigurationError`` naming the position, never the value.
    """
    names = value.split(",")
    valid = {*TOOL_GROUPS, GROUP_ALL}
    for position, name in enumerate(names, start=1):
        if name.strip() not in valid:
            kind = "empty item" if not name.strip() else "unknown group"
            raise ConfigurationError(
                f"--tool-groups: {kind} at position {position} (valid: {_GROUP_NAMES})."
            )
    return [name.strip() for name in names]


def access_policy(
    inventory: InventoryConfig,
    profile: ProfileName | None = None,
    tool_groups: Sequence[str] | None = None,
) -> AccessPolicy:
    """Policy from a validated document; an explicit option (the CLI) wins over the file."""
    caps = {
        device.id: ToolClass(device.max_class)
        for device in inventory.devices
        if device.max_class is not None
    }
    chosen = inventory.access.profile if profile is None else profile
    names = tool_groups if tool_groups is not None else inventory.access.tool_groups
    groups = ALL_GROUPS if names is None else parse_group_names(names)
    return AccessPolicy(chosen, caps, groups)


def access_configured(inventory: InventoryConfig) -> bool:
    """True when the document sets any access setting (an ``[access]`` table or a cap)."""
    return "access" in inventory.model_fields_set or any(
        "max_class" in device.model_fields_set for device in inventory.devices
    )


def access_facts(inventory: InventoryConfig) -> dict[str, str | int] | None:
    """Configured access facts for ``config validate`` and ``doctor``; None when unset.

    Reports the file's profile ("as configured"); a serve ``--profile`` overrides it.
    """
    if not access_configured(inventory):
        return None
    facts: dict[str, str | int] = {
        "profile": inventory.access.profile,
        "capped_devices": sum(device.max_class is not None for device in inventory.devices),
    }
    if inventory.access.tool_groups is not None:
        facts["tool_groups"] = ",".join(sorted(parse_group_names(inventory.access.tool_groups)))
    return facts


def access_line(facts: Mapping[str, str | int]) -> str:
    line = (
        "Access (as configured; a serve --profile overrides it): "
        f"profile {facts['profile']}, {facts['capped_devices']} device(s) with a maximum class."
    )
    if "tool_groups" in facts:
        line += (
            f" Tool groups (as configured; a serve --tool-groups overrides it): "
            f"{facts['tool_groups']}."
        )
    return line


MAX_CONFIG_BYTES = 65536
_GENERIC_INVALID = (
    "Invalid inventory configuration{located}: check schema version, unique device "
    "IDs, credential-free HTTP(S) root URLs and supported settings."
)


def validate_document(content: bytes) -> InventoryConfig:
    """Validate complete configuration bytes exactly as startup does (issue #16, TD-16-4).

    Shared by ``load_config``, ``wled-mcp config validate``/``add-device`` and
    ``doctor``: the same 64 KiB bound, schema-version naming and positional, value-free
    messages. Never reads or writes a file.
    """
    if len(content) > MAX_CONFIG_BYTES:
        raise ConfigurationError("Configuration exceeds the 64 KiB limit.")
    try:
        parsed = tomllib.loads(content.decode("utf-8"))
        _check_schema_version(parsed.get("schema_version"))
        return InventoryConfig.model_validate(parsed)
    except (ValueError, UnicodeError, ValidationError, RecursionError) as exc:
        if isinstance(exc, ConfigurationError):
            raise
        located = _locators(exc) if isinstance(exc, ValidationError) else ""
        raise ConfigurationError(_GENERIC_INVALID.format(located=located)) from None


def load_config(
    config_path: str | None,
    data_dir: str | None,
    environ: Mapping[str, str] | None = None,
    profile: ProfileName | None = None,
    tool_groups: str | None = None,
) -> StartupConfig:
    """Validate the entire configuration before creating any device request.

    ``profile`` is the serve option ``--profile``; it overrides ``[access] profile``
    (precedence: option, file, ``full``). ``tool_groups`` is the serve option
    ``--tool-groups`` (comma list), with the same precedence (option, file, ``all``).
    """
    env = os.environ if environ is None else environ
    raw_config = config_path if config_path is not None else env.get("WLED_MCP_CONFIG")
    raw_data = data_dir if data_dir is not None else env.get("WLED_MCP_DATA_DIR")
    if not raw_config or not raw_data:
        raise ConfigurationError(
            "Both --config and --data-dir paths are required "
            "(or their WLED_MCP environment variables)."
        )
    try:
        config, data = Path(raw_config), Path(raw_data)
        if not config.is_absolute() or not data.is_absolute():
            raise ConfigurationError("Configuration and data directory paths must be absolute.")
        if not data.is_dir():
            raise ConfigurationError("The data directory must already exist and be a directory.")
        with config.open("rb") as stream:
            content = stream.read(MAX_CONFIG_BYTES + 1)
    except (OSError, ValueError) as exc:
        if isinstance(exc, ConfigurationError):
            raise
        raise ConfigurationError(_GENERIC_INVALID.format(located="")) from None
    option_groups = None if tool_groups is None else parse_tool_groups_option(tool_groups)
    validated = validate_document(content)
    return StartupConfig(
        config.resolve(),
        data.resolve(),
        tuple(validated.devices),
        validated.http,
        validated.backups,
        access_policy(validated, profile, option_groups),
        hashlib.sha256(content).hexdigest(),
        tuple(validated.discovery.ranges),
        validated.discovery.interface,
    )


def _check_schema_version(version: object) -> None:
    """Name an unsupported integer ``schema_version`` (issue #21, TD-21-5).

    Only an integer from 0 to 9999 is echoed (as for snapshots); any other value keeps
    the generic message, which never quotes file content. The file is only read, never
    rewritten.
    """
    if type(version) is not int or version == SCHEMA_VERSION or not 0 <= version <= 9999:
        return
    message = (
        f"Unsupported inventory configuration schema_version {version}; this server reads "
        f"schema_version {SCHEMA_VERSION}."
    )
    if version > SCHEMA_VERSION:
        message += (
            " The file was written for a newer server version; after a downgrade, use the "
            "configuration kept for this version (docs/contract/versioning.md)."
        )
    raise ConfigurationError(message)


def _locators(exc: ValidationError) -> str:
    """Name offending entries from error locations only, never from values or text.

    Device indexes follow the ``[[devices]]`` order; ``access`` entries follow the device
    entries and ``discovery`` entries follow those (range indexes are positions).
    Unknown keys are reported without their name because keys are file content.
    """
    found: set[tuple[int, int, str]] = set()
    for error in exc.errors(include_url=False, include_context=False, include_input=False):
        loc = error["loc"]
        if loc and loc[0] == "discovery":
            if len(loc) == 1:
                text, position = "discovery: invalid", 0
            elif loc[1] == "interface":
                text, position = "discovery.interface: invalid", 0
            elif loc[1] != "ranges":
                text, position = "discovery: unsupported field", 0
            elif len(loc) > 2 and type(loc[2]) is int:  # a non-string entry
                found.add((_DISCOVERY_ORDER, 1 + loc[2], f"discovery.ranges[{loc[2]}]: invalid"))
                continue
            elif _RANGE_MARK in error["msg"]:
                for mark in error["msg"].split(_RANGE_MARK, 1)[1].split(","):
                    if mark.isdigit():
                        text = f"discovery.ranges[{mark}]: invalid"
                        found.add((_DISCOVERY_ORDER, 1 + int(mark), text))
                continue
            else:
                text, position = "discovery.ranges: invalid", 0
            found.add((_DISCOVERY_ORDER, position, text))
            continue
        if loc and loc[0] == "access":
            if len(loc) == 1:
                text = "access: invalid"
            elif loc[1] == "profile":
                text = "access.profile: invalid"
            elif loc[1] == "tool_groups":
                if len(loc) > 2 and type(loc[2]) is int:  # a non-string entry
                    found.add((_ACCESS_ORDER, 1 + loc[2], f"access.tool_groups[{loc[2]}]: invalid"))
                    continue
                if _GROUP_MARK in error["msg"]:
                    for mark in error["msg"].split(_GROUP_MARK, 1)[1].split(","):
                        if mark.isdigit():
                            text = (
                                f"access.tool_groups[{mark}]: unknown group (valid: {_GROUP_NAMES})"
                            )
                            found.add((_ACCESS_ORDER, 1 + int(mark), text))
                    continue
                text = (
                    "access.tool_groups: invalid (expected a non-empty list of at most "
                    f"{_MAX_GROUP_ITEMS} group names: {_GROUP_NAMES})"
                )
            else:
                text = "access: unsupported field"
            found.add((_ACCESS_ORDER, 0, text))
            continue
        if len(loc) < 2 or loc[0] != "devices" or type(loc[1]) is not int:
            continue
        index = loc[1]
        field = loc[2] if len(loc) > 2 else None
        if field is None:
            order, text = -1, f"devices[{index}]: invalid"
        elif field in _DEVICE_FIELDS:
            category = "missing" if error["type"] == "missing" else "invalid"
            order, text = _DEVICE_FIELDS.index(field), f"devices[{index}].{field}: {category}"
        else:
            order, text = len(_DEVICE_FIELDS), f"devices[{index}]: unsupported field"
        found.add((index, order, text))
    if not found:
        return ""
    texts = [text for _, _, text in sorted(found)]
    shown = ", ".join(texts[:_MAX_LOCATORS])
    if len(texts) > _MAX_LOCATORS:
        shown += f" and {len(texts) - _MAX_LOCATORS} more"
    return f" ({shown})"
