"""Shared test setup.

The challenge-loop tests check rules (retry, replacement, logging) on a PREDICTABLE plan, so they run
with SELECTOR=fixed. The adaptive selector has its own tests (test_selection.py), which set it.

The login hour is part of the risk score (app/engine/risk.py: night = more risk). Tests must not
depend on when they are run, so the clock is pinned to 12:00 Tashkent time for every test.
A test that needs another hour sets it again with monkeypatch.
"""

from datetime import datetime

import pytest

from app.core import context

NOON = datetime(2026, 11, 26, 12, 0, tzinfo=context.TASHKENT)


@pytest.fixture(autouse=True)
def pinned_clock(monkeypatch):
    monkeypatch.setattr(context, "now_tashkent", lambda: NOON)


@pytest.fixture(autouse=True)
def fixed_selector(monkeypatch):
    monkeypatch.setenv("SELECTOR", "fixed")
