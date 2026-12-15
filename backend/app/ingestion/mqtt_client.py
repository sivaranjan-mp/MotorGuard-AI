"""Subscribe-only authenticated MQTT client with automatic reconnect and offline watchdog."""

from __future__ import annotations

import contextlib
import logging
import threading
from typing import Any

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion, MQTTProtocolVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from app.ingestion.processor import IngestionProcessor

TELEMETRY_SUBSCRIPTION = "motorguard/v1/+/telemetry"
STATUS_SUBSCRIPTION = "motorguard/v1/+/status"


class MqttIngestionService:
    """Subscribe-only MQTT client driving IngestionProcessor and periodic offline checks.

    HARD LIMIT: This service never publishes to any MQTT topic.
    """

    def __init__(
        self,
        processor: IngestionProcessor,
        *,
        broker_host: str,
        broker_port: int = 1883,
        username: str,
        password: str,
        client_id: str = "motorguard-backend-ingestor",
        keepalive: int = 30,
        reconnect_min_delay: int = 1,
        reconnect_max_delay: int = 30,
        offline_check_interval_seconds: float = 5.0,
        logger: logging.Logger | None = None,
    ) -> None:
        if not username:
            raise ValueError("MQTT backend username must be configured")
        if not password:
            raise ValueError("MQTT backend password must be configured")

        self._processor = processor
        self._broker_host = broker_host
        self._broker_port = broker_port
        self._username = username
        self._password = password
        self._client_id = client_id
        self._keepalive = keepalive
        self._reconnect_min_delay = reconnect_min_delay
        self._reconnect_max_delay = reconnect_max_delay
        self._offline_check_interval = max(0.2, offline_check_interval_seconds)
        self._logger = logger or logging.getLogger("motorguard.mqtt")

        self._client = self._build_client()
        self._stop_event = threading.Event()
        self._connected_event = threading.Event()
        self._watchdog_thread: threading.Thread | None = None
        self._started = False

    def _build_client(self) -> mqtt.Client:
        client = mqtt.Client(
            callback_api_version=CallbackAPIVersion.VERSION2,
            client_id=self._client_id,
            protocol=MQTTProtocolVersion.MQTTv5,
        )
        client.username_pw_set(self._username, self._password)
        client.reconnect_delay_set(
            min_delay=self._reconnect_min_delay,
            max_delay=self._reconnect_max_delay,
        )
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        return client

    def _on_connect(
        self,
        client: mqtt.Client,
        _userdata: Any,
        _flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason_code.is_failure:
            self._logger.error("MQTT connection failed: %s", reason_code)
            self._connected_event.clear()
            return
        self._logger.info(
            "Connected to MQTT broker %s:%d; subscribing to telemetry and status",
            self._broker_host,
            self._broker_port,
        )
        client.subscribe(
            [(TELEMETRY_SUBSCRIPTION, 1), (STATUS_SUBSCRIPTION, 1)],
        )
        self._connected_event.set()

    def _on_disconnect(
        self,
        _client: mqtt.Client,
        _userdata: Any,
        _flags: mqtt.DisconnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        self._connected_event.clear()
        if not self._stop_event.is_set():
            self._logger.warning(
                "Disconnected from MQTT broker (%s); paho-mqtt will reconnect automatically",
                reason_code,
            )

    def _on_message(
        self,
        _client: mqtt.Client,
        _userdata: Any,
        msg: mqtt.MQTTMessage,
    ) -> None:
        try:
            self._processor.process_message(msg.topic, bytes(msg.payload))
        except Exception:
            self._logger.exception("Unhandled error processing MQTT message on %s", msg.topic)

    def _watchdog_loop(self) -> None:
        while not self._stop_event.wait(timeout=self._offline_check_interval):
            try:
                self._processor.check_offline_devices()
            except Exception:
                self._logger.exception("Unhandled error in offline device watchdog")

    def start(self) -> None:
        """Begin non-blocking MQTT connection loop with auto-reconnect and offline watchdog."""
        if self._started:
            return
        self._stop_event.clear()
        self._client.connect_async(
            self._broker_host,
            self._broker_port,
            keepalive=self._keepalive,
        )
        self._client.loop_start()
        self._watchdog_thread = threading.Thread(
            target=self._watchdog_loop,
            name="motorguard-offline-watchdog",
            daemon=True,
        )
        self._watchdog_thread.start()
        self._started = True

    def wait_until_connected(self, timeout: float = 10.0) -> bool:
        """Wait up to timeout seconds for the MQTT client to establish a session."""
        return self._connected_event.wait(timeout=timeout)

    def stop(self) -> None:
        """Stop the offline watchdog and cleanly disconnect from MQTT."""
        if not self._started:
            return
        self._stop_event.set()
        with contextlib.suppress(Exception):
            self._client.disconnect()
        self._client.loop_stop()
        if self._watchdog_thread is not None:
            self._watchdog_thread.join(timeout=5.0)
            self._watchdog_thread = None
        self._connected_event.clear()
        self._started = False
