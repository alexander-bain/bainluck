"""#15210: an answer to an account ask is counted with the moment that asked for it."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import get_args

from app.models.models import FunnelStepCounter
from app.routes.funnel import FUNNEL_STEPS, FunnelStep

_REPO = Path(__file__).resolve().parents[2]


def _growth_read():
    path = _REPO / "tools" / "admin" / "growth_read.py"
    spec = importlib.util.spec_from_file_location("growth_read_15210", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _split_steps() -> list[str]:
    return [s for s in FUNNEL_STEPS if re.match(r"account_(yes|no)_", s)]


def test_the_growth_read_and_the_server_know_the_same_four_moments():
    # The website's list is held equal to the server's by its own test,
    # `funnelCount14566.test.tsx`, step by step.
    moments = list(_growth_read().ACCOUNT_MOMENTS)
    assert len(moments) == 4
    assert _split_steps() == [f"account_{a}_{m}" for a in ("yes", "no") for m in moments]


def test_the_request_check_knows_every_step_and_the_column_holds_it():
    assert get_args(FunnelStep) == FUNNEL_STEPS
    width = FunnelStepCounter.__table__.c.step.type.length
    assert max(map(len, FUNNEL_STEPS)) <= width


def test_the_growth_read_knows_who_sends_them():
    doors = _growth_read().doors_that_send
    assert {doors(step) for step in _split_steps()} == {"GE"}
    assert (doors("account_yes"), doors("account_no")) == ("GSE", "GSE")
    assert (doors("reminder_yes"), doors("first_follow")) == ("S", "GSE")
