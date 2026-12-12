# MotorGuard AI — Infrastructure, Database & Broker Setup

## 1. Environment Configuration

Copy `.env.example` to `.env` at the repository root and replace all placeholder passwords before starting services:

```powershell
Copy-Item .env.example .env
```

- Never commit `.env` to Git (it is ignored by `.gitignore`).
- Mosquitto credentials (`MQTT_BACKEND_USER`, `MQTT_BACKEND_PASSWORD`, `MQTT_DEVICE_USER`, `MQTT_DEVICE_PASSWORD`) are never baked into Docker images.

## 2. Docker Compose Services

[`docker-compose.yml`](../docker-compose.yml) defines:

- **`postgres` (`postgres:16`)**: Named volume `postgres_data`, healthcheck via `pg_isready`.
- **`mosquitto` (`eclipse-mosquitto:2`)**: Named volumes `mosquitto_data` and `mosquitto_log`, `allow_anonymous false`, password & ACL files generated at startup by [`infra/mosquitto/entrypoint.sh`](../infra/mosquitto/entrypoint.sh).
- **`backend`**: FastAPI placeholder service exposing `GET /health`, starting only after both `postgres` and `mosquitto` report healthy.

Start the stack:

```powershell
docker compose up -d --build
docker compose ps
```

## 3. Mosquitto Passwords & ACLs

At startup, [`infra/mosquitto/generate-passwd.sh`](../infra/mosquitto/generate-passwd.sh) validates that all four MQTT environment variables are set and non-empty (exiting immediately on missing values, with no default password fallback), runs `mosquitto_passwd -b`, renders [`infra/mosquitto/acl.template`](../infra/mosquitto/acl.template), and sets `0600` permissions owned by `mosquitto:mosquitto`.

### ACL Rules (v1)

- **`MQTT_BACKEND_USER`**: `read motorguard/v1/#` only (cannot publish).
- **`MQTT_DEVICE_USER`**: `write motorguard/v1/+/telemetry` and `write motorguard/v1/+/status` only (cannot subscribe or publish to other topics).
- **No command or control topics exist in v1.**

### Regenerating Mosquitto Password/ACL Files

To regenerate credentials after updating `.env`:

```powershell
docker compose restart mosquitto
```

Or run the helper script directly inside the Mosquitto container:

```powershell
docker compose exec mosquitto /bin/sh /usr/local/bin/generate-passwd.sh
```

## 4. Database Migrations & Demo Seed

Run Alembic migrations inside the backend container (or locally with `DATABASE_URL` pointing to `localhost:5432`):

```powershell
docker compose exec backend alembic upgrade head
docker compose exec backend python -m app.db.seed
```

To verify clean downgrade and re-upgrade from an empty database:

```powershell
docker compose exec backend alembic downgrade base
docker compose exec backend alembic upgrade head
```

> All threshold values seeded by `app.db.seed` are explicitly marked **`PLACEHOLDER DEMO VALUE`** and must be replaced with motor-nameplate and engineering limits before real monitoring.
