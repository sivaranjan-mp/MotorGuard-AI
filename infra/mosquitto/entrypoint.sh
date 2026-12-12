#!/bin/sh
set -eu

/bin/sh /usr/local/bin/generate-passwd.sh

exec /usr/sbin/mosquitto -c /mosquitto/config/mosquitto.conf
