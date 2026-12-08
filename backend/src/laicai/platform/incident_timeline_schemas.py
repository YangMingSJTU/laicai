"""Read-only event views; existing stored snapshots and hashes never change."""

from typing import Annotated

from pydantic import AwareDatetime, Field, model_validator

from laicai.platform.incident_schemas import (
    Count,
    EventType,
    Identifier,
    IncidentRow,
    PublicModel,
    Scope,
    Version,
)


class TimelineEntry(PublicModel):
    sequence: Version
    event_type: EventType
    previous_event_id: Identifier | None
    record: IncidentRow

    @model_validator(mode="after")
    def event_reference(self):
        row = self.record
        if (
            self.sequence < row.version
            or (self.previous_event_id is None) != (row.version == 1)
            or self.previous_event_id == row.event_id
            or (row.version == 1 and self.event_type != "observed")
            or (row.version == 1 and row.first_detected_at != row.detected_at)
            or (self.event_type == "acknowledged") != (row.acknowledgement is not None)
            or (self.event_type == "not_reported" and row.state != "unverified")
            or (
                row.acknowledgement is not None
                and (
                    row.acknowledgement.acknowledged_event_id != self.previous_event_id
                    or row.acknowledgement.event_id != row.event_id
                    or row.acknowledgement.acknowledged_at != row.recorded_at
                )
            )
        ):
            raise ValueError("Timeline references must describe the recorded event")
        return self


def consecutive(newer, older):
    """Adjacent references and copy-only events preserve their exact old basis."""
    if (
        newer.record.version != older.record.version + 1
        or newer.sequence <= older.sequence
        or newer.previous_event_id != older.record.event_id
        or newer.record.detected_at < older.record.detected_at
        or newer.record.recorded_at < older.record.recorded_at
    ):
        return False
    if newer.event_type in {"acknowledged", "not_reported"} and (
        newer.record.snapshot != older.record.snapshot
        or newer.record.source_occurred_at != older.record.source_occurred_at
    ):
        return False
    if newer.event_type == "acknowledged" and (
        newer.record.state != older.record.state
        or newer.record.detected_at != older.record.detected_at
        or older.event_type == "acknowledged"
    ):
        return False
    return True


class TimelinePage(PublicModel):
    scope: Scope
    incident_id: Identifier
    head_event_id: Identifier
    checked_at: AwareDatetime
    watermark: Count
    total_events: Version
    items: Annotated[list[TimelineEntry], Field(min_length=1, max_length=20)]
    next_cursor: Annotated[str, Field(min_length=1, max_length=2048)] | None

    @model_validator(mode="after")
    def event_prefix(self):
        previous = None
        binding = self.items[0].record.binding
        first_detected = self.items[0].record.first_detected_at
        for entry in self.items:
            row = entry.record
            if (
                row.incident_id != self.incident_id
                or row.binding != binding
                or row.first_detected_at != first_detected
                or row.binding.source_scope not in {self.scope, "shared"}
                or entry.sequence > self.watermark
                or row.version > self.total_events
                or row.recorded_at > self.checked_at
                or (previous is not None and not consecutive(previous, entry))
            ):
                raise ValueError("Timeline must be one ordered fixed event prefix")
            previous = entry
        if (
            self.total_events > self.watermark
            or (
                self.items[0].record.version == self.total_events
                and self.items[0].record.event_id != self.head_event_id
            )
            or (self.items[-1].record.version == 1) != (self.next_cursor is None)
        ):
            raise ValueError("Timeline head and pagination must remain consistent")
        return self
