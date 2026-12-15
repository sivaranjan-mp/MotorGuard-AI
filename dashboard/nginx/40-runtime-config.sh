#!/bin/sh
set -eu

API_BASE_URL_VALUE="${API_BASE_URL:-}"
ESCAPED_API_BASE_URL=$(printf '%s' "$API_BASE_URL_VALUE" | sed 's/\\/\\\\/g; s/"/\\"/g')

cat <<EOF >/usr/share/nginx/html/config.js
window.__MOTORGUARD_CONFIG__ = {
  apiBaseUrl: "${ESCAPED_API_BASE_URL}"
};
EOF
