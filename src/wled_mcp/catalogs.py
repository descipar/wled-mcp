"""Effect/palette catalogs: ID-preserving reads, optional fxdata, cache and name resolver.

A catalog ID is the array index of the device list (`/json/eff`, `/json/pal`); lists
are never compacted. Unavailable effect slots are serialized by the baseline firmware
(profile 0: v0.15.1 source, observed on 16.0.1) as the literal name "RSVD" and are
flagged as placeholders. `/json/fxdata`
is optional metadata: a raw string per effect, never a source of names.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

import anyio
from pydantic import JsonValue

from wled_mcp.client import PALX_MAX_PAGES, ClientFailure, Deadline, Endpoint
from wled_mcp.effect_metadata import parse_fxdata
from wled_mcp.readmodels import Collector, InfoIdentity, as_dict, opt_int, read_identity

if TYPE_CHECKING:
    from wled_mcp.resources import OperationContext

Kind = Literal["effects", "palettes"]
PLACEHOLDER_NAME = "RSVD"  # pinned source: FX.cpp `_data_RESERVED`
MAX_CANDIDATES = 10


@dataclass
class Clock:
    """Injectable time source so cache behavior is testable without sleeping."""

    monotonic: Callable[[], float] = time.monotonic
    now: Callable[[], datetime] = lambda: datetime.now(UTC)


@dataclass(frozen=True)
class CatalogEntry:
    names: tuple[str, ...]
    fxdata: tuple[str, ...] | None
    metadata_reason: str | None  # None when available (or not applicable)
    identity: InfoIdentity
    fetched_monotonic: float
    fetched_at: datetime
    warnings: tuple[str, ...]


class CatalogCache:
    """Per (device_id, kind) entries; TTL 0 disables storage. Never holds state/info."""

    def __init__(self, ttl_seconds: int, clock: Clock | None = None) -> None:
        self.ttl_seconds = ttl_seconds
        self.clock = clock if clock is not None else Clock()
        self._entries: dict[tuple[str, Kind], CatalogEntry] = {}
        self._colors: dict[str, ColorsEntry] = {}

    def get(self, key: tuple[str, Kind]) -> CatalogEntry | None:
        """A live entry only; an expired one is removed and never served."""
        entry = self._entries.get(key)
        if entry is None:
            return None
        if self.age(entry) >= self.ttl_seconds:
            del self._entries[key]
            return None
        return entry

    def put(self, key: tuple[str, Kind], entry: CatalogEntry) -> None:
        if self.ttl_seconds > 0:
            self._entries[key] = entry

    def drop(self, key: tuple[str, Kind]) -> None:
        self._entries.pop(key, None)

    def age(self, entry: CatalogEntry) -> float:
        return max(0.0, self.clock.monotonic() - entry.fetched_monotonic)

    def get_colors(self, device_id: str) -> ColorsEntry | None:
        entry = self._colors.get(device_id)
        if entry is None:
            return None
        if max(0.0, self.clock.monotonic() - entry.fetched_monotonic) >= self.ttl_seconds:
            del self._colors[device_id]
            return None
        return entry

    def put_colors(self, device_id: str, entry: ColorsEntry) -> None:
        if self.ttl_seconds > 0:
            self._colors[device_id] = entry

    def drop_colors(self, device_id: str) -> None:
        self._colors.pop(device_id, None)

    def __len__(self) -> int:
        return len(self._entries)


@dataclass(frozen=True)
class ColorsEntry:
    """Cached /json/palx result (READ-PAL-03): one unit per device, own key, same TTL."""

    colors: dict[int, tuple[JsonValue, ...]]
    identity: InfoIdentity
    fetched_monotonic: float
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class PaletteColors:
    """Outcome of an opt-in colour read; `colors` is empty unless status is available."""

    status: Literal["available", "unavailable"]
    reason: str | None
    source: Literal["device", "cache"] | None
    colors: dict[int, tuple[JsonValue, ...]]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class CatalogView:
    entry: CatalogEntry
    source: Literal["device", "cache"]
    age_seconds: float
    refreshed: bool
    warnings: tuple[str, ...]


class AmbiguousName(ClientFailure):
    """AMBIGUOUS_NAME with bounded (id, name) candidates for the envelope data."""

    def __init__(self, candidates: list[JsonValue], total: int) -> None:
        super().__init__(
            "AMBIGUOUS_NAME", f"Name matches {total} catalog entries; choose an ID instead."
        )
        self.candidates = candidates
        self.total = total


class UnknownName(ClientFailure):
    """No match; substring suggestions are diagnostic only, never automatically applied."""

    def __init__(self, kind: Kind, candidates: list[JsonValue], total: int) -> None:
        super().__init__("VALIDATION_ERROR", f"No {kind[:-1]} matches the requested name.")
        self.candidates = candidates
        self.total = total


def _count_warning(kind: Kind, listed: int, info: dict[str, JsonValue]) -> str | None:
    key = "fxcount" if kind == "effects" else "palcount"
    reported = opt_int(info, key, "", Collector())
    if reported is None or reported == listed:
        return None
    suffix = " Custom palettes are not part of /json/pal." if kind == "palettes" else ""
    return (
        f"Device reports {reported} {kind} but the catalog lists {listed}; "
        f"IDs are kept as listed.{suffix}"
    )


async def _fetch(
    ctx: OperationContext,
    cache: CatalogCache,
    kind: Kind,
    identity: InfoIdentity,
    info: dict[str, JsonValue],
) -> CatalogEntry:
    endpoint = Endpoint.EFFECTS if kind == "effects" else Endpoint.PALETTES
    value = await ctx.read(endpoint)
    if not isinstance(value, list) or not all(isinstance(n, str) for n in value):
        raise ClientFailure("INVALID_RESPONSE", f"Device returned a malformed {endpoint.label}.")
    names = tuple(n for n in value if isinstance(n, str))
    warnings: list[str] = []
    fxdata: tuple[str, ...] | None = None
    reason: str | None = None
    if kind == "effects":
        try:
            # Optional metadata gets at most half of the remaining budget so that a
            # hanging /json/fxdata cannot consume the deadline of an otherwise good read.
            remaining = ctx.deadline.remaining()
            optional = Deadline(min(ctx.deadline.expires, anyio.current_time() + remaining / 2))
            raw = await ctx.client.read(ctx.device, Endpoint.FXDATA, optional)
            if not isinstance(raw, list) or not all(isinstance(n, str) for n in raw):
                raise ClientFailure("INVALID_RESPONSE", "Device returned a malformed fxdata.")
            if len(raw) != len(names):
                reason = "length_mismatch"
                warnings.append(
                    "Effect metadata length differs from the effect list; metadata unavailable."
                )
            else:
                fxdata = tuple(n for n in raw if isinstance(n, str))
        except ClientFailure as failure:
            reason = failure.error.code
            warnings.append(
                f"Effect metadata unavailable ({failure.error.code}); names are unaffected."
            )
    mismatch = _count_warning(kind, len(names), info)
    if mismatch:
        warnings.append(mismatch)
    return CatalogEntry(
        names=names,
        fxdata=fxdata,
        metadata_reason=reason,
        identity=identity,
        fetched_monotonic=cache.clock.monotonic(),
        fetched_at=cache.clock.now(),
        warnings=tuple(warnings),
    )


async def load_catalog(
    ctx: OperationContext, cache: CatalogCache, kind: Kind, refresh: bool = False
) -> CatalogView:
    """Fresh /json/info identity read, then cache hit or device read. Raises ClientFailure.

    A hit requires a live entry whose (ver, vid) equals the fresh info; a mismatch drops the
    entry and refetches. No stale fallback: info failure is an error. A failed refresh
    leaves the previous entry untouched.
    """
    raw_info = await ctx.read(Endpoint.INFO)
    identity = read_identity(raw_info)
    key = (ctx.device.id, kind)
    if not refresh:
        entry = cache.get(key)
        if entry is not None:
            if entry.identity == identity:
                return CatalogView(
                    entry, "cache", round(cache.age(entry), 3), False, entry.warnings
                )
            cache.drop(key)
    entry = await _fetch(ctx, cache, kind, identity, as_dict(raw_info))
    cache.put(key, entry)
    return CatalogView(entry, "device", 0.0, refresh, entry.warnings)


def catalog_items(
    entry: CatalogEntry,
    kind: Kind,
    *,
    query: str | None = None,
    two_d: bool | None = None,
    audio_reactive: bool | None = None,
) -> list[JsonValue]:
    items: list[JsonValue] = []
    for index, name in enumerate(entry.names):
        item: dict[str, JsonValue] = {"id": index, "name": name}
        if kind == "effects":
            if name == PLACEHOLDER_NAME:
                continue
            if query is not None and query.casefold() not in name.casefold():
                continue
            flags: dict[str, JsonValue] = {}
            if entry.fxdata is not None:
                parsed, warnings = parse_fxdata(entry.fxdata[index])
                item["metadata"] = {
                    "fxdata": entry.fxdata[index],
                    "parsed": parsed,
                    "warnings": [warning for warning in warnings],
                }
                raw_flags = parsed["flags"]
                assert isinstance(raw_flags, dict)
                flags = raw_flags
            if any(
                wanted is not None and flags.get(key) is not wanted
                for key, wanted in (("two_d", two_d), ("audio_reactive", audio_reactive))
            ):
                continue
        items.append(item)
    return items


def resolve_name(entry: CatalogEntry, kind: Kind, query: str) -> int:
    """Shared catalog resolver: exact, then unique case-folded trimmed match.

    Placeholders are never matched; there is no fuzzy matching. Raises AmbiguousName with
    bounded candidates or VALIDATION_ERROR when nothing matches.
    """
    candidates = [
        (index, name)
        for index, name in enumerate(entry.names)
        if not (kind == "effects" and name == PLACEHOLDER_NAME)
    ]
    if not query.strip():
        raise ClientFailure("VALIDATION_ERROR", f"A {kind[:-1]} name must not be blank.")
    for matches in (
        [c for c in candidates if c[1] == query],
        [c for c in candidates if c[1].strip().casefold() == query.strip().casefold()],
    ):
        if len(matches) == 1:
            return matches[0][0]
        if len(matches) > 1:
            raise AmbiguousName(
                [{"id": i, "name": n} for i, n in matches[:MAX_CANDIDATES]], len(matches)
            )
    suggestions = [c for c in candidates if query.strip().casefold() in c[1].casefold()]
    raise UnknownName(
        kind, [{"id": i, "name": n} for i, n in suggestions[:MAX_CANDIDATES]], len(suggestions)
    )


# --------------------------------------------------------------------- palette colours

PALX_PAGE_SIZE = 8  # palettes per /json/palx page (firmware constant)
MAX_STOPS = 18  # stops kept per palette; the firmware gradient maximum (READ-PAL-02)
COLOR_SLOTS = ("r", "c1", "c2", "c3")  # firmware references: random and colour slots 1-3


class _Malformed(Exception):
    pass


def _byte(value: object) -> int:
    if type(value) is not int or not 0 <= value <= 255:
        raise _Malformed
    return value


def _stop(raw: object) -> JsonValue:
    if isinstance(raw, str):
        if raw not in COLOR_SLOTS:
            raise _Malformed
        return {"slot": raw}
    if isinstance(raw, list) and len(raw) == 4:
        return {
            "position": _byte(raw[0]),
            "rgb": [_byte(raw[1]), _byte(raw[2]), _byte(raw[3])],
        }
    raise _Malformed


def _parse_page(page: JsonValue, names: int) -> tuple[dict[int, tuple[JsonValue, ...]], bool, bool]:
    """(colours by ID, stops truncated, unknown IDs seen) for one validated page object."""
    assert isinstance(page, dict)
    palettes = page["p"]
    assert isinstance(palettes, dict)
    found: dict[int, tuple[JsonValue, ...]] = {}
    truncated = foreign = False
    for key, raw in palettes.items():
        if not key.isdecimal() or not isinstance(raw, list):
            raise _Malformed
        stops = [_stop(item) for item in raw]  # validate every stop, keep the first MAX_STOPS
        index = int(key)
        if index >= names:
            foreign = True
            continue
        truncated = truncated or len(stops) > MAX_STOPS
        found[index] = tuple(stops[:MAX_STOPS])
    return found, truncated, foreign


async def _read_palx(
    ctx: OperationContext, names: int
) -> tuple[dict[int, tuple[JsonValue, ...]], list[str]]:
    """All needed pages or nothing: raises _Malformed or ClientFailure, never partial data."""
    needed = (names + PALX_PAGE_SIZE - 1) // PALX_PAGE_SIZE
    colors: dict[int, tuple[JsonValue, ...]] = {}
    warnings: list[str] = []
    truncated = foreign = False
    last = 0  # highest page index to read; refined by the first page's `m`
    page = 0
    while page <= last:
        value = await ctx.read(Endpoint.PALX, page)
        assert isinstance(value, dict)
        if page == 0:
            highest = value["m"]
            assert isinstance(highest, int)
            if highest < 0:
                raise _Malformed
            last = min(highest, needed - 1, PALX_MAX_PAGES - 1)
            if min(highest, needed - 1) > PALX_MAX_PAGES - 1:
                warnings.append(
                    f"Palette colours are limited to the first {PALX_MAX_PAGES} pages "
                    f"({PALX_MAX_PAGES * PALX_PAGE_SIZE} palettes)."
                )
        found, cut, other = _parse_page(value, names)
        colors.update(found)
        truncated, foreign = truncated or cut, foreign or other
        page += 1
    if truncated:
        warnings.append(f"Palette colours are limited to {MAX_STOPS} stops per palette.")
    if foreign:
        warnings.append("Palette colours contain IDs outside the palette list; they were ignored.")
    return colors, warnings


async def load_palette_colors(
    ctx: OperationContext, cache: CatalogCache, view: CatalogView, refresh: bool = False
) -> PaletteColors:
    """Opt-in colours for the loaded palette names. Never raises for a palx problem.

    A cache hit needs the same (ver, vid) as the fresh info read behind `view`; failures
    are not cached and never yield partial colours (READ-PAL-03/04).
    """
    device_id, identity = ctx.device.id, view.entry.identity
    if not refresh:
        hit = cache.get_colors(device_id)
        if hit is not None:
            if hit.identity == identity:
                return PaletteColors("available", None, "cache", hit.colors, hit.warnings)
            cache.drop_colors(device_id)
    try:
        colors, warnings = await _read_palx(ctx, len(view.entry.names))
    except _Malformed:
        return _colors_unavailable(
            "palx_malformed", "The controller returned malformed /json/palx data."
        )
    except ClientFailure as failure:
        if failure.http_status == 404:
            return _colors_unavailable(
                "palx_unsupported",
                "Firmware without /json/palx; update to WLED 16.0.0 or later.",
            )
        if failure.http_status == 503:
            return _colors_unavailable(
                "palx_busy", "The controller was busy (HTTP 503) reading /json/palx; retry later."
            )
        if failure.error.code == "INVALID_RESPONSE":
            return _colors_unavailable(
                "palx_malformed", "The controller returned malformed /json/palx data."
            )
        return _colors_unavailable(
            failure.error.code.lower(), f"Reading /json/palx failed ({failure.error.code})."
        )
    missing = len(view.entry.names) - len(colors)
    if missing > 0 and not any("limited to the first" in w for w in warnings):
        warnings.append(
            f"{missing} palettes have no colour data on the controller (for example custom "
            "palettes it does not list in /json/palx)."
        )
    entry = ColorsEntry(colors, identity, cache.clock.monotonic(), tuple(warnings))
    cache.put_colors(device_id, entry)
    return PaletteColors("available", None, "device", colors, entry.warnings)


def _colors_unavailable(reason: str, message: str) -> PaletteColors:
    return PaletteColors(
        "unavailable", reason, None, {}, (f"{message} Palette names remain available.",)
    )
