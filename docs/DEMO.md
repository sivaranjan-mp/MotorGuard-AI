# MotorGuard AI — Laptop Hotspot Demo Guide (LAN / Hotspot Only)

This guide covers running **MotorGuard AI** for an in-person laptop demonstration using a Windows Mobile Hotspot over plain HTTP (port `80`) and plain MQTT (port `1883`). There is no cloud server, no custom domain, and no TLS.

> **Safety & Advisory Notice**
> - MotorGuard AI is **strictly advisory**. There are no command routes, no MQTT control topics, and no automatic restart logic.
> - **Never connect mains voltage directly to the ESP32.** Use only galvanically isolated, low-voltage (`0–3.3V`) conditioned sensor signals.
> - All seeded thresholds are labelled **`PLACEHOLDER DEMO VALUE`**.

---

## 1. Prerequisites

- Laptop running Windows 10/11 with **Docker Desktop** (or Docker Engine + Compose v2) running.
- **Git Bash** (or WSL) to run `.sh` helper scripts (`scripts/backup.sh`, `scripts/restore.sh`, `scripts/smoke-test.sh`).
- **PlatformIO** (`pio`) if flashing the ESP32 over USB.
- An active internet connection on the laptop (Ethernet, secondary Wi-Fi, or USB tethering) to share over the hotspot for **NTP time sync**.

---

## 2. Step-by-Step Hotspot Setup

### Step 1: Start a 2.4 GHz Windows Mobile Hotspot

The ESP32 Wi-Fi radio **only supports 2.4 GHz (802.11 b/g/n)**. It cannot see or connect to a 5 GHz hotspot.

1. Open **Windows Settings → Network & internet → Mobile hotspot**.
2. Click **Properties → Edit**.
3. Set **Network band** to **2.4 GHz** (never `Any available` or `5 GHz`).
4. Set a simple **Network name (SSID)** and **Network password** (WPA2).
5. Ensure **Share my internet connection from** selects an active internet interface (needed for ESP32 NTP).
6. Turn **Mobile hotspot** **On**.

### Step 2: Find the Laptop Hotspot IP Address

Open PowerShell and run:

```powershell
ipconfig
```

Look for the **Microsoft Wi-Fi Direct Virtual Adapter** (`Local Area Connection* ...`) entry. On Windows Mobile Hotspot, the laptop IPv4 address is usually **`192.168.137.1`**. Note this exact IPv4 address for `config.h` and `CORS_ORIGINS`.

### Step 3: Allow Port 1883 (and Port 80) in Windows Firewall

Windows Defender Firewall blocks unsolicited inbound connections on the hotspot network by default, which prevents the ESP32 from reaching Mosquitto on TCP port `1883`.

Open an **Administrator PowerShell** and add the inbound firewall rule for MQTT (`1883`):

```powershell
New-NetFirewallRule `
  -DisplayName "MotorGuard Demo MQTT (1883)" `
  -Direction Inbound `
  -Protocol TCP `
  -LocalPort 1883 `
  -Action Allow `
  -Profile Any
```

If you also want a phone or second laptop on the hotspot to view the dashboard (`http://<laptop-ip>`), allow port `80`:

```powershell
New-NetFirewallRule `
  -DisplayName "MotorGuard Demo Dashboard HTTP (80)" `
  -Direction Inbound `
  -Protocol TCP `
  -LocalPort 80 `
  -Action Allow `
  -Profile Any
```

*(After the demo, remove them with `Remove-NetFirewallRule -DisplayName "MotorGuard Demo MQTT (1883)"` and `"MotorGuard Demo Dashboard HTTP (80)"`.)*

### Step 4: Configure `.env` and Start the Production Stack

1. Copy `.env.example` to `.env` if you have not already:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Edit `.env` and replace every `REPLACE_WITH_...` placeholder with unique values:
   - `APP_ENV=production`
   - `POSTGRES_PASSWORD=<strong-local-password>`
   - `DATABASE_URL=postgresql+psycopg://motorguard_user:<same-postgres-password>@postgres:5432/motorguard`
   - `MQTT_BACKEND_USER=motorguard_backend`
   - `MQTT_BACKEND_PASSWORD=<strong-mqtt-backend-password>`
   - `MQTT_DEVICE_USER=motorguard_device`
   - `MQTT_DEVICE_PASSWORD=<strong-mqtt-device-password>`
   - `JWT_SECRET_KEY=<random-secret-at-least-32-characters>`
   - `CORS_ORIGINS=http://localhost,http://127.0.0.1,http://192.168.137.1` *(never use `*` in production)*
   - `DASHBOARD_PORT=80`
   - `DASHBOARD_API_BASE_URL=` *(leave empty so nginx on port 80 proxies `/api/` and `/api/v1/stream` to `backend`)*

3. Build and start [`docker-compose.prod.yml`](../docker-compose.prod.yml):

   ```powershell
   docker compose -f docker-compose.prod.yml up -d --build
   docker compose -f docker-compose.prod.yml ps
   ```

   - PostgreSQL (`postgres`) is **not published** on any host port.
   - Backend runs `alembic upgrade head` automatically before starting `uvicorn` without `--reload`.
   - Mosquitto publishes port `1883` with `allow_anonymous false` and ACLs unchanged.
   - Dashboard is served by nginx on plain HTTP port `80` with SSE buffering disabled.

4. Seed demo motor profiles and create an admin login user:

   ```powershell
   docker compose -f docker-compose.prod.yml exec backend python -m app.db.seed
   docker compose -f docker-compose.prod.yml exec backend python -m app.cli create-admin --username demo_admin
   ```

5. Register the demo motor device (`MG-DEV-001`) if not yet present:

   ```powershell
   docker compose -f docker-compose.prod.yml exec -T backend python -c "
   from app.db.models import Device
   from app.db.session import create_db_engine, create_session_factory
   engine = create_db_engine(); sf = create_session_factory(engine)
   with sf() as s:
       if s.get(Device, 'MG-DEV-001') is None:
           s.add(Device(device_id='MG-DEV-001', motor_profile_id='MG-MOTOR-001', name='Demo Induction Motor', plant='Demo', line='Bench-1', machine='M-01', firmware_version='1.0.0'))
           s.commit()
   engine.dispose()
   "
   ```

### Step 5: Configure `firmware/include/config.h` and Flash ESP32

1. Copy the example firmware header (never commit `firmware/include/config.h`):

   ```powershell
   Copy-Item firmware\include\config.example.h firmware\include\config.h
   ```

2. Edit `firmware/include/config.h`:
   - `WIFI_SSID`: your 2.4 GHz hotspot SSID
   - `WIFI_PASSWORD`: your hotspot password
   - `MQTT_BROKER_HOST`: your laptop hotspot IP (e.g. `"192.168.137.1"`)
   - `MQTT_BROKER_PORT`: `1883`
   - `MQTT_USERNAME`: exact `MQTT_DEVICE_USER` from `.env`
   - `MQTT_PASSWORD`: exact `MQTT_DEVICE_PASSWORD` from `.env`
   - `DEVICE_ID`: `"MG-DEV-001"`
   - `MOTOR_PROFILE_ID`: `"MG-MOTOR-001"`

3. **NTP Internet Requirement**: [`firmware/src/main.cpp`](../firmware/src/main.cpp) syncs UTC time via `pool.ntp.org` / `time.nist.gov` and waits until the system clock is year `>= 2024` before publishing telemetry. Make sure the hotspot has internet access so NTP succeeds.

4. Flash and inspect serial logs:

   ```powershell
   cd firmware
   pio run -e esp32dev -t upload
   pio device monitor -b 115200
   ```

### Step 6: Run Smoke Test & Open the Dashboard

From Git Bash (or WSL):

```bash
SMOKE_TEST_USERNAME=demo_admin SMOKE_TEST_PASSWORD='<your-admin-password>' bash scripts/smoke-test.sh
```

Open **`http://localhost`** in a browser on the laptop (or **`http://<laptop-hotspot-ip>`** from another device on the hotspot).

---

## 3. Backup & Restore (Before / After Demo)

Run from Git Bash / WSL:

```bash
# Save a snapshot to ./backups/
bash scripts/backup.sh

# Restore from a snapshot
bash scripts/restore.sh backups/motorguard_motorguard_<timestamp>.dump
```

---

## 4. Dry-Run Checklist

Perform this checklist **30 minutes before** the live demo:

- [ ] Windows Mobile Hotspot is **On** and set explicitly to **2.4 GHz**.
- [ ] Laptop has internet access so NTP (`pool.ntp.org` / `time.nist.gov`) works for the ESP32.
- [ ] `ipconfig` confirms hotspot IP matches `MQTT_BROKER_HOST` in `firmware/include/config.h`.
- [ ] Windows Firewall inbound TCP rule for port `1883` (and `80` if needed) is enabled.
- [ ] `.env` has `APP_ENV=production`, real random passwords, valid `JWT_SECRET_KEY`, and no `*` in `CORS_ORIGINS`.
- [ ] `docker compose -f docker-compose.prod.yml ps` shows `postgres`, `mosquitto`, `backend`, and `dashboard` all **healthy**.
- [ ] `scripts/smoke-test.sh` passes all 3 checks (`/health`, `/api/v1/auth/login`, anonymous MQTT rejected).
- [ ] ESP32 serial monitor shows `[WIFI]`, NTP valid UTC timestamp, and `[MQTT] Connected; published retained 'online' status`.
- [ ] Dashboard at `http://localhost` shows live SSE telemetry updates (`connected` status) without manual page refresh.
- [ ] Fresh database snapshot taken with `scripts/backup.sh`.

---

## 5. Troubleshooting Table

| Symptom | Likely Cause | Fix |
| --- | --- | --- |
| ESP32 never connects to hotspot Wi-Fi | Hotspot band is set to **5 GHz** or **Any available** | Set Windows Mobile Hotspot **Network band** to **2.4 GHz** and toggle hotspot off/on. |
| ESP32 connects to Wi-Fi, but MQTT fails (`rc=-2` / timeout) | Windows Firewall is blocking port `1883`, or `MQTT_BROKER_HOST` IP is wrong | Run `ipconfig` to confirm hotspot IP (`192.168.137.1`), update `config.h`, and add inbound TCP rule for port `1883`. |
| ESP32 connects to Wi-Fi & MQTT, no telemetry appears | Hotspot has **no internet**, so NTP time sync never reaches year `>= 2024` | Connect the laptop to an internet-capable network and ensure Mobile Hotspot internet sharing is active. |
| MQTT fails with `rc=5` (`Not authorized`) | `MQTT_USERNAME`/`MQTT_PASSWORD` in `config.h` does not match `.env`, or Mosquitto password file is stale | Match `config.h` to `.env`, then run `docker compose -f docker-compose.prod.yml restart mosquitto`. |
| Backend container exits on startup | `APP_ENV=production` with missing `JWT_SECRET_KEY` or `*` in `CORS_ORIGINS`, or DB mismatch | Check `docker compose -f docker-compose.prod.yml logs backend` and fix `.env`. |
| Browser shows CORS error when accessing via hotspot IP | Hotspot IP URL (`http://192.168.137.1`) missing from `CORS_ORIGINS` | Use relative same-origin mode (`DASHBOARD_API_BASE_URL=` empty) or add `http://<laptop-ip>` to `CORS_ORIGINS` and recreate `backend`. |
| Live telemetry only updates on refresh | SSE response buffered or wrong API URL | Verify `DASHBOARD_API_BASE_URL` is empty (using nginx `/api/v1/stream` with `proxy_buffering off;`) or points directly to `http://<laptop-ip>:8000`. |
| `postgres` port `5432` refuses host connection | Expected in `docker-compose.prod.yml` (Postgres port is intentionally not published) | Run `docker compose -f docker-compose.prod.yml exec postgres psql ...` or use `scripts/backup.sh` / `restore.sh`. |
