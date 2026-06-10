"""Smoke tests for Phase 0 bootstrap."""

from __future__ import annotations


def test_app_package_importable() -> None:
    import app  # noqa: F401

    assert app.__version__


def test_main_cli_help_runs(capsys) -> None:
    from typer.testing import CliRunner

    from app.main import app as cli_app

    runner = CliRunner()
    result = runner.invoke(cli_app, ["--help"])
    assert result.exit_code == 0
    assert "openai-agent-solution-runner" in result.stdout or "Commands" in result.stdout


def test_openai_agents_sdk_importable() -> None:
    from agents import Agent, Runner, SQLiteSession, function_tool  # noqa: F401
