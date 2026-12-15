# Contributing to MotorGuard AI

MotorGuard AI is built by a **3-person team**. Follow this workflow to keep hardware/software interfaces consistent and avoid leaking credentials or breaking safety guarantees.

---

## 1. Branch & Pull-Request Workflow (3-Person Team)

1. **Protect `main`**: Never push directly to `main`. All changes go through feature branches and pull requests (PRs).
2. **Create a focused branch** from the latest `main`:
   - `feat/<short-description>` — new module or feature work
   - `fix/<short-description>` — bug fixes
   - `docs/<short-description>` — documentation updates
   - `chore/<short-description>` — tooling, CI, or packaging updates
3. **Run local checks before opening a PR** (for whichever directories you touched):
   - **Backend**: `pytest`, `ruff check .`, `mypy` (inside `backend/`)
   - **Dashboard**: `npm run lint`, `npm run typecheck`, `npm test`, `npm run build` (inside `dashboard/`)
   - **Firmware**: `pio test -e native` and `pio run -e esp32dev` (inside `firmware/`)
   - **Simulator / ML**: `pytest`
4. **Open a Pull Request**:
   - Summarize what changed, why, and which tests/commands you ran.
   - Request review from teammates.
   - Standard PRs require at least **1 teammate approval** (and passing checks) before squash/merge into `main`.

---

## 2. Mandatory Rule for `contracts/` Changes (3/3 Approval)

> **Any pull request that modifies files under [`contracts/`](../contracts/) requires explicit approval from ALL THREE (3/3) team members before merging.**

The JSON schema ([`contracts/telemetry.schema.json`](../contracts/telemetry.schema.json)) and example payloads in `contracts/examples/` are the shared boundary across firmware, simulator, backend ingestion, ML features, and dashboard types.

When a PR changes `contracts/`, the PR author must also:
1. Update [`docs/data-contract.md`](data-contract.md) and `contracts/examples/`.
2. Verify all contract validation tests pass in `backend`, `simulator`, `ml`, and `firmware`.
3. Obtain approving PR reviews from **all 3 team members**.

---

## 3. Safety & Scope Rules

Every contribution must preserve these invariants:
- **No command routes**: Never add REST endpoints that actuate relays, contactors, or motors.
- **No control topics**: Never add MQTT command/control topics or firmware MQTT subscriptions.
- **No automatic restart**: Alarm/trip resets are operator audit records only.
- **No RUL guarantees**: ML outputs are advisory anomaly scores or fault likelihoods only.

---

## 4. Files That Must Never Be Committed

Do **not** commit credentials, device configs, database backups, generated auth files, or local build artifacts. In particular, never commit:

| Path / Pattern | Reason |
| --- | --- |
| `.env`, `.env.*` *(except `.env.example`)* | Contains local DB passwords, MQTT passwords, and `JWT_SECRET_KEY` |
| `firmware/include/config.h` | Contains Wi-Fi SSID/password and MQTT device credentials |
| `backups/`, `*.dump`, `*.sql` | Local database backup snapshots |
| Generated Mosquitto `passwd` and `acl` files | Rendered runtime MQTT credentials |
| `*.pem`, `*.key`, `*.crt`, `*.p12` | Any private keys or certificates |
| `simulator/output/` | Generated simulation output logs and CSVs |
| `node_modules/`, `dashboard/dist/`, `.vite/` | Frontend dependencies and Vite build outputs |
| `.venv/`, `venv/`, `__pycache__/`, `*.pyc` | Python virtual environments and bytecode |
| `.pio/`, `.pio_core/` | PlatformIO build cache and downloaded toolchains |
| `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/` | Local test/lint/typecheck caches |
| `.vscode/`, `.idea/`, `.DS_Store`, `Thumbs.db` | Local IDE and OS metadata |
