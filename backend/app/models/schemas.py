from __future__ import annotations
from datetime import datetime
from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, Field, model_validator
import uuid


# ─── Option / Question / Form ────────────────────────────────────────────────

class Option(BaseModel):
    value: str
    provider_value: str | None = None  # Yandex choice ID; value stays the display label
    weight: int = 1
    enabled: bool = True
    exclusive: bool = False  # if chosen in multi, no other options are added
    go_to_page: int | None = None  # target page index for branching (None = next page)


class TextPoolItem(BaseModel):
    value: str
    weight: int = 1
    enabled: bool = True
    gender: str = "any"  # "m" | "f" | "any" — for gender-filtered name packs


class YandexMatrixRow(BaseModel):
    question_id: str
    row_id: str
    title: str


class Question(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    entry_id: str
    title: str
    description: str | None = None
    qtype: str  # single | multi | text | textarea
    required: bool = False
    enabled: bool = True
    options: list[Option] = []
    yandex_boolean: bool = False
    yandex_matrix_row: YandexMatrixRow | None = None
    # For single choice, omit values already selected in the linked checkbox question.
    exclude_selected_from: str | None = None  # source entry_id
    # checkbox-specific
    min_select: int = 1
    max_select: int = 3
    # text-specific
    text_pool: list[TextPoolItem] = []
    pack: str | None = None            # built-in pack name to use as fallback
    linked_to_entry: str | None = None  # entry_id of gender question for name filtering
    # section/page this question belongs to (0-based)
    page_index: int = 0


class ParsedForm(BaseModel):
    form_id: str
    provider: Literal["google", "yandex"] = "google"
    can_submit: bool = True
    title: str
    description: str | None = None
    questions: list[Question]
    # page_index → next page index after completing that page (-1 = submit)
    page_transitions: dict[str, int] = {}


# ─── Job ─────────────────────────────────────────────────────────────────────

class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobConfig(BaseModel):
    url: str
    form_id: str
    questions: list[Question]
    page_transitions: dict[str, int] = {}
    total: int = Field(default=100, ge=1, le=10_000)
    concurrency: int = Field(default=3, ge=1, le=10)
    min_delay: float = Field(default=2.0, ge=0, allow_inf_nan=False)
    max_delay: float = Field(default=8.0, ge=0, allow_inf_nan=False)
    retry_count: int = Field(default=2, ge=0, le=5)
    batch_size: int = Field(default=10, ge=0)
    batch_pause: float = Field(default=5.0, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_delay_range(self) -> JobConfig:
        if self.min_delay > self.max_delay:
            raise ValueError("min_delay must be less than or equal to max_delay")
        return self

    @model_validator(mode="after")
    def check_choice_exclusions(self) -> JobConfig:
        questions_by_entry = {question.entry_id: question for question in self.questions}
        for question in self.questions:
            if not question.exclude_selected_from:
                continue
            source = questions_by_entry.get(question.exclude_selected_from)
            if question.qtype != "single" or source is None or source.qtype != "multi":
                raise ValueError(
                    f"{question.title}: exclude_selected_from needs a single choice and an existing checkbox question"
                )
            if question.page_index != source.page_index:
                raise ValueError(f"{question.title}: linked questions must share the same section")
            for linked in (question, source):
                unique_values = {opt.value for opt in linked.options}
                if len(unique_values) != len(linked.options) or any(opt.weight < 0 for opt in linked.options):
                    raise ValueError(f"{linked.title}: linked questions need unique options and non-negative weights")
            if not (question.enabled and question.required):
                continue

            candidates = {opt.value for opt in question.options if opt.enabled and opt.weight > 0}
            source_options = [opt for opt in source.options if opt.enabled and opt.weight > 0] if source.enabled else []
            regular = {opt.value for opt in source_options if not opt.exclusive}
            solo = {opt.value for opt in source_options if opt.exclusive}
            max_count = max(1, source.min_select, source.max_select)
            if (not candidates or (candidates <= regular and len(candidates) <= max_count)
                    or (len(candidates) == 1 and candidates <= solo)):
                raise ValueError(f"{question.title}: linked exclusions can leave no answer for this required question")
        return self


class Job(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    status: str = "pending"
    progress: int = 0
    total: int = 0
    success_count: int = 0
    error_count: int = 0
    created_at: datetime = Field(default_factory=datetime.utcnow)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    config: JobConfig | None = None


# ─── API Request/Response models ──────────────────────────────────────────────

class ParseRequest(BaseModel):
    url: str


class ParseResponse(BaseModel):
    success: bool
    form: ParsedForm | None = None
    error: str | None = None


class StartJobRequest(BaseModel):
    config: JobConfig


class JobResponse(BaseModel):
    job: Job


class LogEntry(BaseModel):
    ts: str
    level: str  # INFO | SUCCESS | WARNING | ERROR
    message: str
    job_id: str | None = None


class ConfigExport(BaseModel):
    version: str = "1.0"
    url: str = ""
    form: ParsedForm | None = None
    settings: dict[str, Any] = {}
    profiles: list[str] = []
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat())
