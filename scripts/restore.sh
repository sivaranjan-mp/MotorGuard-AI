#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
COMPOSE_FILE="${COMPOSE_FILE:-${REPO_ROOT}/docker-compose.prod.yml}"
ENV_FILE="${ENV_FILE:-${REPO_ROOT}/.env}"

AUTO_CONFIRM=0
BACKUP_FILE=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --yes|-y)
      AUTO_CONFIRM=1
      shift
      ;;
    --help|-h)
      echo "Usage: $0 [--yes] <backup-file.dump>"
      exit 0
      ;;
    *)
      if [ -n "$BACKUP_FILE" ]; then
        echo "ERROR: Unexpected argument '$1'." >&2
        exit 2
      fi
      BACKUP_FILE="$1"
      shift
      ;;
  esac
done

if [ -z "$BACKUP_FILE" ]; then
  echo "Usage: $0 [--yes] <backup-file.dump>" >&2
  exit 2
fi

if [ ! -s "$BACKUP_FILE" ]; then
  echo "ERROR: Backup file not found or empty: ${BACKUP_FILE}" >&2
  exit 1
fi

if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
fi

: "${POSTGRES_USER:?POSTGRES_USER must be set in environment or .env}"
: "${POSTGRES_DB:?POSTGRES_DB must be set in environment or .env}"

if [ "$AUTO_CONFIRM" -ne 1 ]; then
  printf "This will overwrite database '%s' from '%s'. Continue? [y/N] " "$POSTGRES_DB" "$BACKUP_FILE"
  read -r REPLY
  case "$REPLY" in
    y|Y|yes|YES) ;;
    *)
      echo "Restore cancelled."
      exit 0
      ;;
  esac
fi

echo "Stopping backend before restore..."
docker compose -f "$COMPOSE_FILE" stop backend

echo "Restoring database '${POSTGRES_DB}' from '${BACKUP_FILE}'..."
docker compose -f "$COMPOSE_FILE" exec -T postgres \
  pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  --clean --if-exists --no-owner --no-privileges \
  < "$BACKUP_FILE"

echo "Starting backend..."
docker compose -f "$COMPOSE_FILE" start backend

echo "Restore complete."
