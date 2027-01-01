"""Every backend LLM completion goes through ``complete_chat`` (#11042 slice 3).

``app.services.llm_models`` decides WHICH model a task calls and what it costs.
This module decides WHETHER the call may happen, and books what it spent:

1. **Reserve before every attempt.** Each attempt first reserves the most it can
   be billed (``cost_upper_bound_usd``: a byte-count bound on the prompt plus a
   full-length answer) against the caller's per-job budget, if it has one, and
   against one shared daily budget for every task on every dyno. A reservation
   that does not fit refuses the call. On a response with usage the reservation
   is settled down to the real cost; with no usage it is KEPT, because unknown
   is not zero.
2. **This layer owns retries.** Clients are built with ``max_retries=0`` (guarded
   in ``tests/test_llm_request_budget_11042.py``) and ``complete_chat`` retries a
   timeout, 408/409/429 or 5xx up to ``max_retries`` times (default 2, the SDK
   default every client had) with capped, jittered backoff. Each attempt is
   reserved on its own: an error the provider answered is released (no
   completion was billed); a timeout or dropped connection keeps its
   reservation, because the provider may have finished it.
3. **A bounded number of calls in flight per process.** A thread semaphore held
   by the thread making the call — not by an async wrapper, which cancellation
   would release while the OS thread carries on (see ``app/utils/async_llm.py``).

Every refusal raises ``LLMCallRefused``. Every call site already turns an
exception into its deterministic/no-copy fallback, so a refused call behaves like
a provider outage: the feature degrades, nothing is written.

The shared daily budget is ``LLM_DAILY_BUDGET_USD`` (default 10, the #11042
portfolio ceiling). At the old model's rates the scheduled workload in
``tasks/__init__.py`` is a few dollars a day, so the default bounds a runaway
without binding normal running; the per-task totals the ledger keeps are the
live cost the issue says the cap should later be set from. A malformed value,
or Redis being unreachable, refuses: a spend that cannot be booked is not free.
"""

from __future__ import annotations

import logging
import math
import os
import random
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Optional

from app.services.llm_models import (
    _UNSET,
    MODELS,
    chat_request_kwargs,
    cost_upper_bound_usd,
    estimate_cost_usd,
    prompt_tokens_upper_bound,
)

logger = logging.getLogger(__name__)

DAILY_BUDGET_ENV = "LLM_DAILY_BUDGET_USD"
DEFAULT_DAILY_BUDGET_USD = 10.0

CARD_WRITER_BUDGET_ENV = "LLM_CARD_WRITER_DAILY_BUDGET_USD"
#: Generous runaway-fault safety stop for card writers (Decision 687: A),
#: isolated from the shared daily ceiling. Never a tuning target.
DEFAULT_CARD_WRITER_DAILY_BUDGET_USD = 25.0
CARD_WRITER_BUDGET_TASKS: frozenset[str] = frozenset({
    "guess_daily_writer",
    "guess_daily_second_look",
    "guess_rodeo_writer",
})


def budget_pool_for_task(task: str) -> str:
    """Return the daily budget pool name for ``task`` (``'card_writers'`` or ``'shared'``)."""
    return "card_writers" if task in CARD_WRITER_BUDGET_TASKS else "shared"

CONCURRENCY_ENV = "LLM_MAX_CONCURRENCY"
#: Twice ``app.utils.async_llm.MAX_CONCURRENT_LLM_CALLS``: that pool's four
#: workers plus as many direct callers in the same process never wait.
DEFAULT_MAX_CONCURRENCY = 8
#: How long a call waits for a slot before it is refused.
CONCURRENCY_WAIT_S = 10.0

#: The OpenAI SDK's own defaults, so moving retries here changes no schedule.
DEFAULT_MAX_RETRIES = 2
MAX_RETRIES_CEILING = 3
BACKOFF_BASE_S = 0.5
BACKOFF_CAP_S = 8.0
_RETRYABLE_STATUS = frozenset({408, 409, 429})

_MICROS = 1_000_000
_LEDGER_TTL_S = 3 * 24 * 3600
_KEY_PREFIX = "bainluck:llm_budget"


class LLMCallRefused(RuntimeError):
    """The request layer declined to send a call."""


class LLMBudgetExceeded(LLMCallRefused):
    """The call's reservation does not fit the job or shared daily budget."""


class LLMBudgetUnavailable(LLMCallRefused):
    """The budget cannot be read or booked (malformed config, ledger down)."""


class LLMConcurrencyExhausted(LLMCallRefused):
    """No in-flight slot freed up within ``CONCURRENCY_WAIT_S``."""


def _to_micros(usd: float) -> int:
    return int(math.ceil(usd * _MICROS))


@dataclass(frozen=True)
class ChatResult:
    """A completed call: the SDK response, the model asked, and what it cost.

    ``cost_usd`` is ``None`` when the response carried no usable usage.
    """

    response: Any
    model: str
    cost_usd: Optional[float]


class JobBudget:
    """A per-run spending limit that every attempt reserves against first.

    Thread-safe; lives for one job invocation. Spent is the settled total plus
    any reservation still held (kept reservations are spent).
    """

    def __init__(self, limit_usd: float):
        self._limit = _to_micros(limit_usd)
        self._held = 0
        self._lock = threading.Lock()

    def _reserve(self, micros: int) -> bool:
        with self._lock:
            if self._held + micros > self._limit:
                return False
            self._held += micros
            return True

    def _adjust(self, delta: int) -> None:
        with self._lock:
            self._held += delta

    @property
    def spent_usd(self) -> float:
        return self._held / _MICROS


# --------------------------------------------------------------------------
# The shared daily ledger
# --------------------------------------------------------------------------

_RESERVE_LUA = """
local cur = tonumber(redis.call('GET', KEYS[1]) or '0')
local amount = tonumber(ARGV[1])
if cur + amount > tonumber(ARGV[2]) then
  return 0
end
redis.call('INCRBY', KEYS[1], amount)
redis.call('EXPIRE', KEYS[1], ARGV[3])
redis.call('HINCRBY', KEYS[2], ARGV[4], amount)
redis.call('HINCRBY', KEYS[2], ARGV[4] .. ':calls', 1)
redis.call('EXPIRE', KEYS[2], ARGV[3])
return 1
"""


class RedisBudgetLedger:
    """Micro-dollars reserved per UTC day, partitioned by pool across processes.

    Shared tasks book ``bainluck:llm_budget:<day>``; card-writer tasks book
    ``bainluck:llm_budget:card_writers:<day>``. Check and increment run in one
    Lua script, so two dynos cannot both squeeze into the last dollar.
    """

    def __init__(self):
        self._script = None

    def _client(self):
        from app.tasks.redis_state import get_redis_client

        return get_redis_client()

    @staticmethod
    def _day_key(day: str, task: str) -> str:
        pool = budget_pool_for_task(task)
        if pool == "shared":
            return f"{_KEY_PREFIX}:{day}"
        return f"{_KEY_PREFIX}:{pool}:{day}"

    def reserve(self, day: str, task: str, micros: int, cap_micros: int) -> bool:
        client = self._client()
        if self._script is None:
            self._script = client.register_script(_RESERVE_LUA)
        key = self._day_key(day, task)
        return bool(
            self._script(keys=[key, f"{key}:tasks"], args=[micros, cap_micros, _LEDGER_TTL_S, task], client=client)
        )

    def adjust(self, day: str, task: str, delta: int) -> None:
        key = self._day_key(day, task)
        pipe = self._client().pipeline()
        pipe.incrby(key, delta)
        pipe.hincrby(f"{key}:tasks", task, delta)
        pipe.execute()


class MemoryBudgetLedger:
    """The same contract in one process; tests install it (``set_ledger``)."""

    def __init__(self):
        self.totals: dict[str, int] = {}
        self.card_writer_totals: dict[str, int] = {}
        self.pool_totals: dict[tuple[str, str], int] = {}
        self.tasks: dict[tuple[str, str], int] = {}
        self._lock = threading.Lock()

    def _pool_bucket(self, pool: str) -> dict[str, int]:
        return self.card_writer_totals if pool == "card_writers" else self.totals

    def reserve(self, day: str, task: str, micros: int, cap_micros: int) -> bool:
        pool = budget_pool_for_task(task)
        with self._lock:
            bucket = self._pool_bucket(pool)
            if bucket.get(day, 0) + micros > cap_micros:
                return False
            new_total = bucket.get(day, 0) + micros
            bucket[day] = new_total
            self.pool_totals[(pool, day)] = new_total
            self.tasks[(day, task)] = self.tasks.get((day, task), 0) + micros
            return True

    def adjust(self, day: str, task: str, delta: int) -> None:
        pool = budget_pool_for_task(task)
        with self._lock:
            bucket = self._pool_bucket(pool)
            new_total = bucket.get(day, 0) + delta
            bucket[day] = new_total
            self.pool_totals[(pool, day)] = new_total
            self.tasks[(day, task)] = self.tasks.get((day, task), 0) + delta


_ledger: Any = None
_ledger_lock = threading.Lock()


def set_ledger(ledger: Any) -> None:
    """Install the ledger every call books against (``None`` = Redis, lazily)."""
    global _ledger
    _ledger = ledger


def _get_ledger():
    global _ledger
    with _ledger_lock:
        if _ledger is None:
            _ledger = RedisBudgetLedger()
        return _ledger


def _parse_budget_micros(env_name: str, default_usd: float) -> int:
    raw = os.getenv(env_name)
    if raw is None or not raw.strip():
        return _to_micros(default_usd)
    try:
        value = float(raw)
    except ValueError:
        value = float("nan")
    if not math.isfinite(value) or value < 0:
        raise LLMBudgetUnavailable(f"{env_name}={raw!r} is not a non-negative number")
    return _to_micros(value)


def daily_budget_micros() -> int:
    return _parse_budget_micros(DAILY_BUDGET_ENV, DEFAULT_DAILY_BUDGET_USD)


def card_writer_daily_budget_micros() -> int:
    return _parse_budget_micros(CARD_WRITER_BUDGET_ENV, DEFAULT_CARD_WRITER_DAILY_BUDGET_USD)


def daily_budget_micros_for_task(task: str) -> int:
    if budget_pool_for_task(task) == "card_writers":
        return card_writer_daily_budget_micros()
    return daily_budget_micros()


class _Hold:
    """One attempt's reservation: settle it to a known cost, release it, or keep it."""

    def __init__(self, ledger, day: str, task: str, micros: int, job: Optional[JobBudget]):
        self._ledger, self._day, self._task = ledger, day, task
        self.micros = micros
        self._job = job

    def settle(self, actual_micros: int) -> None:
        delta = actual_micros - self.micros
        if delta == 0:
            return
        if delta > 0:
            logger.warning("LLM task %s cost %d micro-USD over its reservation", self._task, delta)
        if self._job is not None:
            self._job._adjust(delta)
        try:
            self._ledger.adjust(self._day, self._task, delta)
        except Exception as exc:  # the reservation stands: an over-count, never an under-count
            logger.warning("LLM budget settle failed for %s: %s", self._task, exc)

    def keep(self) -> None:
        """Unknown cost: the worst case stays booked."""


def _reserve(task: str, micros: int, cap: int, job: Optional[JobBudget], day: str) -> _Hold:
    if job is not None and not job._reserve(micros):
        raise LLMBudgetExceeded(f"LLM task {task}: job budget exhausted")
    ledger = _get_ledger()
    try:
        ok = ledger.reserve(day, task, micros, cap)
    except Exception as exc:
        if job is not None:
            job._adjust(-micros)
        raise LLMBudgetUnavailable(f"LLM budget ledger unavailable: {exc}") from exc
    if not ok:
        if job is not None:
            job._adjust(-micros)
        pool_label = "card-writers daily budget" if budget_pool_for_task(task) == "card_writers" else "shared daily budget"
        logger.warning("LLM task %s refused: %s exhausted (%s)", task, pool_label, day)
        raise LLMBudgetExceeded(f"LLM task {task}: {pool_label} exhausted")
    return _Hold(ledger, day, task, micros, job)


# --------------------------------------------------------------------------
# Concurrency
# --------------------------------------------------------------------------

_slots: Optional[threading.BoundedSemaphore] = None
_slots_lock = threading.Lock()


def _get_slots() -> threading.BoundedSemaphore:
    global _slots
    with _slots_lock:
        if _slots is None:
            try:
                size = int(os.getenv(CONCURRENCY_ENV) or DEFAULT_MAX_CONCURRENCY)
            except ValueError:
                size = DEFAULT_MAX_CONCURRENCY
            _slots = threading.BoundedSemaphore(max(1, size))
        return _slots


# --------------------------------------------------------------------------
# Retries
# --------------------------------------------------------------------------

_sleep = time.sleep


def _provider_errors():
    status_errors: list[type[BaseException]] = []
    transport_errors: list[type[BaseException]] = []
    try:
        import openai

        status_errors.append(openai.APIStatusError)
        transport_errors.append(openai.APIConnectionError)
    except ImportError:  # pragma: no cover - the package is a requirement
        pass
    try:
        import anthropic

        status_errors.append(anthropic.APIStatusError)
        transport_errors.append(anthropic.APIConnectionError)
    except ImportError:  # pragma: no cover - optional in slim test envs
        pass
    for http_mod_name in ("httpx", "httpx2"):
        try:
            http_mod = __import__(http_mod_name)
        except ImportError:
            continue
        for err_attr in ("TransportError", "TimeoutException"):
            err_cls = getattr(http_mod, err_attr, None)
            if isinstance(err_cls, type) and issubclass(err_cls, BaseException):
                transport_errors.append(err_cls)
    return tuple(status_errors), tuple(transport_errors)


_ANTHROPIC_UNSUPPORTED_KEYS = frozenset({"response_format", "temperature", "top_p", "top_k", "thinking"})
#: Anthropic automatic ephemeral prompt caching starts paying off above ~1,024 tokens (~4 KiB).
_ANTHROPIC_MIN_CACHE_BYTES = 4096


def _client_accepts_kwarg(fn: Any, kwarg: str) -> bool:
    """True when ``fn`` accepts ``kwarg`` explicitly or via ``**kwargs``."""
    import inspect

    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.name == kwarg or param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
    return False


def _anthropic_payload(
    request: dict[str, Any], messages: list, extra: dict[str, Any]
) -> dict[str, Any]:
    """Adapt chat-style messages + request kwargs into Anthropic Messages API shape.

    Anthropic SDK v2.x removed sampling kwargs (``temperature``, ``top_p``,
    ``top_k``) from ``Messages.create`` and raises ``TypeError`` if they are
    forwarded; strip them here alongside OpenAI-only ``response_format``. Models
    such as ``claude-fable-5-2`` take ``output_config.effort`` and refuse manual
    ``thinking`` overrides or forced ``tool_choice`` (684: A).
    """
    system_parts: list[str] = []
    non_system: list[dict[str, Any]] = []
    for msg in messages:
        if msg.get("role") == "system":
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                system_parts.append(content)
        else:
            non_system.append({"role": msg.get("role", "user"), "content": msg.get("content", "")})
    payload: dict[str, Any] = {
        "model": request["model"],
        "max_tokens": request.get("max_tokens") or request.get("max_completion_tokens"),
        "messages": non_system,
    }
    if "output_config" in request:
        payload["output_config"] = request["output_config"]
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)
    for key, val in extra.items():
        if key in _ANTHROPIC_UNSUPPORTED_KEYS:
            continue
        if (
            key == "tool_choice"
            and "output_config" in request
            and isinstance(val, dict)
            and val.get("type") in ("any", "tool")
        ):
            continue
        payload[key] = val
    return payload


def _find_soft_time_limit(exc: BaseException) -> Optional[BaseException]:
    """Return any ``SoftTimeLimitExceeded`` in ``exc``'s cause/context chain, or ``None``."""
    try:
        from celery.exceptions import SoftTimeLimitExceeded
    except ImportError:  # pragma: no cover - optional in slim test envs
        return None
    seen: set[int] = set()
    cur: Optional[BaseException] = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, SoftTimeLimitExceeded):
            return cur
        cur = cur.__cause__ if cur.__cause__ is not None else cur.__context__
    return None


def _retry_delay(attempt: int, exc: Any) -> float:
    """Full-jitter exponential backoff, honouring a short ``Retry-After``."""
    headers = getattr(getattr(exc, "response", None), "headers", None) or {}
    try:
        after = float(headers.get("retry-after"))
    except (TypeError, ValueError):
        after = None
    if after is not None and 0 <= after <= BACKOFF_CAP_S:
        return after
    return random.uniform(0, min(BACKOFF_CAP_S, BACKOFF_BASE_S * (2 ** attempt)))


def _extract_advisor_tool_spec(extra: dict[str, Any]) -> tuple[Optional[str], int, int]:
    """Return ``(advisor_model, max_uses, advisor_max_tokens)`` if an ``advisor_20260301`` tool is attached."""
    raw_tools = extra.get("tools")
    if not isinstance(raw_tools, (list, tuple)):
        return None, 0, 0
    for tool in raw_tools:
        if isinstance(tool, dict) and tool.get("type") == "advisor_20260301":
            adv_model = tool.get("model") or None
            try:
                max_uses = max(0, int(tool.get("max_uses", 1) or 0))
            except (TypeError, ValueError):
                max_uses = 1
            try:
                adv_max_tokens = max(0, int(tool.get("max_tokens", 0) or 0))
            except (TypeError, ValueError):
                adv_max_tokens = 0
            return adv_model, max_uses, adv_max_tokens
    return None, 0, 0


def _call_upper_bound_usd(
    model: str,
    messages: list,
    max_output_tokens: int,
    extra: dict[str, Any],
) -> float:
    """Upper bound on call cost including attached ``advisor_20260301`` reads and outputs."""
    bound = cost_upper_bound_usd(model, messages, max_output_tokens)
    advisor_model, max_uses, adv_max_tokens = _extract_advisor_tool_spec(extra)
    if advisor_model and max_uses > 0:
        adv_spec = MODELS.get(advisor_model)
        adv_in_per_m = adv_spec.input_per_m if adv_spec is not None else 0.0
        exec_output_bound = max(0, int(max_output_tokens))
        # Each advisor invocation reads the prompt plus what the executor writes.
        bound += max_uses * (
            cost_upper_bound_usd(advisor_model, messages, adv_max_tokens)
            + (exec_output_bound * adv_in_per_m) / 1_000_000
        )
    return bound


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------
# The one entry point
# --------------------------------------------------------------------------


def _merge_stream_delta_usage(response: Any, last_delta_usage: Any) -> None:
    """Carry ``message_delta.usage`` breakdown (e.g. ``iterations``) onto ``response.usage`` (Call 209)."""
    if last_delta_usage is None:
        return
    final_usage = getattr(response, "usage", None)
    if final_usage is None:
        try:
            setattr(response, "usage", last_delta_usage)
        except Exception as exc:
            logger.warning("llm_stream_usage_carry_failed key=usage err=%s", type(exc).__name__)
        return
    extra_items: dict[str, Any] = {}
    if isinstance(last_delta_usage, dict):
        extra_items.update(last_delta_usage)
    else:
        model_extra = getattr(last_delta_usage, "model_extra", None)
        if isinstance(model_extra, dict):
            extra_items.update(model_extra)
        iterations = getattr(last_delta_usage, "iterations", None)
        if iterations is not None:
            extra_items["iterations"] = iterations
    for key, val in extra_items.items():
        if val is None:
            continue
        if isinstance(final_usage, dict):
            if key == "iterations" or final_usage.get(key) is None:
                final_usage[key] = val
        elif key == "iterations" or getattr(final_usage, key, None) is None:
            try:
                setattr(final_usage, key, val)
            except Exception as exc:
                logger.warning("llm_stream_usage_carry_failed key=%s err=%s", key, type(exc).__name__)


def complete_chat_detailed(
    task: str,
    client: Any,
    *,
    messages: list,
    max_output_tokens: int,
    temperature: float,
    max_retries: int = DEFAULT_MAX_RETRIES,
    job_budget: Optional[JobBudget] = None,
    today: Optional[date] = None,
    stream: bool = False,
    model_override: Optional[str] = None,
    effort_override: Any = _UNSET,
    **extra: Any,
) -> ChatResult:
    """Send one Chat Completions request for ``task`` under every bound above.

    ``extra`` carries the call site's remaining arguments (``response_format``).
    Raises ``UnsupportedModelError`` for an unregistered task or unpriced model,
    ``LLMCallRefused`` when a bound refuses, and the SDK's error after the last
    retry.
    """
    # Refuse an unregistered task or unpriced model before waiting for a slot.
    # The request is built again per attempt below, on that attempt's day.
    _call_upper_bound_usd(
        chat_request_kwargs(
            task,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
            today=today,
            model_override=model_override,
            effort_override=effort_override,
        )["model"],
        messages,
        max_output_tokens,
        extra,
    )
    cap = daily_budget_micros_for_task(task)
    retries = max(0, min(int(max_retries), MAX_RETRIES_CEILING))
    status_errors, transport_errors = _provider_errors()

    slots = _get_slots()
    if not slots.acquire(timeout=CONCURRENCY_WAIT_S):
        raise LLMConcurrencyExhausted(f"LLM task {task}: no free slot in {CONCURRENCY_WAIT_S}s")
    try:
        attempt = 0
        while True:
            # CERT-4127: the day is read per attempt, AFTER the slot wait and any
            # backoff, so a retry past midnight books today's budget. A hold
            # keeps the day it booked, so its settlement lands where it was taken.
            day = today or _utc_now().date()
            request = chat_request_kwargs(
                task,
                max_output_tokens=max_output_tokens,
                temperature=temperature,
                today=day,
                model_override=model_override,
                effort_override=effort_override,
            )
            model = request["model"]
            provider = MODELS[model].provider
            reservation = _to_micros(_call_upper_bound_usd(model, messages, max_output_tokens, extra))
            hold = _reserve(task, reservation, cap, job_budget, day.isoformat())
            try:
                if provider == "anthropic":
                    anth_payload = _anthropic_payload(request, messages, extra)
                    use_stream = stream and hasattr(client.messages, "stream")
                    target_fn = client.messages.stream if use_stream else client.messages.create
                    if (
                        "cache_control" not in anth_payload
                        and prompt_tokens_upper_bound(messages) >= _ANTHROPIC_MIN_CACHE_BYTES
                        and _client_accepts_kwarg(target_fn, "cache_control")
                    ):
                        anth_payload["cache_control"] = {"type": "ephemeral"}
                    if use_stream:
                        with client.messages.stream(**anth_payload) as msg_stream:
                            last_delta_usage = None
                            if hasattr(msg_stream, "__iter__"):
                                for event in msg_stream:
                                    if getattr(event, "type", None) == "message_delta":
                                        ev_usage = getattr(event, "usage", None)
                                        if ev_usage is not None:
                                            last_delta_usage = ev_usage
                            response = msg_stream.get_final_message()
                        _merge_stream_delta_usage(response, last_delta_usage)
                    else:
                        response = client.messages.create(**anth_payload)
                else:
                    response = client.chat.completions.create(**request, messages=messages, **extra)
            except status_errors as exc:
                soft_exc = _find_soft_time_limit(exc)
                if soft_exc is not None:
                    hold.keep()  # interrupted locally by Celery soft limit: cost unknown, never retry
                    raise soft_exc from exc
                hold.settle(0)  # the provider answered with an error: nothing was generated
                status = getattr(exc, "status_code", None)
                if attempt >= retries or not (status in _RETRYABLE_STATUS or (status or 0) >= 500):
                    raise
                delay = _retry_delay(attempt, exc)
            except transport_errors as exc:
                hold.keep()  # timed out or dropped: the provider may have finished it
                soft_exc = _find_soft_time_limit(exc)
                if soft_exc is not None:
                    raise soft_exc from exc
                if attempt >= retries:
                    raise
                delay = _retry_delay(attempt, exc)
            except BaseException:
                hold.keep()  # cancelled, killed or failed locally: cost unknown
                raise
            else:
                advisor_model, _, _ = _extract_advisor_tool_spec(extra)
                cost = estimate_cost_usd(
                    model, getattr(response, "usage", None), advisor_model=advisor_model
                )
                if cost is None:
                    hold.keep()
                else:
                    hold.settle(_to_micros(cost))
                return ChatResult(response=response, model=model, cost_usd=cost)
            logger.info("LLM task %s attempt %d failed; retrying in %.2fs", task, attempt + 1, delay)
            _sleep(delay)
            attempt += 1
    finally:
        slots.release()


def stop_reason(response: Any) -> Optional[str]:
    """Why the reply ended, when it ended for any stated reason but the model finishing it."""
    reason = getattr(response.choices[0], "finish_reason", None)
    return reason if isinstance(reason, str) and reason != "stop" else None


def finished_text(response: Any) -> Optional[str]:
    """A chat-completions reply's text when the model finished its answer, else ``None`` (#11042).

    A reply that ended at the token limit, at a content filter or in a tool call is
    not the answer the call site asked for, however whole it looks: a sentence can
    end on a full stop and a JSON object can close, one clause or one field short.
    The stop reason says so; the shape of the text cannot. A reply that states no
    reason (an older stand-in, an SDK object without the field) is read as finished.
    """
    if stop_reason(response) is not None:
        return None
    content = getattr(response.choices[0].message, "content", None)
    return content if isinstance(content, str) else None


def complete_chat(task: str, client: Any, **kwargs: Any) -> Any:
    """``complete_chat_detailed`` returning only the SDK response."""
    return complete_chat_detailed(task, client, **kwargs).response


__all__ = [
    "CARD_WRITER_BUDGET_ENV",
    "CARD_WRITER_BUDGET_TASKS",
    "DEFAULT_CARD_WRITER_DAILY_BUDGET_USD",
    "ChatResult",
    "JobBudget",
    "LLMBudgetExceeded",
    "LLMBudgetUnavailable",
    "LLMCallRefused",
    "LLMConcurrencyExhausted",
    "MemoryBudgetLedger",
    "RedisBudgetLedger",
    "budget_pool_for_task",
    "card_writer_daily_budget_micros",
    "complete_chat",
    "complete_chat_detailed",
    "daily_budget_micros",
    "daily_budget_micros_for_task",
    "set_ledger",
]
