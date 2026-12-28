"""Controller backup and preset restore tools (issues #347 and #348).

``wled_create_backup`` only reads devices and writes one server file per controller;
``wled_restore_backup_presets`` writes entries through the same per-entry state and
playlist routes, snapshots and verification as the bundle import. Backup content is never
returned or logged. Contract: docs/contract/controller-backup.md.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Final

import anyio
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from wled_mcp.access import ToolClass
from wled_mcp.backup_restore import (
    OUTCOMES,
    RestorePlan,
    needed_catalogs,
    plan_restore,
    selection,
)
from wled_mcp.backups import Firmware
from wled_mcp.bundle_tools import (
    READING,
    EntryResult,
    Progress,
    _preparation_timeout,
    execute_writes,
    stop_result,
)
from wled_mcp.bundles import (
    MAX_CATALOG_ID,
    MAX_IMPORT_ENTRIES,
    BundleEntry,
    ImportPlan,
    Mappings,
    Target,
    parse_id_keys,
)
from wled_mcp.capabilities import aggregate_cct, matrix_of
from wled_mcp.catalogs import load_catalog
from wled_mcp.client import ClientFailure, Deadline, Endpoint
from wled_mcp.config import Device
from wled_mcp.config_restore import is_complete
from wled_mcp.config_restore_tools import build_restore_configuration
from wled_mcp.controller_backups import BackupContent, ControllerBackupStore, Saved
from wled_mcp.models import DomainError, Outcome
from wled_mcp.preset_tools import DESTRUCTIVE, READ_ONLY
from wled_mcp.preset_writes import Route, live_before, route_payload
from wled_mcp.presets import DeviceId, PresetId, classify, entry_name, parse_store
from wled_mcp.readmodels import as_dict, is_int, read_identity
from wled_mcp.resources import OperationContext, Resources
from wled_mcp.server import Operation
from wled_mcp.write_warnings import SYNC_SEND_WARNING, sync_send_enabled

MAX_PARALLEL: Final = 4
MAX_NAME: Final = 256

RESTORE_RECONCILE: Final = (
    "Read the target's presets before any new attempt; do not replay a write. Verified "
    "entries stay written, snapshots are kept and a new call skips identical entries."
)
PREPARATION_RECONCILE: Final = (
    "Nothing was sent to the device; snapshots already taken are kept. A new call plans "
    "afresh. For slow snapshot storage raise http.operation_timeout_seconds or restore "
    "fewer presets."
)
LIVE_EFFECT: Final = (
    "Each state preset is applied to the lights as it is written, and a playlist starts "
    "playing; the lighting before the restore is not restored."
)


class CreateBackupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device_ids: list[DeviceId] | None = Field(default=None, min_length=1, max_length=256)
    all_devices: bool = False
    dry_run: bool = False

    @model_validator(mode="after")
    def one_selector(self) -> CreateBackupRequest:
        if (self.device_ids is None) != self.all_devices:
            raise ValueError("pass exactly one of device_ids and all_devices=true")
        if self.device_ids is not None and len(set(self.device_ids)) != len(self.device_ids):
            raise ValueError("device_ids must be unique")
        return self


class ListBackupsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device_id: DeviceId | None = None


class RestoreBackupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device_id: DeviceId = Field(description="Target controller")
    backup_id: str = Field(min_length=1, max_length=64)
    source_device_id: DeviceId | None = Field(
        default=None, description="Controller the backup was taken from; default device_id"
    )
    preset_ids: list[PresetId] | None = Field(default=None, min_length=1, max_length=250)
    overwrite: bool = False
    effect_map: dict[str, int] | None = Field(default=None, max_length=512)
    palette_map: dict[str, int] | None = Field(default=None, max_length=512)
    dry_run: bool = False

    @field_validator("preset_ids")
    @classmethod
    def unique(cls, value: list[int] | None) -> list[int] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("preset_ids must be unique")
        return value

    @field_validator("effect_map", "palette_map")
    @classmethod
    def catalog_maps(cls, value: dict[str, int] | None) -> dict[str, int] | None:
        parsed = parse_id_keys(value, 0, MAX_CATALOG_ID, "catalog map")
        if any(not 0 <= target <= MAX_CATALOG_ID for target in parsed.values()):
            raise ValueError("catalog map targets are out of range")
        return value


def _failed(
    name: str,
    device_id: str | None,
    failure: ClientFailure,
    *,
    dry_run: bool = False,
    data: dict[str, JsonValue] | None = None,
    warnings: list[str] | None = None,
) -> Outcome:
    return Outcome(
        ok=False,
        operation=name,
        device_id=device_id,
        dry_run=dry_run,
        application="not_attempted",
        verification="not_requested",
        data=data or {},
        warnings=warnings or [],
        error=failure.error,
    )


def _count(leds: dict[str, JsonValue], key: str) -> int | None:
    value = leds.get(key)
    return value if isinstance(value, int) and is_int(value) and 0 <= value <= 1_000_000 else None


async def _names(context: OperationContext, endpoint: Endpoint) -> dict[int, str]:
    value = await context.read(endpoint)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ClientFailure("INVALID_RESPONSE", f"Device returned a malformed {endpoint.label}.")
    return {
        index: item
        for index, item in enumerate(value)
        if isinstance(item, str) and 0 < len(item) <= MAX_NAME
    }


async def _read_configuration(
    context: OperationContext,
) -> tuple[dict[str, JsonValue] | None, DomainError | None]:
    """The configuration, or why it is missing; a failure never loses the presets."""
    # Leave time to store the presets when this read is what runs out of time.
    remaining = context.deadline.remaining()
    bounded = Deadline(context.deadline.expires - min(1.0, remaining * 0.25))
    try:
        value = await context.client.read(context.device, Endpoint.CONFIG, bounded)
    except ClientFailure as failure:
        return None, failure.error
    if not isinstance(value, dict) or not is_complete(value):
        return None, DomainError(
            code="INVALID_RESPONSE",
            message="The controller's configuration was incomplete and was not stored.",
            reconciliation="Nothing was written to the device.",
        )
    return value, None


async def _read_content(context: OperationContext) -> BackupContent:
    info = as_dict(await context.read(Endpoint.INFO))
    identity = read_identity(info)
    raw = await context.read(Endpoint.PRESETS)
    if not isinstance(raw, dict):
        raise ClientFailure("INVALID_RESPONSE", "Device returned a malformed preset file.")
    store = parse_store(raw)
    if store.malformed_keys:  # a backup must not lose an entry
        raise ClientFailure(
            "INVALID_RESPONSE", "The preset file contains unrecognized keys; no backup was made."
        )
    entries = tuple(
        BundleEntry(identifier, entry_name(entry), classify(entry)[0], entry)
        for identifier, entry in store.entries.items()
    )
    leds = as_dict(info.get("leds"))
    arch = info.get("arch")
    return BackupContent(
        identity.version,
        arch[:128] if isinstance(arch, str) else None,
        _count(leds, "count"),
        _count(leds, "maxseg"),
        matrix_of(info),
        await _names(context, Endpoint.EFFECTS),
        await _names(context, Endpoint.PALETTES),
        entries,
    )


def build_backup_operations(resources: Resources) -> tuple[Operation, ...]:
    """Create, list and restore, in registry order."""
    # One store per server; separate from the preset snapshots, same retention setting.
    store = ControllerBackupStore(
        resources.config.data_dir / "controller-backups",
        resources.config.backups.retain_per_device,
        lambda: resources.clock.now(),
    )

    # ------------------------------------------------------------------ create

    async def back_up(device_id: str, dry_run: bool) -> tuple[dict[str, JsonValue], list[str]]:
        entry: dict[str, JsonValue] = {
            "device_id": device_id,
            "status": "failed",
            "backup_id": None,
            "preset_count": None,
            "pruned": 0,
            "error": None,
        }
        saved: Saved | None = None
        count = 0
        missing: DomainError | None = None
        try:
            resources.require_access(device_id, ToolClass.MANAGE)
            async with resources.operation(device_id) as context:
                content = await _read_content(context)
                configuration, missing = await _read_configuration(context)
                content = replace(content, configuration=configuration)
                count = len(content.presets or ())
                if dry_run:
                    await anyio.to_thread.run_sync(store.check_size, device_id, content)
                else:
                    # Shielded: a cancelled call must not leave a half-promoted file.
                    with anyio.CancelScope(shield=True):
                        saved = await anyio.to_thread.run_sync(store.save, device_id, content)
        except ClientFailure as failure:
            if saved is None:  # a deadline that expired after the file is durable is no failure
                entry["error"] = failure.error.model_dump(mode="json")
                return entry, []
        except Exception:
            if saved is None:
                entry["error"] = DomainError(
                    code="BACKUP_FAILED",
                    message="The backup of this controller failed.",
                    reconciliation="Nothing was written to the device.",
                ).model_dump(mode="json")
                return entry, []
        entry["status"] = "would_save" if dry_run else "saved"
        entry["preset_count"] = count
        if missing is not None:  # the presets are stored, the controller still counts as failed
            entry["status"] = "failed"
            entry["error"] = missing.model_dump(mode="json")
        if saved is None:
            return entry, []
        entry["backup_id"], entry["pruned"] = saved.backup_id, saved.pruned
        return entry, [f"{device_id}: {warning}" for warning in saved.warnings]

    async def create_backup(arguments: dict[str, Any]) -> Outcome:
        name = "wled_create_backup"
        request = CreateBackupRequest.model_validate(arguments)
        if request.device_ids is None:
            selected = [device.id for device in resources.inventory]
        else:
            selected = request.device_ids
            try:
                for device_id in selected:
                    resources.resolve(device_id)
            except ClientFailure as failure:
                return _failed(name, None, failure, dry_run=request.dry_run)
        results: list[tuple[dict[str, JsonValue], list[str]] | None] = [None] * len(selected)
        pending = iter(enumerate(selected))

        async def worker() -> None:
            for index, device_id in pending:
                results[index] = await back_up(device_id, request.dry_run)

        async with anyio.create_task_group() as group:
            for _ in range(min(MAX_PARALLEL, len(selected))):
                group.start_soon(worker)
        devices = [result[0] for result in results if result is not None]
        warnings = [warning for result in results if result is not None for warning in result[1]]
        failed = [entry for entry in devices if entry["status"] == "failed"]
        return Outcome(
            ok=not failed,
            operation=name,
            device_id=None,
            dry_run=request.dry_run,
            application="not_attempted",
            verification="not_requested",
            data={
                "devices": list[JsonValue](devices),
                "summary": {
                    "total": len(devices),
                    "succeeded": len(devices) - len(failed),
                    "failed": len(failed),
                },
            },
            warnings=warnings,
            error=DomainError.model_validate(failed[0]["error"]) if failed else None,
        )

    # ------------------------------------------------------------------ list

    async def list_backups(arguments: dict[str, Any]) -> Outcome:
        name = "wled_list_backups"
        request = ListBackupsRequest.model_validate(arguments)
        try:
            found, invalid, warnings = await anyio.to_thread.run_sync(
                store.list_backups, request.device_id
            )
        except ClientFailure as failure:
            return _failed(name, request.device_id, failure)
        return Outcome(
            ok=True,
            operation=name,
            device_id=request.device_id,
            application="not_attempted",
            verification="not_requested",
            data={
                "backups": [item.data() for item in found],
                "count": len(found),
                "invalid_count": invalid,
            },
            warnings=warnings,
        )

    # ------------------------------------------------------------------ restore

    def sendable(route: Route, entry: dict[str, JsonValue], preset_id: int) -> None:
        resources.client.encode_payload(route_payload(route, entry, preset_id))

    async def read_target(
        context: OperationContext, content: BackupContent, selected: list[BundleEntry]
    ) -> tuple[Target, Firmware, bool]:
        info = as_dict(await context.read(Endpoint.INFO))
        identity = read_identity(info)
        state = as_dict(await context.read(Endpoint.STATE))
        presets = parse_store(as_dict(await context.read(Endpoint.PRESETS)))
        presets.require_wellformed()
        need_effects, need_palettes = needed_catalogs(content, selected)
        effects = palettes = None
        if need_effects:
            effects = (await load_catalog(context, resources.metadata_cache, "effects")).entry.names
        if need_palettes:
            palettes = (
                await load_catalog(context, resources.metadata_cache, "palettes")
            ).entry.names
        leds = as_dict(info.get("leds"))
        target = Target(
            store=presets,
            firmware_version=identity.version,
            led_count=_count(leds, "count"),
            max_segments=_count(leds, "maxseg"),
            matrix=matrix_of(info),
            cct=aggregate_cct(info),
            effects=effects,
            palettes=palettes,
            before=live_before(state),
        )
        return target, Firmware(identity.version, identity.build_id), sync_send_enabled(state)

    def result_data(
        plan: RestorePlan,
        progress: Progress,
        request: RestoreBackupRequest,
        source_device_id: str,
    ) -> dict[str, JsonValue]:
        results = {result.planned.destination: result for result in progress.results}
        entries: list[JsonValue] = []
        counts = dict.fromkeys(OUTCOMES, 0)
        for decision in plan.decisions:
            planned = decision.planned
            counts[decision.outcome] += 1
            result = results.get(planned.destination)
            item: dict[str, JsonValue] = {
                "source_id": planned.source.source_id,
                "destination_id": planned.destination,
                "name": planned.source.name,
                "type": planned.source.type,
                "route": planned.route,
                "outcome": decision.outcome,
                "status": "not_attempted" if planned.position is not None else "skipped",
                "reason": decision.reason,
            }
            if result is not None:
                written = result.data()
                written.pop("observed", None)  # backup content is never returned (BAK-02)
                item.update(written)
            if planned.mappings:
                item["catalog_mappings"] = list(planned.mappings)
            entries.append(item)
        return {
            "source_device_id": source_device_id,
            "backup_id": request.backup_id,
            "entries": entries,
            "counts": dict(counts),
            "required_mappings": list(plan.required_mappings),
            "snapshot_ids": list(progress.backup_ids),
            "live_effect": LIVE_EFFECT,
            "previous_lighting_restored": False,
            **({"no_replay": True} if progress.dispatched else {}),
        }

    def outcome_of(
        name: str,
        device_id: str,
        plan: RestorePlan,
        progress: Progress,
        data: dict[str, JsonValue],
        warnings: list[str],
    ) -> Outcome:
        results = progress.results
        verified = sum(1 for result in results if result.status == "verified")
        failing = next((result for result in results if result.status != "verified"), None)
        all_warnings = [*plan.warnings, *warnings, *progress.backup_warnings]
        interference = sorted({i for result in results for i in result.interference})
        if interference:
            data["interference"] = list[JsonValue](interference)
            all_warnings.append(
                "Unrelated preset entries changed during the restore (IDs in "
                "data.interference); they were reported, not corrected."
            )
        if any(result.transport_error for result in results):
            all_warnings.append("Transport error during a write; outcome decided by readback.")
        if failing is None:
            return Outcome(
                ok=True,
                operation=name,
                device_id=device_id,
                application="applied" if results else "not_attempted",
                verification="verified" if results else "not_requested",
                data=data,
                warnings=all_warnings,
            )
        application, verification, error = stop_result(
            failing, verified, progress, RESTORE_RECONCILE
        )
        return Outcome(
            ok=False,
            operation=name,
            device_id=device_id,
            application=application,
            verification=verification,
            data=data,
            warnings=all_warnings,
            error=error,
        )

    async def restore_locked(
        name: str,
        device: Device,
        request: RestoreBackupRequest,
        content: BackupContent,
        selected: list[BundleEntry],
    ) -> Outcome:
        device_id = device.id
        source_device_id = request.source_device_id or device_id
        mappings = Mappings(
            ids={},
            effects=parse_id_keys(request.effect_map, 0, MAX_CATALOG_ID, "effect_map"),
            palettes=parse_id_keys(request.palette_map, 0, MAX_CATALOG_ID, "palette_map"),
            overwrite=frozenset(),
        )
        # Time bounds of the import (ISSUE-117-DEC-001), from the moment the lock is held.
        per_write = resources.config.http.operation_timeout_seconds
        most = min(len(selected), MAX_IMPORT_ENTRIES)
        locked_seconds = per_write * (most * (2 if request.overwrite else 1) + 2) + 1.0
        progress = Progress(noun="restore", preparation_reconcile=PREPARATION_RECONCILE)
        context = OperationContext(device, resources.client, Deadline(0.0), store=resources.backups)
        plan: RestorePlan | None = None
        sync = False
        warnings: list[str] = []
        try:
            try:
                with anyio.fail_after(locked_seconds):
                    async with resources.locks[device_id]:
                        with resources.holding(context):
                            start = anyio.current_time()
                            context.deadline = Deadline(start + per_write)
                            progress.records = context.backup_records
                            progress.step, progress.bound = READING, per_write
                            target, firmware, sync = await read_target(context, content, selected)
                            plan = plan_restore(
                                content, selected, target, mappings, request.overwrite, sendable
                            )
                            order = plan.write_order()
                            occupied = sum(1 for entry in order if entry.existing is not None)
                            if request.dry_run:
                                data = result_data(plan, progress, request, source_device_id)
                                data["write_order"] = [entry.destination for entry in order]
                                data["live_before"] = target.before
                                data["backup_required"] = False
                                if occupied:
                                    data.update(
                                        await anyio.to_thread.run_sync(
                                            resources.backups.plan_backup, device_id
                                        )
                                    )
                                return Outcome(
                                    ok=True,
                                    operation=name,
                                    device_id=device_id,
                                    dry_run=True,
                                    application="not_attempted",
                                    verification="not_requested",
                                    data=data,
                                    warnings=[
                                        *plan.warnings,
                                        *([SYNC_SEND_WARNING] if sync and order else []),
                                    ],
                                )
                            if order:
                                progress.results = [EntryResult(planned) for planned in order]
                                progress.occupied = occupied
                                progress.bound = per_write * (occupied + 2)
                                context.deadline = Deadline(start + progress.bound)
                                overall = Deadline(start + progress.bound + per_write * len(order))
                                await execute_writes(
                                    resources,
                                    device,
                                    context,
                                    ImportPlan(order, [], [], []),
                                    firmware,
                                    progress,
                                    overall,
                                    per_write,
                                    plan.relied,
                                )
            except TimeoutError:
                progress.call_bound = locked_seconds
                raise ClientFailure(
                    "TIMEOUT", "Operation deadline expired.", retryable=True
                ) from None
        except ClientFailure as failure:
            if plan is None or not progress.dispatched:
                if failure.error.code == "TIMEOUT" and progress.step is not None:
                    failure = _preparation_timeout(progress, failure)
                return _failed(
                    name,
                    device_id,
                    failure,
                    dry_run=request.dry_run,
                    data={"snapshot_ids": list[JsonValue](progress.backup_ids)}
                    if progress.records
                    else {},
                    warnings=progress.backup_warnings,
                )
            progress.stop_error = progress.stop_error or failure.error
            warnings.append("The restore's overall deadline expired.")
        except Exception:
            if plan is None or not progress.dispatched:
                return _failed(
                    name,
                    device_id,
                    ClientFailure("VALIDATION_ERROR", "Restore preparation failed."),
                    dry_run=request.dry_run,
                    data={"snapshot_ids": list[JsonValue](progress.backup_ids)}
                    if progress.records
                    else {},
                )
            warnings.append("The restore stopped unexpectedly after a write.")
        assert plan is not None
        if sync and progress.dispatched:
            warnings.append(SYNC_SEND_WARNING)
        data = result_data(plan, progress, request, source_device_id)
        return outcome_of(name, device_id, plan, progress, data, warnings)

    async def restore_backup_presets(arguments: dict[str, Any]) -> Outcome:
        name = "wled_restore_backup_presets"
        request = RestoreBackupRequest.model_validate(arguments)
        try:
            device = resources.resolve(request.device_id)
        except ClientFailure as failure:
            return _failed(name, None, failure, dry_run=request.dry_run)
        source = request.source_device_id or device.id
        try:
            resources.require_write(device.id)  # G3: this path posts outside the engines
            store.check_ids(source, request.backup_id)
            with store.holding(source, request.backup_id):
                backup = await anyio.to_thread.run_sync(store.load, source, request.backup_id)
                if backup.content.presets is None:
                    raise ClientFailure(
                        "VALIDATION_ERROR",
                        "This backup holds no presets.",
                        reconciliation="Nothing was read from or written to a device.",
                    )
                selected = selection(backup.content, request.preset_ids)
                return await restore_locked(name, device, request, backup.content, selected)
        except ClientFailure as failure:
            return _failed(name, device.id, failure, dry_run=request.dry_run)

    return (
        Operation(
            name="wled_create_backup",
            tool_class=ToolClass.MANAGE,
            group="backup",
            description=(
                "Back up presets, playlists and configuration of the listed device_ids, or of "
                "all controllers with all_devices=true, to one server file each. Only "
                "reads the controllers; one failure does not stop the others (data.devices). "
                "Beyond the retention limit the oldest backups of a controller are deleted. Use "
                "dry_run=true to check without writing a file."
            ),
            request_model=CreateBackupRequest,
            execute=create_backup,
            annotations=DESTRUCTIVE,
        ),
        Operation(
            name="wled_list_backups",
            tool_class=ToolClass.READ,
            group="backup",
            description=(
                "List stored controller backups, newest first, with metadata only (never "
                "preset content). No device I/O."
            ),
            request_model=ListBackupsRequest,
            execute=list_backups,
            annotations=READ_ONLY,
        ),
        Operation(
            name="wled_restore_backup_presets",
            tool_class=ToolClass.MANAGE,
            group="backup",
            description=(
                "Write backed-up presets and playlists to a controller under their original "
                "IDs. LIVE EFFECT: each preset is applied to the lights as it is written and a "
                "playlist starts; previous lighting is not restored. Occupied IDs are skipped "
                "unless overwrite=true (snapshot first); other presets stay. Every entry is "
                "listed with its outcome; at most 50 writes and one playlist per call, repeat "
                "for deferred ones. Never replayed; stops at the first unverified write. Use "
                "dry_run=true when unsure."
            ),
            request_model=RestoreBackupRequest,
            execute=restore_backup_presets,
            annotations=DESTRUCTIVE,
        ),
        build_restore_configuration(resources, store),
    )
