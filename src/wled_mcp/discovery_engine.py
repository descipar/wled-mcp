"""Shared discovery engine (issue #199; DISC-01 to DISC-05, DISC-12, DISC-13).

Contract: docs/contract/discovery.md (hard caps, known controllers, coverage report) and
DEC-035. One synchronous, standard-library engine finds WLED controllers by

* several mDNS rounds (``_wled._tcp`` plus the ``_http._tcp`` fallback), where every
  answer is verified through ``GET /json/info``, and
* a bounded unicast ``GET /json/info`` probe of caller-supplied RFC 1918 ranges,

merges both by MAC, marks each candidate ``new``, ``known`` or ``address_changed``
against a caller-supplied inventory snapshot (never modified) and returns a coverage
report that says so when it could not look.

mDNS listens on exactly one local RFC 1918 address. Inventory host names are resolved
once per run, within bounds, only to compare addresses; a resolved address is never a probe
target. ``configured_only`` only removes requests from a default run.

The engine is a library: it reads no configuration, registers nothing, writes nothing to
the inventory or to a device, and sends nothing to an address that was not passed in as a
range, announced by an mDNS answer (and then only if it is an RFC 1918 address) or listed
in the known-device snapshot. Callers wrap it (the CLI directly, the MCP tool through a
worker thread). Process-level rules (single flight, the gap between probe phases) belong
to the caller. Diagnostics go nowhere: the engine prints nothing.
"""

import http.client
import ipaddress
import json
import math
import queue
import re
import socket
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from time import monotonic
from typing import Any, Literal, Protocol

from wled_mcp import discovery
from wled_mcp import discovery_caps as caps
from wled_mcp.client import validate_json
from wled_mcp.discovery import (
    MDNS_GROUP,
    MDNS_PORT,
    SERVICES,
    TYPE_PTR,
    Collector,
    DatagramSocket,
    InterfaceUnavailable,
    build_query,
    follow_up_query,
    name_key,
    open_multicast_socket,
    safe_text,
    suggest_id,
    suggest_name,
)

# -- hard caps (TP-4) live in discovery_caps (shared with the startup validator and the
# tool); no parameter, configuration key or environment variable raises them
MAX_RANGES = caps.MAX_RANGES
MIN_PREFIX = caps.MIN_PREFIX
MAX_PREFIX = caps.MAX_PREFIX
PROBE_PORT = caps.PROBE_PORT
HOST_TIMEOUT = caps.HOST_TIMEOUT
MAX_BODY_BYTES = caps.MAX_BODY_BYTES
MAX_IN_FLIGHT = caps.MAX_IN_FLIGHT
PROBE_DEADLINE = caps.PROBE_DEADLINE
CALL_DEADLINE = caps.CALL_DEADLINE
MDNS_ROUNDS = caps.MDNS_ROUNDS
MDNS_ROUND_GAP = 1.0
MDNS_WINDOW = caps.MDNS_WINDOW
MAX_CANDIDATES = caps.MAX_CANDIDATES
MAX_KNOWN_READS = caps.MAX_KNOWN_READS
MAX_ALTERNATE_ADDRESSES = 4
MAX_RESOLVED_NAMES = MAX_KNOWN_READS
MAX_ADDRESSES_PER_MAC = 4  # configured_only: reads allowed by an announced TXT MAC
USER_AGENT = "wled-mcp-discovery"

CAPS = caps.CAPS
DiscoveryRangeError = caps.DiscoveryRangeError
validate_ranges = caps.validate_ranges
_address_allowed = caps.address_allowed

LIMITS = (
    "Multicast stays in the local network segment and does not cross VLANs or routed "
    "subnets; a container on a bridge network usually cannot use it.",
    "A controller with an empty mDNS name does not announce itself.",
    "A probe reaches only the configured ranges.",
    "Hosts that did not answer in time are unknown, not absent.",
)
LIMIT_ONE_INTERFACE = (
    "mDNS used one local interface address; other interfaces and their networks were not searched."
)
LIMIT_CONFIGURED_ONLY = (
    "This run was limited to configured controllers: other hosts were not read, so it was "
    "not exhaustive."
)
LIMIT_NOT_EXHAUSTIVE = (
    "This run was not exhaustive: a method was skipped, partial or failed, or a deadline "
    "or cap left hosts unprobed."
)

_MAC = re.compile(r"[0-9a-f]{12}")
_VERSION = re.compile(r"[ -~]{1,32}")

Method = Literal["mdns", "unicast"]
METHODS: tuple[Method, ...] = ("mdns", "unicast")


# -- the HTTP probe


@dataclass(frozen=True)
class InfoResult:
    """Outcome of one ``GET /json/info``.

    ``wled``: a JSON object that passed the identity check; ``other``: something
    answered but it is not a WLED ``/json/info`` (wrong content, redirect, oversize,
    malformed); ``refused``; ``timeout`` (no usable answer in time); ``error``: the
    transport raised unexpectedly.
    """

    kind: Literal["wled", "other", "refused", "timeout", "error"]
    mac: str | None = None
    version: str | None = None
    product: str | None = None
    name: str | None = None


class Transport(Protocol):
    def get_info(self, address: str, port: int, timeout: float) -> InfoResult: ...


def identify(document: object) -> InfoResult | None:
    """WLED identity check on a parsed ``/json/info`` (docs/SOURCES.md): ``brand`` is
    ``"WLED"``, ``ver`` is a printable string and ``mac`` is 12 hex digits. Never by port."""
    if not isinstance(document, dict) or document.get("brand") != "WLED":
        return None
    version, mac = document.get("ver"), document.get("mac")
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        return None
    if not isinstance(mac, str):
        return None
    mac = mac.lower().replace(":", "")
    if not _MAC.fullmatch(mac):
        return None
    product, name = document.get("product"), document.get("name")
    return InfoResult(
        "wled",
        mac,
        version,
        safe_text(product, 63) if isinstance(product, str) else None,
        safe_text(name, 63) if isinstance(name, str) else None,
    )


class HttpTransport:
    """GET ``/json/info`` only: no redirects, no proxy, no connection reuse, a fixed
    ``User-Agent``, a total time bound and at most ``MAX_BODY_BYTES`` read."""

    def __init__(
        self,
        connection_factory: Callable[..., Any] = http.client.HTTPConnection,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._factory = connection_factory
        self._clock = clock

    def get_info(self, address: str, port: int, timeout: float) -> InfoResult:
        deadline = self._clock() + timeout
        connection: Any = None
        raw: list[Any] = []  # the socket, kept here: http.client drops it from the connection
        lock = threading.Lock()  # for ``Connection: close`` answers
        aborted = threading.Event()

        def shut(sock: Any) -> None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        def abort() -> None:
            # A total per-request bound: socket timeouts apply per operation, so a
            # server that drips bytes could otherwise hold the request open.
            with lock:
                aborted.set()
                for sock in raw:
                    shut(sock)
            try:
                if connection is not None:
                    connection.close()
            except OSError:
                pass

        timer = threading.Timer(timeout, abort)
        timer.daemon = True
        try:
            connection = self._factory(address, port, timeout=timeout)
            timer.start()
            connection.connect()
            sock = getattr(connection, "sock", None)
            with lock:
                if sock is not None:
                    raw.append(sock)
                if aborted.is_set():  # the timer fired during connect
                    if sock is not None:
                        shut(sock)
                    return InfoResult("timeout")
            connection.request(
                "GET",
                "/json/info",
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json",
                    "Connection": "close",
                },
            )
            response = connection.getresponse()
            if response.status != 200:  # redirects are not followed
                return InfoResult("other")
            body = bytearray()
            while len(body) <= MAX_BODY_BYTES:
                if self._clock() > deadline or aborted.is_set():
                    return InfoResult("timeout")
                chunk = response.read(min(4096, MAX_BODY_BYTES + 1 - len(body)))
                if not chunk:
                    break
                body += chunk
            if aborted.is_set():
                return InfoResult("timeout")
            if len(body) > MAX_BODY_BYTES:
                return InfoResult("other")
            document = json.loads(bytes(body))
            validate_json(document)
        except ConnectionRefusedError:
            return InfoResult("refused")
        except (TimeoutError, OSError):
            return InfoResult("timeout")
        except (http.client.HTTPException, ValueError, RecursionError):
            return InfoResult("timeout" if aborted.is_set() else "other")
        finally:
            timer.cancel()
            if connection is not None:
                connection.close()
            for sock in raw:
                try:
                    sock.close()
                except OSError:
                    pass
        return identify(document) or InfoResult("other")


def _safe_get(transport: Transport, address: str, port: int, timeout: float) -> InfoResult:
    try:
        return transport.get_info(address, port, timeout)
    except Exception:  # an unexpected transport failure must not abort the run
        return InfoResult("error")


def probe_many(
    targets: Sequence[tuple[str, int]],
    transport: Transport,
    timeout: float,
    deadline: float,
    clock: Callable[[], float],
) -> list[InfoResult | None]:
    """Probe ``targets`` with at most ``MAX_IN_FLIGHT`` requests in flight.

    Stops scheduling at ``deadline``; targets never started are ``None`` (``not_probed``).
    """
    results: list[InfoResult | None] = [None] * len(targets)
    if not targets:
        return results
    finished: queue.Queue[tuple[int, InfoResult]] = queue.Queue()
    inflight: set[int] = set()

    def work(index: int, address: str, port: int) -> None:
        finished.put((index, _safe_get(transport, address, port, timeout)))

    def grace() -> float:
        # Real time a request may still run past the deadline: its own per-request bound.
        return max(0.0, deadline - clock()) + timeout

    def settle() -> bool:
        try:
            index, result = finished.get(timeout=grace())
        except queue.Empty:
            return False
        inflight.discard(index)
        results[index] = result
        return True

    # Daemon threads, not an executor: a hung probe must never keep the process alive or
    # make this call wait; its target counts as timed out.
    for index, (address, port) in enumerate(targets):
        while len(inflight) >= MAX_IN_FLIGHT:
            if not settle():
                break
        if len(inflight) >= MAX_IN_FLIGHT or clock() >= deadline:
            break
        inflight.add(index)
        threading.Thread(target=work, args=(index, address, port), daemon=True).start()
    while inflight and settle():
        pass
    for index in inflight:  # stragglers: no usable answer in time
        results[index] = InfoResult("timeout")
    return results


# -- inputs and outputs


@dataclass(frozen=True)
class KnownDevice:
    """One configured controller of the inventory snapshot (read-only)."""

    id: str
    host: str
    mac: str | None = None
    port: int = 80


@dataclass
class FoundDevice:
    address: str
    base_url: str
    suggested_id: str
    suggested_name: str
    mac: str
    firmware_version: str
    product: str | None
    found_by: list[str]
    status: Literal["new", "known", "address_changed"] = "new"
    known_device_id: str | None = None
    configured_address: str | None = None
    alternate_addresses: list[str] = field(default_factory=list)
    instance: str | None = None  # mDNS instance name; not part of ``as_dict``

    def as_dict(self) -> dict[str, Any]:
        document: dict[str, Any] = {
            "address": self.address,
            "base_url": self.base_url,
            "suggested_id": self.suggested_id,
            "suggested_name": self.suggested_name,
            "mac": self.mac,
            "firmware_version": self.firmware_version,
            "product": self.product,
            "found_by": list(self.found_by),
            "status": self.status,
        }
        if self.known_device_id is not None:
            document["known_device_id"] = self.known_device_id
        if self.configured_address is not None:
            document["configured_address"] = self.configured_address
        if self.alternate_addresses:
            document["alternate_addresses"] = list(self.alternate_addresses)
        return document


@dataclass
class DiscoveryResult:
    candidates: list[FoundDevice]
    coverage: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    malformed_responses: int = 0
    dropped_datagrams: int = 0
    queries_sent: int = 0  # mDNS datagrams sent (rounds plus follow-ups)
    follow_up_sent: bool = False
    truncated: bool = False  # more mDNS instances answered than were examined
    # Inventory host name -> resolved IPv4 addresses of this run; not part of ``as_dict``.
    resolved: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def conclusion(self) -> str:
        return str(self.coverage["conclusion"])

    def as_dict(self) -> dict[str, Any]:
        return {
            "conclusion": self.conclusion,
            "candidates": [candidate.as_dict() for candidate in self.candidates],
            "coverage": self.coverage,
            "warnings": list(self.warnings),
        }


@dataclass
class _Sighting:
    """One verified answer: a MAC at an address, seen by one method."""

    mac: str
    address: str
    info: InfoResult
    method: Method
    instance: str | None = None


@dataclass
class _MethodState:
    requested: bool
    status: str = "skipped"
    reason: str | None = None

    def report(self, method: Method) -> dict[str, Any]:
        document: dict[str, Any] = {
            "method": method,
            "requested": self.requested,
            "status": self.status,
        }
        if self.reason is not None:
            document["reason"] = self.reason
        return document


def _clamp(value: float | None, cap: float) -> float:
    if value is None or isinstance(value, bool) or not value > 0 or not math.isfinite(value):
        return cap
    return min(float(value), cap)


# -- host names


def resolve_ipv4(host: str) -> list[str]:
    """IPv4 addresses of a host name from the OS resolver (blocking; the caller bounds it)."""
    found = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)
    return list(dict.fromkeys(str(item[4][0]) for item in found))


def _is_name(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return True
    return False


def _start_name_lookup(
    known: Sequence[KnownDevice], resolver: Callable[[str], Sequence[str]], timeout: float
) -> Callable[[], dict[str, tuple[str, ...]]]:
    """Start resolving the first ``MAX_RESOLVED_NAMES`` configured host names in parallel.

    Returns the collector of their addresses, so that the wait can overlap the mDNS
    listening. A name that fails, is not answered within ``timeout`` from this call or is
    over the bound is absent.
    """
    names = list(dict.fromkeys(d.host for d in known if _is_name(d.host)))[:MAX_RESOLVED_NAMES]
    finished: queue.Queue[tuple[str, tuple[str, ...]]] = queue.Queue()

    def work(name: str) -> None:
        try:
            addresses = tuple(resolver(name))
        except Exception:  # any resolver failure means: not resolved
            addresses = ()
        finished.put((name, addresses if monotonic() <= end else ()))  # late: not resolved

    end = monotonic() + timeout  # threads wait in real time, whatever ``clock`` is injected
    for name in names:  # daemon threads: a hung resolver never keeps the process alive
        threading.Thread(target=work, args=(name,), daemon=True).start()

    def collect() -> dict[str, tuple[str, ...]]:
        resolved: dict[str, tuple[str, ...]] = {}
        for _ in names:
            try:
                name, addresses = finished.get(timeout=max(0.0, end - monotonic()))
            except queue.Empty:
                break
            if addresses:
                resolved[name] = addresses
        return resolved

    return collect


# -- mDNS


@dataclass(frozen=True)
class _Scope:
    """``configured_only``: what a configured entry allows to be read."""

    addresses: frozenset[str]
    macs: frozenset[str]


def _mdns_phase(
    opener: Callable[[str | None], DatagramSocket],
    interface: str | None,
    clock: Callable[[], float],
    collector: Collector,
    window: float,
) -> tuple[int, int, str] | str:
    """Up to ``MDNS_ROUNDS`` rounds ``MDNS_ROUND_GAP`` apart inside ``window``.

    Returns the rounds and follow-up datagrams sent and the local address used, or the
    failure reason when the socket could not be opened or the first query not sent.
    """
    destination = (MDNS_GROUP, MDNS_PORT)
    try:
        sock = opener(interface)
    except InterfaceUnavailable:
        return "interface_unavailable"
    except OSError:
        return "multicast_unavailable"
    sent = follow_ups = 0
    try:
        address = str(sock.getsockname()[0])
        start = clock()
        query = build_query([(service, TYPE_PTR) for service in SERVICES])
        for number in range(MDNS_ROUNDS):
            at = start + number * MDNS_ROUND_GAP
            if number and at >= start + window:
                break
            if number:  # wait for the round time, collecting answers
                discovery.listen(sock, at, clock, collector)
            try:
                sock.sendto(query, destination)
            except OSError:
                if number == 0:
                    return "multicast_unavailable"
                break
            sent += 1
            follow_up = follow_up_query(collector.missing_questions()) if number else None
            if follow_up is not None:
                try:
                    sock.sendto(follow_up, destination)
                    follow_ups += 1
                except OSError:
                    pass  # best effort; the next round asks again
        discovery.listen(sock, start + window, clock, collector)
    finally:
        sock.close()
    return sent, follow_ups, address


def _txt_mac(collector: Collector, key: tuple[str, ...]) -> str | None:
    """The announced TXT ``mac`` (docs/SOURCES.md), unauthenticated."""
    raw = collector.texts.get(key, {}).get("mac", b"")
    value = raw.decode("ascii", errors="replace").lower().replace(":", "")
    return value if _MAC.fullmatch(value) else None


def _mdns_targets(
    collector: Collector, scope: _Scope | None = None
) -> tuple[list[tuple[str, str, int]], int, int, int]:
    """(instance, address, port) probe targets, responders, unusable answers and the
    number of announced addresses that ``scope`` left unread."""
    targets: list[tuple[str, str, int]] = []
    rejected = 0
    skipped: set[str] = set()
    by_mac: dict[str, set[str]] = {}
    for key, name in collector.instances.items():
        service = collector.services.get(key)
        port = service[0] if service is not None else None
        addresses = (
            [str(a) for a in collector.hosts.get(name_key(service[1]), [])]
            if service is not None
            else []
        )
        usable = [a for a in addresses if _address_allowed(ipaddress.IPv4Address(a))]
        if port != PROBE_PORT or not usable:
            rejected += 1
            continue
        if scope is not None:
            mac = _txt_mac(collector, key)
            permitted = []
            for address in usable:
                if address not in scope.addresses:
                    seen = by_mac.setdefault(mac, set()) if mac in scope.macs else None
                    if seen is None or (address not in seen and len(seen) >= MAX_ADDRESSES_PER_MAC):
                        skipped.add(address)
                        continue
                    seen.add(address)
                permitted.append(address)
            usable = permitted
        targets.extend((safe_text(name[0]), address, PROBE_PORT) for address in usable)
    unread = skipped - {address for _, address, _ in targets}
    return targets, len(collector.instances), rejected, len(unread)


# -- the run


def run_discovery(
    *,
    methods: Iterable[str] = METHODS,
    ranges: Iterable[str | ipaddress.IPv4Network] = (),
    known: Iterable[KnownDevice] = (),
    timeout: float | None = None,
    max_candidates: int | None = None,
    transport: Transport | None = None,
    opener: Callable[[str | None], DatagramSocket] = open_multicast_socket,
    clock: Callable[[], float] = monotonic,
    interface: str | None = None,
    configured_only: bool = False,
    resolver: Callable[[str], Sequence[str]] | None = None,
) -> DiscoveryResult:
    """Run discovery once and return candidates plus the coverage report.

    ``ranges`` are probed as given after re-validation against the hard caps
    (``DiscoveryRangeError`` before anything is sent). ``known`` is a snapshot that is
    only read. ``timeout`` and ``max_candidates`` can only lower the caps.

    ``interface`` is the local address mDNS listens on (``None``: the OS choice).
    ``configured_only`` reads and lists only what matches ``known`` (DISC-16).
    """
    requested = {m for m in methods if m in METHODS}
    networks = validate_ranges(ranges) if "unicast" in requested else []
    known_list = list(known)
    http_transport: Transport = transport or HttpTransport(clock=clock)
    call_timeout = _clamp(timeout, CALL_DEADLINE)
    host_timeout = min(HOST_TIMEOUT, call_timeout)
    limit = (
        MAX_CANDIDATES
        if not isinstance(max_candidates, int) or isinstance(max_candidates, bool)
        else max(1, min(max_candidates, MAX_CANDIDATES))
    )
    started = clock()
    call_deadline = started + call_timeout
    states = {m: _MethodState(m in requested) for m in METHODS}
    for state in states.values():
        if not state.requested:
            state.reason = "not_requested"
    sightings: list[_Sighting] = []
    warnings: list[str] = []
    internal_error = {"mdns": False, "unicast": False}
    collector = Collector()
    # Names are looked up once per run while mDNS listens, so the lookup takes no time from
    # an mDNS run; without one it takes at most half of the deadline before probing.
    lookup = _start_name_lookup(
        known_list, resolver or resolve_ipv4, min(HOST_TIMEOUT, call_timeout / 2)
    )
    window = min(MDNS_WINDOW, call_timeout)
    phase = (
        _mdns_phase(opener, interface, clock, collector, window) if "mdns" in requested else None
    )
    resolved = lookup()
    scope: _Scope | None = None
    if configured_only:
        scope = _Scope(
            frozenset(d.host for d in known_list if not _is_name(d.host))
            | frozenset(a for addresses in resolved.values() for a in addresses),
            frozenset(d.mac for d in known_list if d.mac),
        )
    mdns_report: dict[str, Any] | None = None
    follow_ups_sent = 0
    unicast_report: dict[str, Any] | None = None
    not_probed_total = 0

    if phase is not None:
        state = states["mdns"]
        if isinstance(phase, str):
            state.status, state.reason = "failed", phase
        else:
            rounds, follow_ups_sent, used_address = phase
            targets, responders, rejected, unread = _mdns_targets(collector, scope)
            results = probe_many(
                [(address, port) for _, address, port in targets],
                http_transport,
                host_timeout,
                call_deadline,
                clock,
            )
            verified_instances: set[str] = set()
            unprobed = 0
            for (instance, address, _), result in zip(targets, results, strict=True):
                if result is None:
                    unprobed += 1
                elif result.kind == "error":
                    internal_error["mdns"] = True
                elif result.kind == "wled" and result.mac is not None:
                    verified_instances.add(instance)
                    sightings.append(_Sighting(result.mac, address, result, "mdns", instance))
            attempted = len({t[0] for t in targets})
            rejected += max(0, attempted - len(verified_instances))
            state.status = "completed"
            if responders == 0:
                state.reason = "no_answers"
            if unprobed:
                state.status, state.reason = "partial", "deadline_reached"
                not_probed_total += unprobed
            if collector.truncated:
                state.status, state.reason = "partial", "cap_reached"
                warnings.append(
                    "More mDNS instances answered than were examined; the rest were ignored."
                )
            if internal_error["mdns"]:
                state.status, state.reason = "partial", "internal_error"
            mdns_report = {
                "rounds_sent": rounds,
                "window_seconds": window,
                "services_queried": [".".join(service) for service in SERVICES],
                "responders": responders,
                "answers_verified": len(verified_instances),
                "answers_rejected": rejected,
                "interface": used_address,
            }
            if scope is not None:
                mdns_report["skipped_unconfigured"] = unread

    if "unicast" in requested:
        state = states["unicast"]
        if not networks:
            state.reason = "no_ranges_configured"
        else:
            phase_deadline = min(clock() + PROBE_DEADLINE, call_deadline)
            targets_u: list[tuple[str, int]] = []
            owners: list[int] = []
            counters: list[dict[str, Any]] = []
            for index, network in enumerate(networks):
                hosts = [str(host) for host in network.hosts()]
                counters.append(
                    {
                        "cidr": str(network),
                        "hosts_total": len(hosts),
                        "hosts_probed": 0,
                        "answered_wled": 0,
                        "answered_other": 0,
                        "refused": 0,
                        "timed_out": 0,
                        "not_probed": 0,
                    }
                )
                if scope is not None:
                    selected = [host for host in hosts if host in scope.addresses]
                    counters[-1]["skipped_unconfigured"] = len(hosts) - len(selected)
                    hosts = selected
                targets_u.extend((host, PROBE_PORT) for host in hosts)
                owners.extend([index] * len(hosts))
            if scope is not None and not targets_u:
                state.reason = "no_configured_targets"
            else:
                results_u = probe_many(
                    targets_u, http_transport, host_timeout, phase_deadline, clock
                )
                for (address, _), owner, result in zip(targets_u, owners, results_u, strict=True):
                    row = counters[owner]
                    if result is None:
                        row["not_probed"] += 1
                        not_probed_total += 1
                        continue
                    row["hosts_probed"] += 1
                    if result.kind == "wled" and result.mac is not None:
                        row["answered_wled"] += 1
                        sightings.append(_Sighting(result.mac, address, result, "unicast"))
                    elif result.kind == "other":
                        row["answered_other"] += 1
                    elif result.kind == "refused":
                        row["refused"] += 1
                    elif result.kind == "timeout":
                        row["timed_out"] += 1
                    else:
                        internal_error["unicast"] = True
                deadline_hit = any(row["not_probed"] for row in counters)
                state.status = "completed"
                if deadline_hit:
                    state.status, state.reason = "partial", "deadline_reached"
                if internal_error["unicast"]:
                    state.status, state.reason = "partial", "internal_error"
                unicast_report = {"ranges": counters, "deadline_reached": deadline_hit}

    candidates = _merge(sightings)
    # Known-controller marking: reads only configured hosts, never rewrites anything.
    checked, unmatched = _mark_known(
        candidates,
        known_list,
        resolved,
        http_transport,
        host_timeout,
        call_deadline,
        clock,
        read=not configured_only,
    )
    if configured_only:
        candidates = [c for c in candidates if c.status != "new"]
    taken = {device.id for device in known_list}
    labels: dict[str, str] = {}
    for sighting in sightings:  # the first label seen per MAC; a generic name is no label
        label = sighting.instance or sighting.info.name
        if label and label != "WLED":
            labels.setdefault(sighting.mac, label)
    for candidate in candidates:
        label = labels.get(candidate.mac) or f"wled-{candidate.mac[-6:]}"
        candidate.suggested_id = suggest_id(label, taken)
        candidate.suggested_name = suggest_name(label)
    if len(candidates) > limit:
        candidates = candidates[:limit]
        warnings.append("The candidate cap was reached; more controllers answered than are listed.")
        for state in states.values():
            if state.status == "completed":
                state.status, state.reason = "partial", "cap_reached"

    ran = [s for s in states.values() if s.requested and s.status in ("completed", "partial")]
    complete = (
        not configured_only
        and len(requested) == len(METHODS)
        and all(s.status == "completed" for s in states.values())
        and not_probed_total == 0
    )
    if not ran:
        conclusion = "not_looked"
    elif candidates:
        conclusion = "candidates_found"
    else:
        conclusion = "none_found_complete" if complete else "none_found_incomplete"

    coverage: dict[str, Any] = {
        "schema": 1,
        "conclusion": conclusion,
        "complete": complete and bool(ran),
        "methods": [states[m].report(m) for m in METHODS],
    }
    if mdns_report is not None:
        coverage["mdns"] = mdns_report
    if unicast_report is not None:
        coverage["unicast"] = unicast_report
    coverage.update(
        {
            "known_devices_checked": checked,
            "known_devices_unmatched": unmatched,
            "caps": dict(CAPS),
        }
    )
    unresolved = [d.id for d in known_list if _is_name(d.host) and d.host not in resolved]
    if unresolved:
        coverage["unresolved_device_ids"] = unresolved
    limits = list(LIMITS)
    if mdns_report is not None:
        limits.append(LIMIT_ONE_INTERFACE)
    if configured_only:  # kept last: the CLI prints the last sentence of an incomplete run
        coverage["configured_only"] = True
        limits.append(LIMIT_CONFIGURED_ONLY)
    elif not coverage["complete"]:
        limits.append(LIMIT_NOT_EXHAUSTIVE)
    coverage["limits"] = limits
    queries_sent = (mdns_report["rounds_sent"] + follow_ups_sent) if mdns_report else 0
    return DiscoveryResult(
        candidates,
        coverage,
        warnings,
        collector.malformed,
        collector.dropped_sources,
        queries_sent,
        follow_ups_sent > 0,
        collector.truncated,
        resolved,
    )


# -- merging and known marking


def _merge(sightings: list[_Sighting]) -> list[FoundDevice]:
    """Merge by MAC; the lowest address is primary, the rest are alternates."""
    grouped: dict[str, list[_Sighting]] = {}
    for sighting in sightings:
        grouped.setdefault(sighting.mac, []).append(sighting)
    devices: list[FoundDevice] = []
    for mac, group in grouped.items():
        addresses = sorted({s.address for s in group}, key=lambda a: int(ipaddress.IPv4Address(a)))
        info = group[0].info
        devices.append(
            FoundDevice(
                address=addresses[0],
                base_url=f"http://{addresses[0]}",
                suggested_id="",
                suggested_name="",
                mac=mac,
                firmware_version=info.version or "",
                product=info.product,
                found_by=[m for m in METHODS if any(s.method == m for s in group)],
                alternate_addresses=addresses[1 : 1 + MAX_ALTERNATE_ADDRESSES],
                instance=next((s.instance for s in group if s.instance), None),
            )
        )
    return sorted(devices, key=lambda d: int(ipaddress.IPv4Address(d.address)))


def _mark_known(
    candidates: list[FoundDevice],
    known: list[KnownDevice],
    resolved: Mapping[str, tuple[str, ...]],
    transport: Transport,
    timeout: float,
    deadline: float,
    clock: Callable[[], float],
    *,
    read: bool,
) -> tuple[int, int]:
    """Set status and known fields; returns ``(known_devices_checked, _unmatched)``.

    A MAC match wins, then a configured address literal, then the resolved address of a
    host-name entry (inventory order). ``read`` allows the extra reads of entries without
    a stored MAC.
    """
    by_mac = {device.mac: device for device in known if device.mac}
    by_host = {device.host: device for device in known}
    by_resolved: dict[str, KnownDevice] = {}
    for device in known:
        for address in resolved.get(device.host, ()):
            by_resolved.setdefault(address, device)
    pending: list[FoundDevice] = []
    for candidate in candidates:
        addresses = [candidate.address, *candidate.alternate_addresses]
        entry = by_mac.get(candidate.mac)
        if entry is None:
            entry = next((by_host[a] for a in addresses if a in by_host), None)
        if entry is None:
            entry = next((by_resolved[a] for a in addresses if a in by_resolved), None)
        if entry is None:
            pending.append(candidate)
            continue
        _apply(candidate, entry, addresses, resolved)
    checked = unmatched = 0
    matched = {c.known_device_id for c in candidates if c.known_device_id}
    unread = [d for d in known if not d.mac and d.id not in matched]
    if read and pending and unread:
        reads = unread[:MAX_KNOWN_READS]
        results = probe_many([(d.host, d.port) for d in reads], transport, timeout, deadline, clock)
        checked = sum(1 for result in results if result is not None)
        for entry, result in zip(reads, results, strict=True):
            if result is None or result.kind != "wled" or result.mac is None:
                unmatched += 1
                continue
            for candidate in pending:
                if candidate.mac == result.mac and candidate.status == "new":
                    addresses = [candidate.address, *candidate.alternate_addresses]
                    _apply(candidate, entry, addresses, resolved)
    return checked, unmatched


def _apply(
    candidate: FoundDevice,
    entry: KnownDevice,
    addresses: list[str],
    resolved: Mapping[str, tuple[str, ...]],
) -> None:
    candidate.known_device_id = entry.id
    if any(a in addresses for a in (entry.host, *resolved.get(entry.host, ()))):
        candidate.status = "known"
    else:
        candidate.status = "address_changed"
        candidate.configured_address = entry.host
