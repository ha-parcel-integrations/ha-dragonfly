"""Which Dragonfly response fields are published under ``extra``, and which are not.

``extra`` holds what the parcel contract has no field for. It ends up in sensor
attributes and in events, which Home Assistant stores, so a field only reaches
it from ``EXTRA_FIELDS``. Every other known field is in ``WITHHELD_FIELDS``; one
in neither is left out and logged once, so it gets a deliberate place.
``docs/api-fields.md`` explains the choice per field and a test keeps it in
step with this module.

A path is dotted and looks through lists: ``status_list.step`` is ``step`` on
every entry. Listing an object itself covers everything in it.
"""

from __future__ import annotations

from collections.abc import Iterator
import logging
from typing import Any

_LOGGER = logging.getLogger(__name__)

_NEW_ISSUE_URL = (
    "https://github.com/ha-parcel-integrations/ha-dragonfly/issues/new"
    "?template=unrecognised_status.yml"
)

# Response path -> name in ``extra``. A field other carriers have too gets the
# name they share; one only Dragonfly has keeps its own, in snake_case.
EXTRA_FIELDS = {
    "eta": "eta",
    "live_buffered_eta": "live_eta",
    "last_status.etaType": "eta_type",
    "last_status.showEta": "show_eta",
    "last_status.task_type": "task_type",
}

# ``last_status`` and the ``status_list`` entries are the same kind of object.
_STATUS_FIELDS = frozenset(
    {
        "canCancel",
        "canReschedule",
        "client",
        "driver",
        "dropoff",
        "etaBuffer",
        "etaType",
        "freqCap",
        "hidden",
        "isDelivered",
        "label",
        "labels",
        "liveEtaBuffer",
        "longLabel",
        "lottie",
        "package_location",
        "shortLabel",
        "showEta",
        "status",
        "statusCode",
        "step",
        "task_type",
        "timestamp",
    }
)

WITHHELD_FIELDS = (
    frozenset(
        {
            "allow_cancel",
            "allow_reschedule",
            "buffered_eta",
            "can_cancel",
            "can_reschedule",
            "client",
            "client_code",
            "driver",
            "driver_name",
            "is_green_task",
            "package_location",
            "public_eta",
            "service_type",
            "subsidiary",
            "tracking_id",
            "version",
        }
    )
    | {f"last_status.{field}" for field in _STATUS_FIELDS}
    | {f"status_list.{field}" for field in _STATUS_FIELDS}
) - EXTRA_FIELDS.keys()

_KNOWN_FIELDS = EXTRA_FIELDS.keys() | WITHHELD_FIELDS
# The objects whose fields are listed one by one.
_CONTAINERS = frozenset(
    path.rpartition(".")[0] for path in _KNOWN_FIELDS if "." in path
)

# Fields already reported, so each is logged once and not on every poll.
_unknown_fields_logged: set[str] = set()


def build_extra(raw: dict) -> dict[str, Any]:
    """Return the published fields of a response, flat, without the empty ones."""
    extra: dict[str, Any] = {}
    for path, name in EXTRA_FIELDS.items():
        value: Any = raw
        for key in path.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        if value is not None:
            extra[name] = value
    return extra


def _unknown(value: Any, prefix: str) -> Iterator[str]:
    """Yield the path of every field we have not placed yet."""
    if isinstance(value, list):
        for item in value:
            yield from _unknown(item, prefix)
    elif isinstance(value, dict):
        for key, item in value.items():
            path = f"{prefix}{key}"
            if path in _CONTAINERS:
                yield from _unknown(item, f"{path}.")
            elif path not in _KNOWN_FIELDS:
                yield path


def warn_unknown_fields(raw: dict) -> None:
    """Log response fields we have not placed yet: names only, once each."""
    new = set(_unknown(raw, "")) - _unknown_fields_logged
    if not new:
        return
    _unknown_fields_logged.update(new)
    _LOGGER.warning(
        "Dragonfly sent fields this integration does not know yet. They are "
        "left out of the extra attribute; tracking is not affected. Please open "
        "an issue and paste this line (it holds field names only): %s\n  %s",
        _NEW_ISSUE_URL,
        ", ".join(sorted(new)),
    )
