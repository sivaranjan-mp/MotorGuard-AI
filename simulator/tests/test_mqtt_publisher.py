"""Unit and optional integration tests for MQTT simulator publishing and Last Will."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.enums import CallbackAPIVersion, MQTTProtocolVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode
from pydantic import ValidationError

from simulator.mqtt_publisher import MqttDevicePublisher, serialize_payload
from simulator.runner import run_simulation
from simulator.scenarios import DeviceSimulationConfig, ScenarioName


class _FakePublishInfo:
    def wait_for_publish(self, timeout: float | None = None) -> None:
        return None


class _FakeMqttClient:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.on_connect: Any = None
        self.username: str | None = None
        self.password: str | None = None

    def username_pw_set(self, username: str, password: str | None = None) -> None:
        self.username = username
        self.password = password
        self.calls.append(("username_pw_set", username))

    def will_set(
        self,
        topic: str,
        payload: str | bytes | None = None,
        qos: int = 0,
        retain: bool = False,
        properties: Properties | None = None,
    ) -> None:
        self.calls.append(("will_set", (topic, payload, qos, retain)))

    def connect(self, host: str, port: int = 1883, keepalive: int = 60) -> None:
        self.calls.append(("connect", (host, port, keepalive)))

    def loop_start(self) -> None:
        self.calls.append(("loop_start", None))
        if self.on_connect is not None:
            # ReasonCode(0) is Success in MQTTv5
            rc = ReasonCode(packetType=2, aName="Success")
            self.on_connect(self, None, None, rc, None)

    def publish(
        self,
        topic: str,
        payload: str | bytes | None = None,
        qos: int = 0,
        retain: bool = False,
    ) -> _FakePublishInfo:
        self.calls.append(("publish", (topic, payload, qos, retain)))
        return _FakePublishInfo()

    def disconnect(self) -> None:
        self.calls.append(("disconnect", None))

    def loop_stop(self) -> None:
        self.calls.append(("loop_stop", None))


def test_serialize_payload_rejects_extra_fields_like_simulated_or_label() -> None:
    """Pre-publish Pydantic validation forbids 'simulated', 'label', and unknown fields."""
    bad_payload = {
        "schema_version": "1.0",
        "device_id": "MG-DEV-001",
        "motor_profile_id": "MG-MOTOR-001",
        "timestamp": "2026-12-12T00:00:00Z",
        "state": "running",
        "firmware_version": "1.0.0",
        "alarm_state": "normal",
        "simulated": True,
        "measurements": {
            "temperature_c": {"value": 48.5, "unit": "C", "status": "ok"},
        },
    }
    with pytest.raises(ValidationError):
        serialize_payload(bad_payload)


def test_mqtt_publisher_sets_lwt_before_connect_and_handles_online_offline(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify LWT is set before connect() and online/telemetry/offline are published."""
    created_clients: list[_FakeMqttClient] = []

    def _client_factory(*args: Any, **kwargs: Any) -> _FakeMqttClient:
        client = _FakeMqttClient(*args, **kwargs)
        created_clients.append(client)
        return client

    monkeypatch.setattr("simulator.mqtt_publisher.mqtt.Client", _client_factory)

    publisher = MqttDevicePublisher(
        ["MG-DEV-001"],
        broker_host="localhost",
        broker_port=1883,
        username="motorguard_device_dev",
        password="secret",
    )
    run_simulation(
        [DeviceSimulationConfig("MG-DEV-001", "MG-MOTOR-001", ScenarioName.NORMAL, seed=42)],
        rate_hz=1.0,
        duration_s=3.0,
        ground_truth_csv=tmp_path / "gt.csv",
        publisher=publisher,
        sleep_between_ticks=False,
    )
    # Runner doesn't close externally supplied publisher; test explicit connect/close or close here:
    publisher.close()

    assert len(created_clients) == 1
    calls = created_clients[0].calls
    call_names = [name for name, _ in calls]

    will_idx = call_names.index("will_set")
    connect_idx = call_names.index("connect")
    assert will_idx < connect_idx

    assert calls[will_idx][1] == ("motorguard/v1/MG-DEV-001/status", "offline", 1, True)

    publishes = [args for name, args in calls if name == "publish"]
    assert publishes[0] == ("motorguard/v1/MG-DEV-001/status", "online", 1, True)
    assert publishes[-1] == ("motorguard/v1/MG-DEV-001/status", "offline", 1, True)

    telemetry_publishes = [p for p in publishes if p[0] == "motorguard/v1/MG-DEV-001/telemetry"]
    assert len(telemetry_publishes) == 3
    for _topic, payload_str, qos, retain in telemetry_publishes:
        assert qos == 1
        assert retain is False
        decoded = json.loads(payload_str)
        assert "simulated" not in decoded
        assert "label" not in decoded


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("RUN_INTEGRATION_TESTS") != "1",
    reason="Requires live Eclipse Mosquitto 2 broker (set RUN_INTEGRATION_TESTS=1)",
)
def test_live_mosquitto_publish_and_subscribe(tmp_path: Path) -> None:
    """Publish live simulated telemetry to Mosquitto and receive it as backend subscriber."""
    host = os.getenv("MQTT_BROKER_HOST", "localhost")
    port = int(os.getenv("MQTT_BROKER_PORT", "1883"))
    backend_user = os.environ["MQTT_BACKEND_USER"]
    backend_password = os.environ["MQTT_BACKEND_PASSWORD"]
    device_user = os.environ["MQTT_DEVICE_USER"]
    device_password = os.environ["MQTT_DEVICE_PASSWORD"]

    received: list[tuple[str, str]] = []
    sub_ready = threading.Event()
    got_telemetry = threading.Event()

    def on_connect(
        client: mqtt.Client,
        _userdata: Any,
        _flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        assert not reason_code.is_failure
        client.subscribe("motorguard/v1/MG-DEV-001/#", qos=1)

    def on_subscribe(
        _client: mqtt.Client,
        _userdata: Any,
        _mid: int,
        _rcs: list[ReasonCode],
        _props: Properties | None,
    ) -> None:
        sub_ready.set()

    def on_message(_client: mqtt.Client, _userdata: Any, msg: mqtt.MQTTMessage) -> None:
        received.append((msg.topic, msg.payload.decode("utf-8")))
        if msg.topic == "motorguard/v1/MG-DEV-001/telemetry":
            got_telemetry.set()

    sub_client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        protocol=MQTTProtocolVersion.MQTTv5,
    )
    sub_client.username_pw_set(backend_user, backend_password)
    sub_client.on_connect = on_connect
    sub_client.on_subscribe = on_subscribe
    sub_client.on_message = on_message
    sub_client.connect(host, port, keepalive=15)
    sub_client.loop_start()

    try:
        assert sub_ready.wait(timeout=5.0)
        run_simulation(
            [DeviceSimulationConfig("MG-DEV-001", "MG-MOTOR-001", ScenarioName.NORMAL, seed=42)],
            rate_hz=1.0,
            duration_s=2.0,
            ground_truth_csv=tmp_path / "gt.csv",
            broker_host=host,
            broker_port=port,
            username=device_user,
            password=device_password,
            sleep_between_ticks=False,
        )
        assert got_telemetry.wait(timeout=5.0)
        time.sleep(0.2)
    finally:
        sub_client.disconnect()
        sub_client.loop_stop()

    topics = [t for t, _ in received]
    assert "motorguard/v1/MG-DEV-001/telemetry" in topics
    assert "motorguard/v1/MG-DEV-001/status" in topics
