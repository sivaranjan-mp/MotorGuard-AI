"""Unit tests for MQTT topic parsing, dead-letter rejection paths, and client wiring."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from app.core.config import Settings
from app.db.models import DeadLetter, Device
from app.ingestion import (
    STATUS_SUBSCRIPTION,
    TELEMETRY_SUBSCRIPTION,
    IngestionProcessor,
    MqttIngestionService,
    create_ingestion_service,
    parse_topic,
)


@dataclass
class _FakeSession:
    """Minimal in-memory SQLAlchemy Session stand-in for dead-letter unit tests."""

    devices: dict[str, Device] = field(default_factory=dict)
    added: list[Any] = field(default_factory=list)
    committed: int = 0
    rolled_back: int = 0

    def __enter__(self) -> _FakeSession:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def get(self, model: type[Any], key: Any) -> Any:
        if model is Device:
            return self.devices.get(str(key))
        return None

    def scalar(self, _stmt: Any) -> Any:
        return None

    def scalars(self, _stmt: Any) -> Any:
        class _Empty:
            def all(self) -> list[Any]:
                return []

        return _Empty()

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def commit(self) -> None:
        self.committed += 1

    def rollback(self) -> None:
        self.rolled_back += 1


def _valid_telemetry_dict(device_id: str = "MG-DEV-001") -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "device_id": device_id,
        "motor_profile_id": "MG-MOTOR-001",
        "timestamp": "2026-12-13T12:00:00Z",
        "state": "running",
        "firmware_version": "1.0.0",
        "alarm_state": "normal",
        "measurements": {
            "temperature_c": {"value": 48.5, "unit": "C", "status": "ok"},
        },
    }


def test_parse_topic_valid_and_invalid() -> None:
    parsed_tel = parse_topic("motorguard/v1/MG-DEV-001/telemetry")
    assert parsed_tel is not None
    assert parsed_tel.device_id == "MG-DEV-001"
    assert parsed_tel.channel == "telemetry"

    parsed_st = parse_topic("motorguard/v1/MG-DEV-002/status")
    assert parsed_st is not None
    assert parsed_st.device_id == "MG-DEV-002"
    assert parsed_st.channel == "status"

    assert parse_topic("motorguard/v1/MG-DEV-001/control") is None
    assert parse_topic("motorguard/v2/MG-DEV-001/telemetry") is None
    assert parse_topic("other/topic") is None


def test_processor_logs_invalid_and_unregistered_messages_to_dead_letter() -> None:
    session = _FakeSession()
    processor = IngestionProcessor(lambda: session)  # type: ignore[arg-type]
    now = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)

    # 1. Unexpected topic
    res1 = processor.process_message("motorguard/v1/MG-DEV-001/unknown", b"{}", now=now)
    assert res1.accepted is False
    assert res1.dead_letter_reason is not None and "unexpected_topic" in res1.dead_letter_reason

    # 2. Invalid UTF-8
    res2 = processor.process_message("motorguard/v1/MG-DEV-001/telemetry", b"\xff\xfe", now=now)
    assert res2.accepted is False
    assert res2.dead_letter_reason == "invalid_utf8"

    # 3. Malformed JSON
    res3 = processor.process_message(
        "motorguard/v1/MG-DEV-001/telemetry", b"{not-json", now=now
    )
    assert res3.accepted is False
    assert res3.dead_letter_reason is not None and "invalid_json" in res3.dead_letter_reason

    # 4. Pydantic validation failure (unknown extra property / bad schema)
    bad_payload = _valid_telemetry_dict()
    bad_payload["relay_command"] = "trip"
    res4 = processor.process_message(
        "motorguard/v1/MG-DEV-001/telemetry",
        json.dumps(bad_payload).encode("utf-8"),
        now=now,
    )
    assert res4.accepted is False
    assert res4.dead_letter_reason is not None and "validation_error" in res4.dead_letter_reason

    # 5. Topic device_id mismatch
    res5 = processor.process_message(
        "motorguard/v1/MG-DEV-002/telemetry",
        json.dumps(_valid_telemetry_dict("MG-DEV-001")).encode("utf-8"),
        now=now,
    )
    assert res5.accepted is False
    assert (
        res5.dead_letter_reason is not None
        and "topic_device_id_mismatch" in res5.dead_letter_reason
    )

    # 6. Unregistered device_id
    res6 = processor.process_message(
        "motorguard/v1/MG-DEV-999/telemetry",
        json.dumps(_valid_telemetry_dict("MG-DEV-999")).encode("utf-8"),
        now=now,
    )
    assert res6.accepted is False
    assert res6.dead_letter_reason is not None and "unregistered_device" in res6.dead_letter_reason

    # 7. Invalid status payload
    res7 = processor.process_message("motorguard/v1/MG-DEV-001/status", b"rebooting", now=now)
    assert res7.accepted is False
    assert (
        res7.dead_letter_reason is not None
        and "invalid_status_payload" in res7.dead_letter_reason
    )

    dead_letters = [obj for obj in session.added if isinstance(obj, DeadLetter)]
    assert len(dead_letters) == 7
    assert session.committed == 7


def test_mqtt_ingestion_service_subscribes_both_topics_and_requires_credentials() -> None:
    session = _FakeSession()
    processor = IngestionProcessor(lambda: session)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="username"):
        MqttIngestionService(processor, broker_host="localhost", username="", password="pw")
    with pytest.raises(ValueError, match="password"):
        MqttIngestionService(processor, broker_host="localhost", username="user", password="")

    service = MqttIngestionService(
        processor,
        broker_host="localhost",
        broker_port=1883,
        username="motorguard_backend_dev",
        password="secret",
    )

    subscribed: list[Any] = []

    class _MockClient:
        def subscribe(self, topics: Any) -> tuple[int, int]:
            subscribed.append(topics)
            return (0, 1)

    ok_rc = ReasonCode(PacketTypes.CONNACK, identifier=0)
    service._on_connect(_MockClient(), None, None, ok_rc, None)  # type: ignore[arg-type]
    assert subscribed == [[(TELEMETRY_SUBSCRIPTION, 1), (STATUS_SUBSCRIPTION, 1)]]
    assert service._connected_event.is_set()

    fail_rc = ReasonCode(PacketTypes.CONNACK, identifier=135)
    service._on_connect(_MockClient(), None, None, fail_rc, None)  # type: ignore[arg-type]
    assert not service._connected_event.is_set()


def test_create_ingestion_service_returns_none_when_unconfigured() -> None:
    settings = Settings(
        database_url=None,
        mqtt_backend_user=None,
        mqtt_backend_password=None,
        mqtt_enabled=True,
    )
    assert create_ingestion_service(settings) is None
