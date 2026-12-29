# Dragonfly & Intelcom — Parcel Tracker

<!-- ha-marketplace:exclude-start -->
[![Release](https://img.shields.io/github/v/release/ha-parcel-integrations/ha-dragonfly.svg)](https://github.com/ha-parcel-integrations/ha-dragonfly/releases)
[![Downloads](https://img.shields.io/github/downloads/ha-parcel-integrations/ha-dragonfly/total.svg)](https://github.com/ha-parcel-integrations/ha-dragonfly/releases)
[![Marketplace](https://img.shields.io/badge/Marketplace-Default-41BDF5.svg)](https://hacs.xyz)
[![License](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
<!-- ha-marketplace:exclude-end -->

> 📦 Part of [**ha-parcel-integrations**](https://ha-parcel-integrations.github.io/), a family of package-tracking integrations for Home Assistant that all publish the same parcel format, statuses and events, so they plug into cross-carrier automations and the optional [Parcel Aggregator](https://github.com/ha-parcel-integrations/ha-parcel-aggregator). Browse the other carriers on the website.
>
> 💬 Questions or feedback? Join the discussion on the [Home Assistant community](https://community.home-assistant.io/t/packages-postnl-dhl-nl-dpd-and-gls-parcel-integration/112433/).

A custom Home Assistant integration that tracks your [Dragonfly Shipping](https://dragonflyshipping.nl) parcels — Netherlands, Australia or Canada (Intelcom). No account is needed — you enter the Track & Trace code yourself, just like on the Dragonfly/Intelcom website. Not even a postal code is required.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Configuration](#configuration)
- [Options](#options)
- [Dynamic polling](#dynamic-polling)
- [Removal](#removal)
- [Sensors](#sensors)
- [Parcel status reference](#parcel-status-reference)
- [Events](#events)
- [Services](#services)
- [Examples](#examples)
- [Debugging](#debugging)
- [Troubleshooting](#troubleshooting)
- [Related integrations](#related-integrations)
- [Credits](#credits)
- [Disclaimer](#disclaimer)
- [Contributing](#contributing)
- [License](#license)

## Features

- Track any number of Dragonfly parcels by Track & Trace code — no account, no postal code
- Per-parcel sensor with the canonical status (`registered` / `in_transit` / `out_for_delivery` / `delivered` / …), the carrier's own status text (in your hub's country language), the expected delivery window and a tracking deep-link
- Summary sensors: incoming parcels, next delivery, recently delivered parcels
- Read-only **Deliveries** calendar with the expected delivery windows; a parcel expected sometime on a day shows as an all-day event
- `dragonfly.track_parcel` / `dragonfly.untrack_parcel` services, so a dashboard button can add a parcel
- A `contents` field on every parcel, set by you with `dragonfly.update_contents` (or the optional `contents` field of `track_parcel`); it titles the calendar event and shows on the next-delivery sensor
- Events + device triggers for no-code automations (parcel registered, status changed, delivered, delivery time changed)
- Opt-in per-parcel status history
- Manual refresh button and a diagnostic last-update sensor

## Requirements

- A Dragonfly Shipping parcel and its Track & Trace code (from the shipping
  confirmation email or the missed-delivery card) — no account or postal code
  needed

<!-- ha-marketplace:exclude-start -->
## Installation

### Marketplace (recommended)

1. Open the Marketplace and search for **Dragonfly Shipping**.
2. Install it and restart Home Assistant if it asks you to.

Or click the button below to open it directly in the Marketplace:

[![Open your Home Assistant instance and open a repository inside the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ha-parcel-integrations&repository=ha-dragonfly&category=integration)

### Manual

Copy `custom_components/dragonfly` into your `config/custom_components/` folder and restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Configuration

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=dragonfly)

Or set it up by hand: add the integration via **Settings → Devices & Services → Add Integration → Dragonfly Shipping**. The only thing to pick is your country — Netherlands, Australia or Canada — which cannot be changed afterward; no account or postal code is needed.

Then add parcels via the integration's **Configure** dialog, the [`dragonfly.track_parcel`](#services) service, or a [dashboard button](examples/dashboards/add_parcel_card.yaml). The Track & Trace code is on your shipping confirmation email or the missed-delivery card.

## Options

Open **Configure** on the integration entry:

| Section | Option | Default | Description |
|---|---|---|---|
| Parcels | Add / remove | — | Manage the tracked Track & Trace codes. Changes apply immediately, no restart. |
| Delivered parcels | Filter by / amount | last 7 days | How long delivered parcels stay visible on the delivered sensor. |
| Parcel history | Include status history | off | Adds a `history` attribute per parcel with each status update. |

## Dynamic polling

Instead of polling Dragonfly at the same rate around the clock, the
integration adjusts its own cadence to what your tracked parcels are actually
doing:

- **Quiet hours** — no polling between 00:00–06:00 local time, aside from one
  catch-up check at each end of that window (around midnight and around 6
  AM), so an overnight update is never missed.
- **Hot (every 15 minutes)** — while any tracked parcel is out for delivery
  today, starting an hour before its delivery window opens (or immediately if
  no window is known yet).
- **Normal (every 45 minutes)** — for anything else still on its way.
- **Fully paused** — once every tracked parcel has been delivered, or nothing
  is tracked at all, polling stops until you add a parcel back (adding one
  always triggers an immediate check, regardless of the pause).
- A small, fixed per-hub offset is added on top, so not every Dragonfly hub
  out there polls at exactly the same second.

## Removal

Standard HA removal applies: **Settings → Devices & Services → Dragonfly
Shipping → ⋮ → Delete**. Nothing is stored on Dragonfly's side.

## Sensors

| Entity | Description |
|---|---|
| `sensor.dragonfly_incoming_parcels` | Number of active tracked parcels, full list under the `parcels` attribute |
| `sensor.dragonfly_parcel_<code>` | One per tracked parcel; state is the canonical status, attributes carry the full normalised parcel |
| `sensor.dragonfly_next_delivery` | Earliest expected delivery moment across all active parcels |
| `sensor.dragonfly_delivered_parcels` | Recently delivered parcels (see the retention option) |
| `sensor.dragonfly_last_successful_update` | Diagnostic: when Dragonfly was last polled successfully |
| `calendar.dragonfly_deliveries` | Expected delivery dates for active parcels, read-only, no extra API calls |
| `button.dragonfly_refresh` | Forces an immediate poll without waiting for the next scheduled interval |

A delivered parcel moves from its per-parcel sensor to the delivered sensor automatically.

## Parcel status reference

The `status` field is the carrier-agnostic enum shared by the whole integration family:

| Status | Meaning |
|---|---|
| `registered` | Announced / received by Dragonfly |
| `in_transit` | In the sorting network |
| `out_for_delivery` | With the courier today |
| `delivered` | Delivered |
| `problem` | Dragonfly reports an exception (the red state on their site) |
| `unknown` | Not yet scanned, or a status we have not mapped yet |

The carrier's own human-readable Dutch text is always available as `raw_status`.

The `extra` attribute holds the few other fields Dragonfly sends that can be useful, such as its live estimate; [API fields](docs/api-fields.md) lists every field and what we do with it.

## Events

The integration fires these on the event bus (also available as device triggers on the Dragonfly device):

| Event | When |
|---|---|
| `dragonfly_parcel_registered` | A new parcel appears in the active list |
| `dragonfly_parcel_status_changed` | A parcel's canonical status changes (`old_status` / `new_status` in the payload), except the final hop to delivered |
| `dragonfly_parcel_delivered` | A parcel is delivered |
| `dragonfly_parcel_delivery_time_changed` | The expected delivery window changes |

Every payload is the full normalised parcel plus the hub's `device_id`. Events are suppressed on the first refresh after start-up.

## Services

| Service | Fields | Description |
|---|---|---|
| `dragonfly.track_parcel` | `tracking_code`, `contents` (optional) | Start tracking a parcel |
| `dragonfly.untrack_parcel` | `tracking_code` | Stop tracking a parcel |
| `dragonfly.update_contents` | `tracking_code`, `contents` (optional) | Set what is in a parcel, in your own words; empty clears it |

## Examples

Ready-to-paste automations and dashboard snippets live in [`examples/`](examples/), including tracking a new parcel straight from a dashboard.

### Community Lovelace cards

Third-party cards that work with this integration's sensors:

- [jonisnet/ha-parcel-card](https://github.com/jonisnet/ha-parcel-card)
- [klaptafel/ha-package-tracker-card](https://github.com/klaptafel/ha-package-tracker-card)

## Debugging

```yaml
logger:
  logs:
    custom_components.dragonfly: debug
```

## Troubleshooting

- **A parcel shows `unknown`** — Dragonfly has not scanned it yet (their API answers `not_found` until the first scan), or the code is wrong. It will pick up automatically once scanned.
- **A status logs "Unrecognised Dragonfly step"** — please [open an issue](https://github.com/ha-parcel-integrations/ha-dragonfly/issues/new?template=unrecognised_status.yml) with the logged line so the mapping can be extended.

## Related integrations

This integration is part of [**ha-parcel-integrations**](https://ha-parcel-integrations.github.io/) — a family of
parcel-carrier integrations that all publish the same canonical parcel format,
statuses and events.

- [**Parcel Aggregator**](https://github.com/ha-parcel-integrations/ha-parcel-aggregator) rolls every installed carrier
  up into one set of sensors.
- Browse [the organisation](https://ha-parcel-integrations.github.io/) for the current list of supported carriers.

## Credits

This integration was originally created by [@HummelsTech](https://github.com/HummelsTech), who built it from the ground up and generously transferred it to the [ha-parcel-integrations](https://ha-parcel-integrations.github.io/) organisation so it can be maintained alongside the other parcel integrations. Thank you, Alwin! He remains a codeowner of the integration.

## Disclaimer

This is an independent, community-built project. It is not affiliated with, endorsed by, sponsored by, or supported by Dragonfly Shipping, Home Assistant, or any other third party referenced in this project. Please don't contact Dragonfly Shipping for support with this integration.

All third-party trademarks, trade names, product names, logos, and other brand assets are the property of their respective owners. References to them are solely to identify the relevant carrier or service and do not imply affiliation, sponsorship, or endorsement. Nothing in this project grants or implies any licence or right to use third-party brand assets.

This integration may rely on public, unofficial, or undocumented carrier interfaces, accessed with your own account or API key where required. These may change or be withdrawn without notice and may be subject to Dragonfly Shipping's terms. Data is sent only to Dragonfly Shipping's own services or those of its group; this project operates no servers of its own. You are responsible for ensuring that your use complies with applicable law and those terms. Use is at your own risk; see the [licence](LICENSE) for warranty limitations.

This integration uses the same public tracking endpoint as the Dragonfly consumer website. Be gentle with the polling interval.

## Contributing

Pull requests and issues are welcome. Please open an issue before
submitting a large change.

## License

[MIT](LICENSE)
