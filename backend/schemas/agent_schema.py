"""Schemas for the agent, tool calls and grounded answers."""
from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class Citation(BaseModel):
    email_id: int
    subject: str
    sender: str
    received_at: str
    snippet: str = ""
    score: float = 0.0


class ToolCall(BaseModel):
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class ToolResult(BaseModel):
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    ok: bool
    data: Any = None
    error: Optional[str] = None
    duration_ms: float = 0.0
    attempts: int = 1


class Plan(BaseModel):
    intent: str
    steps: list[ToolCall]
    confidence: float = 0.0
    planner: str = "rules"


class SuggestedAction(BaseModel):
    type: str  # add_to_calendar | open_email | complete_task | update_task | draft_reply
    label: str
    payload: dict[str, Any] = Field(default_factory=dict)


class AgentResponse(BaseModel):
    question: str
    intent: str
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    tool_trace: list[ToolResult] = Field(default_factory=list)
    actions: list[SuggestedAction] = Field(default_factory=list)
    grounded: bool = True
    generator: str = "extractive"
