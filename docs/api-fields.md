# API fields

Every field we know of in the carrier's tracking response, what the integration
uses it for, and whether it is in a parcel's `extra` attribute.

`extra` holds useful details that have no attribute of their own, exactly as
the carrier sends them. A field the carrier leaves empty is not there. The other
fields are left out because the parcel's own attributes already carry them,
because they are personal, or because nobody has needed them yet.

A field the carrier adds later is left out too, and its name is logged once per
restart so it can be given a place here. Missing a field? Open an issue and say
what you want to use it for.

A type is *not confirmed* until we have seen the field in a real response.

## Top level

| Field | Type | In `extra` as | Used by the integration for | Why |
|---|---|---|---|---|
| `eta` | ISO 8601 string | `eta` | `planned_from` | The original estimate, before any revision |
| `live_buffered_eta` | ISO 8601 string | `live_eta` | `planned_to` | The courier's revised estimate |
| `buffered_eta` | ISO 8601 string | – | `planned_to` | Already in `planned_to` |
| `public_eta` | object: `from`, `to`, `min`, `max` | – | `planned_from`, `planned_to` | Already in the delivery window |
| `client_code` | string | – | `sender` | Already in `sender` |
| `tracking_id` | string | – | `barcode`, `url` | Already in `barcode` |
| `package_location` | object | – | – | Personal: the delivery address and its coordinates |
| `client` | not confirmed | – | – | Personal |
| `driver` | not confirmed | – | – | Personal |
| `driver_name` | string | – | – | Personal |
| `is_green_task` | boolean | – | – | Its meaning is not known |
| `allow_cancel` | not confirmed | – | – | Not needed so far |
| `allow_reschedule` | not confirmed | – | – | Not needed so far |
| `can_cancel` | not confirmed | – | – | Not needed so far |
| `can_reschedule` | not confirmed | – | – | Not needed so far |
| `service_type` | not confirmed | – | – | Not needed so far |
| `subsidiary` | not confirmed | – | – | Not needed so far |
| `version` | not confirmed | – | – | Not needed so far |

## `last_status`

An object: the parcel's current status.

| Field | Type | In `extra` as | Used by the integration for | Why |
|---|---|---|---|---|
| `last_status.etaType` | string, such as `none` | `eta_type` | – | Tells what kind of estimate the carrier shows |
| `last_status.showEta` | boolean | `show_eta` | – | Tells whether the carrier shows the estimate on its own site |
| `last_status.task_type` | string: `last_mile_delivery`, `last_mile_pickup` | `task_type` | – | Tells a delivery from a pickup |
| `last_status.isDelivered` | boolean | – | `status`, `delivered` | Already in `delivered` |
| `last_status.step` | integer; negative is an exception | – | `status` | Already in `status` |
| `last_status.timestamp` | integer, epoch milliseconds | – | `delivered_at` | Already in `delivered_at` |
| `last_status.labels` | object: `shortLabel`, `longLabel` | – | `raw_status` | Already in `raw_status` |
| `last_status.shortLabel` | object: text per language | – | `raw_status` | Already in `raw_status` |
| `last_status.longLabel` | object: text per language | – | – | Longer wording of `raw_status` |
| `last_status.status` | not confirmed | – | – | Not needed so far |
| `last_status.statusCode` | not confirmed | – | – | Not needed so far |
| `last_status.package_location` | object | – | `raw_status` | Personal: the delivery address |
| `last_status.canCancel` | not confirmed | – | – | Not needed so far |
| `last_status.canReschedule` | not confirmed | – | – | Not needed so far |
| `last_status.client` | not confirmed | – | – | Personal |
| `last_status.driver` | not confirmed | – | – | Personal |
| `last_status.dropoff` | not confirmed | – | – | Not needed so far |
| `last_status.etaBuffer` | not confirmed | – | – | Not needed so far |
| `last_status.freqCap` | not confirmed | – | – | Not needed so far |
| `last_status.hidden` | not confirmed | – | – | Not needed so far |
| `last_status.label` | not confirmed | – | – | Not needed so far |
| `last_status.liveEtaBuffer` | not confirmed | – | – | Not needed so far |
| `last_status.lottie` | not confirmed | – | – | Not needed so far |

## `status_list`

A list of objects: every status so far. `status_list.step` means `step` on every
entry. Turn on the parcel history option to get these as the `history`
attribute.

| Field | Type | In `extra` as | Used by the integration for | Why |
|---|---|---|---|---|
| `status_list.step` | integer; negative is an exception | – | `history` | Already in `history` |
| `status_list.timestamp` | integer, epoch milliseconds | – | `history` | Already in `history` |
| `status_list.labels` | object: `shortLabel`, `longLabel` | – | `history` | Already in `history` |
| `status_list.shortLabel` | object: text per language | – | `history` | Already in `history` |
| `status_list.longLabel` | object: text per language | – | – | Longer wording of the history text |
| `status_list.package_location` | object | – | `history` | Personal: the delivery address |
| `status_list.etaType` | not confirmed | – | – | Not needed so far |
| `status_list.isDelivered` | not confirmed | – | – | Not needed so far |
| `status_list.showEta` | not confirmed | – | – | Not needed so far |
| `status_list.status` | not confirmed | – | – | Not needed so far |
| `status_list.statusCode` | not confirmed | – | – | Not needed so far |
| `status_list.task_type` | not confirmed | – | – | Not needed so far |
| `status_list.canCancel` | not confirmed | – | – | Not needed so far |
| `status_list.canReschedule` | not confirmed | – | – | Not needed so far |
| `status_list.client` | not confirmed | – | – | Personal |
| `status_list.driver` | not confirmed | – | – | Personal |
| `status_list.dropoff` | not confirmed | – | – | Not needed so far |
| `status_list.etaBuffer` | not confirmed | – | – | Not needed so far |
| `status_list.freqCap` | not confirmed | – | – | Not needed so far |
| `status_list.hidden` | not confirmed | – | – | Not needed so far |
| `status_list.label` | not confirmed | – | – | Not needed so far |
| `status_list.liveEtaBuffer` | not confirmed | – | – | Not needed so far |
| `status_list.lottie` | not confirmed | – | – | Not needed so far |
