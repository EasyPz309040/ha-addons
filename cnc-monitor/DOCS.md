# CNC Monitor

CNC Monitor is a Home Assistant panel for watching the status of a CNC machine.

It shows whether the machine is online, its state, whether a program is running or paused, and the X, Y and Z positions. It only reads: it cannot control the machine, and it is not a safety signal.

## 3D view

The panel draws the travel box, the tool and a trail of where it has been. Drag to rotate and scroll to zoom. Positions are machine coordinates, with X and Y from 0 upwards and Z from 0 downwards. It shows the path travelled, not a preview of the program. The add-on keeps the last 20,000 points until it restarts or you choose **Clear trail**.

## Log

The panel shows the last 200 log lines the machine publishes, also while it is offline.

## Install

Add this repository in the add-on store, install **EasyPz CNC Monitor**, start it and enable **Show in sidebar**.

## Your own logo

Save an SVG file as `/share/cnc-monitor/logo.svg` on Home Assistant, for example with the Samba share add-on, then reload the panel. It replaces the bundled logo at the top of the page; delete the file to go back. No restart is needed. The add-on store image does not change.

## MQTT

The panel reads two retained topics that a publisher on the machine must provide, and an optional log:

| Topic | Payload |
|---|---|
| `cnc/online` | `online` or `offline` |
| `cnc/status` | JSON, for example `{"state": "on", "interp": "idle", "x": 12.5, "y": 0.0, "z": -3.25}`, sent at least every 5 seconds |

A publisher may also send `cnc/log`, retained: `{"lines": ["oldest", "newest"]}`.

`state` is `estop`, `estop_reset`, `off` or `on`; `interp` is `idle`, `reading`, `paused` or `waiting`.

## Options

With the Mosquitto broker add-on, leave all options empty: Home Assistant supplies the connection. For another broker, fill them in.

| Option | Purpose |
|---|---|
| `mqtt_host` | Broker host name or address |
| `mqtt_port` | Broker port, default 1883 |
| `mqtt_user` | Broker user |
| `mqtt_password` | Broker password |
| `x_travel`, `y_travel`, `z_travel` | Size of your machine's travel in mm for the 3D view (default 300, 300, 100) |
