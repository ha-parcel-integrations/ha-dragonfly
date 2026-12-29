"""Tests for Dragonfly diagnostics."""

from unittest.mock import MagicMock

from custom_components.dragonfly.diagnostics import async_get_config_entry_diagnostics


async def test_diagnostics_redacts_and_counts(hass):
    entry = MagicMock()
    entry.options = {"parcels": [{"tracking_code": "INTLCM123456"}]}
    entry.runtime_data.coordinator.data = [
        {
            "barcode": "INTLCM123456",
            "sender": "ACME",
            "contents": "Running shoes",
            "status": "out_for_delivery",
            "extra": {"eta": "2026-04-29T13:00:00Z"},
        }
    ]
    entry.runtime_data.coordinator.payloads = [
        {
            "tracking_id": "INTLCM123456",
            "driver_name": "Piet",
            "package_location": {"address": {"city": "Rotterdam"}},
            "is_green_task": False,
        }
    ]
    entry.runtime_data.coordinator.delivered = []
    entry.runtime_data.coordinator.delivered_codes = set()

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["counts"] == {
        "incoming_active": 1,
        "delivered": 0,
        "skipped_from_fetch": 0,
    }
    # tracking codes and payload PII are redacted
    assert result["entry_options"]["parcels"][0]["tracking_code"] == "**REDACTED**"
    assert result["incoming"][0]["barcode"] == "**REDACTED**"
    assert result["incoming"][0]["contents"] == "**REDACTED**"
    # the full response, not just the published selection, is in the download
    assert result["payloads"] == [
        {
            "tracking_id": "**REDACTED**",
            "driver_name": "**REDACTED**",
            "package_location": "**REDACTED**",
            "is_green_task": False,
        }
    ]
    # non-PII fields survive
    assert result["incoming"][0]["status"] == "out_for_delivery"
