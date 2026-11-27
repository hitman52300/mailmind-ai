"""Executes a plan: validates arguments, resolves references between steps, enforces
step/retry limits, measures time and logs every tool call to AGENT_LOGS."""
from __future__ import annotations

import re
import time
from typing import Any

from pydantic import ValidationError

from config import get_settings
from backend.agent.tools import TOOLS, ToolContext
from backend.rag.hybrid_retriever import norm_tokens
from backend.schemas.agent_schema import Plan, ToolCall, ToolResult
from backend.utils.logging_config import get_logger

log = get_logger("agent.executor")


class ExecutionLimitExceeded(RuntimeError):
    pass


def _summary(data: Any) -> str:
    if isinstance(data, dict):
        parts = []
        for k, v in data.items():
            if isinstance(v, list):
                parts.append(f"{k}={len(v)}")
            elif isinstance(v, (int, float, str)) and len(str(v)) < 40:
                parts.append(f"{k}={v}")
        return ", ".join(parts)[:300]
    return str(data)[:300]


def _best_match(question: str, items: list[dict], key: str) -> Any:
    q = set(norm_tokens(question)) - {"calendar", "add", "mark", "done", "completed", "task", "deadline", "my", "google"}
    best, best_score = None, 0.0
    for it in items:
        text = " ".join(str(it.get(k, "")) for k in ("title", "source_subject", "evidence"))
        score = len(q & set(norm_tokens(text))) / (len(q) or 1)
        if score > best_score:
            best, best_score = it.get(key), score
    return best if best_score >= 0.3 else None


def resolve_refs(call: ToolCall, results: list[ToolResult], question: str) -> dict:
    args = dict(call.arguments)
    for k, v in list(args.items()):
        if v == "$top_email":
            found = next((r.data["results"] for r in reversed(results) if r.ok and r.tool == "search_emails"), [])
            args[k] = found[0]["id"] if found else None
        elif v == "$best_deadline":
            dls = next((r.data["deadlines"] for r in reversed(results) if r.ok and r.tool == "get_upcoming_deadlines"), [])
            args[k] = _best_match(question, dls, "id")
        elif v == "$best_task":
            tasks = next((r.data["tasks"] for r in reversed(results) if r.ok and r.tool == "get_pending_actions"), [])
            args[k] = _best_match(question, tasks, "id")
    if isinstance(args.get("filters"), dict):
        args["filters"] = {k: v for k, v in args["filters"].items() if v is not None}
    return args


def execute_plan(plan: Plan, ctx: ToolContext, question: str, session_id: str = "") -> list[ToolResult]:
    s = get_settings()
    results: list[ToolResult] = []
    if len(plan.steps) > s.agent_max_steps:
        log.warning("Plan truncated from %d to %d steps", len(plan.steps), s.agent_max_steps)
    for call in plan.steps[: s.agent_max_steps]:
        tool = TOOLS.get(call.tool)
        if tool is None:
            results.append(ToolResult(tool=call.tool, ok=False, error="unknown tool"))
            ctx.repo.log_agent(session_id=session_id, task=question[:500], tool_name=call.tool, status="rejected",
                               error_message="unknown tool")
            continue
        args = resolve_refs(call, results, question)
        if any(v is None for k, v in args.items() if k in ("email_id", "deadline_id", "task_id")):
            results.append(ToolResult(tool=call.tool, arguments=args, ok=False,
                                      error="Could not identify which item you meant. Please be more specific."))
            ctx.repo.log_agent(session_id=session_id, task=question[:500], tool_name=call.tool, arguments=args,
                               status="rejected", error_message="unresolved reference")
            continue
        try:
            parsed = tool.args_model.model_validate(args)
        except ValidationError as exc:
            msg = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())[:500]
            results.append(ToolResult(tool=call.tool, arguments=args, ok=False, error=f"invalid arguments: {msg}"))
            ctx.repo.log_agent(session_id=session_id, task=question[:500], tool_name=call.tool, arguments=args,
                               status="rejected", error_message=msg)
            continue
        attempts, start = 0, time.perf_counter()
        while True:
            attempts += 1
            try:
                data = tool.fn(ctx, parsed)
                if data is None:
                    raise ValueError("tool returned no data")
                ms = (time.perf_counter() - start) * 1000
                results.append(ToolResult(tool=call.tool, arguments=parsed.model_dump(), ok=True, data=data,
                                          duration_ms=round(ms, 1), attempts=attempts))
                ctx.repo.log_agent(session_id=session_id, task=question[:500], tool_name=call.tool,
                                   arguments=parsed.model_dump(mode="json"), status="success", execution_time=ms,
                                   result_summary=_summary(data))
                break
            except Exception as exc:
                if attempts <= s.agent_max_retries and not isinstance(exc, (ValueError, PermissionError)):
                    log.warning("Tool %s failed (attempt %d), retrying: %s", call.tool, attempts, exc)
                    continue
                ms = (time.perf_counter() - start) * 1000
                err = f"{type(exc).__name__}: {exc}"[:500]
                results.append(ToolResult(tool=call.tool, arguments=parsed.model_dump(), ok=False, error=err,
                                          duration_ms=round(ms, 1), attempts=attempts))
                ctx.repo.log_agent(session_id=session_id, task=question[:500], tool_name=call.tool,
                                   arguments=parsed.model_dump(mode="json"), status="error", execution_time=ms,
                                   error_message=err)
                break
    return results
