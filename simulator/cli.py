"""CLI entrypoint for the MotorGuard AI simulated motor telemetry publisher."""

from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Sequence
from pathlib import Path

from simulator.logging_utils import configure_simulator_logger
from simulator.profiles import load_profiles
from simulator.runner import load_devices_file, run_simulation
from simulator.scenarios import (
    DeviceSimulationConfig,
    ScenarioName,
    parse_start_time,
)


def _load_dotenv_if_present(dotenv_path: Path | None = None) -> None:
    """Populate missing environment variables from .env without overriding existing env."""
    candidate = dotenv_path or (Path.cwd() / ".env")
    if not candidate.is_file():
        return
    for raw_line in candidate.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def _parse_broker(raw_broker: str, default_port: int) -> tuple[str, int]:
    cleaned = raw_broker.strip()
    for prefix in ("mqtt://", "tcp://"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix) :]
    if ":" in cleaned:
        host, _, port_str = cleaned.rpartition(":")
        if host and port_str.isdigit():
            return host, int(port_str)
    return cleaned, default_port


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser for `python -m simulator`."""
    parser = argparse.ArgumentParser(
        prog="python -m simulator",
        description=(
            "MotorGuard AI motor simulator (SIMULATED DATA ONLY). "
            "Publishes contract-validated telemetry over MQTT and writes a ground-truth CSV."
        ),
    )
    parser.add_argument("--device", help="Device ID (e.g. MG-DEV-001)")
    parser.add_argument("--profile", help="Motor profile ID (e.g. MG-MOTOR-001)")
    parser.add_argument(
        "--scenario",
        choices=[s.value for s in ScenarioName],
        default=ScenarioName.NORMAL.value,
        help="Simulation scenario name (default: normal)",
    )
    parser.add_argument(
        "--devices-file",
        type=Path,
        help="Path to JSON file defining multiple simulated devices",
    )
    parser.add_argument(
        "--profiles-file",
        type=Path,
        help="Optional JSON file defining additional or custom motor profiles",
    )
    parser.add_argument(
        "--rate-hz",
        type=float,
        default=1.0,
        help="Telemetry publish frequency in Hz (default: 1.0)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic PRNG seed (default: 42)",
    )
    parser.add_argument(
        "--duration-s",
        type=float,
        default=600.0,
        help="Simulation duration in seconds (default: 600.0)",
    )
    parser.add_argument(
        "--start-time",
        default=None,
        help=(
            "Initial UTC ISO-8601 timestamp (e.g. 2026-12-12T00:00:00Z) or 'now'. "
            "Defaults to a fixed timestamp so the same seed yields byte-identical output."
        ),
    )
    parser.add_argument(
        "--firmware-version",
        default="1.0.0",
        help="Simulated firmware SemVer string (default: 1.0.0)",
    )
    parser.add_argument(
        "--broker",
        default=None,
        help="MQTT broker host or host:port (env: MQTT_BROKER_HOST, default: localhost)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="MQTT broker port (env: MQTT_BROKER_PORT, default: 1883)",
    )
    parser.add_argument(
        "--username",
        default=None,
        help="MQTT username (env: MQTT_DEVICE_USER)",
    )
    parser.add_argument(
        "--password",
        default=None,
        help="MQTT password (env: MQTT_DEVICE_PASSWORD)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("simulator/output"),
        help="Directory for ground_truth.csv and simulator.log (default: simulator/output)",
    )
    parser.add_argument(
        "--ground-truth-csv",
        type=Path,
        default=None,
        help="Explicit output path for ground-truth CSV (overrides <output-dir>/ground_truth.csv)",
    )
    parser.add_argument(
        "--output-jsonl",
        type=Path,
        default=None,
        help="Optional path to write published telemetry payloads as JSON lines",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="Optional structured log file path (defaults to <output-dir>/simulator.log)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate, validate, and write ground-truth CSV without connecting to MQTT",
    )
    parser.add_argument(
        "--fast",
        "--no-sleep",
        dest="no_sleep",
        action="store_true",
        help="Do not sleep 1/rate-hz between ticks when publishing",
    )
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="Write generated telemetry JSON lines to stdout",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Reduce log verbosity to WARNING",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the simulator CLI and return an exit status code."""
    _load_dotenv_if_present()
    parser = build_parser()
    args = parser.parse_args(argv)

    output_dir: Path = args.output_dir
    log_path: Path = args.log_file if args.log_file is not None else (output_dir / "simulator.log")
    logger = configure_simulator_logger(
        log_file=log_path,
        level=logging.WARNING if args.quiet else logging.INFO,
    )

    if args.devices_file is not None:
        configs = load_devices_file(
            args.devices_file,
            default_scenario=ScenarioName(args.scenario),
            base_seed=args.seed,
            default_firmware=args.firmware_version,
        )
    else:
        if not args.device or not args.profile:
            parser.error("Provide both --device and --profile, or specify --devices-file.")
        configs = [
            DeviceSimulationConfig(
                device_id=args.device,
                motor_profile_id=args.profile,
                scenario=ScenarioName(args.scenario),
                seed=args.seed,
                firmware_version=args.firmware_version,
            )
        ]

    profiles = load_profiles(args.profiles_file)
    start_time = parse_start_time(args.start_time)

    env_port = int(os.getenv("MQTT_BROKER_PORT", "1883"))
    default_port = args.port if args.port is not None else env_port
    raw_broker = (
        args.broker if args.broker is not None else os.getenv("MQTT_BROKER_HOST", "localhost")
    )
    broker_host, parsed_port = _parse_broker(raw_broker, default_port)
    broker_port = args.port if args.port is not None else parsed_port

    username = args.username if args.username is not None else os.getenv("MQTT_DEVICE_USER")
    password = args.password if args.password is not None else os.getenv("MQTT_DEVICE_PASSWORD")

    ground_truth_csv = (
        args.ground_truth_csv
        if args.ground_truth_csv is not None
        else (output_dir / "ground_truth.csv")
    )

    run_simulation(
        configs,
        profiles=profiles,
        rate_hz=args.rate_hz,
        duration_s=args.duration_s,
        start_time=start_time,
        ground_truth_csv=ground_truth_csv,
        telemetry_jsonl=args.output_jsonl,
        broker_host=broker_host,
        broker_port=broker_port,
        username=username,
        password=password,
        dry_run=args.dry_run,
        sleep_between_ticks=not args.no_sleep,
        emit_stdout=args.stdout,
        logger=logger,
    )
    return 0
