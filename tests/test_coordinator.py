"""Tests for the Dragonfly coordinator logic."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import UpdateFailed
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dragonfly.api import DragonflyApiError
from custom_components.dragonfly.const import (
    CAPABILITIES,
    CONF_DELIVERED_FILTER_AMOUNT,
    CONF_DELIVERED_FILTER_TYPE,
    CONF_PARCELS,
    CONF_SEEN_DELIVERED,
    CONF_TRACKING_CODE,
    DOMAIN,
    HOT_INTERVAL_MINUTES,
    KNOWN_CAPABILITIES,
    MID_INTERVAL_MINUTES,
    STAGGER_MINUTES,
    ParcelStatus,
)
from custom_components.dragonfly.coordinator import (
    _ANCHOR_SLACK,
    DragonflyCoordinator,
    _hottest_tier_minutes,
    _in_quiet_window,
    _next_anchor,
    _next_update_interval,
    _stagger_minutes,
)
from custom_components.dragonfly.parcels import (
    build_history,
    map_event_status,
    map_parcel_status,
    normalize_parcel,
    sort_parcels_by_ts,
    status_label,
)

from .payloads import active_sample, delivered_sample, status

# ---------------------------------------------------------------------------
# map_parcel_status / map_event_status
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        (1, ParcelStatus.REGISTERED),
        (2, ParcelStatus.IN_TRANSIT),
        (3, ParcelStatus.OUT_FOR_DELIVERY),
        (4, ParcelStatus.DELIVERED),
    ],
)
def test_map_parcel_status_known(step, expected):
    assert map_parcel_status(step) == expected


def test_map_parcel_status_none_is_unknown():
    assert map_parcel_status(None) == ParcelStatus.UNKNOWN


def test_map_parcel_status_negative_is_problem():
    """The site paints a negative step red — the exception state."""
    assert map_parcel_status(-3) == ParcelStatus.PROBLEM


def test_map_parcel_status_unmapped_is_unknown():
    assert map_parcel_status(99) == ParcelStatus.UNKNOWN


def test_map_event_status_none_negative_and_unmapped():
    assert map_event_status(None) is None
    assert map_event_status(98) is None
    assert map_event_status(-2) == ParcelStatus.PROBLEM
    assert map_event_status(4) == ParcelStatus.DELIVERED


def test_unmapped_step_warns_only_once():
    # Second call hits the "already logged" early return branch.
    assert map_parcel_status(97) == ParcelStatus.UNKNOWN
    assert map_parcel_status(97) == ParcelStatus.UNKNOWN


# ---------------------------------------------------------------------------
# status_label
# ---------------------------------------------------------------------------


def test_status_label_prefers_dutch():
    entry = status(3, "2026-04-29T08:46:00Z", "Bij de bezorger", "Out for delivery")
    assert status_label(entry) == "Bij de bezorger"


def test_status_label_falls_back_to_english():
    entry = status(3, "2026-04-29T08:46:00Z", "", "Out for delivery")
    assert status_label(entry) == "Out for delivery"


def test_status_label_legacy_top_level_labels():
    """Older payloads carry the label dicts directly on the status object."""
    status = {"shortLabel": {"nl": "Onderweg"}}
    assert status_label(status) == "Onderweg"


def test_status_label_none_cases():
    assert status_label(None) is None
    assert status_label({}) is None
    assert status_label({"labels": {"shortLabel": {}}}) is None


def test_status_label_strips_link_markup():
    status = {
        "labels": {"shortLabel": {"nl": "Zie [link https://x.example]de site[/link]"}}
    }
    assert status_label(status) == "Zie de site"


def test_status_label_fills_address_tokens():
    status = {
        "labels": {"shortLabel": {"nl": "Afgeleverd in {city}"}},
        "package_location": {"address": {"city": "Rotterdam"}},
    }
    assert status_label(status) == "Afgeleverd in Rotterdam"


def test_status_label_keeps_unknown_tokens():
    status = {
        "labels": {"shortLabel": {"nl": "Bij {pickup_name}"}},
        "package_location": {"address": {"city": "Rotterdam"}},
    }
    assert status_label(status) == "Bij {pickup_name}"


# ---------------------------------------------------------------------------
# build_history
# ---------------------------------------------------------------------------


def test_build_history_maps_status_list_oldest_to_newest():
    history = build_history(delivered_sample()["status_list"])
    assert len(history) == 4
    assert history[0]["raw_status"] == "Zending ontvangen"
    assert history[0]["status"] == ParcelStatus.REGISTERED
    assert history[-1]["status"] == ParcelStatus.DELIVERED


def test_build_history_caps_to_max_events():
    status_list = [
        status(2, f"2026-04-{d:02d}T10:00:00Z", "x", "x") for d in range(1, 26)
    ]
    assert len(build_history(status_list, max_events=20)) == 20


def test_build_history_handles_missing_and_empty():
    assert build_history(None) == []
    assert build_history([{"step": 1}]) == []  # no timestamp -> skipped
    assert build_history(["not-a-dict"]) == []


def test_build_history_keeps_unparseable_timestamp_last():
    status_list = [
        status(1, "2026-04-24T10:00:00Z", "ok", "ok"),
        status(2, "not-a-date", "raar", "weird"),
    ]
    history = build_history(status_list)
    assert len(history) == 2
    assert history[-1]["raw_status"] == "raar"


# ---------------------------------------------------------------------------
# normalize_parcel
# ---------------------------------------------------------------------------


def test_normalize_delivered_parcel():
    parcel = normalize_parcel(delivered_sample())
    assert parcel["carrier"] == "Dragonfly"
    assert parcel["barcode"] == "INTLCMB2C000123456"
    assert parcel["sender"] == "ACME"
    assert parcel["status"] == ParcelStatus.DELIVERED
    assert parcel["raw_status"] == "Afgeleverd"
    assert parcel["delivered"] is True
    assert parcel["delivered_at"] == "2026-04-29T13:12:42Z"
    assert parcel["planned_from"] is None
    assert parcel["planned_to"] is None
    assert parcel["url"] == (
        "https://dragonflyshipping.nl/nl/volg-je-pakket/?tracking-id=INTLCMB2C000123456"
    )
    assert parcel["history"] is None  # opt-in, default off


def test_normalize_delivered_parcel_au():
    """AU has no Dutch label and its own deep-link domain."""
    parcel = normalize_parcel(delivered_sample(), country="AU")
    assert parcel["raw_status"] == "Delivered"
    assert parcel["url"] == (
        "https://dragonflyshipping.com.au/track-your-package/"
        "?tracking-id=INTLCMB2C000123456"
    )


def test_normalize_delivered_parcel_ca():
    """CA prefers English over French when both are present."""
    parcel = normalize_parcel(delivered_sample(), country="CA")
    assert parcel["raw_status"] == "Delivered"
    assert parcel["url"] == (
        "https://intelcom.ca/en/track-your-package/?tracking-id=INTLCMB2C000123456"
    )


def test_normalize_history_opt_in():
    parcel = normalize_parcel(delivered_sample(), include_history=True)
    assert len(parcel["history"]) == 4
    assert parcel["history"][0]["status"] == ParcelStatus.REGISTERED


def test_normalize_leaves_contents_empty_for_the_user_to_fill():
    assert normalize_parcel(active_sample())["contents"] is None
    assert normalize_parcel(delivered_sample())["contents"] is None


def test_capabilities_are_known_values():
    """A typo here would silently misreport this carrier on the docs site."""
    assert CAPABILITIES <= KNOWN_CAPABILITIES


def test_normalize_active_parcel_has_window():
    parcel = normalize_parcel(active_sample())
    assert parcel["status"] == ParcelStatus.OUT_FOR_DELIVERY
    assert parcel["delivered"] is False
    assert parcel["planned_from"] == "2026-04-29T13:00:00Z"
    assert parcel["planned_to"] == "2026-04-29T15:00:00Z"


def test_normalize_surfaces_eta_even_when_site_would_hide_it(hass):
    """``showEta``/``etaType`` only gate the consumer site's own display —

    a day-level estimate while still in transit (live-verified: a real
    in-transit parcel carried ``showEta: false``, ``etaType: "none"`` and a
    concrete next-day ``eta``) is still useful to an HA user, so it is
    surfaced regardless.
    """
    sample = active_sample()
    sample["last_status"]["showEta"] = False
    parcel = normalize_parcel(sample)
    assert parcel["planned_from"] == "2026-04-29T13:00:00Z"

    sample = active_sample()
    sample["last_status"]["etaType"] = "none"
    parcel = normalize_parcel(sample)
    assert parcel["planned_from"] == "2026-04-29T13:00:00Z"


def test_normalize_pending_placeholder():
    parcel = normalize_parcel({"tracking_id": "INTLCM123456", "last_status": None})
    assert parcel["status"] == ParcelStatus.UNKNOWN
    assert parcel["delivered"] is False
    assert parcel["raw_status"] is None
    assert parcel["history"] is None


def test_normalize_delivered_via_flag_without_step():
    raw = delivered_sample()
    raw["last_status"]["step"] = None
    parcel = normalize_parcel(raw)
    assert parcel["delivered"] is True  # last_status.isDelivered


def test_a_driver_pickup_task_is_not_a_pickup_point():
    raw = active_sample()
    raw["last_status"]["task_type"] = "last_mile_pickup"
    parcel = normalize_parcel(raw)
    assert parcel["pickup"] is False
    assert parcel["pickup_point"] is None


def test_normalize_missing_client_code_is_none():
    raw = active_sample()
    raw["client_code"] = ""
    parcel = normalize_parcel(raw)
    assert parcel["sender"] is None


def test_normalize_real_payload_epoch_ms_and_eta_fallback():
    """Modeled on a live out-for-delivery parcel (July 2026).

    The real worker stamps statuses in epoch **milliseconds** and left
    ``public_eta: null`` while carrying a concrete top-level ``eta`` whose
    ``buffered_eta`` was the exact same instant (a point estimate, not a
    window).
    """
    raw = {
        "version": "v3",
        "tracking_id": "AMZNL000000000000",
        "eta": "2026-07-16T17:50:47.000000+02:00",
        "buffered_eta": "2026-07-16T15:50:47.000Z",
        "public_eta": None,
        "client_code": None,
        "driver_name": None,
        "last_status": {
            "timestamp": 1784203767167,
            "task_type": "last_mile_delivery",
            "status": 300,
            "statusCode": 300,
            "label": "Loaded",
            "step": 3,
            "showEta": True,
            "etaType": "time",
            "isDelivered": False,
            "labels": {
                "shortLabel": {
                    "en": "On our way to you!",
                    "fr": "",
                    "nl": "We zijn onderweg naar je!",
                },
            },
        },
        "status_list": [
            {
                "step": 3,
                "status": 300,
                "timestamp": 1784203767167,
                "labels": {"shortLabel": {"nl": "We zijn onderweg naar je!"}},
            },
            {
                "step": 1,
                "status": 0,
                "timestamp": 1784153769791,
                "labels": {"shortLabel": {"nl": "Je pakket is veilig bij Dragonfly"}},
            },
        ],
    }
    parcel = normalize_parcel(raw, include_history=True)
    assert parcel["status"] == ParcelStatus.OUT_FOR_DELIVERY
    assert parcel["raw_status"] == "We zijn onderweg naar je!"
    assert parcel["sender"] is None
    # public_eta null → top-level eta; buffered_eta == eta → the end of its day
    assert parcel["planned_from"] == "2026-07-16T17:50:47.000000+02:00"
    assert parcel["planned_to"] == "2026-07-16T23:59:59+02:00"
    # epoch-ms history timestamps become ISO strings, oldest first
    assert parcel["history"][0]["timestamp"] == "2026-07-15T22:16:09.791000+00:00"
    assert parcel["history"][0]["status"] == ParcelStatus.REGISTERED
    assert parcel["history"][-1]["status"] == ParcelStatus.OUT_FOR_DELIVERY


def test_normalize_delivered_at_converts_epoch_ms():
    raw = delivered_sample()
    raw["last_status"]["timestamp"] = 1784203767167
    parcel = normalize_parcel(raw)
    assert parcel["delivered_at"] == "2026-07-16T12:09:27.167000+00:00"


def test_normalize_date_only_eta_spans_its_whole_day():
    """#11: a parcel without a window yet carries local midnight only."""
    raw = active_sample()
    raw["public_eta"] = None
    raw["eta"] = "2026-11-19T00:00:00.000000+01:00"
    raw["buffered_eta"] = "2026-11-18T23:00:00.000Z"
    parcel = normalize_parcel(raw)
    assert parcel["planned_from"] == "2026-11-19T00:00:00.000000+01:00"
    assert parcel["planned_to"] == "2026-11-19T23:59:59+01:00"


async def test_normalize_utc_moment_ends_the_day_in_the_users_zone(hass):
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    raw = active_sample()
    raw["public_eta"] = None
    raw["eta"] = "2026-07-16T16:00:00Z"
    raw["buffered_eta"] = "2026-07-16T16:00:00Z"
    assert normalize_parcel(raw)["planned_to"] == "2026-07-16T23:59:59+02:00"


def test_normalize_distinct_buffered_eta_becomes_window_end():
    raw = active_sample()
    raw["public_eta"] = None
    raw["eta"] = "2026-07-16T16:00:00Z"
    raw["buffered_eta"] = "2026-07-16T18:00:00Z"
    parcel = normalize_parcel(raw)
    assert parcel["planned_from"] == "2026-07-16T16:00:00Z"
    assert parcel["planned_to"] == "2026-07-16T18:00:00Z"


def test_normalize_live_buffered_eta_takes_priority_over_buffered_eta():
    """Modeled on a live parcel (2026-08-08): eta/buffered_eta stayed the

    exact same instant throughout, so only ``live_buffered_eta`` — the
    courier's GPS-driven revision, populated over an hour later than the
    static estimate — ever produced a real window end.
    """
    raw = active_sample()
    raw["public_eta"] = None
    raw["eta"] = "2026-08-08T16:37:51.000000+02:00"
    raw["buffered_eta"] = "2026-08-08T14:37:51.000Z"
    raw["live_buffered_eta"] = "2026-08-08T15:50:24.000Z"
    parcel = normalize_parcel(raw)
    assert parcel["planned_from"] == "2026-08-08T16:37:51.000000+02:00"
    assert parcel["planned_to"] == "2026-08-08T15:50:24.000Z"


def test_normalize_live_buffered_eta_earlier_than_eta_is_ordered():
    """Issue #7: the courier's revision landed before the static estimate,

    which left ``planned_from`` after ``planned_to``.
    """
    raw = active_sample()
    raw["public_eta"] = None
    raw["eta"] = "2026-10-01T15:59:16.000000+02:00"
    raw["buffered_eta"] = "2026-10-01T13:59:16.000Z"
    raw["live_buffered_eta"] = "2026-10-01T13:05:00.000Z"
    parcel = normalize_parcel(raw)
    assert parcel["planned_from"] == "2026-10-01T13:05:00.000Z"
    assert parcel["planned_to"] == "2026-10-01T15:59:16.000000+02:00"


def test_normalize_in_transit_day_level_eta_is_surfaced():
    """Modeled on a live in-transit parcel (2026-08-08): ``showEta: false``,

    ``etaType: "none"``, a next-day-midnight ``eta`` and a ``buffered_eta``
    at the same instant. The site hides this day-level estimate; HA still
    surfaces ``planned_from``; the two timestamps coincide, so the window
    runs to the end of that day (#11).
    """
    raw = active_sample()
    raw["public_eta"] = None
    raw["last_status"]["showEta"] = False
    raw["last_status"]["etaType"] = "none"
    raw["eta"] = "2026-08-09T00:00:00.000000+02:00"
    raw["buffered_eta"] = "2026-08-08T22:00:00.000Z"
    parcel = normalize_parcel(raw)
    assert parcel["planned_from"] == "2026-08-09T00:00:00.000000+02:00"
    assert parcel["planned_to"] == "2026-08-09T23:59:59+02:00"


def test_normalize_live_buffered_eta_absent_falls_back_to_buffered_eta():
    raw = active_sample()
    raw["public_eta"] = None
    raw["live_buffered_eta"] = None
    raw["eta"] = "2026-07-16T16:00:00Z"
    raw["buffered_eta"] = "2026-07-16T18:00:00Z"
    parcel = normalize_parcel(raw)
    assert parcel["planned_to"] == "2026-07-16T18:00:00Z"


# ---------------------------------------------------------------------------
# sort_parcels_by_ts
# ---------------------------------------------------------------------------


def test_sort_parcels_puts_unparseable_last():
    parcels = [
        {"barcode": "a", "planned_from": "2026-05-02T10:00:00Z"},
        {"barcode": "b", "planned_from": None},
        {"barcode": "c", "planned_from": "2026-05-01T10:00:00Z"},
    ]
    ordered = [p["barcode"] for p in sort_parcels_by_ts(parcels, "planned_from")]
    assert ordered == ["c", "a", "b"]


# ---------------------------------------------------------------------------
# Dynamic polling (barcode-based) — pure
# helpers
# ---------------------------------------------------------------------------


def test_quiet_window_is_midnight_to_six():
    assert _in_quiet_window(datetime(2026, 1, 1, 0, 0, tzinfo=UTC))
    assert _in_quiet_window(datetime(2026, 1, 1, 5, 59, tzinfo=UTC))
    assert not _in_quiet_window(datetime(2026, 1, 1, 6, 0, tzinfo=UTC))
    assert not _in_quiet_window(datetime(2026, 1, 1, 23, 59, tzinfo=UTC))


def test_next_anchor_before_six_is_six_today():
    now = datetime(2026, 1, 1, 2, 30, tzinfo=UTC)
    assert _next_anchor(now) == datetime(2026, 1, 1, 6, 0, tzinfo=UTC)


def test_next_anchor_after_six_is_midnight_tomorrow():
    now = datetime(2026, 1, 1, 14, 0, tzinfo=UTC)
    assert _next_anchor(now) == datetime(2026, 1, 2, 0, 0, tzinfo=UTC)


def test_stagger_is_stable_and_bounded():
    a = _stagger_minutes("entry-1")
    b = _stagger_minutes("entry-1")
    c = _stagger_minutes("entry-2")
    assert a == b
    assert 0 <= a < STAGGER_MINUTES
    assert 0 <= c < STAGGER_MINUTES


def test_tier_is_none_when_nothing_active():
    assert _hottest_tier_minutes([], datetime(2026, 1, 1, 12, tzinfo=UTC)) is None


def test_tier_is_mid_for_non_hot_statuses():
    now = datetime(2026, 1, 1, 12, tzinfo=UTC)
    parcels = [
        {"status": "registered", "planned_from": None},
        {"status": "problem", "planned_from": None},
        {"status": "returning", "planned_from": None},
    ]
    assert _hottest_tier_minutes(parcels, now) == MID_INTERVAL_MINUTES


def test_tier_is_hot_when_out_for_delivery_without_planned_from():
    now = datetime(2026, 1, 1, 12, tzinfo=UTC)
    parcels = [
        {"status": "in_transit", "planned_from": None},
        {"status": "out_for_delivery", "planned_from": None},
    ]
    assert _hottest_tier_minutes(parcels, now) == HOT_INTERVAL_MINUTES


def test_tier_is_hot_within_lookahead_of_planned_from():
    planned = datetime(2026, 1, 1, 13, 0, tzinfo=UTC)
    now = planned - timedelta(minutes=30)  # inside the 1h lookahead
    parcels = [{"status": "out_for_delivery", "planned_from": planned.isoformat()}]
    assert _hottest_tier_minutes(parcels, now) == HOT_INTERVAL_MINUTES


def test_tier_is_mid_before_lookahead_of_planned_from():
    planned = datetime(2026, 1, 1, 13, 0, tzinfo=UTC)
    now = planned - timedelta(hours=3)  # well outside the 1h lookahead
    parcels = [{"status": "out_for_delivery", "planned_from": planned.isoformat()}]
    assert _hottest_tier_minutes(parcels, now) == MID_INTERVAL_MINUTES


def test_next_update_interval_is_none_for_none_tier():
    assert (
        _next_update_interval(datetime(2026, 1, 1, 12, tzinfo=UTC), None, "entry-1")
        is None
    )


def test_daytime_candidate_outside_window_is_tier_plus_stagger():
    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    interval = _next_update_interval(now, MID_INTERVAL_MINUTES, "entry-1")
    stagger = _stagger_minutes("entry-1")
    assert interval == timedelta(minutes=MID_INTERVAL_MINUTES + stagger)


def test_now_inside_quiet_window_jumps_to_next_anchor():
    now = datetime(2026, 1, 1, 1, 0, tzinfo=UTC)  # an anchor poll itself
    interval = _next_update_interval(now, HOT_INTERVAL_MINUTES, "entry-1")
    assert now + interval == datetime(2026, 1, 1, 6, 0, tzinfo=UTC) + _ANCHOR_SLACK


def test_candidate_landing_in_quiet_window_clamps_to_the_midnight_anchor():
    now = datetime(2026, 1, 1, 23, 50, tzinfo=UTC)
    interval = _next_update_interval(now, MID_INTERVAL_MINUTES, "entry-1")
    assert now + interval == datetime(2026, 1, 2, 0, 0, tzinfo=UTC) + _ANCHOR_SLACK


def test_a_poll_just_before_an_anchor_does_not_loop():
    # HA can fire the anchor poll up to a second early; its follow-up must
    # still land past the anchor instead of a fraction of a second later.
    for anchor in (
        datetime(2026, 1, 2, 0, 0, tzinfo=UTC),
        datetime(2026, 1, 2, 6, 0, tzinfo=UTC),
    ):
        early = anchor - timedelta(milliseconds=500)
        interval = _next_update_interval(early, HOT_INTERVAL_MINUTES, "entry-1")
        assert interval is not None
        assert early + interval - timedelta(seconds=1) > anchor


# ---------------------------------------------------------------------------
# Dynamic polling — wired into _async_update_data
# ---------------------------------------------------------------------------


async def test_polling_stops_entirely_with_nothing_tracked(hass):
    entry = _entry_with([])
    entry.add_to_hass(hass)
    client = AsyncMock()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()

    assert coordinator.current_tier_minutes is None
    assert coordinator.update_interval is None


async def test_polling_stops_when_everything_delivered(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000123456"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = delivered_sample()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()

    assert coordinator.current_tier_minutes is None
    assert coordinator.update_interval is None


async def test_polling_is_hot_for_an_out_for_delivery_parcel(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = active_sample()  # out_for_delivery
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()

    assert coordinator.current_tier_minutes == HOT_INTERVAL_MINUTES
    assert coordinator.update_interval is not None


async def test_polling_resumes_when_a_parcel_is_added_back(hass):
    """Adding a tracked parcel back re-arms scheduling on the next refresh."""
    entry = _entry_with([])
    entry.add_to_hass(hass)
    client = AsyncMock()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()
    assert coordinator.update_interval is None

    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_PARCELS: [{CONF_TRACKING_CODE: "INTLCMB2C000999999"}],
        },
    )
    client.async_get_parcel.return_value = active_sample()
    await coordinator._async_update_data()

    assert coordinator.update_interval is not None


# ---------------------------------------------------------------------------
# DragonflyCoordinator._async_update_data
# ---------------------------------------------------------------------------


def _entry_with(parcels: list[dict]) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        # Keep-most-recent-100 so the delivered-retention filter never trims
        # the (old, fixed-date) sample parcels these tests assert on.
        options={
            CONF_PARCELS: parcels,
            CONF_DELIVERED_FILTER_TYPE: "parcels",
            CONF_DELIVERED_FILTER_AMOUNT: 100,
        },
        unique_id=DOMAIN,
    )


async def test_update_merges_multiple_parcels(hass):
    entry = _entry_with(
        [
            {CONF_TRACKING_CODE: "INTLCMB2C000999999"},
            {CONF_TRACKING_CODE: "INTLCMB2C000123456"},
        ]
    )
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.side_effect = lambda code: (
        active_sample() if code == "INTLCMB2C000999999" else delivered_sample()
    )
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    data = await coordinator._async_update_data()

    assert len(data) == 1  # one active
    assert data[0]["barcode"] == "INTLCMB2C000999999"
    assert len(coordinator.delivered) == 1
    assert coordinator.last_success_time is not None


async def test_delivered_code_skipped_from_fetch(hass):
    """A delivered code stops being fetched from the next cycle on."""
    entry = _entry_with(
        [
            {CONF_TRACKING_CODE: "INTLCMB2C000999999"},
            {CONF_TRACKING_CODE: "INTLCMB2C000123456"},
        ]
    )
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.side_effect = lambda code: (
        active_sample() if code == "INTLCMB2C000999999" else delivered_sample()
    )
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()
    assert client.async_get_parcel.call_count == 2
    assert coordinator.delivered_codes == {"INTLCMB2C000123456"}

    client.async_get_parcel.reset_mock()
    data = await coordinator._async_update_data()

    # Only the still-active code is fetched — the delivered one is skipped.
    client.async_get_parcel.assert_called_once_with("INTLCMB2C000999999")
    assert any(p["barcode"] == "INTLCMB2C000123456" for p in coordinator.delivered)
    assert data[0]["barcode"] == "INTLCMB2C000999999"


async def test_delivered_code_forgotten_when_untracked(hass):
    """Untracking a delivered code drops it from the skip set too."""
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000123456"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = delivered_sample()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()
    assert coordinator.delivered_codes == {"INTLCMB2C000123456"}

    hass.config_entries.async_update_entry(entry, options={CONF_PARCELS: []})
    await coordinator._async_update_data()
    assert coordinator.delivered_codes == set()


async def test_delivered_code_is_flagged_in_the_options(hass):
    entry = _entry_with(
        [
            {CONF_TRACKING_CODE: "INTLCMB2C000999999"},
            {CONF_TRACKING_CODE: "INTLCMB2C000123456"},
        ]
    )
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.side_effect = lambda code: (
        active_sample() if code == "INTLCMB2C000999999" else delivered_sample()
    )
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()

    assert entry.options[CONF_PARCELS] == [
        {CONF_TRACKING_CODE: "INTLCMB2C000999999"},
        {CONF_TRACKING_CODE: "INTLCMB2C000123456", CONF_SEEN_DELIVERED: True},
    ]


async def test_forgotten_delivered_code_is_untracked(hass):
    """A code seen delivered that Dragonfly no longer knows leaves the list (#15)."""
    entry = _entry_with(
        [
            {CONF_TRACKING_CODE: "INTLCMB2C000999999"},
            {CONF_TRACKING_CODE: "INTLCMB2C000123456", CONF_SEEN_DELIVERED: True},
        ]
    )
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.side_effect = lambda code: (
        active_sample() if code == "INTLCMB2C000999999" else None
    )
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")
    coordinator.contents_store.async_set("INTLCMB2C000123456", "Shoes")

    data = await coordinator._async_update_data()

    assert [p["barcode"] for p in data] == ["INTLCMB2C000999999"]
    assert coordinator.delivered == []
    assert entry.options[CONF_PARCELS] == [{CONF_TRACKING_CODE: "INTLCMB2C000999999"}]
    assert coordinator.contents_store.get("INTLCMB2C000123456") is None


async def test_unknown_code_never_seen_delivered_stays_tracked(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000123456"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = None
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    data = await coordinator._async_update_data()

    assert data[0]["status"] == ParcelStatus.UNKNOWN
    assert entry.options[CONF_PARCELS] == [{CONF_TRACKING_CODE: "INTLCMB2C000123456"}]


async def test_update_uses_the_coordinator_country(hass):
    """The coordinator's ``country`` reaches normalize_parcel end-to-end."""
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000123456"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = delivered_sample()
    coordinator = DragonflyCoordinator(hass, client, entry, country="AU")

    await coordinator._async_update_data()

    assert coordinator.delivered[0]["raw_status"] == "Delivered"
    assert coordinator.delivered[0]["url"].startswith(
        "https://dragonflyshipping.com.au/"
    )


async def test_update_not_found_shows_pending_placeholder(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCM999999"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = None  # not_found
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    data = await coordinator._async_update_data()

    assert len(data) == 1
    assert data[0]["barcode"] == "INTLCM999999"
    assert data[0]["status"] == ParcelStatus.UNKNOWN


async def test_update_keeps_cached_on_error(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000123456"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = delivered_sample()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")
    await coordinator._async_update_data()  # populates cache

    client.async_get_parcel.side_effect = DragonflyApiError("HTTP 500")
    await coordinator._async_update_data()  # error -> cached raw reused
    assert len(coordinator.delivered) == 1


async def test_update_all_fail_raises(hass):

    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000123456"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.side_effect = DragonflyApiError("HTTP 500")
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


async def test_failed_poll_drops_the_overnight_interval(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000123456"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.side_effect = DragonflyApiError("HTTP 500")
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")
    coordinator.update_interval = timedelta(hours=5, minutes=40)

    noon = datetime(2026, 1, 15, 12, tzinfo=UTC)
    with (
        patch(
            "custom_components.dragonfly.coordinator.dt_util.now",
            return_value=noon,
        ),
        pytest.raises(UpdateFailed),
    ):
        await coordinator._async_update_data()

    assert coordinator.update_interval is not None
    assert coordinator.update_interval <= timedelta(
        minutes=MID_INTERVAL_MINUTES + STAGGER_MINUTES
    )


async def test_update_skips_items_missing_fields(hass):
    entry = _entry_with(
        [
            {CONF_TRACKING_CODE: ""},  # skipped
            {CONF_TRACKING_CODE: "INTLCMB2C000123456"},
        ]
    )
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = delivered_sample()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()
    assert client.async_get_parcel.await_count == 1  # empty item never fetched


async def test_update_backfills_missing_tracking_id(hass):
    """An edge payload without tracking_id keeps the requested code as key."""
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCM424242"}])
    entry.add_to_hass(hass)
    sample = active_sample()
    del sample["tracking_id"]
    client = AsyncMock()
    client.async_get_parcel.return_value = sample
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    data = await coordinator._async_update_data()
    assert data[0]["barcode"] == "INTLCM424242"


async def test_update_event_carries_device_id(hass):

    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
    )
    client = AsyncMock()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    events = []
    hass.bus.async_listen(f"{DOMAIN}_parcel_status_changed", lambda e: events.append(e))

    in_transit = active_sample("INTLCMB2C000999999")
    in_transit["last_status"]["step"] = 2
    client.async_get_parcel.return_value = in_transit
    await coordinator._async_update_data()
    client.async_get_parcel.return_value = active_sample("INTLCMB2C000999999")
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert events[0].data["device_id"] == device.id


async def test_update_fires_status_changed_event(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    events = []
    hass.bus.async_listen(f"{DOMAIN}_parcel_status_changed", lambda e: events.append(e))

    # First refresh: in_transit (step 2), events suppressed.
    in_transit = active_sample()
    in_transit["last_status"]["step"] = 2
    client.async_get_parcel.return_value = in_transit
    await coordinator._async_update_data()

    # Second refresh: out_for_delivery (step 3) — still active, status changed.
    client.async_get_parcel.return_value = active_sample()
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0].data["new_status"] == ParcelStatus.OUT_FOR_DELIVERY


async def test_update_fires_delivered_event_not_status_changed(hass):
    """The hop to delivered fires parcel_delivered — never status_changed."""
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    delivered = []
    changed = []
    hass.bus.async_listen(f"{DOMAIN}_parcel_delivered", lambda e: delivered.append(e))
    hass.bus.async_listen(
        f"{DOMAIN}_parcel_status_changed", lambda e: changed.append(e)
    )

    client.async_get_parcel.return_value = active_sample("INTLCMB2C000999999")
    await coordinator._async_update_data()
    client.async_get_parcel.return_value = delivered_sample("INTLCMB2C000999999")
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert changed == []
    assert len(delivered) == 1
    assert delivered[0].data["barcode"] == "INTLCMB2C000999999"
    assert delivered[0].data["status"] == ParcelStatus.DELIVERED


async def test_a_parcel_the_delivered_list_leaves_out_still_fires_delivered(hass):
    """The retention option limits the delivered sensor, never the events."""
    older_code, newer_code = "INTLCMB2C000999999", "INTLCMB2C000123456"
    entry = _entry_with(
        [{CONF_TRACKING_CODE: older_code}, {CONF_TRACKING_CODE: newer_code}]
    )
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_DELIVERED_FILTER_AMOUNT: 1}
    )
    client = AsyncMock()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    delivered = []
    hass.bus.async_listen(f"{DOMAIN}_parcel_delivered", lambda e: delivered.append(e))

    client.async_get_parcel.side_effect = lambda code: active_sample(code)
    await coordinator._async_update_data()

    newer = delivered_sample(newer_code)
    newer["last_status"]["timestamp"] = "2026-04-30T13:12:42Z"
    client.async_get_parcel.side_effect = lambda code: (
        delivered_sample(code) if code == older_code else newer
    )
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert sorted(event.data["barcode"] for event in delivered) == sorted(
        [older_code, newer_code]
    )
    assert [p["barcode"] for p in coordinator.delivered] == [newer_code]


async def test_a_failed_first_fetch_keeps_the_parcel_and_the_polling(hass):
    """A delivered parcel next to it must not let polling stop."""
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000123456"}])
    entry.add_to_hass(hass)
    replies = {
        "INTLCMB2C000123456": delivered_sample("INTLCMB2C000123456"),
        "INTLCMB2C000999999": DragonflyApiError("HTTP 500"),
    }
    client = AsyncMock()

    async def _get(code, *args, **kwargs):
        if isinstance(replies[code], Exception):
            raise replies[code]
        return replies[code]

    client.async_get_parcel.side_effect = _get
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_PARCELS: [
                {CONF_TRACKING_CODE: "INTLCMB2C000123456"},
                {CONF_TRACKING_CODE: "INTLCMB2C000999999"},
            ],
        },
    )

    for _ in range(2):
        data = await coordinator._async_update_data()

        assert [parcel["barcode"] for parcel in data] == ["INTLCMB2C000999999"]
        assert data[0]["status"] == ParcelStatus.UNKNOWN
        assert coordinator.update_interval is not None


async def test_a_failed_first_fetch_does_not_fake_a_delivery(hass):
    """A parcel delivered long ago may fail its first fetch."""
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    replies = {
        "INTLCMB2C000999999": active_sample("INTLCMB2C000999999"),
        "INTLCMB2C000123456": DragonflyApiError("HTTP 500"),
    }
    client = AsyncMock()

    async def _get(code, *args, **kwargs):
        if isinstance(replies[code], Exception):
            raise replies[code]
        return replies[code]

    client.async_get_parcel.side_effect = _get
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_PARCELS: [
                {CONF_TRACKING_CODE: "INTLCMB2C000999999"},
                {CONF_TRACKING_CODE: "INTLCMB2C000123456"},
            ],
        },
    )
    fired = []
    for suffix in ("parcel_registered", "parcel_status_changed", "parcel_delivered"):
        hass.bus.async_listen(f"{DOMAIN}_{suffix}", lambda e: fired.append(e))

    await coordinator._async_update_data()
    await coordinator._async_update_data()
    replies["INTLCMB2C000123456"] = delivered_sample("INTLCMB2C000123456")
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert len(coordinator.delivered) == 1
    assert fired == []


async def test_a_failed_fetch_does_not_forget_an_unknown_parcel(hass):
    """Its delivery must still fire when a request failed in between."""
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    replies = {
        "INTLCMB2C000999999": active_sample("INTLCMB2C000999999"),
        "INTLCMB2C000123456": None,
    }
    client = AsyncMock()

    async def _get(code, *args, **kwargs):
        if isinstance(replies[code], Exception):
            raise replies[code]
        return replies[code]

    client.async_get_parcel.side_effect = _get
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_PARCELS: [
                {CONF_TRACKING_CODE: "INTLCMB2C000999999"},
                {CONF_TRACKING_CODE: "INTLCMB2C000123456"},
            ],
        },
    )
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    fired = []
    for suffix in ("parcel_registered", "parcel_status_changed", "parcel_delivered"):
        hass.bus.async_listen(f"{DOMAIN}_{suffix}", lambda e: fired.append(e))

    replies["INTLCMB2C000123456"] = DragonflyApiError("HTTP 500")
    await coordinator._async_update_data()
    replies["INTLCMB2C000123456"] = delivered_sample("INTLCMB2C000123456")
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert len(coordinator.delivered) == 1
    assert [event.event_type for event in fired] == [f"{DOMAIN}_parcel_delivered"]


async def test_no_events_for_parcel_first_seen_delivered(hass):
    """A parcel already delivered when first tracked fires neither registered nor delivered."""
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.side_effect = lambda code: (
        active_sample(code) if code == "INTLCMB2C000999999" else delivered_sample(code)
    )
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    fired = []
    hass.bus.async_listen(f"{DOMAIN}_parcel_registered", lambda e: fired.append(e))
    hass.bus.async_listen(f"{DOMAIN}_parcel_delivered", lambda e: fired.append(e))

    await coordinator._async_update_data()  # first refresh: seeds state

    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_PARCELS: [
                {CONF_TRACKING_CODE: "INTLCMB2C000999999"},
                {CONF_TRACKING_CODE: "INTLCMB2C000123456"},
            ],
        },
    )
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert fired == []


async def test_update_fires_registered_event_for_new_parcel(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = active_sample("INTLCMB2C000999999")
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    events = []
    hass.bus.async_listen(f"{DOMAIN}_parcel_registered", lambda e: events.append(e))

    await coordinator._async_update_data()  # first refresh: suppressed

    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_PARCELS: [
                {CONF_TRACKING_CODE: "INTLCMB2C000999999"},
                {CONF_TRACKING_CODE: "INTLCMB2C000888888"},
            ],
        },
    )
    client.async_get_parcel.side_effect = lambda code: active_sample(code)
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0].data["barcode"] == "INTLCMB2C000888888"


async def test_update_fires_delivery_time_changed_event(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    events = []
    hass.bus.async_listen(
        f"{DOMAIN}_parcel_delivery_time_changed", lambda e: events.append(e)
    )

    client.async_get_parcel.return_value = active_sample()
    await coordinator._async_update_data()  # first refresh: suppressed

    moved = active_sample()
    moved["public_eta"]["from"] = "2026-04-29T16:00:00Z"
    moved["public_eta"]["to"] = "2026-04-29T18:00:00Z"
    client.async_get_parcel.return_value = moved
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0].data["new_planned_from"] == "2026-04-29T16:00:00Z"


async def test_update_cached_only_poll_does_not_stamp_last_success(hass):
    """A poll served entirely from cache must not look like a success."""
    # Must still be active (not delivered) — a delivered code is skipped from
    # the fetch entirely from the next cycle on, which is covered separately
    # by test_delivered_code_skipped_from_fetch.
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000123456"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = active_sample()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")
    await coordinator._async_update_data()
    stamp = coordinator.last_success_time
    assert stamp is not None

    client.async_get_parcel.side_effect = DragonflyApiError("HTTP 500")
    await coordinator._async_update_data()  # served from cache
    assert coordinator.last_success_time == stamp


async def test_delivered_filter_days_and_count(hass):

    now = datetime.now(UTC)
    recent = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")
    old = (now - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S")
    delivered = [
        {"barcode": "RECENT", "delivered_at": recent},
        {"barcode": "OLD", "delivered_at": old},
    ]

    entry = _entry_with([])
    entry.add_to_hass(hass)
    coordinator = DragonflyCoordinator(hass, AsyncMock(), entry, country="NL")

    # days: 7-day window drops the 30-day-old one.
    hass.config_entries.async_update_entry(
        entry,
        options={CONF_DELIVERED_FILTER_TYPE: "days", CONF_DELIVERED_FILTER_AMOUNT: 7},
    )
    kept = coordinator._apply_delivered_filter(delivered)
    assert {p["barcode"] for p in kept} == {"RECENT"}

    # parcels: keep only the most recent 1.
    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_DELIVERED_FILTER_TYPE: "parcels",
            CONF_DELIVERED_FILTER_AMOUNT: 1,
        },
    )
    kept = coordinator._apply_delivered_filter(delivered)
    assert kept == delivered[:1]


async def test_update_prunes_cache_for_untracked_parcels(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000123456"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = delivered_sample()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")
    coordinator._raw_cache["GONE"] = {"tracking_id": "GONE", "last_status": None}

    await coordinator._async_update_data()

    assert "GONE" not in coordinator._raw_cache
    assert "INTLCMB2C000123456" in coordinator._raw_cache


async def test_update_fetches_parcels_concurrently(hass):
    """All tracked parcels are fetched via one gather, not one-by-one."""

    entry = _entry_with(
        [
            {CONF_TRACKING_CODE: "INTLCMB2C000999999"},
            {CONF_TRACKING_CODE: "INTLCMB2C000123456"},
        ]
    )
    entry.add_to_hass(hass)
    in_flight = 0
    peak = 0

    async def _slow_fetch(code):
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0)
        in_flight -= 1
        return active_sample(code)

    client = AsyncMock()
    client.async_get_parcel.side_effect = _slow_fetch
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()
    assert peak == 2


# ---------------------------------------------------------------------------
# contents overlay
# ---------------------------------------------------------------------------


async def test_user_contents_overlays_the_parcel_and_can_be_cleared(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = active_sample()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    data = await coordinator._async_update_data()
    assert data[0]["contents"] is None

    coordinator.contents_store.async_set("INTLCMB2C000999999", "Running shoes")
    data = await coordinator._async_update_data()
    assert data[0]["contents"] == "Running shoes"

    coordinator.contents_store.async_set("INTLCMB2C000999999", None)
    data = await coordinator._async_update_data()
    assert data[0]["contents"] is None


async def test_user_contents_is_keyed_on_the_requested_code(hass):
    """A response carrying another code still finds the value stored for the request."""
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = active_sample("INTLCMB2C000777777")
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")
    coordinator.contents_store.async_set("INTLCMB2C000999999", "Running shoes")

    data = await coordinator._async_update_data()

    assert data[0]["barcode"] == "INTLCMB2C000777777"
    assert data[0]["contents"] == "Running shoes"


async def test_user_contents_reaches_the_delivered_list_and_events(hass):
    entry = _entry_with([{CONF_TRACKING_CODE: "INTLCMB2C000999999"}])
    entry.add_to_hass(hass)
    client = AsyncMock()
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")
    coordinator.contents_store.async_set("INTLCMB2C000999999", "Running shoes")
    delivered = []
    hass.bus.async_listen(f"{DOMAIN}_parcel_delivered", lambda e: delivered.append(e))

    client.async_get_parcel.return_value = active_sample("INTLCMB2C000999999")
    await coordinator._async_update_data()
    client.async_get_parcel.return_value = delivered_sample("INTLCMB2C000999999")
    await coordinator._async_update_data()
    await hass.async_block_till_done()

    assert coordinator.delivered[0]["contents"] == "Running shoes"
    assert delivered[0].data["contents"] == "Running shoes"
