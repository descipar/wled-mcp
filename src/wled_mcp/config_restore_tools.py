"""The configuration restore tool (issue #348, DEC-045).

The only configuration write of this server: one allowlisted ``POST /json/cfg`` per call,
never repeated, after the target's current configuration was stored, verified by readback.
An optional reboot is a separate ``{"rb": true}`` state request after that. Planning is in
config_restore.py. Contract: docs/contract/configuration-restore.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Final

import anyio
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from wled_mcp.access import ToolClass
from wled_mcp.capabilities import matrix_of
from wled_mcp.client import ClientFailure, Deadline, Endpoint
from wled_mcp.config import Device
from wled_mcp.config_restore import (
    ConfigPlan,
    check_chip,
    check_source,
    check_target,
    has_i2c_pins,
    mismatches,
    network_outputs,
    plan,
    unexpected_changes,
)
from wled_mcp.controller_backups import BackupContent, ControllerBackup, ControllerBackupStore
from wled_mcp.models import Application, DomainError, ErrorCode, Outcome, Verification
from wled_mcp.preset_tools import DESTRUCTIVE
from wled_mcp.presets import DeviceId, parse_store
from wled_mcp.readmodels import as_dict, is_int, read_identity
from wled_mcp.resources import OperationContext, Resources
from wled_mcp.server import Operation

NAME: Final = "wled_restore_backup_configuration"
REBOOT_WAIT_SECONDS: float = 60.0
REBOOT_POLL_SECONDS: float = 1.0
REJECTED_STATUS: Final = frozenset({400, 401, 403})

RECONCILE: Final = (
    "Do not replay the write. Read the controller's settings, then plan again with "
    "dry_run=true; the previous configuration is the backup named in data.prior_backup_id."
)
_NOTHING_SENT: Final = "Nothing was sent to the device."

WARN_SYNC: Final = "Changed UDP sync send settings may affect other controllers."
WARN_LIVE: Final = (
    "A configuration write resets the live transition and UDP sync send toggle to the "
    "configured values; segments can change."
)
WARN_HARDWARE: Final = (
    "A wrong LED or pin setup can leave the strip dark or need physical access. The chip type "
    "check does not distinguish module variants, so check that the pins fit this board."
)
WARN_BUTTONS: Final = (
    "WLED does a factory reset when button 0 is released after more than 10 seconds: presets and "
    "configuration including Wi-Fi are erased and the controller leaves the network. Check that "
    "the restored button settings fit this board's pins."
)
WARN_I2C: Final = (
    "The backup's I2C pins are not restored, because a configured pin blocks every later "
    "restore; set them in the WLED interface afterwards."
)
WARN_NETWORK_OUTPUT: Final = "Network LED outputs send data to the addresses stored in the backup."
WARN_UNVERIFIED: Final = (
    "The readback shows the running configuration; without a verified reboot it is not proven "
    "that it was saved."
)


class RestoreConfigurationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    device_id: DeviceId = Field(description="Target controller")
    backup_id: str = Field(min_length=1, max_length=64)
    source_device_id: DeviceId | None = Field(
        default=None, description="Controller the backup was taken from; default device_id"
    )
    hardware: bool = Field(default=False, description="Also LED, pin and matrix settings")
    reboot: bool = Field(default=False, description="Reboot afterwards if needed")
    dry_run: bool = False


@dataclass(frozen=True)
class Target:
    version: str
    arch: str | None
    uptime: int | None
    info: dict[str, JsonValue]
    configuration: dict[str, JsonValue]


@dataclass
class Progress:
    """What is known so far; the outcome of an interrupted call is built from it."""

    plan: ConfigPlan | None = None
    prior_backup_id: str | None = None
    pruned: int = 0
    dispatched: bool = False
    reboot: str = "not_requested"
    mismatch: list[str] = field(default_factory=list)
    unexpected: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and is_int(value) and 0 <= value <= 1_000_000 else None


def _uptime(value: object) -> int | None:
    """Seconds since boot; long-running controllers report large values."""
    return value if type(value) is int and 0 <= value < 2**63 else None


async def _read(
    resources: Resources, device: Device, endpoint: Endpoint, deadline: Deadline
) -> JsonValue:
    return await resources.client.read(device, endpoint, deadline)


async def _read_target(resources: Resources, device: Device, deadline: Deadline) -> Target:
    info = as_dict(await _read(resources, device, Endpoint.INFO, deadline))
    identity = read_identity(info)
    configuration = await _read(resources, device, Endpoint.CONFIG, deadline)
    arch = info.get("arch")
    return Target(
        identity.version,
        arch[:128] if isinstance(arch, str) else None,
        _uptime(info.get("uptime")),
        info,
        check_target(identity.version, configuration),
    )


def _error(code: ErrorCode, message: str, reconciliation: str = RECONCILE) -> DomainError:
    return DomainError(code=code, message=message, reconciliation=reconciliation)


def build_restore_configuration(resources: Resources, store: ControllerBackupStore) -> Operation:
    def data_of(
        request: RestoreConfigurationRequest, source_device_id: str, progress: Progress
    ) -> dict[str, JsonValue]:
        planned = progress.plan
        if planned is None:
            return {}
        data: dict[str, JsonValue] = {
            "source_device_id": source_device_id,
            "backup_id": request.backup_id,
            "hardware": request.hardware,
            "changes": [change.data() for change in planned.changes],
            "not_restored": [dict(item) for item in planned.not_restored],
            "reboot_required": planned.reboot_required,
        }
        if request.dry_run:
            return data
        data["prior_backup_id"] = progress.prior_backup_id
        data["pruned"] = progress.pruned
        if not planned.reboot_required:
            data["reboot"] = "not_needed"
        else:
            data["reboot"] = progress.reboot
            data["reboot_required"] = progress.reboot != "verified"
        if progress.dispatched:
            data["mismatch"] = list[JsonValue](progress.mismatch)
            data["unexpected_changes"] = list[JsonValue](progress.unexpected)
            data["persistence"] = "verified" if progress.reboot == "verified" else "unverified"
            data["no_replay"] = True
        return data

    def outcome(
        request: RestoreConfigurationRequest,
        source_device_id: str,
        progress: Progress,
        application: Application,
        verification: Verification,
        error: DomainError | None = None,
    ) -> Outcome:
        return Outcome(
            ok=error is None,
            operation=NAME,
            device_id=request.device_id,
            dry_run=request.dry_run,
            application=application,
            verification=verification,
            data=data_of(request, source_device_id, progress),
            warnings=progress.warnings,
            error=error,
        )

    async def preset_warnings(device: Device, planned: ConfigPlan, deadline: Deadline) -> list[str]:
        references = planned.preset_references()
        if not references:
            return []
        try:
            raw = as_dict(await _read(resources, device, Endpoint.PRESETS, deadline))
            missing = sorted(references - set(parse_store(raw).entries))
        except ClientFailure:
            return ["The restored settings refer to presets; their presence was not checked."]
        if not missing:
            return []
        listed = ", ".join(map(str, missing))
        return [f"Preset IDs referenced by the restored settings are absent on it: {listed}."]

    def prior_content(target: Target) -> BackupContent:
        leds = as_dict(target.info.get("leds"))
        return BackupContent(
            target.version,
            target.arch,
            _count(leds.get("count")),
            _count(leds.get("maxseg")),
            matrix_of(target.info),
            {},
            {},
            None,
            target.configuration,
        )

    async def poll_configuration(
        device: Device,
        planned: ConfigPlan,
        arch: str | None,
        deadline: Deadline,
    ) -> tuple[object, list[str] | None]:
        """Poll until the sent values are read back; returns the last readable one."""
        assert planned.payload is not None
        observed: object = None
        missing: list[str] | None = None
        try:
            while True:
                try:
                    value = await _read(resources, device, Endpoint.CONFIG, deadline)
                except ClientFailure:
                    value = None
                if isinstance(value, dict):
                    observed = value
                    missing = mismatches(planned.payload, value, arch)
                    if not missing:
                        break
                await anyio.sleep(min(resources.poll_interval_seconds, deadline.remaining()))
        except ClientFailure:
            pass  # the deadline; the last observation decides
        return observed, missing

    async def reboot(
        device: Device,
        target: Target,
        before: dict[str, JsonValue],
        planned: ConfigPlan,
        progress: Progress,
    ) -> None:
        """One reboot request, then wait for a lower uptime and read back again."""
        assert planned.payload is not None
        per_request = resources.config.http.operation_timeout_seconds
        baseline = target.uptime
        try:
            info = as_dict(
                await _read(resources, device, Endpoint.INFO, Deadline.after(per_request))
            )
            current = _uptime(info.get("uptime"))
            baseline = baseline if current is None else current
        except ClientFailure:
            pass  # the earlier, smaller uptime stays the stricter baseline
        assert baseline is not None
        progress.reboot = "unconfirmed"
        body = resources.client.encode_payload({"rb": True})
        try:
            await resources.client.post_state(device, body, Deadline.after(per_request))
        except ClientFailure:
            progress.warnings.append("The reboot request failed or was not answered.")
        deadline = Deadline.after(REBOOT_WAIT_SECONDS)
        try:
            while True:
                await anyio.sleep(min(REBOOT_POLL_SECONDS, deadline.remaining()))
                step = Deadline(min(deadline.expires, anyio.current_time() + per_request))
                try:
                    info = as_dict(await _read(resources, device, Endpoint.INFO, step))
                    uptime = _uptime(info.get("uptime"))
                    if uptime is None or uptime >= baseline:
                        continue
                    value = await _read(resources, device, Endpoint.CONFIG, step)
                except ClientFailure:
                    continue
                if not isinstance(value, dict):
                    continue
                progress.mismatch = mismatches(planned.payload, value, target.arch)
                progress.unexpected = unexpected_changes(
                    before, value, planned.payload, target.arch
                )
                failed = progress.mismatch or progress.unexpected
                progress.reboot = "mismatch" if failed else "verified"
                return
        except ClientFailure:
            return  # not seen again in time

    async def restore_locked(
        device: Device,
        request: RestoreConfigurationRequest,
        source_device_id: str,
        source: ControllerBackup,
        configuration: dict[str, JsonValue],
        progress: Progress,
    ) -> Outcome:
        per_request = resources.config.http.operation_timeout_seconds

        def planned_for(target: Target) -> ConfigPlan:
            if request.hardware:
                check_chip(source.content.arch, target.arch)
            return plan(
                configuration, target.configuration, hardware=request.hardware, arch=target.arch
            )

        deadline = Deadline.after(per_request)
        target = await _read_target(resources, device, deadline)
        planned = planned_for(target)
        progress.plan = planned
        if request.reboot and planned.reboot_required and target.uptime is None:
            raise ClientFailure(
                "INVALID_RESPONSE",
                "The controller reports no uptime, so a reboot could not be confirmed.",
                reconciliation=_NOTHING_SENT,
            )
        if request.hardware and has_i2c_pins(configuration):
            progress.warnings.append(WARN_I2C)
        if planned.payload is None:
            return outcome(request, source_device_id, progress, "not_attempted", "not_requested")
        body = resources.client.encode_payload(planned.payload)
        if any(path.startswith("if.sync.send.") for path in planned.paths):
            progress.warnings.append(WARN_SYNC)
        progress.warnings.append(WARN_LIVE)
        if any(change.section == "hardware" for change in planned.changes):
            progress.warnings.append(WARN_HARDWARE)
            if any(path.startswith("hw.btn.") for path in planned.paths):
                progress.warnings.append(WARN_BUTTONS)
            if network_outputs(planned.payload):
                progress.warnings.append(WARN_NETWORK_OUTPUT)
        progress.warnings.extend(await preset_warnings(device, planned, deadline))
        if request.dry_run:
            return outcome(request, source_device_id, progress, "not_attempted", "not_requested")

        # The prior configuration is durable before anything is sent.
        with anyio.CancelScope(shield=True):
            saved = await anyio.to_thread.run_sync(store.save, device.id, prior_content(target))
        progress.prior_backup_id = saved.backup_id
        progress.pruned = saved.pruned
        progress.warnings.extend(saved.warnings)
        if saved.pruned:
            progress.warnings.append(
                f"Storing the current configuration removed {saved.pruned} older backup(s) of "
                "this controller (retention limit); they may have held presets."
            )
        await anyio.lowlevel.checkpoint()

        with store.holding(device.id, saved.backup_id):
            conflict = ClientFailure(
                "PRESET_CONFLICT",
                "The controller's configuration changed while the restore was prepared.",
                reconciliation=_NOTHING_SENT,
            )
            try:
                fresh = await _read_target(resources, device, Deadline.after(per_request))
                replanned = planned_for(fresh)
            except ClientFailure as failure:
                if failure.error.code in ("UNSUPPORTED_CAPABILITY", "VALIDATION_ERROR"):
                    raise conflict from None
                raise
            if replanned.changes != planned.changes or replanned.payload is None:
                raise conflict
            progress.plan = planned = replanned
            assert planned.payload is not None
            body = resources.client.encode_payload(planned.payload)

            write = Deadline.after(per_request)
            # Reserve part of the window for the readback after the one dispatch.
            dispatch = Deadline(write.expires - min(1.0, per_request * 0.25))
            dispatch.remaining()
            progress.dispatched = True
            post_failed = False
            try:
                await resources.client.post_config(device, body, dispatch)
            except ClientFailure as failure:
                if failure.http_status in REJECTED_STATUS:
                    progress.dispatched = False
                    return outcome(
                        request,
                        source_device_id,
                        progress,
                        "not_applied",
                        "not_requested",
                        _error(
                            "ACCESS_DENIED",
                            "The controller rejected the configuration write (HTTP "
                            f"{failure.http_status}); a settings PIN lock is one cause.",
                            "Unlock the settings in the WLED interface, then plan again.",
                        ),
                    )
                post_failed = True  # an answer never proves the outcome either way

            observed, missing = await poll_configuration(device, planned, fresh.arch, write)
            assert planned.payload is not None
            if missing is None:
                return outcome(
                    request,
                    source_device_id,
                    progress,
                    "unknown",
                    "unknown",
                    _error("WRITE_OUTCOME_UNKNOWN", "The configuration could not be read back."),
                )
            progress.mismatch = missing
            progress.unexpected = unexpected_changes(
                fresh.configuration, observed, planned.payload, fresh.arch
            )
            if missing and post_failed:
                return outcome(
                    request,
                    source_device_id,
                    progress,
                    "unknown",
                    "unknown",
                    _error(
                        "WRITE_OUTCOME_UNKNOWN",
                        "The write was not answered and the readback does not show it.",
                    ),
                )
            if missing or progress.unexpected:
                return outcome(
                    request,
                    source_device_id,
                    progress,
                    "unknown" if missing else "applied",
                    "mismatch",
                    _error(
                        "VERIFICATION_MISMATCH",
                        "The readback differs from the planned configuration (data.mismatch, "
                        "data.unexpected_changes). Nothing was corrected or rolled back.",
                    ),
                )
            if post_failed:
                progress.warnings.append("Transport error during the write; readback decided.")
            if request.reboot and planned.reboot_required:
                await reboot(device, fresh, fresh.configuration, planned, progress)

        if progress.reboot == "mismatch":
            return outcome(
                request,
                source_device_id,
                progress,
                "applied",
                "mismatch",
                _error(
                    "VERIFICATION_MISMATCH",
                    "After the reboot the configuration differs from the planned one.",
                ),
            )
        if progress.reboot == "unconfirmed":
            return outcome(
                request,
                source_device_id,
                progress,
                "unknown",
                "unknown",
                _error(
                    "WRITE_OUTCOME_UNKNOWN",
                    "The configuration was read back before the reboot, but the controller was "
                    "not confirmed to be back within the wait time.",
                    "Check the controller; do not send the reboot or the write again blindly.",
                ),
            )
        if progress.reboot != "verified":
            progress.warnings.append(WARN_UNVERIFIED)
            if planned.reboot_required:
                progress.warnings.append(
                    "A reboot is required. Nothing is left to send, so a later call cannot "
                    "reboot: restart the controller in its interface or by power."
                )
        return outcome(request, source_device_id, progress, "applied", "verified")

    async def restore_configuration(arguments: dict[str, Any]) -> Outcome:
        request = RestoreConfigurationRequest.model_validate(arguments)
        source_device_id = request.source_device_id or request.device_id
        progress = Progress()

        def failed(failure: ClientFailure, device_id: str | None) -> Outcome:
            return Outcome(
                ok=False,
                operation=NAME,
                device_id=device_id,
                dry_run=request.dry_run,
                application="not_attempted",
                verification="not_requested",
                data=(
                    {"prior_backup_id": progress.prior_backup_id, "pruned": progress.pruned}
                    if progress.prior_backup_id
                    else {}
                ),
                warnings=progress.warnings,
                error=failure.error,
            )

        try:
            device = resources.resolve(request.device_id)
        except ClientFailure as failure:
            return failed(failure, None)

        def interrupted(message: str) -> Outcome:
            return outcome(
                request,
                source_device_id,
                progress,
                "unknown",
                "unknown",
                _error("WRITE_OUTCOME_UNKNOWN", message),
            )

        try:
            resources.require_write(device.id)  # G3: this path posts outside the engines
            store.check_ids(source_device_id, request.backup_id)
            with store.holding(source_device_id, request.backup_id):
                source = await anyio.to_thread.run_sync(
                    store.load, source_device_id, request.backup_id
                )
                configuration = check_source(
                    source.content.firmware_version, source.content.configuration
                )
                per_request = resources.config.http.operation_timeout_seconds
                # Lock wait, planning, write and, on request, the reboot wait.
                bound = per_request * 5 + (REBOOT_WAIT_SECONDS if request.reboot else 0) + 1.0
                with anyio.fail_after(bound):
                    async with resources.locks[device.id]:
                        context = OperationContext(
                            device, resources.client, Deadline(0.0), store=resources.backups
                        )
                        with resources.holding(context):
                            return await restore_locked(
                                device,
                                request,
                                source_device_id,
                                source,
                                configuration,
                                progress,
                            )
        except ClientFailure as failure:
            if progress.dispatched:
                return interrupted("The restore failed after the write was sent.")
            return failed(failure, device.id)
        except TimeoutError:
            if progress.dispatched:
                return interrupted("The deadline expired after the write was sent.")
            return failed(
                ClientFailure("TIMEOUT", "Operation deadline expired.", retryable=True), device.id
            )
        except Exception:
            if progress.dispatched:
                return interrupted("The restore stopped unexpectedly after the write.")
            return failed(
                ClientFailure(
                    "VALIDATION_ERROR",
                    "Restore preparation failed.",
                    reconciliation=_NOTHING_SENT,
                ),
                device.id,
            )

    return Operation(
        name=NAME,
        tool_class=ToolClass.MANAGE,
        group="backup",
        description=(
            "Overwrite settings with a controller backup: name, light, boot, timers, sync and "
            "time; LED, pin (not I2C) and matrix settings only with hardware=true and same chip. "
            "Never writes network, AP, Wi-Fi, Ethernet, security, MQTT, Hue, Alexa, realtime, "
            "DMX or usermod settings. Use dry_run=true first: it lists every change and what is "
            "left out. Saves the current configuration first (data.prior_backup_id), writes "
            "once, verifies by readback, never retries or rolls back. Pass reboot=true in the "
            "same call when a reboot is needed."
        ),
        request_model=RestoreConfigurationRequest,
        execute=restore_configuration,
        annotations=DESTRUCTIVE,
    )
