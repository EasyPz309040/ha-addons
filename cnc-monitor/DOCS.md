# CNC Monitor

CNC Monitor is a Home Assistant panel for watching the status of a CNC machine.

It shows whether the machine is online, its state, whether a program is running or paused, and the X, Y and Z positions. It cannot move the machine, and it is not a safety signal. Its one command is **Shut down Pi**.

## 3D view

The panel draws the travel box with its size on each axis, the tool and a trail of where it has been. Drag to rotate and scroll to zoom. Positions are machine coordinates. The box comes from the axis limits the machine reports; until it does, from the travel options. It shows the path travelled, not a preview of the program. The add-on keeps the last 20,000 points until it restarts or you choose **Clear trail**.

## Shut down

**Shut down Pi** asks the machine's computer to power off, after a confirmation. The publisher decides: it refuses while a program is running or the machine is moving, and its answer is shown beside the button. It can only be started again at the machine.

The add-on publishes `shutdown` to `cnc/command` (not retained) and reads the answer from `cnc/command_result` as `{"ok": true, "message": "..."}`. A publisher must ignore retained commands. Anyone with access to your MQTT broker can send this command.

## Log

The panel shows the last 200 log lines the machine publishes, also while it is offline.

## Install

Add this repository in the add-on store, install **EasyPz CNC Monitor**, start it and enable **Show in sidebar**.

## Your own logo

Save an SVG file as `/share/cnc-monitor/logo.svg` on Home Assistant, for example with the Samba share add-on, then reload the panel. It replaces the bundled logo at the top right of the status box; delete the file to go back. No restart is needed. The add-on store image does not change.

## MQTT

The panel reads two retained topics that a publisher on the machine must provide, and an optional log:

| Topic | Payload |
|---|---|
| `cnc/online` | `online` or `offline` |
| `cnc/status` | JSON, for example `{"state": "on", "interp": "idle", "x": 12.5, "y": 0.0, "z": -3.25}`, sent at least every 5 seconds |

A publisher may also send `cnc/log`, retained: `{"lines": ["oldest", "newest"]}`.

`cnc/status` may also carry `"limits": [[min, max], [min, max], [min, max]]` for X, Y and Z, in mm.

`state` is `estop`, `estop_reset`, `off` or `on`; `interp` is `idle`, `reading`, `paused` or `waiting`.

## Options

With the Mosquitto broker add-on, leave all options empty: Home Assistant supplies the connection. For another broker, fill them in.

| Option | Purpose |
|---|---|
| `mqtt_host` | Broker host name or address |
| `mqtt_port` | Broker port, default 1883 |
| `mqtt_user` | Broker user |
| `mqtt_password` | Broker password |
| `x_travel`, `y_travel`, `z_travel` | Travel in mm for the 3D view, used only if the machine reports no limits (default 300, 300, 100) |
