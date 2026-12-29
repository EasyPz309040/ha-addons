# CNC Monitor

CNC Monitor is a Home Assistant panel for watching the status of a CNC machine.

This first version is a starting point: it installs, adds the **CNC Monitor** menu entry and shows its page. It does not connect to a machine yet.

## Install

Add this repository in the add-on store, install **EasyPz CNC Monitor**, start it and enable **Show in sidebar**.

## Your own logo

Save an SVG file as `/share/cnc-monitor/logo.svg` on Home Assistant, for example with the Samba share add-on, then reload the panel. It replaces the bundled logo at the top of the page; delete the file to go back. No restart is needed. The add-on store image does not change.

## Options

None yet. Any machine or network detail added later is entered here in your own Home Assistant configuration, never stored in this repository.
