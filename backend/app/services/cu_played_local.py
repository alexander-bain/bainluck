"""Local adapter for *past* records. No database reader, pack builder or network access."""

from dataclasses import dataclass
from datetime import date, datetime

from app.models.models import GuessUserAnswer, GuessUserGame
from app.utils import cu_label_inbox as inbox


@dataclass(frozen=True)
class Served:
    """One historically served card, supplied by the trusted local replay."""

    game_id: int
    game_kind: str
    day_pt: date
    card_id: str
    card_index: int
    card_kind: str
    market_id: int
    outcome_id: int | None
    topic: str
    answer_value: int
    statement: str
    context: str = ""


class History:
    """Only registered, immutable assignments can be shown by a loopback catalog."""

    def __init__(self, *, reserved: frozenset[str]):
        self.reserved = frozenset(reserved)
        self._accepted = {}

    def register(
        self,
        game: GuessUserGame,
        answer: GuessUserAnswer,
        card: Served,
        *,
        now: datetime,
    ) -> inbox.Exercise:
        # Check dates and linkage before using any copy. A game summary is insufficient.
        if (
            now.utcoffset() is None
            or game.game_kind not in ("daily", "rodeo")
            or not game.day_pt
            or game.day_pt >= now.astimezone(inbox.PT).date()
            or not game.id
            or game.id <= 0
            or not game.user_id
            or game.user_id <= 0
            or not game.cards_count
            or game.cards_count <= 0
            or not game.completed_at
            or not answer.answered_at
            or game.completed_at.utcoffset() is None
            or answer.answered_at.utcoffset() is None
            or not game.day_pt <= answer.answered_at.astimezone(inbox.PT).date()
            or answer.answered_at > game.completed_at
            or game.completed_at.astimezone(inbox.PT).date()
            >= now.astimezone(inbox.PT).date()
            or game.id != answer.game_id
            or game.user_id != answer.user_id
            or game.day_pt != answer.day_pt
            or game.game_kind != answer.game_kind
            or not answer.card_id
            or not answer.market_id
            or answer.guess_value is None
            or answer.answer_value is None
            or not answer.card_kind
            or any(
                getattr(answer, k) != getattr(card, k)
                for k in (
                    "game_id",
                    "game_kind",
                    "day_pt",
                    "card_id",
                    "card_index",
                    "card_kind",
                    "market_id",
                    "outcome_id",
                    "topic",
                    "answer_value",
                )
            )
            or f"m{card.market_id}" in self.reserved
        ):
            raise ValueError(
                "A prior completed play and the matching served card are required"
            )
        # Bind to the edition and printed card, never a player or their guess.
        tag = "played:" + inbox.fingerprint(
            [
                card.game_kind,
                card.day_pt.isoformat(),
                card.card_id,
                card.market_id,
                card.outcome_id,
            ]
        )
        if tag in self.reserved:
            raise ValueError("Unavailable source")
        task = inbox.Exercise(
            purpose="played",
            category=card.topic,
            source="completed_play",
            source_day=card.day_pt.isoformat(),
            family=card.game_kind,
            refs=[card.market_id],
            aliases=[tag],
            prompt="How good was this card?",
            panels=[inbox.Panel(title=card.statement, foot=card.context)],
        )
        if self._accepted.setdefault(tag, task.binding()) != task.binding():
            raise ValueError("Conflicting versions of one played card")
        return task

    def accepts(self, raw: dict) -> bool:
        task = inbox.Exercise.model_validate(raw)
        return (
            task.purpose == "played"
            and not self.reserved.intersection(task.evidence())
            and self._accepted.get(task.aliases[0]) == task.binding()
        )
