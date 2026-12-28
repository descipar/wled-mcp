"""Controller backup files (issue #347): format 1, strict parser and store.

Layout: ``<data_dir>/controller-backups/<device_id>/<backup_id>.json``, separate from the
preset snapshots. Path, symlink, permission and durable-create rules are those of the
snapshot store. No device I/O. Backup content never appears in logs or error messages.
Contract: docs/contract/controller-backup.md.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import secrets
import stat
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from wled_mcp.backups import DEVICE_ID_RE, SnapshotStore, promote_file
from wled_mcp.bundles import BundleEntry, parse_entries, parse_names
from wled_mcp.capabilities import parse_matrix
from wled_mcp.client import ClientFailure
from wled_mcp.models import ErrorCode

LOGGER = logging.getLogger("wled_mcp.backups")

FORMAT: Final = "wled-mcp.controller-backup"
FORMAT_VERSION: Final = 1
MAX_BACKUP_BYTES: Final = 4 * 1024 * 1024
MAX_DIRECTORY_ENTRIES: Final = 10_000
MAX_TEXT: Final = 128
ID_ATTEMPTS: Final = 5

BACKUP_ID_RE: Final = re.compile(r"^c-(\d{8}T\d{6}Z)-[0-9a-f]{12}$")
FILE_NAME_RE: Final = re.compile(r"^(c-\d{8}T\d{6}Z-[0-9a-f]{12})\.json$")
TIMESTAMP_RE: Final = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
ENVELOPE_KEYS: Final = frozenset(
    {
        "format",
        "format_version",
        "backup_id",
        "device_id",
        "created_at",
        "firmware",
        "capabilities",
        "catalog",
        "presets",
        "configuration",
    }
)

_RECONCILE: Final = "Nothing was read from or written to a device."
_SYMLINK_WARNING: Final = (
    "The controller backup directory is a symbolic link and is not followed; existing "
    "backups are not listed. Point data_dir at the real directory."
)


def _fail(code: ErrorCode, message: str) -> ClientFailure:
    return ClientFailure(code, message, reconciliation=_RECONCILE)


def _invalid(message: str) -> ClientFailure:
    return _fail("VALIDATION_ERROR", message)


def _storage_failed() -> ClientFailure:
    return _fail("BACKUP_FAILED", "The controller backup storage could not be used.")


@dataclass(frozen=True)
class BackupContent:
    """What one controller reported; ``presets`` is None only for a file without presets."""

    firmware_version: str
    arch: str | None
    led_count: int | None
    max_segments: int | None
    matrix: tuple[int, int] | None
    effects: dict[int, str]
    palettes: dict[int, str]
    presets: tuple[BundleEntry, ...] | None
    configuration: dict[str, JsonValue] | None = None


@dataclass(frozen=True)
class ControllerBackup:
    backup_id: str
    device_id: str
    created_at: str
    content: BackupContent


@dataclass(frozen=True)
class BackupSummary:
    """Metadata only; safe to return to a client."""

    backup_id: str
    device_id: str
    created_at: str
    firmware_version: str
    arch: str | None
    preset_count: int
    has_configuration: bool

    def data(self) -> dict[str, JsonValue]:
        return dict(vars(self))


@dataclass(frozen=True)
class Saved:
    backup_id: str
    pruned: int
    warnings: tuple[str, ...]


def _summary(backup: ControllerBackup) -> BackupSummary:
    content = backup.content
    return BackupSummary(
        backup.backup_id,
        backup.device_id,
        backup.created_at,
        content.firmware_version,
        content.arch,
        len(content.presets or ()),
        content.configuration is not None,
    )


# ------------------------------------------------------------------------- format


def serialize(backup: ControllerBackup) -> bytes:
    content = backup.content
    matrix = content.matrix
    document: dict[str, JsonValue] = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "backup_id": backup.backup_id,
        "device_id": backup.device_id,
        "created_at": backup.created_at,
        "firmware": {"version": content.firmware_version, "arch": content.arch},
        "capabilities": {
            "led_count": content.led_count,
            "max_segments": content.max_segments,
            "matrix": None if matrix is None else {"w": matrix[0], "h": matrix[1]},
        },
        "catalog": {
            "effects": {str(key): name for key, name in content.effects.items()},
            "palettes": {str(key): name for key, name in content.palettes.items()},
        },
        "presets": None
        if content.presets is None
        else [
            {
                "source_id": entry.source_id,
                "name": entry.name,
                "type": entry.type,
                "preset": entry.preset,
            }
            for entry in content.presets
        ],
        "configuration": content.configuration,
    }
    try:
        text = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        body = text.encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        raise _fail(
            "INVALID_RESPONSE", "The controller data cannot be stored as strict JSON."
        ) from None
    if len(body) > MAX_BACKUP_BYTES:
        raise _invalid(f"The backup would exceed {MAX_BACKUP_BYTES} bytes.")
    return body


def _unique(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


def _object(value: object, keys: set[str]) -> dict[str, JsonValue]:
    if not isinstance(value, dict) or set(value) != keys:
        raise _invalid("Backup file has missing or unknown keys.")
    return value


def _count(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or not 0 <= value <= 1_000_000:
        raise _invalid("Backup capabilities are malformed.")
    return value


def parse_backup(raw: bytes, device_id: str, backup_id: str) -> ControllerBackup:
    """Strictly validate one format-1 file against the requested device and ID."""
    if len(raw) > MAX_BACKUP_BYTES:
        raise _invalid("Backup file exceeds the size limit.")
    try:
        document = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique,
            parse_constant=_finite,
            parse_float=_finite,
        )
    except (ValueError, RecursionError):
        raise _invalid("Backup file is not valid strict JSON.") from None
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise _invalid("The file is not a controller backup.")
    version = document.get("format_version")
    if type(version) is not int or version != FORMAT_VERSION:
        raise _invalid(
            f"Unsupported backup format version; this server reads version {FORMAT_VERSION}."
        )
    document = _object(document, set(ENVELOPE_KEYS))
    if document["backup_id"] != backup_id or document["device_id"] != device_id:
        raise _invalid("Backup file does not match the requested controller and backup ID.")
    created = document["created_at"]
    match = BACKUP_ID_RE.match(backup_id)
    if (
        not isinstance(created, str)
        or not TIMESTAMP_RE.match(created)
        or match is None
        or match.group(1) != created.translate(str.maketrans("", "", "-:"))
    ):
        raise _invalid("Backup timestamp is malformed.")
    firmware = _object(document["firmware"], {"version", "arch"})
    fw_version, arch = firmware["version"], firmware["arch"]
    if not isinstance(fw_version, str) or not 0 < len(fw_version) <= MAX_TEXT:
        raise _invalid("Backup firmware version is malformed.")
    if arch is not None and not (isinstance(arch, str) and len(arch) <= MAX_TEXT):
        raise _invalid("Backup chip type is malformed.")
    caps = _object(document["capabilities"], {"led_count", "max_segments", "matrix"})
    matrix = parse_matrix(caps["matrix"])
    if caps["matrix"] is not None and matrix is None:
        raise _invalid("Backup matrix size is malformed.")
    catalog = _object(document["catalog"], {"effects", "palettes"})
    configuration = document["configuration"]
    if configuration is not None and not isinstance(configuration, dict):
        raise _invalid("Backup configuration must be an object or null.")
    try:
        effects = parse_names(catalog["effects"], "catalog.effects")
        palettes = parse_names(catalog["palettes"], "catalog.palettes")
        presets = None if document["presets"] is None else parse_entries(document["presets"])
    except ClientFailure:
        # The shared parser names bundle fields and may echo file text; use a fixed message.
        raise _invalid("Backup catalog or preset entries are malformed.") from None
    content = BackupContent(
        fw_version,
        arch,
        _count(caps["led_count"]),
        _count(caps["max_segments"]),
        matrix,
        effects,
        palettes,
        presets,
        configuration,
    )
    return ControllerBackup(backup_id, device_id, created, content)


# -------------------------------------------------------------------------- store


def _is_directory(path: Path) -> bool:
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except OSError:
        return False


class ControllerBackupStore:
    """Writes of one device are serialized by the caller's device lock."""

    def __init__(
        self, directory: Path, retain_per_device: int, now: Callable[[], datetime] | None = None
    ) -> None:
        self.directory = directory
        self.retain_per_device = retain_per_device
        self._now = now if now is not None else (lambda: datetime.now(UTC))
        self._held: Counter[tuple[str, str]] = Counter()

    @staticmethod
    def check_ids(device_id: str, backup_id: str | None = None) -> None:
        if not DEVICE_ID_RE.match(device_id):
            raise _invalid("Device ID is not a valid configured identifier.")
        if backup_id is not None and not BACKUP_ID_RE.match(backup_id):
            raise _invalid("Backup ID is malformed.")

    @contextmanager
    def holding(self, device_id: str, backup_id: str) -> Iterator[None]:
        """Keep a backup a running restore uses from retention pruning."""
        key = (device_id, backup_id)
        self._held[key] += 1
        try:
            yield
        finally:
            self._held[key] -= 1

    def load(self, device_id: str, backup_id: str) -> ControllerBackup:
        self.check_ids(device_id, backup_id)
        device_dir = self.directory / device_id
        path = device_dir / f"{backup_id}.json"
        missing = _invalid("No backup with this ID exists for the controller.")
        unreadable = _invalid("Backup is not a readable regular file.")
        if not _is_directory(self.directory) or not _is_directory(device_dir):
            raise missing
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                raise unreadable
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            fd = os.open(path, flags)
        except FileNotFoundError:
            raise missing from None
        except OSError:
            raise unreadable from None
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise unreadable
            with os.fdopen(fd, "rb", closefd=False) as handle:
                raw = handle.read(MAX_BACKUP_BYTES + 1)
        except OSError:
            raise _storage_failed() from None
        finally:
            os.close(fd)
        return parse_backup(raw, device_id, backup_id)

    def _names(self, directory: Path, warnings: list[str]) -> list[str]:
        names: list[str] = []
        try:
            with os.scandir(directory) as entries:
                for count, entry in enumerate(entries):
                    if count >= MAX_DIRECTORY_ENTRIES:
                        warnings.append("Backup directory scan limit reached; listing is partial.")
                        break
                    names.append(entry.name)
        except OSError:
            raise _storage_failed() from None
        return names

    def list_backups(
        self, device_id: str | None = None
    ) -> tuple[list[BackupSummary], int, list[str]]:
        """Valid backups newest first, the number of invalid files and warnings."""
        if device_id is not None:
            self.check_ids(device_id)
        warnings: list[str] = []
        if self.directory.is_symlink():
            return [], 0, [_SYMLINK_WARNING]
        if not _is_directory(self.directory):
            return [], 0, []
        devices = [device_id] if device_id is not None else self._names(self.directory, warnings)
        found: list[BackupSummary] = []
        invalid = 0
        for device in devices:
            device_dir = self.directory / device
            if not DEVICE_ID_RE.match(device) or not _is_directory(device_dir):
                continue
            for name in self._names(device_dir, warnings):
                match = FILE_NAME_RE.match(name)
                if match is None:
                    continue
                try:
                    found.append(_summary(self.load(device, match.group(1))))
                except ClientFailure:
                    invalid += 1
        found.sort(key=lambda item: (item.created_at, item.backup_id), reverse=True)
        if invalid:
            warnings.append(f"{invalid} invalid backup file(s) ignored and left untouched.")
        return found, invalid, warnings

    def _new_identity(self) -> tuple[str, str]:
        created = self._now().astimezone(UTC).replace(microsecond=0)
        stamp = created.strftime("%Y%m%dT%H%M%SZ")
        return f"c-{stamp}-{secrets.token_hex(6)}", created.strftime("%Y-%m-%dT%H:%M:%SZ")

    def check_size(self, device_id: str, content: BackupContent) -> None:
        """Dry run: the same serialization and size check, without any file."""
        backup_id, created_at = self._new_identity()
        serialize(ControllerBackup(backup_id, device_id, created_at, content))

    def save(self, device_id: str, content: BackupContent) -> Saved:
        """Durably store one backup, then prune; call inside the device lock."""
        self.check_ids(device_id)
        device_dir = self.directory / device_id
        try:
            for directory in (self.directory, device_dir):
                created_directory = False
                try:
                    directory.mkdir(mode=0o700)
                    created_directory = True
                except FileExistsError:
                    pass
                if not _is_directory(directory):
                    raise _storage_failed()
                if created_directory:
                    SnapshotStore._fsync_directory(directory.parent)
            for _ in range(ID_ATTEMPTS):
                backup_id, created_at = self._new_identity()
                body = serialize(ControllerBackup(backup_id, device_id, created_at, content))
                check = partial(parse_backup, device_id=device_id, backup_id=backup_id)
                if promote_file(device_dir, backup_id, body, check, SnapshotStore._fsync_directory):
                    break
            else:
                raise _storage_failed()
        except OSError:
            LOGGER.warning("controller backup store failure device=%s", device_id)
            raise _storage_failed() from None
        pruned, warnings = self._prune(device_id, backup_id)
        return Saved(backup_id, pruned, warnings)

    def _prune(self, device_id: str, keep: str) -> tuple[int, tuple[str, ...]]:
        """Remove the oldest valid backups of this device beyond retention; warn on failure."""
        try:
            listed, _invalid_count, warnings = self.list_backups(device_id)
            excess = len(listed) - self.retain_per_device
            removed = 0
            for item in reversed(listed):
                if excess <= 0:
                    break
                if item.backup_id == keep or self._held[(device_id, item.backup_id)] > 0:
                    continue
                path = self.directory / device_id / f"{item.backup_id}.json"
                try:
                    if not stat.S_ISREG(path.lstat().st_mode):
                        continue
                    path.unlink()
                except OSError:
                    warnings.append("Retention pruning could not remove an old backup.")
                    continue
                removed += 1
                excess -= 1
            return removed, tuple(warnings)
        except Exception as error:
            LOGGER.warning(
                "controller backup prune failure device=%s class=%s",
                device_id,
                type(error).__name__,
            )
            return 0, ("Retention pruning was skipped; the new backup is intact.",)
