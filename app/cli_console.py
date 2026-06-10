"""Rich-friendly console helpers used by the CLI demo flows."""

from __future__ import annotations

import json
import re
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

_console = Console()


def get_console() -> Console:
    return _console


# ---------- event renderer ----------

_EVENT_COLORS = {
    "agent_build_started": "cyan",
    "model_resolved": "cyan",
    "agent_built": "cyan",
    "run_started": "bold green",
    "input_received": "green",
    "tool_called": "blue",
    "tool_result": "blue",
    "subagent_called": "magenta",
    "subagent_completed": "magenta",
    "approval_requested": "yellow",
    "approval_decision": "yellow",
    "action_executed": "bold yellow",
    "guardrail_triggered": "red",
    "final_output": "bold green",
    "run_completed": "bold green",
    "run_failed": "bold red",
}

_NOISE_KEYS = {
    "event",
    "timestamp",
    "solution_id",
    "environment",
    "request_id",
    "session_id",
}


def _summarize_record(record: dict[str, Any]) -> str:
    keys = [k for k in record.keys() if k not in _NOISE_KEYS]
    pairs: list[str] = []
    for k in keys:
        v = record[k]
        if isinstance(v, (dict, list)):
            v = json.dumps(v, default=str)
            if len(v) > 80:
                v = v[:77] + "..."
        pairs.append(f"{k}={v}")
    return " ".join(pairs)


def make_event_printer(console: Console | None = None):
    """Return a subscriber callable that prints each event to the console."""
    console = console or _console

    def _print(record: dict[str, Any]) -> None:
        event = record.get("event", "?")
        color = _EVENT_COLORS.get(event, "white")
        ts = record.get("timestamp", "")
        short_ts = re.sub(r"\.\d+\+\d{2}:\d{2}$", "", ts)[-8:]
        summary = _summarize_record(record)
        console.print(f"[dim]{short_ts}[/dim] [{color}]{event:<22}[/{color}] {summary}")

    return _print


# ---------- final-output rendering ----------


def render_final_output(final_output: Any, console: Console | None = None) -> None:
    console = console or _console
    if final_output is None:
        console.print(Panel.fit("[bold red]No final output produced[/bold red]"))
        return

    if hasattr(final_output, "model_dump"):
        data = final_output.model_dump()
    elif isinstance(final_output, dict):
        data = final_output
    else:
        console.print(Panel.fit(str(final_output), title="final output"))
        return

    table = Table(show_header=False, box=None, pad_edge=False)
    table.add_column("field", style="cyan", no_wrap=True)
    table.add_column("value")
    for k, v in data.items():
        if isinstance(v, list):
            v_str = "\n".join(f"- {item}" for item in v) if v else "(none)"
        else:
            v_str = str(v)
        table.add_row(str(k), v_str)
    console.print(Panel(table, title="Final output", border_style="green"))


def render_approval_summary(approvals: list[Any], console: Console | None = None) -> None:
    console = console or _console
    if not approvals:
        return
    table = Table(title="Approvals", show_lines=False)
    table.add_column("tool", style="bold")
    table.add_column("decision")
    table.add_column("args", overflow="fold")
    for record in approvals:
        decision = getattr(record.decision, "value", str(record.decision))
        color = "green" if decision == "approve" else "red"
        table.add_row(
            record.tool_name,
            f"[{color}]{decision}[/{color}]",
            record.arguments,
        )
    console.print(table)
