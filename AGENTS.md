# Working in this repository

Home Assistant custom integration for **Dragonfly Shipping**
(dragonflyshipping.nl, an Intelcom brand) NL parcel tracking. Distributed via
the Marketplace; not part of HA core. Fifth carrier in the suite — same canonical shape,
events and entity set. No DTO layer.

## Shared conventions — fetch when relevant

Suite-wide rules live in
[`.github/CONVENTIONS.md`](https://github.com/ha-parcel-integrations/.github/blob/main/CONVENTIONS.md)
and are **not** repeated here. Don't fetch it every session — fetch it **before**
you act in one of these areas:

| Before you … | Fetch `CONVENTIONS.md` § |
|---|---|
| touch entities, sensors, config/options flow, coordinator, diagnostics, translations | *Home Assistant developer docs* (its table points on to the canonical HA page — don't rely on memory) |
| add/rename a parcel field, a `ParcelStatus`, or a bus event; change first-refresh or unmapped-status logging | *Parcel contract* (this repo implements it; below is only integration-level deviations) |
| consider "fixing" a lint/pattern the skill flags (poll interval, inline client) | *Deliberate skill divergences* — likely intentional, don't re-flag |
| commit, bump, tag, release, or write release notes; add a feature without a test | *Workflow / Commits / Versioning / Testing* |

**API mechanics live in `carrier-research/dragonfly/api/` (private research repo)** — the endpoint,
response envelope, payload→canonical mapping, the step/status vocabulary and the
timestamp formats. Do not duplicate them here; this file is HA-integration
decisions only.

**Structure, options flow, dynamic polling and module layout are suite-wide**
and identical in every carrier — the authoritative spec is
[`ha-carrier-template/scaffold/AGENTS.md`](https://github.com/ha-parcel-integrations/ha-carrier-template/blob/main/scaffold/AGENTS.md).
This repo follows it exactly.

**Suite-wide tripwires, kept inline on purpose:**
- **First refresh in `__init__.py`, before `async_forward_entry_setups`** — from
  a forwarded platform HA can't catch `ConfigEntryNotReady` cleanly.
- **Setup cleanup filters `domain == "sensor"` and excludes
  `non_parcel_unique_ids`** — else it deletes the button / diagnostic sensors.
  Per-parcel sensors are removed via the entity registry (self-removal races).

## Hub model: single instance, zero-input setup

- **`single_config_entry: true`** — with no account and no postcode there's
  nothing to key multiple hubs on. `async_step_user` creates the entry
  immediately with empty `CONF_PARCELS` (no form, no API call); a second flow
  aborts with HA's `single_instance_allowed`. `unique_id = DOMAIN` is
  belt-and-braces.
- **Tracked parcels in `entry.options[CONF_PARCELS]`** as `{tracking_code}` dicts
  (dicts, not strings, so future per-parcel fields need no migration). Added three
  ways (options flow, `dragonfly.track_parcel`/`untrack_parcel` services — no
  postal-code field — and a Lovelace button). Options flow is one
  sectioned form (`parcels`/`delivered`/`history`), remove-then-add order. There
  is no polling section — see Dynamic polling below.
- **`contents` is user text only** — the Dragonfly payload has no description of
  the goods, so `normalize_parcel` returns `contents: None` and `CAPABILITIES`
  does not list it. The user's value lives in a per-entry `ContentsStore`
  (`contents.py`; `.storage`, capped at 200
  codes, removed in `async_remove_entry`), never in `options`, and is overlaid
  by the coordinator right after normalising, keyed on the requested code.
  Set via `dragonfly.update_contents` or the optional `contents` field of
  `track_parcel`; a contents-only change fires no event. The calendar title is
  `contents or sender or fallback`; `contents` is redacted in diagnostics.
- **Option changes apply live, no reload** — update listener calls
  `async_request_refresh()`; do NOT switch to `async_schedule_reload`. Services
  are removed on unload unconditionally (single instance — no other-hubs check
  needed).

## Coordinator behaviour

**Dynamic, status-driven polling is unconditional — no config option.** No
`refresh_interval` anywhere in `const.py`/`config_flow.py`; the coordinator
always recomputes its own cadence at the end of `_async_update_data`: quiet
window 00:00–06:00 local with two catch-up anchors, 15 min hot tier for an
`out_for_delivery` parcel within an hour of `planned_from` (or with none at
all), 45 min mid tier otherwise, full stop (`update_interval = None`) when
nothing is tracked or everything tracked is delivered — resumes on the next
options-triggered refresh (adding a parcel back). A code confirmed delivered
is also dropped from the fetch itself from the next cycle on (it stays in the
options list, sensor and retention window via its cached payload — only the
request stops). See `ha-carrier-template`'s coordinator for the canonical
shape this mirrors.

**A forgotten delivered code is untracked** (#15): Dragonfly drops a code
months after delivery and answers `not_found` (404), the same answer a
never-scanned code gets. The coordinator writes `seen_delivered: true` onto the
parcel's options dict once it sees it delivered; a flagged code that answers
`not_found` is removed from `CONF_PARCELS` (and its contents cleared). Nothing
else is persisted — no payload cache on disk, by the maintainer's choice. The
options flow keeps a kept code's own dict so the flag survives an edit.

Concurrent per-parcel `asyncio.gather`; **`_raw_cache`** keyed on tracking code so
a transient error or an unknown-code blip keeps the last good payload, and a
first-ever unknown code yields a pending placeholder (status `unknown`) rather
than dropping the parcel; **`UpdateFailed` only when every fetch errored and
nothing is cached**; delivered-retention filter (display-only); **`last_success_time`
stamped only on a real success** (a poll served entirely from cache is not one —
the diagnostic sensor exists to reveal that). Four change events
(`registered`/`status_changed`/`delivered`/`delivery_time_changed`) with cached
`device_id` and first-refresh suppression, over active+delivered combined
(terminal hop → only `_delivered`). History is opt-in, default off, and costs no
extra request (it ships in the same response).

## `extra` is an allowlist

`extra` replaces the suite's `raw`: flat, and only what the parcel contract has
no field for. `extra_fields.py` places every known response field in
`EXTRA_FIELDS` or `WITHHELD_FIELDS`. A field is published only when it is about
the parcel or its delivery, not personal, and useful in an automation. A field
other carriers have too gets the shared name; one only Dragonfly has keeps its
own in snake_case, with its value untouched. Empty fields are left out. One in
neither set is logged once, by name only. Placing a field means changing the
set and its row in `docs/api-fields.md`; a test compares the two. The
coordinator keeps the full responses (`payloads`) for diagnostics.

## Entities

`sensor` (incoming summary + per-parcel + next_delivery + delivered_parcels +
diagnostic `last_update`), `button` (refresh), `calendar` (deliveries, read-only,
enabled by default), device triggers. **No pickup-point sensors** — Dragonfly has
no parcel-shop network, so `at_pickup_point` never occurs and the
`en_route_to_pickup_point` / `awaiting_pickup` sensors are left out. `pickup` is
a constant `False` (a `last_mile_pickup` task is a driver collecting from the
sender, not a pickup point).

**Parcel contract:** `parcels.py` carries the shared helpers (`planned_window`,
`planned_for_status`, `is_pickup`). `last_status.isDelivered` is folded into the
status mapping and `delivered` is `status is DELIVERED`. The window is emptied
once delivered; `next_delivery` skips a parcel whose window has ended.

**A lone ETA moment runs to the end of its day** (#11): when no window end
differs from the start (`buffered_eta` is often the same instant),
`planned_to` is 23:59:59 on the moment's own day in its own offset, so a
date-only estimate (local midnight) is 00:00–23:59:59 and the calendar shows
it as an all-day event. The hub serves several time zones, so a moment in UTC
ends the day in Home Assistant's own zone, where the parcel arrives.

## Running tests

```
python -m pytest tests/ --cov=custom_components.dragonfly
```

Coverage must stay **above 95%** (silver `test-coverage` rule). Run before
committing. README stays lean/installer-first (device triggers folded into
**Events**); this file documents integration decisions, `carrier-research/dragonfly/api/` documents the
API. This repo is what the ha-carrier-template was originally extracted from.
