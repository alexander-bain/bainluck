"""Guard tests for #15268 Child M11: ground side facts in Guess card context and roasts."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.utils.guess_daily_writer import (
    _card_supplied_fact_corpus,
    _clause_states_external_fact,
    _is_factual_clause_grounded,
    ground_ancillary_copy,
    validate_written_card,
    write_guess_daily_day,
)
from tests.test_guess_daily_writer_14482 import (
    _detail_for,
    _plan_from_cards,
    _sample_written_cards,
)
from tests.test_guess_daily_writer_683a import _past_details, _past_now


def _fictional_market_detail(
    market_id: int = 990101,
    *,
    now: datetime | None = None,
    name: str = "Will Harbor Arena host the 2025 Northbay Cup?",
    description: str = "Harbor Arena opened in 2018 and seats 18,500 fans.",
    prob: float = 0.62,
) -> dict:
    ref = now or _past_now()
    stamp = (ref - timedelta(hours=1)).isoformat()
    detail = _detail_for(
        market_id,
        [("Yes", prob), ("No", round(1.0 - prob, 2))],
        stamp=stamp,
        name=name,
        resolution_date="2025-12-31T23:59:00+00:00",
    )
    detail["description"] = description
    return detail


def _side_card(context: str, *, market_id: int = 990101) -> dict:
    return {
        "kind": "side",
        "topic": "Odd stuff",
        "emoji": "🏟️",
        "extras": ["🏆", "🎫"],
        "prompt": "Harbor Arena hosts the 2025 Northbay Cup",
        "short": "Harbor Arena hosts Northbay Cup",
        "context": context,
        "source": {"market_id": market_id, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }


def _chance_card(*, context: str, roast_high: str, roast_low: str, market_id: int = 990101) -> dict:
    return {
        "kind": "chance",
        "topic": "Odd stuff",
        "emoji": "🏟️",
        "extras": ["🏆", "📈"],
        "prompt": "Harbor Arena hosts the 2025 Northbay Cup",
        "short": "Harbor Arena hosts Northbay Cup",
        "context": context,
        "source": {"market_id": market_id, "outcome_name": "Yes"},
        "roastHigh": roast_high,
        "roastLow": roast_low,
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }


def test_invented_claim_in_context_rejected_while_evidenced_control_passes():
    now = _past_now()
    details = {990101: _fictional_market_detail(990101, now=now)}

    invented_reasons: list[str] = []
    assert (
        validate_written_card(
            _side_card("The venue was built by a fictional astronaut."),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=invented_reasons,
        )
        is False
    )
    assert "context_ungrounded_fact" in invented_reasons

    control_reasons: list[str] = []
    assert (
        validate_written_card(
            _side_card("Harbor Arena opened in 2018 and seats 18,500 fans."),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=control_reasons,
        )
        is True
    ), control_reasons


def test_invented_claim_in_roast_rejected_while_evidenced_and_nonfactual_controls_pass():
    now = _past_now()
    details = {990101: _fictional_market_detail(990101, now=now)}

    high_reasons: list[str] = []
    assert (
        validate_written_card(
            _chance_card(
                context="Harbor Arena opened in 2018 and seats 18,500 fans.",
                roast_high="{n} said {g}%. Harbor Arena was built by a fictional astronaut in 1984.",
                roast_low="{n} said {g}% on Harbor Arena. Selling Harbor Arena short a bit early.",
            ),
            expected_step="hard",
            market_details=details,
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=high_reasons,
        )
        is False
    )
    assert "roast_ungrounded_fact" in high_reasons

    low_reasons: list[str] = []
    assert (
        validate_written_card(
            _chance_card(
                context="Harbor Arena opened in 2018 and seats 18,500 fans.",
                roast_high="{n} said {g}% on Harbor Arena. Way too confident on that call.",
                roast_low="{n} said {g}%. They won seven straight titles before 2010.",
            ),
            expected_step="hard",
            market_details=details,
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=low_reasons,
        )
        is False
    )
    assert "roast_ungrounded_fact" in low_reasons

    evidenced_reasons: list[str] = []
    assert (
        validate_written_card(
            _chance_card(
                context="Harbor Arena opened in 2018 and seats 18,500 fans.",
                roast_high="{n} said {g}%. Harbor Arena opened in 2018.",
                roast_low="{n} said {g}% on Harbor Arena. Way too confident on that call.",
            ),
            expected_step="hard",
            market_details=details,
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=evidenced_reasons,
        )
        is True
    ), evidenced_reasons


@pytest.mark.asyncio
async def test_write_guess_daily_day_retries_ungrounded_context_once_then_cuts_for_spare(
    caplog: pytest.LogCaptureFixture,
):
    caplog.set_level("INFO", logger="app.utils.guess_daily_writer")
    now = _past_now()
    details = _past_details()
    details[900001]["description"] = "Boston played 82 regular season games this year."
    details[900001]["resolution_date"] = "2025-12-31T00:00:00+00:00"
    details[900004]["description"] = "Flight schedules list the transfer test for spring."
    details[900004]["resolution_date"] = "2025-12-31T00:00:00+00:00"
    details[900031]["description"] = "Portland opened Harbor Field in 2019."
    details[900031]["resolution_date"] = "2025-12-31T00:00:00+00:00"
    details[900032]["description"] = "Current numbers lean strongly one way ahead of the deadline."
    # Spare hard candidate that can take Portland's place if Portland stays ungrounded twice.
    details[900036] = _detail_for(
        900036,
        [("Yes", 0.44), ("No", 0.56)],
        stamp=(now - timedelta(hours=1)).isoformat(),
        name="Will Zephyr City approve a harbor tram in 2025?",
        resolution_date="2025-12-31T00:00:00+00:00",
    )
    details[900036]["description"] = "Zephyr City council votes before December 31, 2025."
    base_cards = _sample_written_cards()

    # Copy 1: Boston has ungrounded context on call 1 (gets retried with grounded copy on retry);
    # Portland stays ungrounded twice and is cut for 900036 (Zephyr City) without falling back to bare date.
    import json as _json

    candidates = []
    for mid, d in details.items():
        outcomes = [[o["name"], round(o["probability"] * 100)] for o in d["outcomes"]]
        candidates.append({"id": mid, "t": "Sports", "q": d["name"], "end": d.get("resolution_date"), "o": outcomes})

    seen_payloads: list[dict] = []

    def _reply_for(kwargs: dict) -> str:
        user_txt = (kwargs.get("messages") or [{}])[-1].get("content") or "{}"
        payload = _json.loads(user_txt)
        seen_payloads.append(payload)
        if payload.get("stage") == "choose":
            plan = _plan_from_cards(base_cards, payload.get("candidates") or ())
            if not any(m.get("m") == [900036] for m in plan.get("hard") or ()):
                plan["hard"].append({"m": [900036]})
            return _json.dumps({"plan": plan})
        step = payload.get("step")
        retry_fb = payload.get("previous_refused_cards") or []
        out = []
        portland_topic = "Sports"
        for c in base_cards:
            kind = c.get("kind")
            c_step = "easy" if kind in ("side", "versus") else ("medium" if kind in ("four", "leader") else "hard")
            if c_step != step:
                continue
            item = dict(c)
            if isinstance(item.get("source"), dict) and item["source"].get("market_id") == 900001:
                if any(900001 in (fb.get("market_ids") or []) for fb in retry_fb):
                    item["context"] = "Boston played 82 regular season games this year."
                else:
                    item["context"] = "The venue was built by a fictional astronaut in 1984."
            if isinstance(item.get("source"), dict) and item["source"].get("market_id") == 900004:
                if any(900004 in (fb.get("market_ids") or []) for fb in retry_fb):
                    item["context"] = "Flight schedules list the transfer test for spring."
                else:
                    item["context"] = "Decided by December 31, 2025."
            if isinstance(item.get("source"), dict) and item["source"].get("market_id") == 900031:
                portland_topic = str(item.get("topic") or "Sports")
                item["context"] = "Portland was built by a fictional astronaut in 1984."
            out.append(item)
        if step == "hard" and any(900031 in (fb.get("market_ids") or []) for fb in retry_fb):
            out.append(
                {
                    "kind": "chance",
                    "topic": portland_topic,
                    "emoji": "🚊",
                    "extras": ["🚋", "🗳️"],
                    "prompt": "Zephyr City approves a harbor tram in 2025",
                    "short": "Zephyr City approves harbor tram in 2025",
                    "context": "Zephyr City council votes before December 31, 2025.",
                    "source": {"market_id": 900036, "outcome_name": "Yes"},
                    "roastHigh": "{n} said {g}% on Zephyr City's tram vote. Bold call.",
                    "roastLow": "{n} said {g}% against Zephyr City's council. Bold fade.",
                    "payout_shape": "binary",
                    "count_basis": "total",
                    "date_basis": "publication",
                }
            )
        return _json.dumps({"cards": out})

    def _msg_create(**kwargs):
        return SimpleNamespace(
            content=[SimpleNamespace(text=_reply_for(kwargs))],
            usage=SimpleNamespace(input_tokens=1200, output_tokens=1800),
        )

    def _chat_create(**kwargs):
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=_reply_for(kwargs)))],
            usage=SimpleNamespace(prompt_tokens=1200, completion_tokens=1800),
        )

    client = SimpleNamespace(
        messages=SimpleNamespace(create=_msg_create),
        chat=SimpleNamespace(completions=SimpleNamespace(create=_chat_create)),
    )

    day_entry, metrics = await write_guess_daily_day(
        target_day=date(2025, 6, 16),
        candidates=candidates,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=client,
        second_look_enabled=False,
        max_calls=8,
        today=date(2025, 6, 15),
    )

    assert day_entry is not None, (
        f"stopped={metrics.get('stopped_reason')} rejections={metrics.get('rejections')} "
        f"counts={metrics.get('cards_per_topic')} calls={metrics.get('llm_calls')}"
    )
    all_cards = [
        c
        for bucket in (day_entry["step_cards"], day_entry["spares"])
        for step in ("easy", "medium", "hard")
        for c in bucket[step]
    ]
    for card in all_cards:
        assert not str(card.get("context") or "").startswith("Decided by ")
    assert any(
        900001 in (fb.get("market_ids") or []) and "context_ungrounded_fact" in str(fb.get("reason") or "")
        for payload in seen_payloads
        for fb in (payload.get("previous_refused_cards") or [])
    )
    assert metrics["rejections"].get("context_ungrounded_fact", 0) >= 2
    assert metrics["rejections"].get("context_date_only_fallback", 0) >= 1
    assert any(c.get("source", {}).get("market_id") == 900001 and "82 regular season games" in c["context"] for c in all_cards)
    assert any(c.get("source", {}).get("market_id") == 900004 and "transfer test for spring" in c["context"] for c in all_cards)
    assert not any(c.get("source", {}).get("market_id") == 900031 for c in day_entry["step_cards"]["hard"])
    assert any(c.get("source", {}).get("market_id") == 900036 for c in day_entry["step_cards"]["hard"])
    accepted_logs = [rec.message for rec in caplog.records if "status=accepted" in rec.message]
    refused_logs = [rec.message for rec in caplog.records if "status=refused" in rec.message]
    assert not any("Decided by " in msg or "fictional astronaut" in msg for msg in accepted_logs)
    assert any("reason=context_ungrounded_fact" in msg for msg in refused_logs)
    assert any("reason=context_date_only_fallback" in msg for msg in refused_logs)


def test_invented_claims_using_market_names_and_present_tense_rejected_15268():
    now = _past_now()
    details = {
        990102: _fictional_market_detail(
            990102,
            now=now,
            name="Will Mara Quill sign with the Harbor Gulls?",
            description="Mara Quill may sign with the Harbor Gulls.",
        )
    }

    def _mara_card(context: str) -> dict:
        return {
            "kind": "side",
            "topic": "Sports",
            "emoji": "⚾",
            "extras": ["✍️", "🏟️"],
            "prompt": "Mara Quill signs with the Harbor Gulls",
            "short": "Mara Quill joins Harbor Gulls",
            "context": context,
            "source": {"market_id": 990102, "outcome_name": "Yes"},
            "payout_shape": "binary",
            "count_basis": "total",
            "date_basis": "publication",
        }

    corpus = _card_supplied_fact_corpus(_mara_card("Mara Quill might sign with the Harbor Gulls."), details)
    entity_tokens = corpus[4]

    invented_rows = (
        "The venue was built by a fictional astronaut.",
        "Mara Quill was drafted by the Harbor Gulls.",
        "Mara Quill previously signed with the Harbor Gulls.",
        "Mara Quill last played for the Harbor Gulls.",
        "Mara Quill is a free agent.",
    )
    for line in invented_rows:
        assert _clause_states_external_fact(line, entity_tokens=entity_tokens, is_roast=False) is True, line
        assert _is_factual_clause_grounded(line, corpus=corpus, is_roast=False) is False, line
        reasons: list[str] = []
        assert (
            validate_written_card(
                _mara_card(line),
                expected_step="easy",
                market_details=details,
                reference_time=now,
                day_seed="2025-06-16",
                played_fps=set(),
                reasons_out=reasons,
            )
            is False
        ), line
        assert "context_ungrounded_fact" in reasons, (line, reasons)

    kept_rows = (
        "Mara Quill might sign with the Harbor Gulls.",
        "Whether Mara Quill signs with the Harbor Gulls.",
        "Could go either way.",
    )
    for line in kept_rows:
        assert _is_factual_clause_grounded(line, corpus=corpus, is_roast=False) is True, line
        reasons = []
        assert (
            validate_written_card(
                _mara_card(line),
                expected_step="easy",
                market_details=details,
                reference_time=now,
                day_seed="2025-06-16",
                played_fps=set(),
                reasons_out=reasons,
            )
            is True
        ), (line, reasons)

    assert _clause_states_external_fact("Could go either way.", entity_tokens=entity_tokens, is_roast=False) is False


def test_ungrounded_context_is_rejected_not_replaced_with_date_fallback_call332():
    now = _past_now()
    detail_with_date = _fictional_market_detail(
        990103,
        now=now,
        name="Will Mara Quill sign with the Harbor Gulls?",
        description="Mara Quill may sign with the Harbor Gulls.",
    )
    detail_with_date["resolution_date"] = "2025-12-31T00:00:00+00:00"
    card = {
        "kind": "side",
        "topic": "Sports",
        "emoji": "⚾",
        "extras": ["✍️", "🏟️"],
        "prompt": "Mara Quill signs with the Harbor Gulls",
        "short": "Mara Quill joins Harbor Gulls",
        "context": "Mara Quill is a free agent.",
        "source": {"market_id": 990103, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }

    assert ground_ancillary_copy(card, market_details={990103: detail_with_date}) is None
    reasons: list[str] = []
    assert (
        validate_written_card(
            dict(card, context="Decided by December 31, 2025."),
            expected_step="easy",
            market_details={990103: detail_with_date},
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=reasons,
        )
        is False
    )
    assert "context_date_only_fallback" in reasons


def test_grounding_abbreviations_inflections_and_connectors_bidirectional_call334():
    now = _past_now()
    detail = _fictional_market_detail(
        990104,
        now=now,
        name="Does Northwind Reach No. 1 in the U.S. Annual Ranking?",
        description=(
            "Larkspur Charts publishes the U.S. No. 1 ranking in June. "
            "The panel reviews streamed audio tracks, certifies releases, "
            "and announces winners on July 4, 2025."
        ),
    )
    detail["resolution_date"] = "2025-07-05T00:00:00+00:00"
    details = {990104: detail}
    base = {
        "kind": "side",
        "topic": "Stars",
        "emoji": "🎵",
        "extras": ["🏆", "📋"],
        "prompt": "Northwind takes No. 1 in the annual U.S. ranking",
        "short": "Northwind tops the annual U.S. chart",
        "source": {"market_id": 990104, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }

    must_pass = (
        # Abbreviation across period (`No. 1`, `U.S.`) does not split sentence fragments cleanly:
        "Reaching No. 1 in the U.S. ranking is announced in July 2025.",
        # Inflected word forms (`releases` <-> `released`, `streamed` <-> `streaming`, `certifies` <-> `certified`):
        "Certified streaming releases of audio tracks count before Larkspur Charts announces winners.",
        # Neutral rule-summary connectors (`means`, `counts`, `decides`):
        "Published July 4, 2025 means Larkspur Charts ranking of streamed tracks counts.",
    )
    for line in must_pass:
        reasons: list[str] = []
        assert (
            validate_written_card(
                dict(base, context=line),
                expected_step="easy",
                market_details=details,
                reference_time=now,
                day_seed="2025-06-16",
                played_fps=set(),
                reasons_out=reasons,
            )
            is True
        ), (line, reasons)

    must_refuse = (
        # Number not in any supplied field:
        "Reaching No. 1 requires 14 consecutive weeks at the top.",
        # Name not in any supplied field:
        "Reaching No. 1 was judged by Elena Vance at Larkspur Charts.",
        # Date / month+year not in any supplied field:
        "Reaching No. 1 is decided on August 19, 2025.",
        # Past result not in any supplied field:
        "Northwind last won the ranking twice before retiring the trophy.",
    )
    for line in must_refuse:
        reasons = []
        assert (
            validate_written_card(
                dict(base, context=line),
                expected_step="easy",
                market_details=details,
                reference_time=now,
                day_seed="2025-06-16",
                played_fps=set(),
                reasons_out=reasons,
            )
            is False
        ), line
        assert reasons and reasons[0] in {
            "context_ungrounded_fact",
            "deadline_mismatch_end_date",
        }, (line, reasons)

    # Qualifiers/ordinals/quantifiers/negation must still be refused even when verb + noun appear in corpus.
    win_detail = _fictional_market_detail(
        990105,
        now=now,
        name="Does Northwind win the Harbor Title?",
        description="Northwind win or won the Harbor Title.",
    )
    win_detail["resolution_date"] = "2025-07-05T00:00:00+00:00"
    win_details = {990105: win_detail}
    win_base = {
        "kind": "side",
        "topic": "Sports",
        "emoji": "🏆",
        "extras": ["⛳", "🥇"],
        "prompt": "Northwind wins the Harbor Title",
        "short": "Northwind wins Harbor Title",
        "source": {"market_id": 990105, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    qualifier_refusals = (
        "Northwind won the first title.",
        "Northwind won the last title.",
        "Northwind won every title.",
        "Northwind did not win the title.",
    )
    for line in qualifier_refusals:
        reasons = []
        assert (
            validate_written_card(
                dict(win_base, context=line),
                expected_step="easy",
                market_details=win_details,
                reference_time=now,
                day_seed="2025-06-16",
                played_fps=set(),
                reasons_out=reasons,
            )
            is False
        ), line
        assert "context_ungrounded_fact" in reasons, (line, reasons)


@pytest.mark.asyncio
async def test_write_guess_daily_day_counts_roast_ungrounded_fallback_call334():
    import json as _json

    now = _past_now()
    details = _past_details()
    base_cards = _sample_written_cards()
    candidates = [
        {
            "id": mid,
            "t": "Sports",
            "q": d["name"],
            "end": d.get("resolution_date"),
            "o": [[o["name"], round(o["probability"] * 100)] for o in d["outcomes"]],
        }
        for mid, d in details.items()
    ]

    def _reply(kwargs: dict) -> str:
        payload = _json.loads((kwargs.get("messages") or [{}])[-1].get("content") or "{}")
        if payload.get("stage") == "choose":
            return _json.dumps({"plan": _plan_from_cards(base_cards, payload.get("candidates") or ())})
        step = payload.get("step")
        out = []
        for c in base_cards:
            kind = c.get("kind")
            c_step = "easy" if kind in ("side", "versus") else ("medium" if kind in ("four", "leader") else "hard")
            if c_step != step:
                continue
            item = dict(c)
            if isinstance(item.get("source"), dict) and item["source"].get("market_id") == 900032:
                item["roastHigh"] = "{n} said {g}%. They won seven straight titles in 1994."
            out.append(item)
        return _json.dumps({"cards": out})

    client = SimpleNamespace(
        messages=SimpleNamespace(
            create=lambda **kw: SimpleNamespace(
                content=[SimpleNamespace(text=_reply(kw))],
                usage=SimpleNamespace(input_tokens=800, output_tokens=1200),
            )
        ),
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **kw: SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=_reply(kw)))],
                    usage=SimpleNamespace(prompt_tokens=800, completion_tokens=1200),
                )
            )
        ),
    )
    day_entry, metrics = await write_guess_daily_day(
        target_day=date(2025, 6, 16),
        candidates=candidates,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=client,
        second_look_enabled=False,
        max_calls=8,
        today=date(2025, 6, 15),
    )
    assert day_entry is not None, metrics
    assert metrics["rejections"].get("roast_ungrounded_fallback", 0) >= 1


@pytest.mark.asyncio
async def test_writer_prompt_grounding_guidance_and_token_feedback_15950():
    import json as _json
    from app.utils.guess_daily_writer import (
        _build_choose_messages,
        _build_writer_messages,
        filter_candidate_pool_for_day,
    )

    now = _past_now()
    details = _past_details()
    details[900001]["description"] = "Boston must vote to ratify terms before the deadline."
    details[900001]["group_title"] = "Northbay Series"
    details[900001]["facts"] = ["A board rule counts regular season wins only."]
    details[900001]["resolution_date"] = "2025-12-31T00:00:00+00:00"

    filtered = filter_candidate_pool_for_day(
        [{"id": 900001, "t": "Sports", "q": "Boston", "end": None, "o": [["Yes", 72], ["No", 28]]}],
        market_details=details,
        target_day=date(2025, 6, 16),
        reference_time=now,
        played_fps=set(),
    )
    assert filtered[0]["group"] == "Northbay Series"
    assert filtered[0]["facts"] == ["A board rule counts regular season wins only."]

    write_msgs = _build_writer_messages(
        target_day=date(2025, 6, 16),
        target_step="easy",
        needed_count=7,
        candidates=filtered,
        recent_refused_cards=[{"step": "easy", "market_ids": [i], "reason": "x"} for i in range(20)],
    )
    assert "context_ungrounded_fact" in write_msgs[0]["content"]
    assert "NEVER invent or pull external stats" in write_msgs[0]["content"]
    assert len(_json.loads(write_msgs[1]["content"])["previous_refused_cards"]) == 12

    choose_msgs = _build_choose_messages(
        target_day=date(2025, 6, 16),
        candidates=filtered,
        recent_refused_cards=[{"step": "easy", "market_ids": [i], "reason": "x"} for i in range(15)],
    )
    assert "strictly from supplied fields" in choose_msgs[0]["content"]
    assert len(_json.loads(choose_msgs[1]["content"])["previous_refused_cards"]) == 12

    # 5-char -ed stems (`voted`, `ruled`) and structural framing (`resolves`, `market`, `deadline`)
    # pass when anchored in supplied text, while bare dates and external trivia still fail.
    detail_frame = _fictional_market_detail(
        990106,
        now=now,
        name="Does Northbay ratify the charter?",
        description="Northbay panels vote and rule on the charter.",
    )
    detail_frame["resolution_date"] = "2025-12-31T00:00:00+00:00"
    frame_card = {
        "kind": "side",
        "topic": "Odd stuff",
        "emoji": "🏛️",
        "extras": ["📜", "🗳️"],
        "prompt": "Northbay ratifies the charter in 2025",
        "short": "Northbay ratifies charter",
        "context": "The market resolves after Northbay panels have voted and ruled before December 31, 2025.",
        "source": {"market_id": 990106, "outcome_name": "Yes"},
        "payout_shape": "binary",
        "count_basis": "total",
        "date_basis": "publication",
    }
    reasons: list[str] = []
    assert (
        validate_written_card(
            frame_card,
            expected_step="easy",
            market_details={990106: detail_frame},
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=reasons,
        )
        is True
    ), reasons

    invented_reasons: list[str] = []
    assert (
        validate_written_card(
            dict(frame_card, context="The market resolves after Northbay hired an astronaut in 1998."),
            expected_step="easy",
            market_details={990106: detail_frame},
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=invented_reasons,
        )
        is False
    )
    assert "context_ungrounded_fact" in invented_reasons

    # Refusal feedback pinpoints the exact ungrounded words so retry drops them.
    base_cards = _sample_written_cards()
    candidates = [
        {
            "id": mid,
            "t": "Sports",
            "q": d["name"],
            "end": d.get("resolution_date"),
            "o": [[o["name"], round(o["probability"] * 100)] for o in d["outcomes"]],
        }
        for mid, d in details.items()
    ]
    recorded_payloads: list[dict] = []

    def _reply(kwargs: dict) -> str:
        payload = _json.loads((kwargs.get("messages") or [{}])[-1].get("content") or "{}")
        if payload.get("stage") == "choose":
            return _json.dumps({"plan": _plan_from_cards(base_cards, payload.get("candidates") or ())})
        recorded_payloads.append(payload)
        step = payload.get("step")
        out = []
        for c in base_cards:
            k = c.get("kind")
            cs = "easy" if k in ("side", "versus") else ("medium" if k in ("four", "leader") else "hard")
            if cs != step:
                continue
            item = dict(c)
            if isinstance(item.get("source"), dict) and item["source"].get("market_id") == 900001:
                fb = payload.get("previous_refused_cards") or []
                if any("ungrounded=" in str(row.get("reason") or "") for row in fb):
                    item["context"] = "Boston must vote to ratify terms under board rule before deadline."
                else:
                    item["context"] = "Boston drafted an astronaut from Mars yesterday."
            out.append(item)
        return _json.dumps({"cards": out})

    client = SimpleNamespace(
        messages=SimpleNamespace(
            create=lambda **kw: SimpleNamespace(
                content=[SimpleNamespace(text=_reply(kw))],
                usage=SimpleNamespace(input_tokens=800, output_tokens=1200),
            )
        ),
        chat=SimpleNamespace(
            completions=SimpleNamespace(
                create=lambda **kw: SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=_reply(kw)))],
                    usage=SimpleNamespace(prompt_tokens=800, completion_tokens=1200),
                )
            )
        ),
    )
    day_entry, metrics = await write_guess_daily_day(
        target_day=date(2025, 6, 16),
        candidates=candidates,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=client,
        second_look_enabled=False,
        max_calls=8,
        today=date(2025, 6, 15),
    )
    assert day_entry is not None, metrics
    assert any(
        "ungrounded=" in str(row.get("reason") or "")
        for p in recorded_payloads
        for row in (p.get("previous_refused_cards") or [])
    )
