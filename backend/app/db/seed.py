"""Idempotent seed script for demo motor profiles (PLACEHOLDER DEMO VALUE)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.db.models import MotorProfile
from app.db.session import create_db_engine, create_session_factory

DEMO_THRESHOLD_NOTE = "PLACEHOLDER DEMO VALUE"


def _threshold(
    *,
    unit: str,
    warn_min: float | None,
    warn_max: float | None,
    critical_min: float | None,
    critical_max: float | None,
) -> dict[str, Any]:
    return {
        "unit": unit,
        "warn_min": warn_min,
        "warn_max": warn_max,
        "critical_min": critical_min,
        "critical_max": critical_max,
        "label": DEMO_THRESHOLD_NOTE,
    }


def build_demo_motor_profiles() -> list[dict[str, Any]]:
    """Return deterministic single-phase and three-phase demo motor profiles."""
    return [
        {
            "id": "MG-MOTOR-001",
            "motor_type": "single_phase",
            "rated_voltage_v": 230.0,
            "rated_current_a": 4.5,
            "rated_frequency_hz": 50.0,
            "rated_speed_rpm": 1440.0,
            "pole_count": 4,
            "duty_class": "S1",
            "thresholds": {
                "label": DEMO_THRESHOLD_NOTE,
                "temperature_c": _threshold(
                    unit="C", warn_min=None, warn_max=70.0, critical_min=None, critical_max=85.0
                ),
                "rpm": _threshold(
                    unit="rpm",
                    warn_min=1360.0,
                    warn_max=1500.0,
                    critical_min=1280.0,
                    critical_max=1550.0,
                ),
                "frequency_hz": _threshold(
                    unit="Hz", warn_min=48.5, warn_max=51.5, critical_min=47.0, critical_max=53.0
                ),
                "voltage_v": _threshold(
                    unit="V", warn_min=207.0, warn_max=253.0, critical_min=195.0, critical_max=260.0
                ),
                "current_a": _threshold(
                    unit="A", warn_min=None, warn_max=4.95, critical_min=None, critical_max=5.6
                ),
                "vibration_rms_g": _threshold(
                    unit="g", warn_min=None, warn_max=0.45, critical_min=None, critical_max=0.80
                ),
                "vibration_peak_g": _threshold(
                    unit="g", warn_min=None, warn_max=1.50, critical_min=None, critical_max=2.50
                ),
                "vibration_crest_factor": _threshold(
                    unit="", warn_min=None, warn_max=4.0, critical_min=None, critical_max=5.5
                ),
                "vibration_kurtosis": _threshold(
                    unit="", warn_min=None, warn_max=4.5, critical_min=None, critical_max=6.0
                ),
            },
        },
        {
            "id": "MG-MOTOR-002",
            "motor_type": "three_phase",
            "rated_voltage_v": 400.0,
            "rated_current_a": 11.5,
            "rated_frequency_hz": 50.0,
            "rated_speed_rpm": 1470.0,
            "pole_count": 4,
            "duty_class": "S1",
            "thresholds": {
                "label": DEMO_THRESHOLD_NOTE,
                "temperature_c": _threshold(
                    unit="C", warn_min=None, warn_max=75.0, critical_min=None, critical_max=90.0
                ),
                "rpm": _threshold(
                    unit="rpm",
                    warn_min=1400.0,
                    warn_max=1510.0,
                    critical_min=1330.0,
                    critical_max=1560.0,
                ),
                "frequency_hz": _threshold(
                    unit="Hz", warn_min=48.5, warn_max=51.5, critical_min=47.0, critical_max=53.0
                ),
                "voltage_v_l1": _threshold(
                    unit="V", warn_min=360.0, warn_max=440.0, critical_min=340.0, critical_max=460.0
                ),
                "voltage_v_l2": _threshold(
                    unit="V", warn_min=360.0, warn_max=440.0, critical_min=340.0, critical_max=460.0
                ),
                "voltage_v_l3": _threshold(
                    unit="V", warn_min=360.0, warn_max=440.0, critical_min=340.0, critical_max=460.0
                ),
                "current_a_l1": _threshold(
                    unit="A", warn_min=None, warn_max=12.6, critical_min=None, critical_max=14.4
                ),
                "current_a_l2": _threshold(
                    unit="A", warn_min=None, warn_max=12.6, critical_min=None, critical_max=14.4
                ),
                "current_a_l3": _threshold(
                    unit="A", warn_min=None, warn_max=12.6, critical_min=None, critical_max=14.4
                ),
                "vibration_rms_g": _threshold(
                    unit="g", warn_min=None, warn_max=0.45, critical_min=None, critical_max=0.80
                ),
                "vibration_peak_g": _threshold(
                    unit="g", warn_min=None, warn_max=1.50, critical_min=None, critical_max=2.50
                ),
                "vibration_crest_factor": _threshold(
                    unit="", warn_min=None, warn_max=4.0, critical_min=None, critical_max=5.5
                ),
                "vibration_kurtosis": _threshold(
                    unit="", warn_min=None, warn_max=4.5, critical_min=None, critical_max=6.0
                ),
            },
        },
    ]


def seed_motor_profiles(session: Session) -> int:
    """Insert missing demo motor profiles idempotently; returns count inserted."""
    inserted = 0
    for profile_data in build_demo_motor_profiles():
        existing = session.get(MotorProfile, profile_data["id"])
        if existing is None:
            session.add(MotorProfile(**profile_data))
            inserted += 1
    session.commit()
    return inserted


def main() -> None:
    """CLI entrypoint to seed demo motor profiles."""
    engine = create_db_engine()
    try:
        session_factory = create_session_factory(engine)
        with session_factory() as session:
            inserted = seed_motor_profiles(session)
        print(f"Seeded {inserted} demo motor profile(s) ({DEMO_THRESHOLD_NOTE}).")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
