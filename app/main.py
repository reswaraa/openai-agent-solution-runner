"""CLI entrypoint for the OpenAI Agents SDK Solution Runner prototype.

Phase 0 minimal version: `--help` works and prints command stubs. Each
subcommand is wired in later phases; for now they print a "not yet
implemented" message instead of failing import-time.
"""

from __future__ import annotations

import typer

app = typer.Typer(
    name="openai-agent-solution-runner",
    help=(
        "Config-first prototype that compiles solution.yaml into a governed "
        "OpenAI Agents SDK agent. Phase 0 bootstrap — most commands are stubs."
    ),
    no_args_is_help=True,
    add_completion=False,
)


@app.command("run")
def run_cmd(
    solution: str = typer.Option(..., help="Path to a solution directory containing solution.yaml."),
    input: str = typer.Option(..., "--input", help="User request to send to the agent."),
    approval_mode: str = typer.Option(
        "manual",
        "--approval-mode",
        help="One of: manual, approve_all, reject_all, none.",
    ),
) -> None:
    """Run the configured solution against a single input."""
    typer.echo(
        f"[stub] run solution={solution} approval_mode={approval_mode} input={input!r}"
    )


@app.command("demo-read-only")
def demo_read_only() -> None:
    """Demo: investigate a ticket without taking any action."""
    typer.echo("[stub] demo-read-only")


@app.command("demo-approved")
def demo_approved() -> None:
    """Demo: investigate a ticket and auto-approve the resulting action."""
    typer.echo("[stub] demo-approved")


@app.command("demo-rejected")
def demo_rejected() -> None:
    """Demo: investigate a ticket and auto-reject the resulting action."""
    typer.echo("[stub] demo-rejected")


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
