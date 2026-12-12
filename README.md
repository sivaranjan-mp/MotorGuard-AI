# MotorGuard AI

An academic prototype for industrial motor health monitoring (single-phase and three-phase induction motors).

## Safety & Advisory Notice

- **Advisory Only**: This software is strictly advisory. No code in this repository switches contactors, relays, or motor power supplies. Real protection is performed by independent, rated protection hardware.
- **No Automatic Restart**: There is no automatic restart logic anywhere. Alarm or trip resets are recorded only as authorized operator events.
- **No Mains Voltage on MCU**: Never connect mains voltage to the ESP32 microcontroller. All sensing must use proper galvanic isolation and signal conditioning.
- **ML Outputs**: AI outputs represent an **anomaly score** or **fault likelihood** — never a prediction guarantee or Remaining Useful Life (RUL).

## Repository Layout

```text
MotorGuard-AI/
├── contracts/   # JSON Schema telemetry contract and validation examples
├── infra/       # Mosquitto configuration, ACL template, and auth scripts
├── firmware/    # ESP32 PlatformIO C++ firmware (Arduino framework)
├── simulator/   # Telemetry & fault simulation tools (labelled simulated)
├── backend/     # Python 3.11 / FastAPI / SQLAlchemy 2.x / Alembic / MQTT service
├── ml/          # Feature extraction & anomaly/fault likelihood models
├── dashboard/   # React 18 / TypeScript / Vite monitoring UI
└── docs/        # Architecture, data contract, and infrastructure documentation
```

## Local Stack Quickstart (Docker Compose)

1. Create `.env` from the template and replace all placeholder passwords:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Start PostgreSQL 16, Eclipse Mosquitto 2, and the FastAPI backend:

   ```powershell
   docker compose up -d --build
   docker compose ps
   ```

3. Apply database migrations and seed demo motor profiles (`PLACEHOLDER DEMO VALUE` thresholds):

   ```powershell
   docker compose exec backend alembic upgrade head
   docker compose exec backend python -m app.db.seed
   ```

4. Regenerating Mosquitto password & ACL files after changing MQTT env vars:

   ```powershell
   docker compose exec mosquitto /bin/sh /usr/local/bin/generate-passwd.sh
   docker compose restart mosquitto
   ```

   See [docs/infrastructure.md](docs/infrastructure.md) for full details and ACL verification commands.
