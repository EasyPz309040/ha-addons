# Home Assistant add-on: EasyPz CNC Monitor.
#
# BUILD_FROM is supplied by the Supervisor with the correct architecture base
# image. Hardcoding a base breaks the build on any other arch.
ARG BUILD_FROM=ghcr.io/home-assistant/amd64-base:3.22
FROM $BUILD_FROM

# Sourced by the Supervisor from config.yaml "version:".
ARG BUILD_VERSION

RUN apk add --no-cache python3 py3-paho-mqtt

LABEL io.hass.version="${BUILD_VERSION}" \
      io.hass.type="addon" \
      io.hass.arch="amd64|aarch64"

COPY run.sh /run.sh
COPY ui.py /usr/bin/ui.py
COPY monitor.py /usr/bin/monitor.py
COPY view.js /usr/bin/view.js
COPY gcode.js /usr/bin/gcode.js
COPY upload.js /usr/bin/upload.js
COPY logo.svg /usr/bin/logo.svg
COPY osifont-lgpl3fe.woff /usr/bin/osifont-lgpl3fe.woff
RUN chmod a+x /run.sh /usr/bin/ui.py

CMD [ "/run.sh" ]
