"""MQTT message validation, dead-letter logging, idempotent persistence, and offline tracking."""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, joinedload, sessionmaker

from app.core.live import LiveEventBroker, LiveMessage
from app.db.models import DeadLetter, Device, Event, MotorProfile, Telemetry
from app.ml_inference import (
    ANOMALY_CLEAR_MESSAGE,
    ANOMALY_EVENT_CODE,
    ANOMALY_EVENT_MESSAGE,
    AnomalyDetector,
)
from app.rules import (
    ConditionTracker,
    EventCategory,
    EventSeverity,
    MotorProfileData,
    RuleConfig,
    RuleEvaluationState,
    RuleTransition,
    evaluate_telemetry,
)
from app.schemas.telemetry import AlarmState, TelemetryPayload

_TOPIC_RE = re.compile(r"^motorguard/v1/([^/]+)/(telemetry|status)$")
_MAX_DEAD_LETTER_PAYLOAD_CHARS = 16384


@dataclass(frozen=True, slots=True)
class ParsedTopic:
    """Parsed v1 MQTT topic components."""

    device_id: str
    channel: Literal["telemetry", "status"]


@dataclass(frozen=True, slots=True)
class IngestionOutcome:
    """Result summary for one processed MQTT message."""

    accepted: bool
    duplicate: bool = False
    dead_letter_reason: str | None = None
    alarm_state: str | None = None
    transitions_applied: int = 0


def parse_topic(topic: str) -> ParsedTopic | None:
    """Parse 'motorguard/v1/{device_id}/telemetry|status'; return None if unmatched."""
    match = _TOPIC_RE.fullmatch(topic)
    if match is None:
        return None
    device_id, channel = match.group(1), match.group(2)
    typed_channel: Literal["telemetry", "status"] = (
        "telemetry" if channel == "telemetry" else "status"
    )
    return ParsedTopic(device_id=device_id, channel=typed_channel)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _decode_raw_payload(raw_payload: bytes | str) -> tuple[str | None, str]:
    """Decode MQTT payload bytes strictly; return (decoded_or_none, safe_raw_for_dead_letter)."""
    if isinstance(raw_payload, str):
        return raw_payload, raw_payload[:_MAX_DEAD_LETTER_PAYLOAD_CHARS]
    try:
        text = raw_payload.decode("utf-8")
        return text, text[:_MAX_DEAD_LETTER_PAYLOAD_CHARS]
    except UnicodeDecodeError:
        safe = raw_payload.decode("utf-8", errors="replace")[:_MAX_DEAD_LETTER_PAYLOAD_CHARS]
        return None, safe


def _profile_to_data(profile: MotorProfile) -> MotorProfileData:
    return MotorProfileData.from_dict(
        {
            "id": profile.id,
            "motor_type": profile.motor_type,
            "rated_voltage_v": profile.rated_voltage_v,
            "rated_current_a": profile.rated_current_a,
            "rated_frequency_hz": profile.rated_frequency_hz,
            "rated_speed_rpm": profile.rated_speed_rpm,
            "pole_count": profile.pole_count,
            "thresholds": profile.thresholds,
        }
    )


def _compute_alarm_state_from_severities(severities: list[str]) -> str:
    if EventSeverity.CRITICAL.value in severities:
        return AlarmState.CRITICAL.value
    if EventSeverity.WARNING.value in severities:
        return AlarmState.WARNING.value
    return AlarmState.NORMAL.value


class IngestionProcessor:
    """Validates MQTT payloads, persists telemetry/events, and monitors device timeouts."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        rule_config: RuleConfig | None = None,
        offline_timeout_seconds: float = 30.0,
        live_broker: LiveEventBroker | None = None,
        anomaly_detector: AnomalyDetector | None = None,
        ml_window_size: int = 10,
        ml_min_window_samples: int = 5,
        ml_debounce_samples: int = 2,
        logger: logging.Logger | None = None,
    ) -> None:
        if offline_timeout_seconds <= 0.0:
            raise ValueError("offline_timeout_seconds must be > 0")
        self._session_factory = session_factory
        self._rule_config = rule_config or RuleConfig()
        self._offline_timeout_seconds = float(offline_timeout_seconds)
        self._live_broker = live_broker
        self._anomaly_detector = anomaly_detector
        self._ml_window_size = max(1, ml_window_size)
        self._ml_min_window_samples = max(1, ml_min_window_samples)
        self._ml_debounce_samples = max(1, ml_debounce_samples)
        self._logger = logger or logging.getLogger("motorguard.ingestion")
        self._lock = threading.Lock()
        self._device_states: dict[str, RuleEvaluationState] = {}
        self._ml_high_streaks: dict[str, int] = {}

    def _record_dead_letter(
        self,
        session: Session,
        *,
        topic: str,
        device_id: str | None,
        payload_raw: str,
        reason: str,
    ) -> IngestionOutcome:
        trimmed_device_id = device_id[:64] if device_id is not None else None
        session.add(
            DeadLetter(
                topic=topic[:255],
                device_id=trimmed_device_id,
                payload_raw=payload_raw,
                reason=reason,
            )
        )
        session.commit()
        self._logger.warning(
            "Rejected MQTT message to dead_letter: topic=%s device_id=%s reason=%s",
            topic,
            trimmed_device_id,
            reason,
        )
        return IngestionOutcome(accepted=False, dead_letter_reason=reason)

    def _load_or_init_device_state(
        self,
        session: Session,
        device_id: str,
    ) -> RuleEvaluationState:
        cached = self._device_states.get(device_id)
        if cached is not None:
            return cached

        state = RuleEvaluationState()
        open_events = session.scalars(
            select(Event).where(
                Event.device_id == device_id,
                Event.cleared_at.is_(None),
            )
        ).all()
        for ev in open_events:
            if ev.code == "DEVICE_OFFLINE":
                continue
            try:
                sev = EventSeverity(ev.severity)
                cat = EventCategory(ev.category)
            except ValueError:
                continue
            state.conditions[ev.code] = ConditionTracker(
                is_open=True,
                open_severity=sev,
                open_category=cat,
            )
        self._device_states[device_id] = state
        return state

    def _clear_open_offline_event(
        self,
        session: Session,
        device_id: str,
        ts: datetime,
    ) -> Event | None:
        open_offline = session.scalar(
            select(Event).where(
                Event.device_id == device_id,
                Event.code == "DEVICE_OFFLINE",
                Event.cleared_at.is_(None),
            )
        )
        if open_offline is None:
            return None
        open_offline.cleared_at = ts
        open_offline.details = {
            **open_offline.details,
            "cleared_at": ts.isoformat(),
            "clear_reason": "device_communication_resumed",
        }
        return open_offline

    def _refresh_device_alarm_state(self, session: Session, device: Device) -> str:
        open_severities = list(
            session.scalars(
                select(Event.severity).where(
                    Event.device_id == device.device_id,
                    Event.cleared_at.is_(None),
                )
            ).all()
        )
        new_alarm = _compute_alarm_state_from_severities(open_severities)
        device.alarm_state = new_alarm
        return new_alarm

    def _apply_transitions(
        self,
        session: Session,
        device_id: str,
        transitions: list[RuleTransition],
    ) -> tuple[int, list[tuple[str, Event]]]:
        applied = 0
        affected_events: list[tuple[str, Event]] = []
        for tr in transitions:
            existing_open = session.scalar(
                select(Event).where(
                    Event.device_id == device_id,
                    Event.code == tr.code,
                    Event.cleared_at.is_(None),
                )
            )
            if tr.action == "open":
                if existing_open is not None:
                    continue
                new_event = Event(
                    device_id=device_id,
                    ts=tr.ts,
                    category=tr.category.value,
                    severity=tr.severity.value,
                    code=tr.code,
                    message=tr.message,
                    details=tr.details,
                )
                session.add(new_event)
                affected_events.append(("open", new_event))
                applied += 1
            elif tr.action == "escalate":
                if existing_open is None:
                    continue
                existing_open.severity = tr.severity.value
                existing_open.message = tr.message
                existing_open.details = {
                    **existing_open.details,
                    **tr.details,
                    "escalated_ts": tr.ts.isoformat(),
                }
                affected_events.append(("escalate", existing_open))
                applied += 1
            elif tr.action == "clear":
                if existing_open is None:
                    continue
                existing_open.cleared_at = tr.ts
                existing_open.details = {
                    **existing_open.details,
                    "cleared_ts": tr.ts.isoformat(),
                    "clear_details": tr.details,
                }
                affected_events.append(("clear", existing_open))
                applied += 1
        return applied, affected_events

    @staticmethod
    def _serialize_event_live(transition_action: str, ev: Event) -> dict[str, Any]:
        return {
            "transition": transition_action,
            "id": ev.id,
            "device_id": ev.device_id,
            "ts": ev.ts.isoformat(),
            "category": ev.category,
            "severity": ev.severity,
            "code": ev.code,
            "message": ev.message,
            "details": ev.details,
            "cleared_at": ev.cleared_at.isoformat() if ev.cleared_at else None,
            "acknowledged_by": ev.acknowledged_by,
            "acknowledged_at": ev.acknowledged_at.isoformat() if ev.acknowledged_at else None,
            "reset_by": ev.reset_by,
            "reset_at": ev.reset_at.isoformat() if ev.reset_at else None,
        }

    def _broadcast_live_events(self, events: list[tuple[str, Event]]) -> None:
        if self._live_broker is None:
            return
        for action, ev in events:
            self._live_broker.broadcast(
                LiveMessage(
                    event_type="event",
                    device_id=ev.device_id,
                    payload=self._serialize_event_live(action, ev),
                )
            )

    def _handle_status_message(
        self,
        session: Session,
        *,
        topic: str,
        device_id: str,
        decoded: str,
        raw_safe: str,
        now: datetime,
    ) -> IngestionOutcome:
        status_value = decoded.strip()
        if status_value not in ("online", "offline"):
            return self._record_dead_letter(
                session,
                topic=topic,
                device_id=device_id,
                payload_raw=raw_safe,
                reason=(
                    f"invalid_status_payload: expected 'online' or 'offline', "
                    f"got '{status_value}'"
                ),
            )

        device = session.get(Device, device_id)
        if device is None:
            return self._record_dead_letter(
                session,
                topic=topic,
                device_id=device_id,
                payload_raw=raw_safe,
                reason=f"unregistered_device: {device_id}",
            )

        device.status = status_value
        cleared_offline: Event | None = None
        if status_value == "online":
            if device.last_seen_at is None or now > _as_utc(device.last_seen_at):
                device.last_seen_at = now
            cleared_offline = self._clear_open_offline_event(session, device_id, now)
        alarm_state = self._refresh_device_alarm_state(session, device)
        session.commit()
        if cleared_offline is not None:
            self._broadcast_live_events([("clear", cleared_offline)])
        return IngestionOutcome(accepted=True, alarm_state=alarm_state)

    def _handle_telemetry_message(
        self,
        session: Session,
        *,
        topic: str,
        topic_device_id: str,
        decoded: str,
        raw_safe: str,
        now: datetime,
    ) -> IngestionOutcome:
        try:
            raw_obj: Any = json.loads(decoded)
        except json.JSONDecodeError as exc:
            return self._record_dead_letter(
                session,
                topic=topic,
                device_id=topic_device_id,
                payload_raw=raw_safe,
                reason=f"invalid_json: {exc.msg}",
            )

        candidate_device_id = (
            raw_obj.get("device_id")
            if isinstance(raw_obj, dict) and isinstance(raw_obj.get("device_id"), str)
            else topic_device_id
        )

        try:
            payload = TelemetryPayload.model_validate(raw_obj)
        except ValidationError as exc:
            return self._record_dead_letter(
                session,
                topic=topic,
                device_id=candidate_device_id,
                payload_raw=raw_safe,
                reason=f"validation_error: {exc}",
            )

        if payload.device_id != topic_device_id:
            return self._record_dead_letter(
                session,
                topic=topic,
                device_id=payload.device_id,
                payload_raw=raw_safe,
                reason=(
                    f"topic_device_id_mismatch: topic='{topic_device_id}' "
                    f"payload='{payload.device_id}'"
                ),
            )

        device = session.scalar(
            select(Device)
            .options(joinedload(Device.motor_profile))
            .where(Device.device_id == payload.device_id)
        )
        if device is None:
            return self._record_dead_letter(
                session,
                topic=topic,
                device_id=payload.device_id,
                payload_raw=raw_safe,
                reason=f"unregistered_device: {payload.device_id}",
            )

        if payload.motor_profile_id != device.motor_profile_id:
            return self._record_dead_letter(
                session,
                topic=topic,
                device_id=payload.device_id,
                payload_raw=raw_safe,
                reason=(
                    f"motor_profile_mismatch: expected='{device.motor_profile_id}' "
                    f"got='{payload.motor_profile_id}'"
                ),
            )

        # Idempotent duplicate check before advancing rule state
        existing_id = session.scalar(
            select(Telemetry.id).where(
                Telemetry.device_id == payload.device_id,
                Telemetry.ts == payload.timestamp,
            )
        )
        if existing_id is not None:
            if device.last_seen_at is None or now > _as_utc(device.last_seen_at):
                device.last_seen_at = now
            device.status = "online"
            cleared_offline = self._clear_open_offline_event(session, payload.device_id, now)
            alarm_state = self._refresh_device_alarm_state(session, device)
            session.commit()
            if cleared_offline is not None:
                self._broadcast_live_events([("clear", cleared_offline)])
            return IngestionOutcome(accepted=True, duplicate=True, alarm_state=alarm_state)

        prev_state = self._load_or_init_device_state(session, payload.device_id)
        profile_data = _profile_to_data(device.motor_profile)
        eval_result = evaluate_telemetry(payload, profile_data, prev_state, self._rule_config)

        serialized = payload.model_dump(mode="json")

        anomaly_score: float | None = None
        ml_transitions: list[RuleTransition] = []
        if self._anomaly_detector is not None:
            prior_rows = list(
                session.scalars(
                    select(Telemetry)
                    .where(Telemetry.device_id == payload.device_id)
                    .order_by(Telemetry.ts.desc(), Telemetry.id.desc())
                    .limit(max(0, self._ml_window_size - 1))
                ).all()
            )
            window_records = [
                (_as_utc(r.ts), r.measurements) for r in reversed(prior_rows)
            ]
            window_records.append((_as_utc(payload.timestamp), serialized["measurements"]))
            if len(window_records) >= self._ml_min_window_samples:
                ml_res = self._anomaly_detector.score_window(window_records)
                anomaly_score = ml_res.anomaly_score
                if ml_res.is_anomalous:
                    streak = self._ml_high_streaks.get(payload.device_id, 0) + 1
                    self._ml_high_streaks[payload.device_id] = streak
                    if streak >= self._ml_debounce_samples:
                        ml_transitions.append(
                            RuleTransition(
                                action="open",
                                code=ANOMALY_EVENT_CODE,
                                category=EventCategory.MOTOR_FAULT,
                                severity=EventSeverity.WARNING,
                                message=ANOMALY_EVENT_MESSAGE,
                                details={
                                    "anomaly_score": ml_res.anomaly_score,
                                    "threshold": ml_res.threshold,
                                    "model_version": ml_res.model_version,
                                    "advisory_only": True,
                                },
                                ts=payload.timestamp,
                            )
                        )
                else:
                    self._ml_high_streaks[payload.device_id] = 0
                    if ml_res.anomaly_score < ml_res.clear_threshold:
                        ml_transitions.append(
                            RuleTransition(
                                action="clear",
                                code=ANOMALY_EVENT_CODE,
                                category=EventCategory.MOTOR_FAULT,
                                severity=EventSeverity.WARNING,
                                message=ANOMALY_CLEAR_MESSAGE,
                                details={
                                    "anomaly_score": ml_res.anomaly_score,
                                    "clear_threshold": ml_res.clear_threshold,
                                    "model_version": ml_res.model_version,
                                },
                                ts=payload.timestamp,
                            )
                        )

        dialect_name = session.bind.dialect.name if session.bind is not None else "postgresql"
        insert_fn = sqlite_insert if dialect_name == "sqlite" else pg_insert
        insert_stmt = (
            insert_fn(Telemetry)
            .values(
                device_id=payload.device_id,
                ts=payload.timestamp,
                state=payload.state.value,
                alarm_state=eval_result.alarm_state.value,
                measurements=serialized["measurements"],
                anomaly_score=anomaly_score,
            )
            .on_conflict_do_nothing(index_elements=["device_id", "ts"])
            .returning(Telemetry.id)
        )
        inserted_id = session.scalar(insert_stmt)
        if inserted_id is None:
            session.rollback()
            return IngestionOutcome(accepted=True, duplicate=True, alarm_state=device.alarm_state)

        if device.last_seen_at is None or now > _as_utc(device.last_seen_at):
            device.last_seen_at = now
        device.status = "online"
        cleared_offline = self._clear_open_offline_event(session, payload.device_id, now)
        all_transitions = [*eval_result.transitions, *ml_transitions]
        applied, affected_events = self._apply_transitions(
            session, payload.device_id, all_transitions
        )
        alarm_state = self._refresh_device_alarm_state(session, device)
        session.flush()
        session.commit()

        self._device_states[payload.device_id] = eval_result.next_state
        if self._live_broker is not None:
            self._live_broker.broadcast(
                LiveMessage(
                    event_type="telemetry",
                    device_id=payload.device_id,
                    payload={
                        "id": inserted_id,
                        "device_id": payload.device_id,
                        "ts": payload.timestamp.isoformat(),
                        "state": payload.state.value,
                        "alarm_state": eval_result.alarm_state.value,
                        "measurements": serialized["measurements"],
                        "anomaly_score": anomaly_score,
                    },
                )
            )
            live_events = list(affected_events)
            if cleared_offline is not None:
                live_events.insert(0, ("clear", cleared_offline))
            self._broadcast_live_events(live_events)

        return IngestionOutcome(
            accepted=True,
            duplicate=False,
            alarm_state=alarm_state,
            transitions_applied=applied,
        )

    def process_message(
        self,
        topic: str,
        raw_payload: bytes | str,
        *,
        now: datetime | None = None,
    ) -> IngestionOutcome:
        """Validate, ingest, and evaluate one incoming MQTT message."""
        current_now = (now or datetime.now(UTC)).astimezone(UTC)
        decoded, raw_safe = _decode_raw_payload(raw_payload)
        parsed_topic = parse_topic(topic)

        with self._lock, self._session_factory() as session:
            if parsed_topic is None:
                return self._record_dead_letter(
                    session,
                    topic=topic,
                    device_id=None,
                    payload_raw=raw_safe,
                    reason=f"unexpected_topic: {topic}",
                )

            if decoded is None:
                return self._record_dead_letter(
                    session,
                    topic=topic,
                    device_id=parsed_topic.device_id,
                    payload_raw=raw_safe,
                    reason="invalid_utf8",
                )

            if parsed_topic.channel == "status":
                return self._handle_status_message(
                    session,
                    topic=topic,
                    device_id=parsed_topic.device_id,
                    decoded=decoded,
                    raw_safe=raw_safe,
                    now=current_now,
                )

            return self._handle_telemetry_message(
                session,
                topic=topic,
                topic_device_id=parsed_topic.device_id,
                decoded=decoded,
                raw_safe=raw_safe,
                now=current_now,
            )

    def check_offline_devices(self, *, now: datetime | None = None) -> int:
        """Mark silent devices offline after timeout and open a system event if not yet open."""
        current_now = (now or datetime.now(UTC)).astimezone(UTC)
        cutoff = current_now - timedelta(seconds=self._offline_timeout_seconds)
        marked_count = 0

        with self._lock, self._session_factory() as session:
            stale_devices = session.scalars(
                select(Device).where(
                    Device.last_seen_at.is_not(None),
                    Device.last_seen_at <= cutoff,
                )
            ).all()

            opened_events: list[tuple[str, Event]] = []
            for device in stale_devices:
                changed = False
                if device.status != "offline":
                    device.status = "offline"
                    changed = True

                open_offline = session.scalar(
                    select(Event).where(
                        Event.device_id == device.device_id,
                        Event.code == "DEVICE_OFFLINE",
                        Event.cleared_at.is_(None),
                    )
                )
                if open_offline is None:
                    last_seen = device.last_seen_at
                    silence_s = (
                        round((current_now - last_seen).total_seconds(), 2)
                        if last_seen is not None
                        else self._offline_timeout_seconds
                    )
                    offline_event = Event(
                        device_id=device.device_id,
                        ts=current_now,
                        category=EventCategory.SYSTEM.value,
                        severity=EventSeverity.WARNING.value,
                        code="DEVICE_OFFLINE",
                        message=(
                            f"Device '{device.device_id}' marked offline after "
                            f"{silence_s:.1f}s without telemetry"
                        ),
                        details={
                            "timeout_seconds": self._offline_timeout_seconds,
                            "silence_seconds": silence_s,
                            "last_seen_at": last_seen.isoformat() if last_seen else None,
                        },
                    )
                    session.add(offline_event)
                    opened_events.append(("open", offline_event))
                    changed = True

                if changed:
                    self._refresh_device_alarm_state(session, device)
                    marked_count += 1

            if marked_count > 0:
                session.flush()
                session.commit()
                self._broadcast_live_events(opened_events)
                self._logger.warning("Marked %d stale device(s) offline", marked_count)

        return marked_count
