# Home Assistant Add-ons

This public repository provides three independently configured Home Assistant add-ons. Add the repository through **Settings → Apps → App Store → ⋮ → Repositories**, using this repository's public Git URL.

## Add-ons

| Add-on | Purpose |
|---|---|
| [Cluster Control](cluster-control/) | Runs playbooks from a repository configured by the operator. |
| [Trade Analyst](trade-analyst/) | Displays live data from a backend service configured by the operator. |
| [CNC Monitor](cnc-monitor/) | A panel for watching the status of a CNC machine (over MQTT; uploads G-code and can shut down the machine's computer). |

See each add-on's documentation for setup and options: [Cluster Control](cluster-control/DOCS.md), [Trade Analyst](trade-analyst/DOCS.md), [CNC Monitor](cnc-monitor/DOCS.md).

## Public repository boundary

This repository contains portable add-on software only. It must not contain private IP addresses, personal or private domain names, private repository locations, fleet or device topology, personal contact details, credentials, or other environment-specific operational values. Private endpoints and repositories must be entered by each installer in their own Home Assistant configuration; no real environment values belong in source, examples, diagrams, or defaults.

For Cluster Control, store SSH keys on the Home Assistant host under its `/share` storage and configure only the private repository URL in the local add-on options. For Trade Analyst, set the backend address and any private market or notification settings in local add-on options. These values must not be committed here.

## Releases and architecture

Each add-on has an independent `slug` and version in its `config.yaml`. Keep slugs stable; bump the version when releasing a change. Base images must use the Supervisor-provided `BUILD_FROM` so the add-on can target its supported architectures.

The component overview diagram is kept with the other solutions' diagrams, in the private webApp repository.
