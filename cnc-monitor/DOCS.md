# CNC Monitor

CNC Monitor is a Home Assistant panel for watching the status of a CNC machine.

It shows whether the machine is online, its state, whether a program is running or paused, and the X, Y and Z positions. It cannot move the machine, and it is not a safety signal. It can upload a G-code file and shut down the machine's computer.

## 3D view

The panel draws the travel box with its size on each axis, the tool and a trail of where it has been. Drag to rotate and scroll to zoom. The view is drawn for an operator standing at the X = 0 end: +X points away, +Y to the left and +Z up. Positions are machine coordinates. The box comes from the axis limits the machine reports; until it does, from the travel options. It shows the path travelled, not a preview of the program. The add-on keeps the last 20,000 points until it restarts or you choose **Clear trail**.

## Files on the Pi

Drop `.ngc`, `.nc` or `.gcode` files anywhere on the panel, or choose them with the upload icon at its top right. They upload one at a time. The publisher saves them in its G-code folder; they are never opened or run. There is no size limit beyond the machine's free space. An existing file is replaced only after you confirm. Check a program in your controller's preview before running it.

The add-on publishes to `cnc/upload/<id>/<step>/<kind>` (not retained): `start` with `{"name", "size", "overwrite"}`, `piece` with up to 256 KB of the file, then `end` with `{"sha256"}`. The publisher answers every step on `cnc/upload_result` with `{"id", "seq", "ok", "exists", "message"}`. Anyone with access to your MQTT broker can upload files.

The panel lists the publisher's G-code folder. It comes from the retained topic `cnc/files`: `{"files": [{"name": "part.ngc", "size": 1234, "modified": 1700000000}]}`, with `modified` in seconds since 1970. Apart from uploading and reading for the preview, the panel cannot change or delete files.

## Preview a file

Select a file tile to load it, with a percentage, and draw its tool path on the **Preview** tab: cutting moves solid, rapid moves dashed. It is placed using the machine's current work offset, and says whether it stays within the travel. It reads straight moves, arcs and drilling cycles; variables, loops, subroutines and cutter compensation are not followed, and it warns when a file uses them. There is no size limit: a large file takes longer to load, and very fine detail is left out of its drawing. Trust your controller's own preview before cutting.

The add-on publishes `{"id", "name", "offset"}` to `cnc/read` (not retained). The publisher answers on `cnc/read_result/<id>/<offset>/ok` with up to 256 KB of the file's bytes (less means the end), or on `.../error` with a message. For the offsets it adds `"offsets": {"g5x": [x, y, z], "g92": [x, y, z], "tool": [x, y, z], "rotation": degrees}` to `cnc/status`. Anyone with access to your MQTT broker can read the files.

## Shut down

**Shut down Pi** asks the machine's computer to power off, after a confirmation. The publisher decides: it refuses while a program is running or the machine is moving, and its answer is shown beside the button. It can only be started again at the machine.

The add-on publishes `shutdown` to `cnc/command` (not retained) and reads the answer from `cnc/command_result` as `{"ok": true, "message": "..."}`. A publisher must ignore retained commands. Anyone with access to your MQTT broker can send this command.

## Log

The panel shows the last 200 log lines the machine publishes, also while it is offline.

## Install

Add this repository in the add-on store, install **EasyPz CNC Monitor**, start it and enable **Show in sidebar**.

## Your own logo

Save an SVG file as `/share/cnc-monitor/logo.svg` on Home Assistant, for example with the Samba share add-on, then reload the panel. It replaces the bundled logo across the top of the status box; delete the file to go back. No restart is needed. The add-on store image does not change.

## MQTT

The panel reads two retained topics that a publisher on the machine must provide, and an optional log:

| Topic | Payload |
|---|---|
| `cnc/online` | `online` or `offline` |
| `cnc/status` | JSON, for example `{"state": "on", "interp": "idle", "x": 12.5, "y": 0.0, "z": -3.25}`, sent at least every 5 seconds |

A publisher may also send `cnc/log`, retained: `{"lines": ["oldest", "newest"]}`. It may add `"times": [null, 1767100000.5]`, one Unix time in seconds (or `null`) for each line, which the panel shows in front of the line.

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
