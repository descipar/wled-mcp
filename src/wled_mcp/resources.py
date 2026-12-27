"""One process resource graph; future sessions share clients, caches and device locks."""

import threading
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Literal

import anyio
import anyio.lowlevel
import httpx2 as httpx
from pydantic import JsonValue

from wled_mcp.access import CURRENT_TOOL_CLASS, AccessPolicy, ToolClass, denial_message
from wled_mcp.backups import BackupRecord, Firmware, RestorePlan, Snapshot, SnapshotStore
from wled_mcp.catalogs import CatalogCache, Clock
from wled_mcp.client import ClientFailure, Deadline, Endpoint, WLEDClient
from wled_mcp.config import Device, InventoryConfig, StartupConfig
from wled_mcp.diagnostics import LastControlStore, ServiceMonitor
from wled_mcp.inventory_writer import InventoryWriteError, InventoryWriter
from wled_mcp.models import DomainError, Outcome
from wled_mcp.setup import url_identity
from wled_mcp.signal_manager import SignalManager

SequenceKind = Literal[
    "success",
    "final_mismatch",
    "failed",
    "stopped",
    "uncertain_unreadable",
    "uncertain_differs",
    "uncertain_matching",
]


@dataclass(frozen=True)
class WriteStep:
    """One single-request write plus the readback check that proves it."""

    action: str
    segment_id: int | None
    payload: dict[str, JsonValue]
    matches: Callable[[JsonValue], bool]


@dataclass(frozen=True)
class SequencePlan:
    """Ordered steps, an exact final check and a bounded observation summary."""

    steps: tuple[WriteStep, ...]
    final_matches: Callable[[JsonValue], bool]
    observe: Callable[[JsonValue], JsonValue]


@dataclass(frozen=True)
class Verdict:
    """One evaluation of a polled readback against a write's postcondition."""

    matched: bool
    observed: JsonValue = None
    # The observed target is identical to its pre-dispatch value (no visible effect yet).
    unchanged: bool = False
    differences: tuple[str, ...] = ()
    interference: tuple[int, ...] = ()
    warnings: tuple[str, ...] = ()
    data: dict[str, JsonValue] = field(default_factory=dict)


@dataclass(frozen=True)
class PolledWrite:
    """One single-POST write whose outcome is decided only by bounded polled readback."""

    endpoint: Endpoint
    payload: dict[str, JsonValue]
    evaluate: Callable[[JsonValue], Verdict]
    data: dict[str, JsonValue]
    reconciliation: str


@dataclass
class _PollRecord:
    plan: PolledWrite | None = None
    post_failed: bool = False
    last: Verdict | None = None


@dataclass
class OperationContext:
    device: Device
    client: WLEDClient
    deadline: Deadline
    dispatched: bool = False
    store: SnapshotStore | None = None
    backup_records: list[BackupRecord] = field(default_factory=list)
    # Snapshot IDs retention pruning must keep during this operation (restore source).
    protected_backups: set[str] = field(default_factory=set)

    async def backup_preset(
        self, preset_id: int, preset: dict[str, JsonValue], firmware: Firmware
    ) -> BackupRecord:
        """Snapshot seam used by the destructive preset tools (issue #9).

        Call inside the operation (device lock held) with a freshly read preset
        object, right before the POST. A raised BACKUP_FAILED in `prepare` aborts
        before any dispatch. The snapshot is kept even if the write later fails.
        """
        if self.store is None:
            raise ClientFailure("BACKUP_FAILED", "Snapshot storage is not available.")
        # Shielded: a cancelled call must not leave a half-promoted snapshot.
        with anyio.CancelScope(shield=True):
            record = await anyio.to_thread.run_sync(
                partial(
                    self.store.backup_preset,
                    self.device.id,
                    preset_id,
                    preset,
                    firmware,
                    frozenset(self.protected_backups),
                )
            )
        self.backup_records.append(record)
        # An outer cancellation that arrived during the shielded write aborts here,
        # before any dispatch; the durable snapshot is kept.
        await anyio.lowlevel.checkpoint()
        return record

    async def read(self, endpoint: Endpoint, page: int | None = None) -> JsonValue:
        return await self.client.read(self.device, endpoint, self.deadline, page)


NO_INVENTORY_FILE_MESSAGE = (
    "This server runs without an inventory file, so there is nothing to write to; "
    "nothing was changed."
)
NO_INVENTORY_FILE_RECONCILIATION = (
    "Nothing was changed. Start the server with --config to keep an inventory file "
    "(`wled-mcp config init` creates one)."
)


# Session enrollment limits (ADDR-13): at most 16 session entries, 256 entries in total
# (the inventory file's own device limit applies to the union).
MAX_SESSION_ENTRIES = 16
MAX_INVENTORY = 256


class SessionRefused(Exception):
    """A session entry the caps do not allow; ``reason`` is ``session_limit`` (fixed text)."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


class InventoryMergeError(Exception):
    """A reload that cannot keep a session entry as it is; the message names no value."""


@dataclass(frozen=True)
class _InventoryView:
    """One immutable inventory snapshot (replaced whole on reload or session enrollment)."""

    devices: tuple[Device, ...]  # the union: file or startup entries, then session entries
    by_id: Mapping[str, Device]
    locks: dict[str, anyio.Lock]
    ranges: tuple[str, ...] = ()
    session: tuple[Device, ...] = ()  # entries of this process only, in enrollment order


class Resources:
    def __init__(
        self,
        config: StartupConfig,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.config = config
        self.clock = clock if clock is not None else Clock()
        self._view = _InventoryView(
            config.devices,
            {device.id: device for device in config.devices},
            {device.id: anyio.Lock() for device in config.devices},
            tuple(config.discovery_ranges),
        )
        # Guards every read-modify-write of ``_view``: ``apply_inventory`` runs in a worker
        # thread (``anyio.to_thread``) while a session enrollment runs on the event loop, and
        # without it one could overwrite the other's update (ADDR-T14). Held for memory-only
        # sections, never across I/O.
        self._view_lock = threading.Lock()
        # The context of the call that owns each device lock (#138), see ``holding``.
        self._holders: dict[str, OperationContext] = {}
        self._writer: InventoryWriter | None = None
        # Entries that came from the startup address (not from a file); fixed for the process.
        self._startup_ids = frozenset(
            device.id for device in config.devices if config.inventory_source == "address"
        )
        # Profile and per-device ceilings (issue #20); the write engines enforce them (G3).
        self.access: AccessPolicy = config.access
        # Last observed outcome per device and call counters (issue #20, TD-20-11); fed by
        # the client's observer, so it never issues a request of its own.
        self.monitor = ServiceMonitor(
            (device.id for device in config.devices),
            self.clock.monotonic,
            LastControlStore((device.id for device in config.devices), self.clock.now),
        )
        self.client = WLEDClient(config.http, transport, observer=self.monitor.observe)
        # One shared effect/palette catalog cache (issue #5); never holds state/info.
        self.metadata_cache = CatalogCache(config.http.catalog_cache_seconds, self.clock)
        # Poll interval for persistent-file/activation readbacks (tests shorten it).
        self.poll_interval_seconds = 0.1
        self.backups = SnapshotStore(
            config.data_dir / "backups",
            config.backups.retain_per_device,
            lambda: self.clock.now(),
        )
        # Temporary signals (issue #28): one manager per resource graph, so the stdio and the
        # HTTP transport share it. Its task group lives between __aenter__ and __aexit__.
        self.signals = SignalManager(self)

    async def __aenter__(self) -> "Resources":
        await self.signals.open()
        return self

    async def __aexit__(self, *args: object) -> None:
        # Active signals get one bounded conditional restore before the client is closed.
        try:
            await self.signals.shutdown()
        finally:
            try:
                await self.signals.close()
            finally:
                with anyio.CancelScope(shield=True):
                    await self.client.aclose()

    @property
    def inventory(self) -> tuple[Device, ...]:
        """The devices now in effect; a tuple snapshot that a later reload never mutates."""
        return self._view.devices

    @property
    def discovery_ranges(self) -> tuple[str, ...]:
        """The stored discovery ranges now in effect (immutable snapshot, replaced by reload)."""
        return self._view.ranges

    @property
    def discovery_interface(self) -> str | None:
        """``[discovery].interface`` as loaded at startup (not changed by a reload)."""
        return self.config.discovery_interface

    @property
    def session_devices(self) -> tuple[Device, ...]:
        """The session entries now in effect (this process only, immutable snapshot)."""
        return self._view.session

    def origin(self, device_id: str) -> Literal["file", "startup", "session"]:
        """Where an inventory entry came from; a status label only (ADDR-14)."""
        if any(device.id == device_id for device in self._view.session):
            return "session"
        return "startup" if device_id in self._startup_ids else "file"

    @property
    def has_inventory_file(self) -> bool:
        return self.config.config_path is not None

    def inventory_writer(self) -> InventoryWriter:
        """The one inventory writer of this process (its baseline advances per own write).

        Raises ``InventoryWriteError`` (``STORAGE_FAILED``, ``no_inventory_file``) when the
        server runs without an inventory file (ADDR-15).
        """
        if self.config.config_path is None:
            raise InventoryWriteError(
                "STORAGE_FAILED", NO_INVENTORY_FILE_MESSAGE, {"reason": "no_inventory_file"}
            )
        if self._writer is None:
            self._writer = InventoryWriter(
                self.config.config_path,
                self.config.config_sha256,
                self.access,
                self.apply_inventory,
            )
        return self._writer

    @property
    def locks(self) -> dict[str, anyio.Lock]:
        return self._view.locks

    def apply_inventory(self, config: InventoryConfig) -> None:
        """Swap in a reloaded device list without a restart (issue #201, TP-10).

        Builds a new immutable view and assigns it by one reference, so an iteration or
        a request that began on the old tuple finishes on the old snapshot. Existing lock
        objects are reused (a running operation keeps holding its lock); a new ID gets a
        new one. IDs are never removed here; the writer refuses a candidate that drops one.

        Session entries (ADDR-10, ADDR-11) survive the reload. A file entry with a session
        entry's ID replaces it only for the same controller (equal MAC): that is the
        promotion, and the lock object is kept. Any other collision of ID, normalized
        address or MAC with a session entry raises ``InventoryMergeError`` before the view
        changes, so the writer restores the file and the session entry stays in effect.
        """
        file_devices = tuple(config.devices)
        with self._view_lock:
            old = self._view
            kept: list[Device] = []
            for entry in old.session:
                same_id = next((d for d in file_devices if d.id == entry.id), None)
                if same_id is not None:
                    if same_id.mac is not None and same_id.mac == entry.mac:
                        continue  # promoted: the file entry now stands for this controller
                    raise InventoryMergeError(
                        "A file entry collides with a session entry of a different controller."
                    )
                identity = url_identity(entry.base_url)
                if any(
                    url_identity(d.base_url) == identity
                    or (entry.mac is not None and d.mac == entry.mac)
                    for d in file_devices
                ):
                    raise InventoryMergeError(
                        "A file entry collides with a session entry by address or MAC."
                    )
                kept.append(entry)
            devices = file_devices + tuple(kept)
            if len(devices) > MAX_INVENTORY:
                raise InventoryMergeError("The inventory and the session entries exceed 256.")
            locks = {
                device.id: old.locks[device.id] if device.id in old.locks else anyio.Lock()
                for device in devices
            }
            self.monitor.extend_ids(device.id for device in devices)
            self._view = _InventoryView(
                devices,
                {d.id: d for d in devices},
                locks,
                tuple(config.discovery.ranges),
                tuple(kept),
            )

    def add_session_device(
        self,
        device: Device,
        refuse: Callable[[tuple[Device, ...]], Exception | None],
    ) -> int:
        """Add one session entry, atomically (ADDR-09, ADDR-10, ADDR-13); returns the total.

        ``refuse`` runs under the view lock on the devices then in effect and returns the
        error to raise (a duplicate by ID, address or MAC), so a concurrent reload or
        enrollment cannot slip a duplicate in between check and add. Nothing is written to a
        file and no network access happens here. The lock object of an ID that already has
        one is kept.
        """
        with self._view_lock:
            old = self._view
            error = refuse(old.devices)
            if error is not None:
                raise error
            if len(old.session) >= MAX_SESSION_ENTRIES:
                raise SessionRefused(
                    "session_limit",
                    f"At most {MAX_SESSION_ENTRIES} session controllers can be added; "
                    "nothing was added.",
                )
            if len(old.devices) >= MAX_INVENTORY:
                raise SessionRefused(
                    "session_limit",
                    f"The inventory holds {MAX_INVENTORY} controllers already; nothing was added.",
                )
            devices = (*old.devices, device)
            locks = dict(old.locks)
            locks.setdefault(device.id, anyio.Lock())
            self.monitor.extend_ids([device.id])
            self._view = _InventoryView(
                devices,
                {d.id: d for d in devices},
                locks,
                old.ranges,
                (*old.session, device),
            )
            return len(devices)

    def resolve(self, device_id: str) -> Device:
        try:
            return self._view.by_id[device_id]
        except KeyError:
            raise ClientFailure("UNKNOWN_DEVICE", "Unknown configured device ID.") from None

    def require_access(self, device_id: str, tool_class: ToolClass) -> None:
        """Raise ACCESS_DENIED when ``tool_class`` exceeds the device's effective ceiling.

        The raising form of the check the write engines run first (issue #20); a composite
        tool such as a scene apply calls it in its preflight so a capped device is
        refused before any read of it and a strict plan writes nothing. The ceiling is the
        lower of the profile and the device cap. An unknown device is left to ``resolve``.
        Pure: no lock, no I/O.
        """
        ceiling = self.access.ceiling(device_id)
        if not self.access.permits(tool_class, device_id):
            raise ClientFailure(
                "ACCESS_DENIED",
                denial_message(device_id, tool_class, ceiling),
                reconciliation="Nothing was sent. The deployment or device does not allow it.",
            )

    def require_write(self, device_id: str) -> None:
        """Guard a state write (G3): the ambient tool class decides what it may do.

        Refuses a write from a ``read`` tool, and from a tool whose class exceeds the
        device ceiling. Outside a tool call the class is unknown and counts as ``manage``,
        so an unrestricted policy lets in-process callers through and any restriction
        fails closed.
        """
        ambient = CURRENT_TOOL_CLASS.get()
        if ambient is ToolClass.READ:
            raise ClientFailure(
                "ACCESS_DENIED",
                f"Device '{device_id}': a read operation cannot write.",
                reconciliation="Nothing was sent. Read operations never write.",
            )
        self.require_access(device_id, ToolClass.MANAGE if ambient is None else ambient)

    def _refused(self, device_id: str, operation: str, dry_run: bool = False) -> Outcome | None:
        """The not_attempted refusal for a guarded engine entry, or None to proceed.

        Same envelope shape as the dispatcher's G2 refusal, including ``dry_run``; the engines
        only ever serve real writes, so their callers leave it ``False``.
        """
        try:
            self.require_write(device_id)
        except ClientFailure as failure:
            return Outcome(
                ok=False,
                operation=operation,
                device_id=device_id,
                dry_run=dry_run,
                application="not_attempted",
                verification="not_requested",
                error=failure.error,
            )
        return None

    @asynccontextmanager
    async def operation(self, device_id: str) -> AsyncIterator[OperationContext]:
        device = self.resolve(device_id)
        deadline = Deadline.after(self.config.http.operation_timeout_seconds)
        try:
            with anyio.fail_after(deadline.remaining()):
                async with self.locks[device_id]:
                    context = OperationContext(device, self.client, deadline, store=self.backups)
                    with self.holding(context):
                        yield context
        except TimeoutError:
            raise ClientFailure("TIMEOUT", "Operation deadline expired.", retryable=True) from None

    @contextmanager
    def holding(self, context: OperationContext) -> Iterator[None]:
        """Publish the lock owner's snapshot use; call only while holding its device lock."""
        self._holders[context.device.id] = context
        try:
            yield
        finally:
            del self._holders[context.device.id]

    def held_backups(self, device_id: str) -> frozenset[str]:
        """Snapshot IDs the running call of this device uses or took (#138)."""
        context = self._holders.get(device_id)
        if context is None:
            return frozenset()
        return frozenset(context.protected_backups) | {r.backup_id for r in context.backup_records}

    async def load_snapshot(self, device_id: str, backup_id: str) -> Snapshot:
        """Validated read of one snapshot; unknown devices fail before any filesystem access."""
        self.resolve(device_id)
        return await anyio.to_thread.run_sync(self.backups.load, device_id, backup_id)

    async def plan_restore(self, device_id: str, backup_id: str, **facts: Any) -> RestorePlan:
        """Read-only restoration plan from caller-supplied device facts (no device I/O)."""
        self.resolve(device_id)
        return await anyio.to_thread.run_sync(
            partial(self.backups.plan_restore, device_id, backup_id, **facts)
        )

    async def write_verified(
        self,
        device_id: str,
        operation: str,
        prepare: Callable[[OperationContext], Awaitable[dict[str, JsonValue]]],
        matches: Callable[[JsonValue], bool],
    ) -> Outcome:
        """Internal foundation, not a public setter. Prepare validates a full future plan."""
        if (refused := self._refused(device_id, operation)) is not None:
            return refused
        seen: list[OperationContext] = []
        outcome = await self._write_verified(device_id, operation, prepare, matches, seen)
        records = seen[0].backup_records if seen else []
        if not records:
            return outcome
        warnings = [w for record in records for w in record.warnings]
        return outcome.model_copy(
            update={
                "data": {**outcome.data, "backup_id": records[-1].backup_id},
                "warnings": [*outcome.warnings, *warnings],
            }
        )

    async def _write_verified(
        self,
        device_id: str,
        operation: str,
        prepare: Callable[[OperationContext], Awaitable[dict[str, JsonValue]]],
        matches: Callable[[JsonValue], bool],
        seen: list[OperationContext],
    ) -> Outcome:
        dispatched = False
        try:
            async with self.operation(device_id) as context:
                seen.append(context)
                payload = await prepare(context)
                body = self.client.encode_payload(payload)
                remaining = context.deadline.remaining()
                if remaining < 0.02:
                    raise ClientFailure(
                        "TIMEOUT", "Insufficient remaining write/verification budget."
                    )
                # Reserve 25% (at most one second) for bounded readback after dispatch.
                reserve = min(1.0, remaining * 0.25)
                dispatch_deadline = Deadline(context.deadline.expires - reserve)
                # Pre-dispatch guard: raises TIMEOUT before anything is sent, so an
                # exhausted budget is reported as not_attempted, not uncertain.
                dispatch_deadline.remaining()
                dispatched = context.dispatched = True
                try:
                    await self.client.post_state(context.device, body, dispatch_deadline)
                except ClientFailure:
                    pass  # ACK/errors never establish the postcondition or trigger replay.
                try:
                    state = await context.read(Endpoint.STATE)
                except ClientFailure:
                    return self._uncertain(device_id, operation)
                if matches(state):
                    return Outcome(
                        ok=True,
                        operation=operation,
                        device_id=device_id,
                        application="applied",
                        verification="verified",
                        data={"state": state},
                    )
                return Outcome(
                    ok=False,
                    operation=operation,
                    device_id=device_id,
                    application="unknown",
                    verification="mismatch",
                    error=DomainError(
                        code="VERIFICATION_MISMATCH",
                        message="Readback did not match the requested postcondition.",
                        reconciliation="Inspect state explicitly; do not replay the write.",
                    ),
                )
        except ClientFailure as failure:
            if dispatched:
                return self._uncertain(device_id, operation)
            return Outcome(
                ok=False,
                operation=operation,
                device_id=device_id,
                application="not_attempted",
                verification="not_requested",
                error=failure.error,
            )
        except Exception:
            if dispatched:
                return self._uncertain(device_id, operation)
            return Outcome(
                ok=False,
                operation=operation,
                device_id=device_id,
                application="not_attempted",
                verification="not_requested",
                error=DomainError(
                    code="VALIDATION_ERROR",
                    message="Operation preparation failed.",
                    reconciliation="Correct the requested plan before writing.",
                ),
            )

    async def write_sequence_verified(
        self,
        device_id: str,
        operation: str,
        prepare: Callable[[OperationContext], Awaitable[SequencePlan]],
    ) -> Outcome:
        """Multi-step write under ONE lock and deadline; every step is read back.

        Exactly one POST attempt per step, never replayed. A step that is uncertain
        or fails verification stops the sequence: no later (especially destructive)
        step is dispatched and nothing is rolled back or corrected. Unlike
        `write_verified`, this does not carry `backup_id` or prune warnings into the
        outcome (segment/layout writes need no snapshot). The preset tools use
        `write_polled`, which does carry them.
        """
        if (refused := self._refused(device_id, operation)) is not None:
            return refused
        plan: SequencePlan | None = None
        statuses: list[str] = []
        in_flight: int | None = None
        observed: JsonValue = None
        try:
            async with self.operation(device_id) as context:
                plan = await prepare(context)
                if not plan.steps:
                    return Outcome(
                        ok=True,
                        operation=operation,
                        device_id=device_id,
                        application="not_attempted",
                        verification="not_requested",
                        data={"steps_report": [], "completed_steps": 0, "remaining_steps": []},
                    )
                bodies = [self.client.encode_payload(step.payload) for step in plan.steps]
                last_state: JsonValue = None
                total = len(plan.steps)
                for index, step in enumerate(plan.steps):
                    try:
                        remaining = context.deadline.remaining()
                        if remaining < 0.02:
                            raise ClientFailure(
                                "TIMEOUT", "Insufficient remaining write/verification budget."
                            )
                        reserve = min(1.0, remaining * 0.25)
                        dispatch_deadline = Deadline(context.deadline.expires - reserve)
                        # Pre-dispatch guard: raises TIMEOUT before the step is sent, so an
                        # exhausted budget stops the sequence before dispatch.
                        dispatch_deadline.remaining()
                    except ClientFailure as failure:
                        return self._sequence_outcome(
                            device_id, operation, plan, statuses, "stopped", observed, failure.error
                        )
                    context.dispatched = True
                    in_flight = index
                    post_failed = False
                    try:
                        await self.client.post_state(
                            context.device, bodies[index], dispatch_deadline
                        )
                    except ClientFailure:
                        post_failed = True  # ACK/errors never establish the postcondition.
                    try:
                        last_state = await context.read(Endpoint.STATE)
                    except ClientFailure:
                        statuses.append("uncertain")
                        in_flight = None
                        return self._sequence_outcome(
                            device_id, operation, plan, statuses, "uncertain_unreadable", observed
                        )
                    observed = plan.observe(last_state)
                    is_last = index == total - 1
                    matched = step.matches(last_state)
                    if post_failed:
                        if matched and is_last and plan.final_matches(last_state):
                            statuses.append("verified")
                            in_flight = None
                            break
                        statuses.append("uncertain")
                        in_flight = None
                        kind: SequenceKind = (
                            "uncertain_matching" if matched else "uncertain_differs"
                        )
                        return self._sequence_outcome(
                            device_id, operation, plan, statuses, kind, observed
                        )
                    if not matched:
                        statuses.append("failed")
                        in_flight = None
                        return self._sequence_outcome(
                            device_id, operation, plan, statuses, "failed", observed
                        )
                    statuses.append("verified")
                    in_flight = None
                if not plan.final_matches(last_state):
                    return self._sequence_outcome(
                        device_id, operation, plan, statuses, "final_mismatch", observed
                    )
                return self._sequence_outcome(
                    device_id, operation, plan, statuses, "success", observed, state=last_state
                )
        except ClientFailure as failure:
            if plan is not None and context_dispatched(statuses, in_flight):
                if in_flight is not None:
                    statuses.append("uncertain")
                    return self._sequence_outcome(
                        device_id, operation, plan, statuses, "uncertain_unreadable", observed
                    )
                return self._sequence_outcome(
                    device_id, operation, plan, statuses, "stopped", observed, failure.error
                )
            return Outcome(
                ok=False,
                operation=operation,
                device_id=device_id,
                application="not_attempted",
                verification="not_requested",
                error=failure.error,
            )
        except Exception:
            if plan is not None and context_dispatched(statuses, in_flight):
                if in_flight is not None:
                    statuses.append("uncertain")
                return self._sequence_outcome(
                    device_id, operation, plan, statuses, "uncertain_unreadable", observed
                )
            return Outcome(
                ok=False,
                operation=operation,
                device_id=device_id,
                application="not_attempted",
                verification="not_requested",
                error=DomainError(
                    code="VALIDATION_ERROR",
                    message="Operation preparation failed.",
                    reconciliation="Correct the requested plan before writing.",
                ),
            )

    async def write_polled(
        self,
        device_id: str,
        operation: str,
        prepare: Callable[[OperationContext], Awaitable[PolledWrite]],
    ) -> Outcome:
        """Single-POST write decided only by bounded polled readback (issue #9).

        `prepare` runs inside the device lock and the one operation deadline, validates
        everything (including snapshot and collision recheck) and raises before dispatch
        on any problem, so nothing is sent. After the single POST (never replayed) the
        readback endpoint is polled until the postcondition holds or the deadline ends.
        The last readable observation survives an expired deadline.
        """
        if (refused := self._refused(device_id, operation)) is not None:
            return refused
        seen: list[OperationContext] = []
        outcome = await self._write_polled(device_id, operation, prepare, seen)
        records = seen[0].backup_records if seen else []
        if not records:
            return outcome
        warnings = [w for record in records for w in record.warnings]
        return outcome.model_copy(
            update={
                "data": {**outcome.data, "backup_id": records[-1].backup_id},
                "warnings": [*outcome.warnings, *warnings],
            }
        )

    async def _write_polled(
        self,
        device_id: str,
        operation: str,
        prepare: Callable[[OperationContext], Awaitable[PolledWrite]],
        seen: list[OperationContext],
    ) -> Outcome:
        record = _PollRecord()
        dispatched = False
        try:
            async with self.operation(device_id) as context:
                seen.append(context)
                plan = record.plan = await prepare(context)
                body = self.client.encode_payload(plan.payload)
                remaining = context.deadline.remaining()
                if remaining < 0.02:
                    raise ClientFailure(
                        "TIMEOUT", "Insufficient remaining write/verification budget."
                    )
                reserve = min(1.0, remaining * 0.25)
                dispatch_deadline = Deadline(context.deadline.expires - reserve)
                # Pre-dispatch guard: raises TIMEOUT before anything is sent, so an
                # exhausted budget is reported as not_attempted, not uncertain.
                dispatch_deadline.remaining()
                dispatched = context.dispatched = True
                try:
                    await self.client.post_state(context.device, body, dispatch_deadline)
                except ClientFailure:
                    record.post_failed = True  # ACK/errors never establish the postcondition.
                while True:
                    try:
                        value = await context.read(plan.endpoint)
                    except ClientFailure:
                        value = None  # unreadable poll; the last readable observation stays
                    if isinstance(value, dict):  # anything else is an unreadable poll
                        verdict = plan.evaluate(value)
                        if verdict.matched:
                            return self._polled_success(device_id, operation, plan, verdict, record)
                        record.last = verdict
                    # Raises TIMEOUT at the deadline; handled below with the last observation.
                    await anyio.sleep(min(self.poll_interval_seconds, context.deadline.remaining()))
        except ClientFailure as failure:
            if dispatched:
                return self._polled_uncertain(device_id, operation, record)
            return Outcome(
                ok=False,
                operation=operation,
                device_id=device_id,
                application="not_attempted",
                verification="not_requested",
                error=failure.error,
            )
        except Exception:
            if dispatched:
                return self._polled_uncertain(device_id, operation, record)
            return Outcome(
                ok=False,
                operation=operation,
                device_id=device_id,
                application="not_attempted",
                verification="not_requested",
                error=DomainError(
                    code="VALIDATION_ERROR",
                    message="Operation preparation failed.",
                    reconciliation="Correct the requested plan before writing.",
                ),
            )

    @staticmethod
    def _polled_success(
        device_id: str,
        operation: str,
        plan: PolledWrite,
        verdict: Verdict,
        record: _PollRecord,
    ) -> Outcome:
        data: dict[str, JsonValue] = {**plan.data, **verdict.data}
        warnings = list(verdict.warnings)
        if verdict.interference:
            data["interference"] = list(verdict.interference)
            warnings.append(
                "Unrelated preset entries changed during the operation (IDs in data.interference);"
                " they were reported, not corrected."
            )
        if record.post_failed:
            warnings.append("Transport error during write; outcome reconciled by readback.")
        return Outcome(
            ok=True,
            operation=operation,
            device_id=device_id,
            application="applied",
            verification="verified",
            data=data,
            warnings=warnings,
        )

    @staticmethod
    def _polled_uncertain(device_id: str, operation: str, record: _PollRecord) -> Outcome:
        plan, last = record.plan, record.last
        data: dict[str, JsonValue] = dict(plan.data) if plan is not None else {}
        data["no_replay"] = True
        reconciliation = (
            plan.reconciliation
            if plan is not None
            else "Perform an explicit read; do not replay the write."
        )
        # A failed POST with the target still unchanged cannot be told from "not applied".
        if last is not None and not (record.post_failed and last.unchanged):
            data["observed"] = last.observed
            if last.differences:
                data["differences"] = list(last.differences)
            if last.interference:
                data["interference"] = list(last.interference)
            return Outcome(
                ok=False,
                operation=operation,
                device_id=device_id,
                application="unknown",
                verification="mismatch",
                data=data,
                error=DomainError(
                    code="VERIFICATION_MISMATCH",
                    message="Readback did not match the requested postcondition.",
                    reconciliation=reconciliation,
                ),
            )
        return Outcome(
            ok=False,
            operation=operation,
            device_id=device_id,
            application="unknown",
            verification="unknown",
            data=data,
            error=DomainError(
                code="WRITE_OUTCOME_UNKNOWN",
                message="Write outcome could not be verified.",
                reconciliation=reconciliation,
            ),
        )

    @staticmethod
    def _sequence_outcome(
        device_id: str,
        operation: str,
        plan: SequencePlan,
        statuses: list[str],
        kind: SequenceKind,
        observed: JsonValue,
        error: DomainError | None = None,
        state: JsonValue = None,
    ) -> Outcome:
        report: list[JsonValue] = []
        remaining: list[JsonValue] = []
        for index, step in enumerate(plan.steps):
            status = statuses[index] if index < len(statuses) else "not_dispatched"
            entry: dict[str, JsonValue] = {
                "index": index,
                "action": step.action,
                "id": step.segment_id,
            }
            report.append({**entry, "status": status})
            if status != "verified":
                remaining.append(entry)
        verified = statuses.count("verified")
        data: dict[str, JsonValue] = {
            "steps_report": report,
            "completed_steps": verified,
            "remaining_steps": remaining,
        }
        if kind == "success":
            data["state"] = state
            return Outcome(
                ok=True,
                operation=operation,
                device_id=device_id,
                application="applied",
                verification="verified",
                data=data,
            )
        data["observed"] = observed
        data["no_replay"] = True
        mismatch = DomainError(
            code="VERIFICATION_MISMATCH",
            message="Readback did not match the planned postcondition.",
            reconciliation="Inspect state explicitly; do not replay the write.",
        )
        if kind in ("final_mismatch", "failed"):
            return Outcome(
                ok=False,
                operation=operation,
                device_id=device_id,
                application="applied" if verified else "unknown",
                verification="mismatch",
                data=data,
                error=mismatch,
            )
        if kind == "stopped":
            assert error is not None
            return Outcome(
                ok=False,
                operation=operation,
                device_id=device_id,
                application="applied" if verified else "not_attempted",
                verification="mismatch" if verified else "not_requested",
                data=data if verified else {},
                error=error,
            )
        if kind == "uncertain_differs":
            return Outcome(
                ok=False,
                operation=operation,
                device_id=device_id,
                application="unknown",
                verification="mismatch",
                data=data,
                error=mismatch,
            )
        return Outcome(
            ok=False,
            operation=operation,
            device_id=device_id,
            application="unknown",
            verification="unknown",
            data=data,
            error=DomainError(
                code="WRITE_OUTCOME_UNKNOWN",
                message="Write outcome could not be verified.",
                reconciliation="Perform an explicit read; do not replay the write.",
            ),
        )

    @staticmethod
    def _uncertain(device_id: str, operation: str) -> Outcome:
        return Outcome(
            ok=False,
            operation=operation,
            device_id=device_id,
            application="unknown",
            verification="unknown",
            error=DomainError(
                code="WRITE_OUTCOME_UNKNOWN",
                message="Write outcome could not be verified.",
                reconciliation="Perform an explicit read; do not replay the write.",
            ),
        )


def context_dispatched(statuses: list[str], in_flight: int | None) -> bool:
    """True once any step of a sequence may have reached the device."""
    return bool(statuses) or in_flight is not None
