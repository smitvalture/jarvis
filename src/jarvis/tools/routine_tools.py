"""Scheduled routines: create, list, delete."""

from __future__ import annotations

from typing import Any, Literal

from ..policy import Tier
from ..scheduler import in_local_time
from .registry import Args, ToolError, tool


class RoutineCreateArgs(Args):
    name: str
    routine_type: Literal["morning_briefing", "eod_recap", "health_check", "condition_monitor"]
    schedule: str
    config: dict[str, Any] | None = None


@tool(
    "routine_create",
    "Create a scheduled routine: morning_briefing (daily summary), eod_recap (end-of-day wrap-up), "
    "health_check (system monitoring), or condition_monitor (watch for a condition). "
    "Schedule examples: 'daily 08:00', 'every 30m', 'daily 18:00', in the user's local time.",
    RoutineCreateArgs, Tier.T1,
    summary=lambda a: f"Create {a.routine_type} routine '{a.name}' on schedule '{a.schedule}'",
)
async def routine_create(args: RoutineCreateArgs) -> dict[str, Any]:
    from ..tools.context import _hub
    if _hub is None:
        raise ToolError("Jarvis core not available.")
    engine = getattr(_hub, "routines", None)
    if engine is None:
        raise ToolError("Routine engine not initialized.")
    try:
        task_id = engine.create_routine(args.name, args.routine_type, args.schedule, args.config)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    return {"task_id": task_id, "name": args.name, "type": args.routine_type, "schedule": args.schedule}


class RoutineListArgs(Args):
    pass


@tool(
    "routine_list",
    "List all active scheduled routines.",
    RoutineListArgs, Tier.T0,
    summary=lambda a: "List active routines",
)
async def routine_list(args: RoutineListArgs) -> dict[str, Any]:
    from ..tools.context import _hub
    if _hub is None:
        raise ToolError("Jarvis core not available.")
    engine = getattr(_hub, "routines", None)
    if engine is None:
        raise ToolError("Routine engine not initialized.")
    routines = [in_local_time(r) for r in engine.list_routines()]
    return {"routines": routines, "count": len(routines)}


class RoutineDeleteArgs(Args):
    task_id: str


@tool(
    "routine_delete",
    "Delete a scheduled routine by its task ID.",
    RoutineDeleteArgs, Tier.T1,
    summary=lambda a: f"Delete routine {a.task_id}",
)
async def routine_delete(args: RoutineDeleteArgs) -> dict[str, Any]:
    from ..tools.context import _hub
    if _hub is None:
        raise ToolError("Jarvis core not available.")
    engine = getattr(_hub, "routines", None)
    if engine is None:
        raise ToolError("Routine engine not initialized.")
    removed = engine.delete_routine(args.task_id)
    if not removed:
        raise ToolError(f"Routine {args.task_id} not found.")
    return {"deleted": args.task_id}
