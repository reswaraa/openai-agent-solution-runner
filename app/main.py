"""CLI entrypoint for the OpenAI Agents SDK Solution Runner prototype.

Commands:

    run             — generic runner; takes --solution, --input, --approval-mode
    demo-read-only  — investigate INC-1007 with approval_mode=none
    demo-approved   — investigate INC-1007 + update, approve_all
    demo-rejected   — investigate INC-1007 + update, reject_all
    eval            — run the local deterministic eval harness
"""

from __future__ import annotations

import asyncio
import uuid

import typer
from dotenv import load_dotenv

# Load `.env` from the current working directory (or any parent) before
# anything else touches `os.environ`. No-op when `.env` is absent, so
# CI / test environments are unaffected.
load_dotenv()

DEFAULT_SOLUTION_DIR = "solutions/it_incident_resolution"
DEMO_INPUTS = {
    "read_only": (
        "Investigate INC-1007 and recommend next steps. "
        "Do not take any action — only summarise findings."
    ),
    "update": (
        "Investigate INC-1007 and update the ticket with a brief status "
        "comment summarising the cache-saturation hypothesis. Then stop."
    ),
}


app = typer.Typer(
    name="openai-agent-solution-runner",
    help=(
        "Config-first prototype that compiles solution.yaml into a governed "
        "OpenAI Agents SDK agent."
    ),
    no_args_is_help=True,
    add_completion=False,
)


def _run_one(
    solution: str,
    input_text: str,
    approval_mode: str,
    *,
    request_id: str | None = None,
) -> int:
    """Build the solution, run a single input, render the event stream."""
    from app.cli_console import (
        get_console,
        make_event_printer,
        render_approval_summary,
        render_final_output,
    )
    from app.config_loader import load_solution
    from app.openai_agent_builder import build_solution
    from app.runner import UnattendedApprovalError, run_solution
    from app.schemas import RuntimeContext
    from app.tools import mock_notification, mock_ticketing

    console = get_console()
    mock_ticketing.reset_state()
    mock_notification.reset_state()

    loaded = load_solution(solution)
    built = build_solution(loaded)
    built.observability.add_subscriber(make_event_printer(console))

    rid = request_id or f"REQ-{uuid.uuid4().hex[:8]}"
    sid = f"session-{uuid.uuid4().hex[:8]}"
    rt_ctx = RuntimeContext(
        user_id="cli-user",
        department="ai-eng",
        solution_id=built.config.solution_id,
        request_id=rid,
    )

    console.rule(f"[bold]{built.config.solution_name}[/bold] — {approval_mode}")
    console.print(f"[dim]request_id={rid} session_id={sid}[/dim]")
    console.print(f"[bold]Input:[/bold] {input_text}\n")

    try:
        outcome = asyncio.run(
            run_solution(
                built,
                input_text=input_text,
                session_id=sid,
                request_id=rid,
                approval_mode=approval_mode,
                context=rt_ctx,
            )
        )
    except UnattendedApprovalError as exc:
        console.print(f"\n[bold red]Aborted:[/bold red] {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001
        console.print(f"\n[bold red]Run failed:[/bold red] {type(exc).__name__}: {exc}")
        return 1

    console.print()
    render_approval_summary(outcome.approvals, console)
    render_final_output(outcome.final_output, console)
    console.print(
        f"[dim]Events written to {built.observability.log_path}[/dim]"
    )
    return 0


@app.command("run")
def run_cmd(
    solution: str = typer.Option(
        DEFAULT_SOLUTION_DIR,
        help="Path to a solution directory containing solution.yaml.",
    ),
    input: str = typer.Option(..., "--input", help="User request to send to the agent."),
    approval_mode: str = typer.Option(
        "manual",
        "--approval-mode",
        help="One of: manual, approve_all, reject_all, none.",
    ),
) -> None:
    """Run the configured solution against a single input."""
    code = _run_one(solution, input, approval_mode)
    if code != 0:
        raise typer.Exit(code=code)


@app.command("demo-read-only")
def demo_read_only(
    solution: str = typer.Option(DEFAULT_SOLUTION_DIR, help="Solution directory."),
) -> None:
    """Demo: investigate a ticket without taking any action."""
    code = _run_one(
        solution,
        DEMO_INPUTS["read_only"],
        approval_mode="none",
        request_id="DEMO-READ-ONLY",
    )
    if code != 0:
        raise typer.Exit(code=code)


@app.command("demo-approved")
def demo_approved(
    solution: str = typer.Option(DEFAULT_SOLUTION_DIR, help="Solution directory."),
) -> None:
    """Demo: investigate a ticket and auto-approve the resulting action."""
    code = _run_one(
        solution,
        DEMO_INPUTS["update"],
        approval_mode="approve_all",
        request_id="DEMO-APPROVED",
    )
    if code != 0:
        raise typer.Exit(code=code)


@app.command("demo-rejected")
def demo_rejected(
    solution: str = typer.Option(DEFAULT_SOLUTION_DIR, help="Solution directory."),
) -> None:
    """Demo: investigate a ticket and auto-reject the resulting action."""
    code = _run_one(
        solution,
        DEMO_INPUTS["update"],
        approval_mode="reject_all",
        request_id="DEMO-REJECTED",
    )
    if code != 0:
        raise typer.Exit(code=code)


@app.command("eval")
def eval_cmd(
    solution: str = typer.Option(..., help="Path to a solution directory containing evals."),
) -> None:
    """Run the local deterministic eval harness for the solution."""
    from app.config_loader import load_solution
    from app.evals.eval_runner import format_report, run_evals_sync
    from app.openai_agent_builder import build_solution

    loaded = load_solution(solution)
    built = build_solution(loaded)
    report = run_evals_sync(built)
    typer.echo(format_report(report))
    if not report.passed:
        raise typer.Exit(code=1)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
