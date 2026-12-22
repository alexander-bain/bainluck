"""Cloud-ready async Gemini adapter with hard SQLite spend caps & repeatability gates.

Designed for Astra 6.3's cloud environment (reads ``GEMINI_API_KEY_RESEARCH`` or
``GEMINI_API_KEY`` from env; zero hardcoded secrets; zero network calls on import
or in unit tests). Supports ``httpx.AsyncClient`` / ``transport`` injection for
100% offline verification.

Hard budget enforcement:
  - Atomic SQLite ``spend_ledger`` reservation BEFORE every HTTP request.
  - Defaults: ``per_run_cap_usd=5.0`` and ``daily_cap_usd=10.0``.
  - Raises ``SpendCapExceeded`` immediately when either cap would be breached.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import sqlite3
import struct
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

try:
    import httpx  # type: ignore
except Exception:  # pragma: no cover
    httpx = None  # type: ignore

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
MICROS_PER_USD = 1_000_000

# Conservative USD pricing per 1M tokens (used for hard reservation & settlement)
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-embedding-001": (0.15, 0.0),
    "text-embedding-004": (0.15, 0.0),
    "gemini-decision-2": (0.50, 2.00),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-3.5-flash": (0.30, 2.50),
    "gemini-3.5-flash-lite": (0.15, 0.60),
    "gemini-3.1-flash-lite": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
    "default": (1.00, 4.00),
}

FRAME_FIELDS: tuple[str, ...] = (
    "primary_entity",
    "primary_entity_type",
    "secondary_entity",
    "geo_anchor",
    "geo_state",
    "life_domain",
    "predicate_family",
    "polarity",
    "salient_number",
    "salient_unit",
    "horizon_bucket",
    "is_arbitrary_line_0_4",
    "familiarity_0_4",
    "vivid_scene_0_4",
    "turning_point_0_4",
    "opposing_reasons_0_4",
    "rooting_interest_0_4",
    "unaided_prior_pct",
)

ORDINAL_0_4_FIELDS: tuple[str, ...] = (
    "is_arbitrary_line_0_4",
    "familiarity_0_4",
    "vivid_scene_0_4",
    "turning_point_0_4",
    "opposing_reasons_0_4",
    "rooting_interest_0_4",
)


class SpendCapExceeded(RuntimeError):
    """Raised BEFORE making an HTTP request when run or daily USD cap is hit."""


class GeminiAdapterError(RuntimeError):
    """Raised on API protocol failures or malformed structured responses."""


# ---------------------------------------------------------------------------
# Embedding packing helpers (pure stdlib; works without numpy)
# ---------------------------------------------------------------------------


def pack_embedding_f32(vec: Sequence[float], *, normalize: bool = True) -> bytes:
    """Pack a float vector into L2-normalized little-endian float32 ``bytes``."""
    vals = [float(x) for x in vec]
    if normalize and vals:
        norm = math.sqrt(sum(x * x for x in vals))
        if norm > 0.0:
            vals = [x / norm for x in vals]
    return struct.pack(f"<{len(vals)}f", *vals)


def unpack_embedding_f32(blob: bytes | memoryview) -> list[float]:
    """Unpack little-endian float32 ``bytes`` back into a Python list of floats."""
    raw = bytes(blob)
    if len(raw) % 4 != 0:
        raise ValueError(f"Invalid float32 blob length: {len(raw)}")
    dim = len(raw) // 4
    return list(struct.unpack(f"<{dim}f", raw))


# ---------------------------------------------------------------------------
# SQLite spend ledger
# ---------------------------------------------------------------------------


def _utc_day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _estimate_micros(model: str, input_tokens: int, output_tokens: int) -> int:
    in_rate, out_rate = _MODEL_PRICING_PER_1M.get(model, _MODEL_PRICING_PER_1M["default"])
    usd = (max(0, input_tokens) * in_rate + max(0, output_tokens) * out_rate) / 1_000_000.0
    return max(1, int(math.ceil(usd * MICROS_PER_USD)))


class SpendLedger:
    """Atomic SQLite spend ledger enforcing per-run and daily USD hard caps."""

    def __init__(
        self,
        db_path_or_conn: Path | str | sqlite3.Connection,
        *,
        per_run_cap_usd: float = 5.0,
        daily_cap_usd: float = 10.0,
    ) -> None:
        self.per_run_cap_micros = int(round(per_run_cap_usd * MICROS_PER_USD))
        self.daily_cap_micros = int(round(daily_cap_usd * MICROS_PER_USD))
        self._owns_conn = not isinstance(db_path_or_conn, sqlite3.Connection)
        if self._owns_conn:
            p = Path(db_path_or_conn)
            p.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(p), isolation_level=None)
        else:
            self._conn = db_path_or_conn
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS spend_ledger (
                call_id TEXT PRIMARY KEY,
                day_utc TEXT NOT NULL,
                task TEXT NOT NULL,
                model TEXT NOT NULL,
                reserved_micros INTEGER NOT NULL,
                charged_micros INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        self._run_committed_micros = 0
        self._run_open_reservations: dict[str, int] = {}

    def close(self) -> None:
        if self._owns_conn:
            self._conn.close()

    def _run_total_micros(self) -> int:
        return self._run_committed_micros + sum(self._run_open_reservations.values())

    def day_total_micros(self, day_utc: str | None = None) -> int:
        day = day_utc or _utc_day()
        row = self._conn.execute(
            """
            SELECT COALESCE(SUM(
                CASE
                    WHEN status = 'settled' THEN charged_micros
                    WHEN status = 'reserved' THEN reserved_micros
                    ELSE 0
                END
            ), 0)
            FROM spend_ledger
            WHERE day_utc = ?
            """,
            (day,),
        ).fetchone()
        return int(row[0] if row and row[0] is not None else 0)

    def reserve(self, task: str, model: str, reserved_micros: int) -> str:
        """Atomically reserve budget before an HTTP call, or raise ``SpendCapExceeded``."""
        reserve_amt = max(1, int(reserved_micros))
        day = _utc_day()
        call_id = f"{task}:{uuid.uuid4().hex}"

        self._conn.execute("BEGIN IMMEDIATE")
        try:
            row = self._conn.execute(
                """
                SELECT COALESCE(SUM(
                    CASE
                        WHEN status = 'settled' THEN charged_micros
                        WHEN status = 'reserved' THEN reserved_micros
                        ELSE 0
                    END
                ), 0)
                FROM spend_ledger
                WHERE day_utc = ?
                """,
                (day,),
            ).fetchone()
            day_used = int(row[0] if row and row[0] is not None else 0)
            run_used = self._run_total_micros()

            if run_used + reserve_amt > self.per_run_cap_micros:
                self._conn.execute("ROLLBACK")
                raise SpendCapExceeded(
                    f"Per-run cap exceeded: used=${run_used/MICROS_PER_USD:.4f} + "
                    f"reserve=${reserve_amt/MICROS_PER_USD:.4f} > "
                    f"cap=${self.per_run_cap_micros/MICROS_PER_USD:.2f}"
                )
            if day_used + reserve_amt > self.daily_cap_micros:
                self._conn.execute("ROLLBACK")
                raise SpendCapExceeded(
                    f"Daily cap exceeded ({day}): used=${day_used/MICROS_PER_USD:.4f} + "
                    f"reserve=${reserve_amt/MICROS_PER_USD:.4f} > "
                    f"cap=${self.daily_cap_micros/MICROS_PER_USD:.2f}"
                )
            self._conn.execute(
                """
                INSERT INTO spend_ledger(
                    call_id, day_utc, task, model, reserved_micros, charged_micros, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, 0, 'reserved', ?)
                """,
                (call_id, day, task, model, reserve_amt, _utc_iso()),
            )
            self._conn.execute("COMMIT")
            self._run_open_reservations[call_id] = reserve_amt
            return call_id
        except Exception:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise

    def settle(self, call_id: str, charged_micros: int) -> None:
        amt = max(0, int(charged_micros))
        self._conn.execute(
            "UPDATE spend_ledger SET status='settled', charged_micros=? WHERE call_id=?",
            (amt, call_id),
        )
        self._conn.commit()
        self._run_open_reservations.pop(call_id, None)
        self._run_committed_micros += amt

    def fail(self, call_id: str) -> None:
        self._conn.execute(
            "UPDATE spend_ledger SET status='failed', charged_micros=0 WHERE call_id=?",
            (call_id,),
        )
        self._conn.commit()
        self._run_open_reservations.pop(call_id, None)


# ---------------------------------------------------------------------------
# Repeatability statistics (pure Python, zero network)
# ---------------------------------------------------------------------------


def _average_ranks(vals: Sequence[float]) -> list[float]:
    n = len(vals)
    indexed = sorted(enumerate(vals), key=lambda kv: kv[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg = 0.5 * (i + j) + 1.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg
        i = j + 1
    return ranks


def _spearman_rho(a: Sequence[float], b: Sequence[float]) -> float | None:
    if len(a) != len(b) or len(a) < 3:
        return None
    ra = _average_ranks(a)
    rb = _average_ranks(b)
    ma = sum(ra) / len(ra)
    mb = sum(rb) / len(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = math.sqrt(sum((x - ma) ** 2 for x in ra))
    vb = math.sqrt(sum((y - mb) ** 2 for y in rb))
    if va == 0.0 or vb == 0.0:
        return None
    return float(cov / (va * vb))


def _quadratic_weighted_kappa(
    a: Sequence[int],
    b: Sequence[int],
    *,
    min_rating: int = 0,
    max_rating: int = 4,
) -> float | None:
    """Quadratic Weighted Kappa (QWK) for ordinal ``0-4`` ratings."""
    n = len(a)
    if n == 0 or len(b) != n:
        return None
    k = max_rating - min_rating + 1
    obs = [[0.0] * k for _ in range(k)]
    hist_a = [0.0] * k
    hist_b = [0.0] * k
    for x, y in zip(a, b):
        ix = max(0, min(k - 1, int(x) - min_rating))
        iy = max(0, min(k - 1, int(y) - min_rating))
        obs[ix][iy] += 1.0
        hist_a[ix] += 1.0
        hist_b[iy] += 1.0
    denom_sq = float((k - 1) ** 2) if k > 1 else 1.0
    num = 0.0
    den = 0.0
    for i in range(k):
        for j in range(k):
            w = ((i - j) ** 2) / denom_sq
            exp = (hist_a[i] * hist_b[j]) / float(n)
            num += w * obs[i][j]
            den += w * exp
    if den == 0.0:
        return 1.0 if num == 0.0 else 0.0
    return float(1.0 - num / den)


def verify_repeatability_200(
    pass_a: Sequence[Mapping[str, Any]],
    pass_b: Sequence[Mapping[str, Any]],
    *,
    rho_threshold: float = 0.72,
    qwk_threshold: float = 0.70,
    id_key: str = "atom_id",
) -> dict[str, Any]:
    """Verify two extraction passes using Spearman ``rho``, MAE, and QWK.

    Replaces brittle 95% exact binary agreement gates:
      - Ordinal ``0-4`` traits are admitted when ``rho >= 0.72`` and ``QWK >= 0.70``.
      - ``unaided_prior_pct`` reports Spearman ``rho`` and ``MAE`` (admitted at ``rho >= 0.72``).
    """
    map_a = {str(r[id_key]): r for r in pass_a if id_key in r}
    map_b = {str(r[id_key]): r for r in pass_b if id_key in r}
    shared_ids = sorted(set(map_a.keys()) & set(map_b.keys()))

    field_reports: dict[str, Any] = {}
    admitted: list[str] = []
    rejected: list[str] = []

    for fld in ORDINAL_0_4_FIELDS:
        va: list[float] = []
        vb: list[float] = []
        for aid in shared_ids:
            xa = map_a[aid].get(fld)
            xb = map_b[aid].get(fld)
            if xa is None or xb is None:
                continue
            try:
                va.append(float(xa))
                vb.append(float(xb))
            except (TypeError, ValueError):
                continue
        rho = _spearman_rho(va, vb)
        qwk = _quadratic_weighted_kappa(
            [int(round(x)) for x in va],
            [int(round(x)) for x in vb],
            min_rating=0,
            max_rating=4,
        )
        ok = bool(
            (rho is not None and rho >= rho_threshold)
            and (qwk is not None and qwk >= qwk_threshold)
        )
        field_reports[fld] = {
            "n_pairs": len(va),
            "spearman_rho": rho,
            "qwk": qwk,
            "mae": float(sum(abs(x - y) for x, y in zip(va, vb)) / len(va)) if va else None,
            "admitted": ok,
        }
        (admitted if ok else rejected).append(fld)

    # unaided_prior_pct
    pa_vals: list[float] = []
    pb_vals: list[float] = []
    for aid in shared_ids:
        xa = map_a[aid].get("unaided_prior_pct")
        xb = map_b[aid].get("unaided_prior_pct")
        if xa is None or xb is None:
            continue
        try:
            pa_vals.append(float(xa))
            pb_vals.append(float(xb))
        except (TypeError, ValueError):
            continue
    prior_rho = _spearman_rho(pa_vals, pb_vals)
    prior_mae = (
        float(sum(abs(x - y) for x, y in zip(pa_vals, pb_vals)) / len(pa_vals))
        if pa_vals
        else None
    )
    prior_ok = bool(prior_rho is not None and prior_rho >= rho_threshold)
    field_reports["unaided_prior_pct"] = {
        "n_pairs": len(pa_vals),
        "spearman_rho": prior_rho,
        "mae": prior_mae,
        "admitted": prior_ok,
    }
    (admitted if prior_ok else rejected).append("unaided_prior_pct")

    return {
        "n_shared": len(shared_ids),
        "thresholds": {"rho_min": rho_threshold, "qwk_min": qwk_threshold},
        "fields": field_reports,
        "admitted_fields": admitted,
        "rejected_fields": rejected,
    }


# ---------------------------------------------------------------------------
# Prompting & JSON parsing helpers
# ---------------------------------------------------------------------------

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)


def _extract_json_payload(text: str) -> Any:
    raw = text.strip()
    m = _JSON_FENCE_RE.search(raw)
    if m:
        raw = m.group(1).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Try first object or array span
        starts = [i for i in (raw.find("{"), raw.find("[")) if i >= 0]
        if not starts:
            raise
        start = min(starts)
        end = max(raw.rfind("}"), raw.rfind("]"))
        if end > start:
            return json.loads(raw[start : end + 1])
        raise


def _clamp_num(val: Any, lo: float, hi: float) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return max(lo, min(hi, f))
    except (TypeError, ValueError):
        return None


def _build_frame_prompt(atom: Mapping[str, Any]) -> str:
    title = atom.get("canonical_proposition") or atom.get("raw_title") or ""
    cat = atom.get("llm_sport_category") or atom.get("category") or ""
    rules = (atom.get("rules_text") or "")[:400]
    return (
        "Extract a structured semantic frame for this prediction market as a single JSON object. "
        "Return ONLY valid JSON with these exact keys:\n"
        "- primary_entity (string or null)\n"
        "- primary_entity_type (person|team|company|country|asset|policy|movie|show|event|other|null)\n"
        "- secondary_entity (string or null)\n"
        "- geo_anchor (city/region/country string or null)\n"
        "- geo_state (US state abbrev or null)\n"
        "- life_domain (sports|politics|economy|tech_ai|entertainment|weather|geopolitics|culture|science|other)\n"
        "- predicate_family (win|reach|exceed|below|release|announce|ban|resign|hire|count|price|award|other)\n"
        "- polarity (integer: -1 negative, 0 neutral, 1 positive)\n"
        "- salient_number (number or null)\n"
        "- salient_unit (usd|pct|games|points|degrees|seats|count|year|null)\n"
        "- horizon_bucket (days|weeks|months|this_year|next_year|multi_year|unknown)\n"
        "- is_arbitrary_line_0_4 (number 0..4; 4 = arbitrary spreadsheet threshold)\n"
        "- familiarity_0_4 (number 0..4; casual US reader name recognition)\n"
        "- vivid_scene_0_4 (number 0..4; easy to picture happening)\n"
        "- turning_point_0_4 (number 0..4; clear before/after change)\n"
        "- opposing_reasons_0_4 (number 0..4; smart people genuinely disagree)\n"
        "- rooting_interest_0_4 (number 0..4; people care who wins)\n"
        "- unaided_prior_pct (number 0..100; intuitive guess before seeing odds)\n\n"
        f"Market: {title}\n"
        f"Category: {cat}\n"
        f"Rules snippet: {rules}\n"
    )


def _validate_frame(atom_id: str, obj: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"atom_id": atom_id}
    for key in (
        "primary_entity",
        "primary_entity_type",
        "secondary_entity",
        "geo_anchor",
        "geo_state",
        "life_domain",
        "predicate_family",
        "salient_unit",
        "horizon_bucket",
    ):
        v = obj.get(key)
        out[key] = str(v).strip() if v is not None and str(v).strip() != "" else None
    pol = obj.get("polarity", 0)
    try:
        out["polarity"] = max(-1, min(1, int(round(float(pol)))))
    except (TypeError, ValueError):
        out["polarity"] = 0
    snum = obj.get("salient_number")
    try:
        out["salient_number"] = float(snum) if snum is not None else None
    except (TypeError, ValueError):
        out["salient_number"] = None
    for fld in ORDINAL_0_4_FIELDS:
        out[fld] = _clamp_num(obj.get(fld), 0.0, 4.0)
    out["unaided_prior_pct"] = _clamp_num(obj.get("unaided_prior_pct"), 0.0, 100.0)
    return out


def _build_combo_verify_prompt(combo: Mapping[str, Any]) -> str:
    titles = combo.get("titles") or []
    probs = combo.get("probabilities") or []
    prompt = combo.get("prompt") or combo.get("headline") or ""
    bridge = combo.get("bridge_reason") or ""
    lines = [f"  {i+1}. {t} ({float(probs[i])*100:.1f}%)" if i < len(probs) else f"  {i+1}. {t}" for i, t in enumerate(titles)]
    return (
        "Audit this proposed prediction-market combination for factual validity and editorial quality. "
        "Return ONLY valid JSON with these exact keys:\n"
        "- truth_valid (boolean: false if ingredients are falsely linked, mismatched entities, or nonsensical)\n"
        "- false_link_reason (string or null)\n"
        "- connection_snap (number 0..4; how immediately satisfying the link is)\n"
        "- humor_or_irony (number 0..4; witty/ironic contrast)\n"
        "- emergent_lift (number 0..4; how much better together than separately)\n"
        "- playability (number 0..4; fun to answer and share)\n\n"
        f"Combination prompt: {prompt}\n"
        f"Bridge claim: {bridge}\n"
        "Ingredients:\n" + "\n".join(lines) + "\n"
    )


def _validate_combo_verdict(combo_id: str, obj: Mapping[str, Any]) -> dict[str, Any]:
    tv = obj.get("truth_valid")
    truth_valid = bool(tv) if isinstance(tv, bool) else str(tv).strip().lower() in {"true", "1", "yes"}
    reason = obj.get("false_link_reason")
    return {
        "combo_id": combo_id,
        "truth_valid": truth_valid,
        "false_link_reason": (str(reason).strip() if reason else None),
        "connection_snap": _clamp_num(obj.get("connection_snap"), 0.0, 4.0),
        "humor_or_irony": _clamp_num(obj.get("humor_or_irony"), 0.0, 4.0),
        "emergent_lift": _clamp_num(obj.get("emergent_lift"), 0.0, 4.0),
        "playability": _clamp_num(obj.get("playability"), 0.0, 4.0),
    }


# ---------------------------------------------------------------------------
# Async Gemini REST Client
# ---------------------------------------------------------------------------


class GeminiAdapter:
    """Async ``httpx`` Gemini adapter with hard SQLite ``spend_ledger`` guards."""

    def __init__(
        self,
        ledger: SpendLedger,
        *,
        api_key: str | None = None,
        base_url: str = GEMINI_API_BASE,
        client: Any | None = None,
        transport: Any | None = None,
        timeout_seconds: float = 60.0,
        max_retries: int = 5,
    ) -> None:
        self.ledger = ledger
        self.api_key = (
            api_key
            if api_key is not None
            else (os.environ.get("GEMINI_API_KEY_RESEARCH") or os.environ.get("GEMINI_API_KEY") or "")
        )
        self.base_url = base_url.rstrip("/")
        self._external_client = client
        self._transport = transport
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

    def _make_client(self) -> Any:
        if httpx is None:
            raise GeminiAdapterError("httpx is required for GeminiAdapter HTTP calls")
        if self._external_client is not None:
            return self._external_client
        return httpx.AsyncClient(transport=self._transport, timeout=self.timeout_seconds)

    def _require_key(self) -> str:
        if not self.api_key:
            raise GeminiAdapterError("Missing GEMINI_API_KEY_RESEARCH / GEMINI_API_KEY")
        return self.api_key

    async def _post_json(
        self,
        *,
        url: str,
        payload: dict[str, Any],
        task: str,
        model: str,
        est_input_tokens: int,
        est_output_tokens: int,
    ) -> dict[str, Any]:
        api_key = self._require_key()
        reserved = _estimate_micros(model, est_input_tokens, est_output_tokens)
        # Hard cap check happens BEFORE any HTTP request!
        call_id = self.ledger.reserve(task=task, model=model, reserved_micros=reserved)

        owns_client = self._external_client is None
        client = self._make_client()
        try:
            last_err: Exception | None = None
            for attempt in range(self.max_retries + 1):
                try:
                    resp = await client.post(
                        url,
                        json=payload,
                        headers={
                            "Content-Type": "application/json",
                            "x-goog-api-key": api_key,
                        },
                    )
                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                        retry_hdr = resp.headers.get("Retry-After")
                        wait_s = 1.5 * (2**attempt)
                        if retry_hdr:
                            try:
                                wait_s = max(wait_s, min(30.0, float(retry_hdr)))
                            except ValueError:
                                pass
                        # Deterministic small jitter keyed by call_id + attempt
                        jitter = ((hash(f"{call_id}:{attempt}") % 100) / 100.0) * 0.6
                        await asyncio.sleep(min(30.0, wait_s + jitter))
                        continue
                    resp.raise_for_status()
                    data = resp.json()
                    usage = data.get("usageMetadata") or {}
                    in_tok = int(usage.get("promptTokenCount") or est_input_tokens)
                    out_tok = int(usage.get("candidatesTokenCount") or est_output_tokens)
                    actual_micros = _estimate_micros(model, in_tok, out_tok)
                    self.ledger.settle(call_id, actual_micros)
                    return data
                except Exception as exc:
                    last_err = exc
                    if attempt >= self.max_retries:
                        break
                    await asyncio.sleep(min(20.0, 1.0 * (2**attempt)))
            self.ledger.fail(call_id)
            raise GeminiAdapterError(f"Gemini call failed ({task}/{model}): {last_err}") from last_err
        finally:
            if owns_client:
                await client.aclose()

    async def embed_atoms_batch(
        self,
        texts: Sequence[str],
        *,
        model: str = "gemini-embedding-001",
        output_dim: int = 768,
        batch_size: int = 64,
    ) -> list[bytes]:
        """Embed texts via ``batchEmbedContents`` and return L2-normalized float32 blobs."""
        if not texts:
            return []
        url = f"{self.base_url}/models/{model}:batchEmbedContents"
        out: list[bytes] = []
        for start in range(0, len(texts), batch_size):
            chunk = texts[start : start + batch_size]
            est_in = sum(max(4, len(t) // 4 + 2) for t in chunk)
            payload = {
                "requests": [
                    {
                        "model": f"models/{model}",
                        "content": {"parts": [{"text": t}]},
                        "outputDimensionality": output_dim,
                    }
                    for t in chunk
                ]
            }
            data = await self._post_json(
                url=url,
                payload=payload,
                task="embed_atoms_batch",
                model=model,
                est_input_tokens=est_in,
                est_output_tokens=0,
            )
            embeddings = data.get("embeddings") or []
            if len(embeddings) != len(chunk):
                raise GeminiAdapterError(
                    f"Expected {len(chunk)} embeddings, got {len(embeddings)}"
                )
            for emb in embeddings:
                vals = emb.get("values") or []
                out.append(pack_embedding_f32(vals, normalize=True))
        return out

    async def _generate_json(
        self,
        *,
        prompt: str,
        task: str,
        model: str,
        est_output_tokens: int = 320,
    ) -> Any:
        url = f"{self.base_url}/models/{model}:generateContent"
        est_in = max(20, len(prompt) // 4 + 16)
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
            },
        }
        data = await self._post_json(
            url=url,
            payload=payload,
            task=task,
            model=model,
            est_input_tokens=est_in,
            est_output_tokens=est_output_tokens,
        )
        candidates = data.get("candidates") or []
        if not candidates:
            raise GeminiAdapterError("No candidates returned by Gemini")
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        text = "".join(str(p.get("text") or "") for p in parts)
        if not text.strip():
            raise GeminiAdapterError("Empty text in Gemini candidate")
        return _extract_json_payload(text)

    async def extract_atom_frames_batch(
        self,
        atoms: Sequence[Mapping[str, Any]],
        *,
        model: str = "gemini-decision-2",
        concurrency: int = 4,
    ) -> list[dict[str, Any]]:
        """Extract 18-field structured semantic frames for a batch of market atoms."""
        if not atoms:
            return []
        sem = asyncio.Semaphore(max(1, concurrency))

        async def _one(atom: Mapping[str, Any]) -> dict[str, Any]:
            aid = str(atom.get("atom_id") or "")
            prompt = _build_frame_prompt(atom)
            async with sem:
                parsed = await self._generate_json(
                    prompt=prompt,
                    task="extract_atom_frame",
                    model=model,
                    est_output_tokens=280,
                )
            if not isinstance(parsed, Mapping):
                raise GeminiAdapterError(f"Expected JSON object frame for {aid}")
            return _validate_frame(aid, parsed)

        return list(await asyncio.gather(*(_one(a) for a in atoms)))

    async def verify_shortlist_combinations(
        self,
        combos: Sequence[Mapping[str, Any]],
        *,
        model: str = "gemini-decision-2",
        concurrency: int = 4,
    ) -> list[dict[str, Any]]:
        """Tier-2 factual-link veto + anchored 0-4 rubric scoring for combos."""
        if not combos:
            return []
        sem = asyncio.Semaphore(max(1, concurrency))

        async def _one(combo: Mapping[str, Any]) -> dict[str, Any]:
            cid = str(combo.get("combo_id") or "")
            prompt = _build_combo_verify_prompt(combo)
            async with sem:
                parsed = await self._generate_json(
                    prompt=prompt,
                    task="verify_shortlist_combo",
                    model=model,
                    est_output_tokens=180,
                )
            if not isinstance(parsed, Mapping):
                raise GeminiAdapterError(f"Expected JSON object verdict for {cid}")
            return _validate_combo_verdict(cid, parsed)

        return list(await asyncio.gather(*(_one(c) for c in combos)))


__all__ = [
    "FRAME_FIELDS",
    "GEMINI_API_BASE",
    "GeminiAdapter",
    "GeminiAdapterError",
    "ORDINAL_0_4_FIELDS",
    "SpendCapExceeded",
    "SpendLedger",
    "pack_embedding_f32",
    "unpack_embedding_f32",
    "verify_repeatability_200",
]
