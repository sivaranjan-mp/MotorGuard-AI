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
├── firmware/    # ESP32 PlatformIO C++ firmware (Arduino framework)
├── simulator/   # Telemetry & fault simulation tools (labelled simulated)
├── backend/     # Python 3.11 / FastAPI / SQLAlchemy / MQTT ingestion service
├── ml/          # Feature extraction & anomaly/fault likelihood models
├── dashboard/   # React 18 / TypeScript / Vite monitoring UI
└── docs/        # Architecture and data contract documentation
```
