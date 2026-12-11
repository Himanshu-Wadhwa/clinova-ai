"""Structured logging with mandatory PHI censoring.

The formatter applies ``policy.redact_phi`` to every record before it is
serialised, so redaction is a property of the logging pipeline rather than a
convention each caller has to remember. Real model token telemetry is Phase 3;
these counters are deliberately char-based and labelled as such.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.agent.policy import redact_phi
from app.config import get_settings

_REDACTED_FIELD = "clinova_redacted"
_RESERVED = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)


class JsonLogFormatter(logging.Formatter):
    """One JSON object per line, with PHI-shaped spans removed."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact_phi(str(record.getMessage()))[:2000],
        }
        extras = {key: value for key, value in record.__dict__.items() if key not in _RESERVED}
        if extras:
            payload["context"] = _redact_any(extras)
        if record.exc_info:
            payload["exception"] = redact_phi(self.formatException(record.exc_info))[:2000]
        return json.dumps(payload, default=str, ensure_ascii=False)


def _redact_any(value: Any) -> Any:
    if isinstance(value, str):
        return redact_phi(value)
    if isinstance(value, dict):
        return {key: _redact_any(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_any(item) for item in value]
    return value


_CONFIGURED = False


def setup_logging(level: str | None = None) -> None:
    """Attach the JSON handler to the app logger. Idempotent."""
    global _CONFIGURED
    resolved = (level or get_settings().log_level).upper()
    root = logging.getLogger("clinova")
    if not _CONFIGURED:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        root.addHandler(handler)
        root.propagate = False
        _CONFIGURED = True
    root.setLevel(resolved)


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(f"clinova.{name}")


def new_request_id() -> str:
    return f"req_{uuid.uuid4().hex[:12]}"


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@dataclass
class RequestTimer:
    """Context manager recording elapsed milliseconds."""

    started_at: float = field(default=0.0)
    elapsed_ms: float = 0.0

    def __enter__(self) -> RequestTimer:
        self.started_at = time.perf_counter()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.elapsed_ms = round((time.perf_counter() - self.started_at) * 1000, 3)


@dataclass
class UsageCounter:
    """Process-local tallies, exposed by the CLI ``info`` command.

    Phase 3 replaces the char estimates with provider token counts and moves the
    tallies into Postgres.
    """

    requests: int = 0
    chats: int = 0
    refusals: int = 0
    replays: int = 0
    conflicts: int = 0
    prompt_chars: int = 0
    completion_chars: int = 0
    retrieved_chars: int = 0

    def record_chat(
        self, prompt_chars: int, completion_chars: int, retrieved_chars: int, refused: bool
    ) -> None:
        self.chats += 1
        self.prompt_chars += prompt_chars
        self.completion_chars += completion_chars
        self.retrieved_chars += retrieved_chars
        if refused:
            self.refusals += 1

    def snapshot(self) -> dict[str, Any]:
        return {
            "requests": self.requests,
            "chats": self.chats,
            "refusals": self.refusals,
            "replays": self.replays,
            "conflicts": self.conflicts,
            "prompt_chars": self.prompt_chars,
            "completion_chars": self.completion_chars,
            "retrieved_chars": self.retrieved_chars,
            "approx_tokens_in": (self.prompt_chars + self.retrieved_chars) // 4,
            "approx_tokens_out": self.completion_chars // 4,
            "unit": "chars (model token telemetry lands in Phase 3)",
        }
