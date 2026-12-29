#!/usr/bin/with-contenv bashio
set -e

bashio::log.info "CNC Monitor starting."

exec env INGRESS_PORT=8099 python3 /usr/bin/ui.py
