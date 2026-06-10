"""Shared pytest setup.

We load `.env` here (not just inside `app/main.py`) so every test module
sees the same environment at collection time. Without this, the order
of test-module imports decides whether `OPENAI_API_KEY` is visible to
`pytest.mark.skipif` markers — which can flip the same test between
"skipped" and "run" depending on collection order.

`load_dotenv()` is a no-op when `.env` is absent (e.g. in CI), so this
does not change behavior in environments that rely on real env vars.
"""

from __future__ import annotations

from dotenv import load_dotenv

load_dotenv()
