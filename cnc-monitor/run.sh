#!/usr/bin/with-contenv bashio
set -e

bashio::log.info "CNC Monitor starting."

# The add-on's own options win; otherwise use the broker Home Assistant offers.
if bashio::config.has_value 'mqtt_host'; then
    export MQTT_HOST="$(bashio::config 'mqtt_host')"
    if bashio::config.has_value 'mqtt_port'; then export MQTT_PORT="$(bashio::config 'mqtt_port')"; fi
    if bashio::config.has_value 'mqtt_user'; then export MQTT_USER="$(bashio::config 'mqtt_user')"; fi
    if bashio::config.has_value 'mqtt_password'; then export MQTT_PASS="$(bashio::config 'mqtt_password')"; fi
elif bashio::services.available 'mqtt'; then
    export MQTT_HOST="$(bashio::services mqtt 'host')"
    export MQTT_PORT="$(bashio::services mqtt 'port')"
    export MQTT_USER="$(bashio::services mqtt 'username')"
    export MQTT_PASS="$(bashio::services mqtt 'password')"
else
    bashio::log.warning "No MQTT broker found. Set mqtt_host in the add-on options."
fi

for axis in x y z; do
    if bashio::config.has_value "${axis}_travel"; then
        export "TRAVEL_${axis^^}=$(bashio::config "${axis}_travel")"
    fi
done

exec env INGRESS_PORT=8099 python3 /usr/bin/ui.py
