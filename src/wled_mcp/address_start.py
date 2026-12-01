"""Start without an inventory file (issue #307, ISSUE-307-DEC-001/-002, ADDR-01 to ADDR-08).

Contract: docs/contract/address-start.md. A serve start has three forms: ``--config`` (the
TOML file, unchanged), one operator-fixed ``--controller-address`` and a bare start (no file
and no address: an empty inventory). Nothing here contacts a device, resolves a name or
echoes a rejected value; the address is read once and is never a tool parameter.
"""

import hashlib
import os
import re
import stat
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit

from pydantic import ValidationError

from wled_mcp.access import ProfileName
from wled_mcp.config import (
    ConfigurationError,
    Device,
    InventoryConfig,
    StartupConfig,
    access_policy,
    load_config,
    parse_tool_groups_option,
)

ADDRESS_OPTION = "--controller-address"
ADDRESS_ENV = "WLED_MCP_CONTROLLER_ADDRESS"
CONFIG_ENV = "WLED_MCP_CONFIG"
DATA_ENV = "WLED_MCP_DATA_DIR"
DEVICE_NAME = "WLED controller"
APP_DIR = "wled-mcp"
# host (at most 253) + ":" + port (at most 5), with a little slack; longer is never valid.
_MAX_ADDRESS = 260
_FORBIDDEN = re.compile(r"[\s\x00-\x1f\x7f/?#@\\%\[\]]|[^\x00-\x7f]")
_DEFAULT_PORT = 80
# A port is plain decimal without a leading zero (the same rule as ``wled_add_device``): the
# inventory validator would accept ``:080`` and store it literally as an alias of port 80.
_PORT = re.compile(r"[1-9][0-9]{0,4}", re.ASCII)
_MAX_ID = 64
_HASH_CHARS = 8

CONFLICT_MESSAGE = (
    "A controller address cannot be combined with a configuration file: use "
    f"--config ({CONFIG_ENV}) or {ADDRESS_OPTION} ({ADDRESS_ENV}), not both."
)
NO_DEFAULT_DIR_MESSAGE = (
    "The default data directory could not be determined or created; pass --data-dir "
    f"(or {DATA_ENV}) with an absolute path of an existing directory."
)
EXPOSED_DIR_ADVISORY = (
    "Notice: the default data directory already existed and is accessible to other users "
    "(group or other permission bits are set), so snapshots and stored definitions may be "
    "readable by them. Restrict it (for example chmod 700) or pass --data-dir."
)
BARE_ADVISORY = (
    "Notice: no inventory file and no controller address; the inventory is empty. Pass "
    f"{ADDRESS_OPTION} or --config to serve a controller."
)


def _invalid(source: str) -> ConfigurationError:
    return ConfigurationError(
        f"{source}: expected host[:port], an IPv4 address or DNS name over HTTP (no scheme, "
        "credentials, path, query, IPv6 address or whitespace)."
    )


def device_id_for(host: str, port: int | None) -> str:
    """``wled-<host slug>[-<port>]``, shortened with a hash suffix to 64 characters (ADDR-04)."""
    slug = re.sub(r"[^a-z0-9]+", "-", host.lower()).strip("-")
    identifier = f"wled-{slug}"
    if port is not None and port != _DEFAULT_PORT:
        identifier += f"-{port}"
    if len(identifier) <= _MAX_ID:
        return identifier
    suffix = hashlib.sha256(identifier.encode("ascii")).hexdigest()[:_HASH_CHARS]
    head = identifier[: _MAX_ID - _HASH_CHARS - 1].rstrip("-")
    return f"{head}-{suffix}"


def parse_controller_address(value: str, source: str) -> Device:
    """The startup entry of ``host[:port]``; raises ``ConfigurationError`` naming ``source`` only.

    The value is checked with the inventory's own URL rules on ``http://<value>`` (so the
    numeric-last-label rule keeps ``127.1`` or ``2130706433`` out); no network rule is added,
    the operator chooses the target as in the file. No lookup is made.
    """
    if not value or len(value) > _MAX_ADDRESS or _FORBIDDEN.search(value) or "://" in value:
        raise _invalid(source)
    if value.count(":") > 1:
        raise _invalid(source)
    host_part, colon, port_text = value.partition(":")
    if colon and (not host_part or not _PORT.fullmatch(port_text)):
        raise _invalid(source)  # empty, non-numeric or zero-padded port
    url = f"http://{value}"
    try:
        # Placeholder ID: only the URL rules matter here; the final ID needs the parsed host.
        probe = Device(id="wled-probe", name=DEVICE_NAME, base_url=url)
        parts = urlsplit(probe.base_url)
        host, port = parts.hostname, parts.port
    except (ValidationError, ValueError):
        raise _invalid(source) from None
    if not host:
        raise _invalid(source)
    return Device(id=device_id_for(host, port), name=DEVICE_NAME, base_url=probe.base_url)


def default_data_dir(environ: Mapping[str, str], platform: str, home: str) -> PurePath | None:
    """Per-user default data directory of a start without a file (D3), or None.

    Pure over ``environ``, the ``sys.platform`` string and the home directory text, so every
    platform's rule is testable on any OS. Linux (and other POSIX): ``$XDG_DATA_HOME/wled-mcp``
    when that variable is an absolute path, else ``<home>/.local/share/wled-mcp``. macOS:
    ``<home>/Library/Application Support/wled-mcp``. Windows: ``%LOCALAPPDATA%\\wled-mcp``
    when absolute. None means the location cannot be determined.
    """
    if platform == "win32":
        local = environ.get("LOCALAPPDATA", "")
        base = PureWindowsPath(local) if local else None
        return base / APP_DIR if base is not None and base.is_absolute() else None
    root = PurePosixPath(home) if home else None
    if root is None or not root.is_absolute():
        return None
    if platform == "darwin":
        return root / "Library" / "Application Support" / APP_DIR
    xdg = environ.get("XDG_DATA_HOME", "")
    if xdg and PurePosixPath(xdg).is_absolute():
        return PurePosixPath(xdg) / APP_DIR
    return root / ".local" / "share" / APP_DIR


def _home(environ: Mapping[str, str]) -> str:
    home = environ.get("HOME", "")
    if home:
        return home
    try:
        return str(Path.home())
    except (RuntimeError, OSError):
        return ""


def _exposed(path: Path) -> bool:
    """True when a POSIX directory has group or other permission bits (never on Windows)."""
    if os.name == "nt":
        return False
    try:
        return bool(stat.S_IMODE(path.stat().st_mode) & 0o077)
    except OSError:
        return False


def ensure_data_dir(config: StartupConfig) -> StartupConfig:
    """Create the default data directory (leaf mode 0700, parents allowed); no-op otherwise.

    Runs after every other startup check so a failed start creates nothing. An existing
    directory is used as it is: its permissions are never changed (the user may have shared it
    on purpose), but one that other users can access is flagged in ``data_dir_exposed`` so the
    caller prints one advisory (POSIX mode bits only; Windows ACLs are not inspected). An
    existing non-directory or any creation failure is a startup error that points to
    ``--data-dir``.
    """
    if not config.create_data_dir:
        return config
    path = config.data_dir
    exposed = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            exposed = _exposed(path)
        else:
            if os.name != "nt":
                path.chmod(stat.S_IRWXU)  # the umask must not widen or narrow the leaf
        if not path.is_dir():
            raise ConfigurationError(NO_DEFAULT_DIR_MESSAGE)
        return replace(
            config, data_dir=path.resolve(), create_data_dir=False, data_dir_exposed=exposed
        )
    except (OSError, ValueError):
        raise ConfigurationError(NO_DEFAULT_DIR_MESSAGE) from None


def load_startup(
    config_path: str | None,
    data_dir: str | None,
    controller_address: str | None,
    environ: Mapping[str, str] | None = None,
    profile: ProfileName | None = None,
    tool_groups: str | None = None,
) -> StartupConfig:
    """Resolve the start form (ADDR-01 to ADDR-07) and validate it without any network access.

    Options win over environment variables. A configuration file together with an address is
    a usage error; with a file, ``load_config`` runs exactly as before (``--data-dir`` stays
    required). Without a file the per-user default data directory is used when none is given
    (resolved here, created later by :func:`ensure_data_dir`).
    """
    env = os.environ if environ is None else environ
    # An explicit option is always a file request (an empty one is refused by ``load_config``
    # as before #307); only an empty environment variable counts as unset.
    raw_config = config_path if config_path is not None else (env.get(CONFIG_ENV) or None)
    if controller_address is not None:
        raw_address: str | None = controller_address
        source = ADDRESS_OPTION
    else:
        raw_address = env.get(ADDRESS_ENV) or None  # an empty variable counts as unset
        source = ADDRESS_ENV
    if raw_config is not None and raw_address is not None:
        raise ConfigurationError(CONFLICT_MESSAGE)
    if raw_config is not None:
        return load_config(config_path, data_dir, env, profile, tool_groups)
    entry = None if raw_address is None else parse_controller_address(raw_address, source)
    option_groups = None if tool_groups is None else parse_tool_groups_option(tool_groups)
    # An explicit option is always checked (an empty one is relative); an empty variable is unset.
    raw_data = data_dir if data_dir is not None else (env.get(DATA_ENV) or None)
    create = raw_data is None
    if raw_data is not None:
        data = Path(raw_data)
        if not data.is_absolute():
            raise ConfigurationError("The data directory path must be absolute.")
        try:
            if not data.is_dir():
                raise ConfigurationError(
                    "The data directory must already exist and be a directory."
                )
            data = data.resolve()
        except OSError:
            raise ConfigurationError(
                "The data directory must already exist and be a directory."
            ) from None
    else:
        default = default_data_dir(env, sys.platform, _home(env))
        if default is None:
            raise ConfigurationError(NO_DEFAULT_DIR_MESSAGE)
        data = Path(str(default))
    inventory = InventoryConfig(schema_version=1, devices=[] if entry is None else [entry])
    return StartupConfig(
        config_path=None,
        data_dir=data,
        devices=tuple(inventory.devices),
        http=inventory.http,
        backups=inventory.backups,
        access=access_policy(inventory, profile, option_groups),
        inventory_source="none" if entry is None else "address",
        create_data_dir=create,
    )
