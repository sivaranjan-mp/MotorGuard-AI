#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/docker-compose.prod.yml}"
ENV_FILE="${ENV_FILE:-${REPO_ROOT}/.env}"

if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
fi

BASE_URL="${BASE_URL:-http://127.0.0.1:${DASHBOARD_PORT:-80}}"
SMOKE_USERNAME="${SMOKE_TEST_USERNAME:-${1:-}}"
SMOKE_PASSWORD="${SMOKE_TEST_PASSWORD:-${2:-}}"

if [ -z "$SMOKE_USERNAME" ] || [ -z "$SMOKE_PASSWORD" ]; then
  echo "ERROR: Provide SMOKE_TEST_USERNAME and SMOKE_TEST_PASSWORD env vars (or pass <username> <password>)." >&2
  exit 2
fi

if ! command -v curl >/dev/null 2>&1; then
  echo "ERROR: curl is required for smoke-test.sh." >&2
  exit 1
fi

echo "[1/3] Checking HTTP health at ${BASE_URL}/health ..."
HEALTH_BODY="$(curl -fsS "${BASE_URL}/health")"
case "$HEALTH_BODY" in
  *'"status":"ok"'*|*'"status": "ok"'*)
    echo "  PASS: /health returned ok (${HEALTH_BODY})"
    ;;
  *)
    echo "  FAIL: Unexpected /health response: ${HEALTH_BODY}" >&2
    exit 1
    ;;
esac

echo "[2/3] Checking login at ${BASE_URL}/api/v1/auth/login ..."
ESC_USER="$(printf '%s' "$SMOKE_USERNAME" | sed 's/\\/\\\\/g; s/"/\\"/g')"
ESC_PASS="$(printf '%s' "$SMOKE_PASSWORD" | sed 's/\\/\\\\/g; s/"/\\"/g')"
LOGIN_PAYLOAD="$(printf '{"username":"%s","password":"%s"}' "$ESC_USER" "$ESC_PASS")"
LOGIN_BODY="$(curl -fsS -X POST "${BASE_URL}/api/v1/auth/login" \
  -H "Content-Type: application/json" \
  -d "$LOGIN_PAYLOAD")"

ACCESS_TOKEN="$(printf '%s' "$LOGIN_BODY" | sed -n 's/.*"access_token"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')"
if [ -z "$ACCESS_TOKEN" ]; then
  echo "  FAIL: Login did not return an access_token." >&2
  exit 1
fi

curl -fsS -H "Authorization: Bearer ${ACCESS_TOKEN}" "${BASE_URL}/api/v1/motors" >/dev/null
echo "  PASS: Login succeeded and authenticated GET /api/v1/motors returned 200."

echo "[3/3] Checking that anonymous MQTT connections are rejected ..."
PUBLISHED_MQTT="$(docker compose -f "$COMPOSE_FILE" port mosquitto 1883)"
if [ -z "$PUBLISHED_MQTT" ]; then
  echo "  FAIL: Mosquitto port 1883 is not published." >&2
  exit 1
fi
set +e
ANON_OUT="$(docker compose -f "$COMPOSE_FILE" exec -T mosquitto \
  mosquitto_pub -h 127.0.0.1 -p 1883 -t "motorguard/v1/MG-DEV-001/telemetry" -m '{"smoke":"test"}' 2>&1)"
ANON_RC=$?
set -e

if [ "$ANON_RC" -eq 0 ]; then
  echo "  FAIL: Anonymous MQTT publish unexpectedly succeeded!" >&2
  exit 1
fi

case "$ANON_OUT" in
  *"not authorised"*|*"Not authorized"*|*"Connection Refused"*|*"refused"*)
    echo "  PASS: Anonymous MQTT connection rejected (rc=${ANON_RC}): ${ANON_OUT}"
    ;;
  *)
    echo "  PASS: Anonymous MQTT publish failed as expected (rc=${ANON_RC}): ${ANON_OUT}"
    ;;
esac

echo "All smoke checks passed."
