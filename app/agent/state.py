"""Typed agent state and budget definitions.

The shape mirrors what a LangGraph state channel needs (a reducer-friendly dict
of accumulators plus an append-only trace), so Phase 2 can bind these fields to
graph nodes instead of inventing a parallel structure.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from app.contracts import EvidenceCitation

StepName = Literal[
    "policy_intake",
    "plan",
    "retrieve",
    "fuse",
    "ground",
    "policy_output",
]

StepStatus = Literal["ok", "skipped", "blocked", "budget_exhausted"]


@dataclass(frozen=True)
class AgentLimits:
    """Hard ceilings. Enforced in ``graph.py``, not merely documented."""

    max_steps: int = 6
    max_candidates: int = 24
    default_top_k: int = 4
    max_context_chars: int = 4000
    max_answer_chars: int = 1400
    #: Nodes may not revisit the same tool with the same argument twice.
    max_tool_calls: int = 8


@dataclass(frozen=True)
class StepRecord:
    name: StepName
    status: StepStatus
    detail: str = ""
    elapsed_ms: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "step": self.name,
            "status": self.status,
            "detail": self.detail,
            "elapsed_ms": round(self.elapsed_ms, 2),
        }


@dataclass
class AgentState:
    """Mutable working state for a single run."""

    query: str
    limits: AgentLimits = field(default_factory=AgentLimits)
    top_k: int = 4
    steps: list[StepRecord] = field(default_factory=list)
    tool_calls: list[str] = field(default_factory=list)
    candidate_ids: list[str] = field(default_factory=list)
    legs_used: list[str] = field(default_factory=list)
    legs_skipped: list[str] = field(default_factory=list)
    context_text: str = ""
    context_chars: int = 0
    dropped_for_budget: list[str] = field(default_factory=list)
    citations: list[EvidenceCitation] = field(default_factory=list)
    answer: str | None = None
    refused: bool = False
    refusal_reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    _visited: set[str] = field(default_factory=set, repr=False)

    @property
    def steps_used(self) -> int:
        return len(self.steps)

    @property
    def budget_exhausted(self) -> bool:
        return len(self.steps) >= self.limits.max_steps

    def record(
        self, name: StepName, status: StepStatus, detail: str = "", elapsed_ms: float = 0.0
    ) -> None:
        self.steps.append(
            StepRecord(name=name, status=status, detail=detail, elapsed_ms=elapsed_ms)
        )

    def claim_step(self) -> bool:
        """Reserve one step. Returns False once the budget is gone."""
        return len(self.steps) < self.limits.max_steps

    def guard_node(self, key: str) -> bool:
        """Cycle guard: False if this node+argument pair already ran."""
        if key in self._visited:
            return False
        self._visited.add(key)
        return True


@dataclass(frozen=True)
class AgentOutcome:
    """What the service receives back from one agent run."""

    answer: str
    citations: list[EvidenceCitation]
    steps_used: int
    refused: bool
    refusal_reasons: list[str]
    trace: list[dict[str, Any]]
    legs_used: list[str]
    legs_skipped: list[str]
    prompt_chars: int
    retrieved_chars: int
    completion_chars: int
    grounded_on: str = "fixture_corpus"
    notes: list[str] = field(default_factory=list)
