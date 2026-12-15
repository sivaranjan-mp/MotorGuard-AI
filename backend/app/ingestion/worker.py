"""Factory and standalone worker CLI for MotorGuard AI MQTT ingestion."""

from __future__ import annotations

import logging
import signal
import threading
from pathlib import Path

from sqlalchemy.engine import Engine

from app.core.config import Settings, get_settings
from app.core.live import LiveEventBroker
from app.db.session import create_db_engine, create_session_factory
from app.ingestion.mqtt_client import MqttIngestionService
from app.ingestion.processor import IngestionProcessor
from app.ml_inference import AnomalyDetector, load_anomaly_detector
from app.rules import RuleConfig


def build_rule_config(settings: Settings) -> RuleConfig:
    """Build RuleConfig from environment-driven Settings."""
    return RuleConfig(
        debounce_samples=settings.rule_debounce_samples,
        clear_debounce_samples=settings.rule_clear_debounce_samples,
        temp_rise_window_seconds=settings.rule_temp_rise_window_seconds,
        temp_rise_min_samples=settings.rule_temp_rise_min_samples,
        temp_rise_min_elapsed_seconds=settings.rule_temp_rise_min_elapsed_seconds,
        temp_rise_warn_c_per_min=settings.rule_temp_rise_warn_c_per_min,
        temp_rise_critical_c_per_min=settings.rule_temp_rise_critical_c_per_min,
        temp_rise_clear_c_per_min=settings.rule_temp_rise_clear_c_per_min,
    )


def create_ingestion_service(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    live_broker: LiveEventBroker | None = None,
) -> tuple[MqttIngestionService, Engine] | None:
    """Build MqttIngestionService if MQTT credentials and DATABASE_URL are configured."""
    cfg = settings or get_settings()
    if not cfg.mqtt_enabled:
        return None
    if not cfg.database_url or not cfg.mqtt_backend_user or not cfg.mqtt_backend_password:
        return None

    db_engine = engine or create_db_engine(cfg.database_url)
    session_factory = create_session_factory(db_engine)
    detector: AnomalyDetector | None = None
    if cfg.ml_anomaly_model_path:
        model_path = Path(cfg.ml_anomaly_model_path)
        if model_path.is_file():
            detector = load_anomaly_detector(model_path, cfg.ml_anomaly_metadata_path)
    processor = IngestionProcessor(
        session_factory,
        rule_config=build_rule_config(cfg),
        offline_timeout_seconds=cfg.device_offline_timeout_seconds,
        live_broker=live_broker,
        anomaly_detector=detector,
        ml_window_size=cfg.ml_anomaly_window_size,
        ml_min_window_samples=cfg.ml_anomaly_min_window_samples,
        ml_debounce_samples=cfg.ml_anomaly_debounce_samples,
    )
    service = MqttIngestionService(
        processor,
        broker_host=cfg.mqtt_broker_host,
        broker_port=cfg.mqtt_broker_port,
        username=cfg.mqtt_backend_user,
        password=cfg.mqtt_backend_password,
        client_id=cfg.mqtt_client_id,
        keepalive=cfg.mqtt_keepalive_seconds,
        reconnect_min_delay=cfg.mqtt_reconnect_min_delay_seconds,
        reconnect_max_delay=cfg.mqtt_reconnect_max_delay_seconds,
        offline_check_interval_seconds=cfg.offline_check_interval_seconds,
    )
    return service, db_engine


def main() -> None:
    """Run the subscribe-only MQTT ingestion worker until interrupted."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    logger = logging.getLogger("motorguard.worker")
    created = create_ingestion_service()
    if created is None:
        raise RuntimeError(
            "DATABASE_URL, MQTT_BACKEND_USER, and MQTT_BACKEND_PASSWORD must be configured"
        )
    service, engine = created
    stop_event = threading.Event()

    def _handle_signal(_signum: int, _frame: object) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    logger.info("Starting MotorGuard MQTT ingestion worker")
    service.start()
    try:
        stop_event.wait()
    finally:
        logger.info("Stopping MotorGuard MQTT ingestion worker")
        service.stop()
        engine.dispose()


if __name__ == "__main__":
    main()
