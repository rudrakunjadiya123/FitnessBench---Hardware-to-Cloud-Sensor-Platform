import json
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class MountSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position: str = Field(min_length=1, max_length=100)
    target: str = Field(min_length=1, max_length=100)
    distance_direction: str = Field(
        pattern="^(increases_on_descent|decreases_on_descent)$"
    )


class SessionStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    device_id: UUID
    exercise_type: str = Field(default="push_up", pattern="^push_up$")
    mount: MountSnapshot


class SessionSummary(BaseModel):
    id: UUID
    device_id: UUID
    state: str
    collection_deadline_at: datetime
    data_revision: int


class StopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_collection_ended_at: datetime
    reason: Literal["user_finished", "collector_interrupted"]

    @field_validator("client_collection_ended_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("A timezone offset is required.")
        return value


class DeviceRunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hardware_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    boot_token: str = Field(pattern=r"^[0-9a-f]{16}$")
    firmware_version: str = Field(min_length=1, max_length=32)
    filter_version: int = Field(ge=1)
    protocol_version: Literal[1]


class SampleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sequence: int = Field(ge=0, le=4294967295)
    device_uptime_ms: int = Field(ge=0, le=4294967295)
    status: Literal["valid", "no_echo", "invalid_echo"]
    raw_distance_mm: int | None = Field(default=None, ge=1, le=65534)
    filtered_distance_mm: int | None = Field(default=None, ge=1, le=65534)
    filtered_held: bool
    connection_id: UUID
    phone_received_at: datetime
    phone_elapsed_ms: int = Field(ge=0)

    @field_validator("phone_received_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("A timezone offset is required.")
        return value

    @model_validator(mode="after")
    def validate_distance_shape(self) -> "SampleInput":
        if self.status == "valid":
            if (
                self.raw_distance_mm is None
                or self.filtered_distance_mm is None
                or self.filtered_held
            ):
                raise ValueError(
                    "A valid sample needs fresh raw and filtered distances."
                )
        elif self.raw_distance_mm is not None or (
            self.filtered_held != (self.filtered_distance_mm is not None)
        ):
            raise ValueError("A failed ping may only carry a held filtered distance.")
        return self


class EventInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    connection_id: UUID | None = None
    event_type: Literal[
        "ble_connected",
        "ble_disconnected",
        "page_hidden",
        "page_resumed",
        "sequence_gap",
        "storage_error",
        "collector_interrupted",
    ]
    phone_occurred_at: datetime
    phone_elapsed_ms: int = Field(ge=0)
    details: dict = Field(default_factory=dict)

    @field_validator("phone_occurred_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("A timezone offset is required.")
        return value

    @field_validator("details")
    @classmethod
    def limit_details(cls, value: dict) -> dict:
        if len(json.dumps(value, separators=(",", ":")).encode()) > 2048:
            raise ValueError("Event details exceed 2048 bytes.")
        return value


class BatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: UUID
    device_run: DeviceRunInput | None = None
    samples: list[SampleInput] = Field(default_factory=list, max_length=100)
    events: list[EventInput] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_batch(self) -> "BatchInput":
        if not self.samples and not self.events:
            raise ValueError("A batch must contain samples or events.")
        if self.samples and self.device_run is None:
            raise ValueError("Sample batches require device_run metadata.")
        return self
