"""Orchestration for single-device and multi-device simulation runs."""

from __future__ import annotations

import csv
import json
import logging
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

from simulator.mqtt_publisher import MqttDevicePublisher, TelemetryPublisher, serialize_payload
from simulator.profiles import MotorProfileSpec, load_profiles
from simulator.scenarios import (
    DeviceSimulationConfig,
    MotorSimulator,
    ScenarioName,
    derive_device_seed,
)


@dataclass(frozen=True, slots=True)
class SimulationRunSummary:
    """Summary metrics returned after completing a simulation run."""

    devices: int
    total_ticks: int
    published_messages: int
    suppressed_messages: int
    ground_truth_csv: Path
    telemetry_jsonl: Path | None


def load_devices_file(
    devices_file: Path,
    *,
    default_scenario: ScenarioName = ScenarioName.NORMAL,
    base_seed: int = 42,
    default_firmware: str = "1.0.0",
) -> list[DeviceSimulationConfig]:
    """Load and validate multi-device simulation configurations from a JSON file."""
    with devices_file.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)

    items = raw.get("devices", raw) if isinstance(raw, dict) else raw
    if not isinstance(items, list) or not items:
        raise ValueError("devices file must be a non-empty JSON array or {'devices': [...]}")

    configs: list[DeviceSimulationConfig] = []
    seen_ids: set[str] = set()
    for entry in items:
        if not isinstance(entry, dict):
            raise ValueError("each entry in devices file must be a JSON object")
        device_id = str(entry.get("device_id") or entry.get("device") or "").strip()
        profile_id = str(entry.get("motor_profile_id") or entry.get("profile") or "").strip()
        if not device_id or not profile_id:
            raise ValueError("each device entry requires 'device_id' and 'motor_profile_id'")
        if device_id in seen_ids:
            raise ValueError(f"Duplicate device_id '{device_id}' in devices file")
        seen_ids.add(device_id)

        scenario_raw = entry.get("scenario", default_scenario.value)
        scenario = ScenarioName(str(scenario_raw))
        firmware_version = str(entry.get("firmware_version", default_firmware))
        seed_raw = entry.get("seed")
        seed = int(seed_raw) if seed_raw is not None else derive_device_seed(base_seed, device_id)

        configs.append(
            DeviceSimulationConfig(
                device_id=device_id,
                motor_profile_id=profile_id,
                scenario=scenario,
                seed=seed,
                firmware_version=firmware_version,
            )
        )
    return configs


def run_simulation(
    configs: list[DeviceSimulationConfig],
    *,
    profiles: dict[str, MotorProfileSpec] | None = None,
    rate_hz: float = 1.0,
    duration_s: float = 600.0,
    start_time: datetime | None = None,
    ground_truth_csv: Path,
    telemetry_jsonl: Path | None = None,
    publisher: TelemetryPublisher | None = None,
    broker_host: str | None = None,
    broker_port: int = 1883,
    username: str | None = None,
    password: str | None = None,
    dry_run: bool = False,
    sleep_between_ticks: bool = True,
    emit_stdout: bool = False,
    stdout_stream: TextIO | None = None,
    logger: logging.Logger | None = None,
) -> SimulationRunSummary:
    """Execute deterministic simulation across one or more devices."""
    if not configs:
        raise ValueError("At least one device configuration is required")

    sim_logger = logger or logging.getLogger("motorguard.simulator")
    profile_map = profiles if profiles is not None else load_profiles()

    simulators: list[MotorSimulator] = []
    for cfg in configs:
        profile = profile_map.get(cfg.motor_profile_id)
        if profile is None:
            raise ValueError(
                f"Unknown motor profile '{cfg.motor_profile_id}' for '{cfg.device_id}'"
            )
        simulators.append(
            MotorSimulator(
                cfg,
                profile,
                rate_hz=rate_hz,
                duration_s=duration_s,
                start_time=start_time,
            )
        )

    active_publisher: TelemetryPublisher | None = publisher
    owns_publisher = False
    if not dry_run and active_publisher is None:
        if not broker_host:
            raise ValueError("broker_host is required unless dry_run=True or publisher is provided")
        active_publisher = MqttDevicePublisher(
            [cfg.device_id for cfg in configs],
            broker_host=broker_host,
            broker_port=broker_port,
            username=username,
            password=password,
            logger=sim_logger,
        )
        owns_publisher = True

    ground_truth_csv.parent.mkdir(parents=True, exist_ok=True)
    if telemetry_jsonl is not None:
        telemetry_jsonl.parent.mkdir(parents=True, exist_ok=True)

    out_stream = stdout_stream if stdout_stream is not None else sys.stdout
    total_ticks = 0
    published_messages = 0
    suppressed_messages = 0
    n_ticks = simulators[0].n_ticks
    tick_interval_s = 1.0 / rate_hz

    sim_logger.info(
        "Starting motor simulation run",
        extra={
            "sim_fields": {
                "event": "simulation_started",
                "devices": [cfg.device_id for cfg in configs],
                "scenarios": {cfg.device_id: cfg.scenario.value for cfg in configs},
                "rate_hz": rate_hz,
                "duration_s": duration_s,
                "dry_run": dry_run,
                "ground_truth_csv": str(ground_truth_csv),
            }
        },
    )

    if active_publisher is not None:
        active_publisher.connect()

    try:
        with ground_truth_csv.open("w", encoding="utf-8", newline="") as csv_handle:
            csv_writer = csv.writer(csv_handle, lineterminator="\n")
            csv_writer.writerow(["timestamp", "device_id", "scenario", "label", "simulated"])

            jsonl_handle = (
                telemetry_jsonl.open("w", encoding="utf-8", newline="\n")
                if telemetry_jsonl is not None
                else None
            )
            try:
                iterators = [sim.generate() for sim in simulators]
                for tick_idx in range(n_ticks):
                    tick_started = time.monotonic()
                    for sim_iter in iterators:
                        tick = next(sim_iter)
                        total_ticks += 1
                        csv_writer.writerow(
                            [
                                tick.timestamp,
                                tick.device_id,
                                tick.scenario.value,
                                tick.label,
                                "true",
                            ]
                        )

                        if not tick.publish or tick.payload is None:
                            suppressed_messages += 1
                            continue

                        encoded = serialize_payload(tick.payload)
                        if active_publisher is not None:
                            active_publisher.publish_telemetry(tick.device_id, tick.payload)
                        if jsonl_handle is not None:
                            jsonl_handle.write(encoded + "\n")
                        if emit_stdout:
                            out_stream.write(encoded + "\n")
                            out_stream.flush()
                        published_messages += 1

                    if sleep_between_ticks and not dry_run and tick_idx < n_ticks - 1:
                        remaining = tick_interval_s - (time.monotonic() - tick_started)
                        if remaining > 0:
                            time.sleep(remaining)
            finally:
                if jsonl_handle is not None:
                    jsonl_handle.close()
    finally:
        if active_publisher is not None and owns_publisher:
            active_publisher.close()

    sim_logger.info(
        "Completed motor simulation run",
        extra={
            "sim_fields": {
                "event": "simulation_completed",
                "total_ticks": total_ticks,
                "published_messages": published_messages,
                "suppressed_messages": suppressed_messages,
                "ground_truth_csv": str(ground_truth_csv),
            }
        },
    )

    return SimulationRunSummary(
        devices=len(configs),
        total_ticks=total_ticks,
        published_messages=published_messages,
        suppressed_messages=suppressed_messages,
        ground_truth_csv=ground_truth_csv,
        telemetry_jsonl=telemetry_jsonl,
    )
