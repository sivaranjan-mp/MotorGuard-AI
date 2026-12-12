#!/bin/sh
set -eu

AUTH_DIR="${MOSQUITTO_AUTH_DIR:-/mosquitto/auth}"
ACL_TEMPLATE="${MOSQUITTO_ACL_TEMPLATE:-/mosquitto/config/acl.template}"
PASSWD_FILE="${AUTH_DIR}/passwd"
ACL_FILE="${AUTH_DIR}/acl"

require_non_empty() {
  var_name="$1"
  eval "var_val=\${$var_name:-}"
  if [ -z "$var_val" ]; then
    echo "ERROR: Required environment variable '$var_name' is unset or empty." >&2
    exit 1
  fi
}

validate_username() {
  var_name="$1"
  var_val="$2"
  case "$var_val" in
    *[!A-Za-z0-9._-]*)
      echo "ERROR: '$var_name' contains invalid characters (allowed: A-Za-z0-9._-)." >&2
      exit 1
      ;;
  esac
}

require_non_empty "MQTT_BACKEND_USER"
require_non_empty "MQTT_BACKEND_PASSWORD"
require_non_empty "MQTT_DEVICE_USER"
require_non_empty "MQTT_DEVICE_PASSWORD"

validate_username "MQTT_BACKEND_USER" "$MQTT_BACKEND_USER"
validate_username "MQTT_DEVICE_USER" "$MQTT_DEVICE_USER"

if [ "$MQTT_BACKEND_USER" = "$MQTT_DEVICE_USER" ]; then
  echo "ERROR: MQTT_BACKEND_USER and MQTT_DEVICE_USER must be distinct." >&2
  exit 1
fi

if [ ! -f "$ACL_TEMPLATE" ]; then
  echo "ERROR: ACL template not found at '$ACL_TEMPLATE'." >&2
  exit 1
fi

mkdir -p "$AUTH_DIR"
rm -f "$PASSWD_FILE" "$ACL_FILE"

mosquitto_passwd -c -b "$PASSWD_FILE" "$MQTT_BACKEND_USER" "$MQTT_BACKEND_PASSWORD"
mosquitto_passwd -b "$PASSWD_FILE" "$MQTT_DEVICE_USER" "$MQTT_DEVICE_PASSWORD"

sed \
  -e "s|__MQTT_BACKEND_USER__|${MQTT_BACKEND_USER}|g" \
  -e "s|__MQTT_DEVICE_USER__|${MQTT_DEVICE_USER}|g" \
  "$ACL_TEMPLATE" > "$ACL_FILE"

chmod 0700 "$AUTH_DIR"
chmod 0600 "$PASSWD_FILE" "$ACL_FILE"

if [ "$(id -u)" -eq 0 ] && id mosquitto >/dev/null 2>&1; then
  chown -R mosquitto:mosquitto "$AUTH_DIR"
  if [ -d /mosquitto/data ]; then
    chown -R mosquitto:mosquitto /mosquitto/data
  fi
  if [ -d /mosquitto/log ]; then
    chown -R mosquitto:mosquitto /mosquitto/log
  fi
fi

echo "Generated Mosquitto password and ACL files in '$AUTH_DIR'."
