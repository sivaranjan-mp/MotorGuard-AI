"""MQTT publisher for simulated devices with Pydantic validation and Last Will."""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Protocol

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion, MQTTProtocolVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from simulator.contract import TelemetryPayload


def telemetry_topic(device_id: str) -> str:
    """Return the v1 MQTT telemetry topic for a device."""
    return f"motorguard/v1/{device_id}/telemetry"


def status_topic(device_id: str) -> str:
    """Return the v1 MQTT availability status topic for a device."""
    return f"motorguard/v1/{device_id}/status"


def serialize_payload(payload: dict[str, Any]) -> str:
    """Validate payload against TelemetryPayload and serialize deterministically."""
    TelemetryPayload.model_validate(payload)
    return json.dumps(payload, separators=(",", ":"))


class TelemetryPublisher(Protocol):
    """Abstract publisher interface used by the simulation runner."""

    def connect(self) -> None: ...

    def publish_telemetry(self, device_id: str, payload: dict[str, Any]) -> None: ...

    def close(self) -> None: ...


class MqttDevicePublisher:
    """Manages one MQTT client per simulated device with Last Will on status topic."""

    def __init__(
        self,
        device_ids: list[str],
        *,
        broker_host: str,
        broker_port: int = 1883,
        username: str | None = None,
        password: str | None = None,
        keepalive: int = 30,
        connect_timeout: float = 10.0,
        logger: logging.Logger | None = None,
    ) -> None:
        self._device_ids = list(dict.fromkeys(device_ids))
        self._broker_host = broker_host
        self._broker_port = broker_port
        self._username = username
        self._password = password
        self._keepalive = keepalive
        self._connect_timeout = connect_timeout
        self._logger = logger or logging.getLogger("motorguard.simulator")
        self._clients: dict[str, mqtt.Client] = {}

    def _create_client(self, device_id: str) -> mqtt.Client:
        client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=f"motorguard-sim-{device_id}",
            protocol=MQTTProtocolVersion.MQTTv5,
        )
        if self._username is not None:
            client.username_pw_set(self._username, self._password)

        # Last Will MUST be configured before connect()
        lwt_topic = status_topic(device_id)
        client.will_set(lwt_topic, payload="offline", qos=1, retain=True)
        return client

    def connect(self) -> None:
        """Connect each simulated device client, set LWT, and publish online status."""
        for device_id in self._device_ids:
            client = self._create_client(device_id)
            connected_event = threading.Event()
            connect_error: list[str] = []

            def on_connect(
                _client: mqtt.Client,
                _userdata: Any,
                _flags: mqtt.ConnectFlags,
                reason_code: ReasonCode,
                _properties: Properties | None,
                *,
                _evt: threading.Event = connected_event,
                _err: list[str] = connect_error,
                _dev_id: str = device_id,
            ) -> None:
                if reason_code.is_failure:
                    _err.append(f"MQTT connect failed for {_dev_id}: {reason_code}")
                _evt.set()

            client.on_connect = on_connect
            client.connect(self._broker_host, self._broker_port, keepalive=self._keepalive)
            client.loop_start()

            if not connected_event.wait(timeout=self._connect_timeout):
                client.loop_stop()
                raise TimeoutError(
                    f"Timed out connecting simulated device {device_id} to "
                    f"{self._broker_host}:{self._broker_port}"
                )
            if connect_error:
                client.loop_stop()
                raise ConnectionError(connect_error[0])

            online_info = client.publish(
                status_topic(device_id), payload="online", qos=1, retain=True
            )
            online_info.wait_for_publish(timeout=self._connect_timeout)

            self._clients[device_id] = client
            self._logger.info(
                "Connected simulated device to MQTT broker",
                extra={
                    "sim_fields": {
                        "event": "mqtt_connected",
                        "device_id": device_id,
                        "broker": f"{self._broker_host}:{self._broker_port}",
                        "status_topic": status_topic(device_id),
                    }
                },
            )

    def publish_telemetry(self, device_id: str, payload: dict[str, Any]) -> None:
        """Validate telemetry payload against Pydantic contract and publish via MQTT."""
        client = self._clients.get(device_id)
        if client is None:
            raise RuntimeError(f"MQTT client for device '{device_id}' is not connected")

        encoded = serialize_payload(payload)
        topic = telemetry_topic(device_id)
        info = client.publish(topic, payload=encoded, qos=1, retain=False)
        info.wait_for_publish(timeout=self._connect_timeout)

    def close(self) -> None:
        """Publish graceful offline status and disconnect all device clients."""
        for device_id, client in list(self._clients.items()):
            try:
                offline_info = client.publish(
                    status_topic(device_id), payload="offline", qos=1, retain=True
                )
                offline_info.wait_for_publish(timeout=self._connect_timeout)
            except Exception as exc:
                self._logger.warning(
                    "Failed to publish offline status during shutdown: %s",
                    exc,
                    extra={"sim_fields": {"event": "mqtt_disconnect_warn", "device_id": device_id}},
                )
            finally:
                client.disconnect()
                client.loop_stop()
                self._logger.info(
                    "Disconnected simulated device from MQTT broker",
                    extra={"sim_fields": {"event": "mqtt_disconnected", "device_id": device_id}},
                )
        self._clients.clear()
