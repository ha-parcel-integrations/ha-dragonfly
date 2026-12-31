"""Tests for the published and withheld fields of ``extra``."""

import logging
from pathlib import Path
import re
from unittest.mock import AsyncMock

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dragonfly.const import CONF_PARCELS, CONF_TRACKING_CODE, DOMAIN
from custom_components.dragonfly.coordinator import DragonflyCoordinator
from custom_components.dragonfly.extra_fields import (
    _CONTAINERS,
    EXTRA_FIELDS,
    WITHHELD_FIELDS,
    build_extra,
    warn_unknown_fields,
)
from custom_components.dragonfly.parcels import normalize_parcel

from .payloads import ACTIVE_CODE, active_sample, delivered_sample, minimal_sample

_DOC = Path(__file__).parent.parent / "docs" / "api-fields.md"


def test_extra_holds_only_published_fields():
    raw = active_sample()
    raw["eta"] = "2026-04-29T13:00:00Z"
    raw["live_buffered_eta"] = "2026-04-29T14:00:00Z"
    raw["package_location"] = {"address": {"city": "Rotterdam"}}
    raw["brand_new"] = "x"
    parcel = normalize_parcel(raw)
    assert "raw" not in parcel
    assert parcel["extra"] == {
        "eta": "2026-04-29T13:00:00Z",
        "live_eta": "2026-04-29T14:00:00Z",
        "eta_type": "time",
        "show_eta": True,
        "task_type": "last_mile_delivery",
    }


def test_extra_leaves_out_empty_fields_but_keeps_false():
    raw = {"eta": None, "last_status": {"showEta": False}}
    assert build_extra(raw) == {"show_eta": False}


def test_extra_of_a_never_scanned_parcel_is_empty():
    assert build_extra({"tracking_id": "X", "last_status": None}) == {}


def test_known_payloads_log_nothing(caplog):
    for sample in (active_sample(), delivered_sample(), minimal_sample()):
        warn_unknown_fields(sample)
    warn_unknown_fields({"tracking_id": "X", "last_status": None})
    assert not caplog.records


def test_fields_of_a_full_response_are_known_and_withheld(caplog):
    """The field names a real 3.0.0 installation reported (#17)."""
    top = (
        "allow_cancel",
        "allow_reschedule",
        "can_cancel",
        "can_reschedule",
        "service_type",
        "subsidiary",
        "version",
    )
    status = (
        "canCancel",
        "canReschedule",
        "client",
        "driver",
        "dropoff",
        "etaBuffer",
        "freqCap",
        "hidden",
        "label",
        "liveEtaBuffer",
        "lottie",
    )
    raw = active_sample()
    expected = build_extra(raw)
    raw.update(dict.fromkeys(top, "x"))
    for entry in (raw["last_status"], *raw["status_list"]):
        entry.update(dict.fromkeys(status, "x"))

    warn_unknown_fields(raw)

    assert not caplog.records
    assert build_extra(raw) == expected


def test_unknown_fields_are_logged_once_by_name_only(caplog):
    raw = active_sample()
    raw["door_code"] = "secret-1"
    raw["last_status"]["extra"] = {"nested": "secret-2"}
    for entry in raw["status_list"]:
        entry["scan_site"] = "secret-3"

    warn_unknown_fields(raw)
    warn_unknown_fields(raw)

    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.WARNING
    assert "door_code, last_status.extra, status_list.scan_site" in caplog.text
    assert "secret" not in caplog.text

    raw["another"] = 1
    warn_unknown_fields(raw)
    assert len(caplog.records) == 2
    assert "door_code" not in caplog.records[1].getMessage()


def test_the_document_matches_the_module():
    text = _DOC.read_text("utf-8")
    rows = re.findall(
        r"^\| `([^`]+)` \| ([^|]+) \| (?:`([^`]+)`|–) \|", text, re.MULTILINE
    )
    assert len(rows) == len({field for field, _, _ in rows})
    assert {field: name for field, _, name in rows if name} == EXTRA_FIELDS
    assert {field for field, _, name in rows if not name} == WITHHELD_FIELDS
    # What we publish has a type someone can build on.
    assert not [field for field, kind, name in rows if name and kind == "not confirmed"]
    # Every object listed field by field has its own section, holding its fields.
    top, *sections = re.split(r"^## `([^`]+)`$", text, flags=re.MULTILINE)
    assert set(sections[::2]) == _CONTAINERS
    assert not re.search(r"^\| `[^`]+\.", top, re.MULTILINE)
    for name, body in zip(sections[::2], sections[1::2], strict=True):
        fields = re.findall(r"^\| `([^`]+)`", body, re.MULTILINE)
        assert fields
        assert all(field.startswith(f"{name}.") for field in fields)


async def test_the_coordinator_reports_unknown_fields(hass, caplog):
    entry = MockConfigEntry(
        domain=DOMAIN,
        options={CONF_PARCELS: [{CONF_TRACKING_CODE: ACTIVE_CODE}]},
    )
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_parcel.return_value = {**active_sample(), "brand_new": 1}
    coordinator = DragonflyCoordinator(hass, client, entry, country="NL")

    await coordinator._async_update_data()

    assert "brand_new" in caplog.text
    assert coordinator.payloads[0]["brand_new"] == 1
