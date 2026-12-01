#!/usr/bin/env python3
"""R2 / #307: Gemini closed-set root-cause ranking → docs/eval-topk.{json,md}.

Leak-proof: prompts carry sanitized symptom/telemetry snapshots only.
GroundTruth / match_spec / expected_hypothesis_class / injector ids are never
prompted. Scoring compares the model ranking to the scenario catalog key offline.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_ORDER = (
    "bad-deployment",
    "dependency-timeout",
    "db-exhaustion",
    "memory-leak",
    "cpu-exhaustion",
    "queue-backlog",
    "bad-config",
    "cascading-failure",
)
TOP_K = 3
OUT_JSON = ROOT / "docs" / "eval-topk.json"
OUT_MD = ROOT / "docs" / "eval-topk.md"
PROMPT_VERSION = "topk-rca.v2"

# Fields that must never appear in the model-facing snapshot / prompt text.
_FORBIDDEN_PROMPT_MARKERS = (
    "ground_truth",
    "match_spec",
    "answer_payload",
    "answer_key",
    "actual_root_cause",
    "expected_hypothesis_class",
    "injector_id",
    "ground_truth_key",
    "eval.ground_truth",
)

# Fair closed-set semantics (Pass D / #316): what each label *means* as a hypothesis.
# Never states which scenario is active.
CANDIDATE_GLOSSARY: dict[str, str] = {
    "bad_deploy": "Recent deploy to the failing service caused the regression.",
    "dependency_timeout": "Upstream/dependency latency or timeouts are the lasting cause.",
    "db_exhaustion": "Datastore / inventory capacity exhausted (inflight or 503 saturation).",
    "memory_leak": "Memory allocation is growing over time on a service (trend, not a one-shot MB reading).",
    "cpu_exhaustion": "CPU burn / compute saturation on a service.",
    "queue_backlog": "Message/queue delay is the primary bottleneck.",
    "bad_config": "Auth/session or config misconfiguration (e.g. elevated 401s).",
    "cascading_failure": "Multiple services failing together; failure propagates across the stack.",
    "innocent_deploy": (
        "A recent deploy exists but is unrelated; the true fault matches a non-deploy "
        "mechanism on a different service than the deploy target."
    ),
    "delayed_deploy": (
        "Deploy landed earlier; symptoms appear only after a warm-up / delayed window."
    ),
    "canary_partial": (
        "Only a canary/partial replica fraction is bad, so error rates stay modest."
    ),
    "rollback_ineffective": (
        "A rollback already happened (or would not help); lasting dependency latency remains."
    ),
    "red_herring": (
        "A loud secondary alert is a decoy; a quieter primary misconfig is the real cause."
    ),
}


class RankResponse(BaseModel):
    """Structured ranking — closed-set hypothesis / fault keys, best first."""

    ranked_causes: list[str] = Field(min_length=1)
    rationale: str = ""


def _norm_cause(s: str) -> str:
    return s.strip().lower().replace("-", "_").replace(" ", "_")


def normalize_closed_ranking(
    ranked: list[str],
    candidates: list[str],
) -> tuple[list[str] | None, str | None]:
    """Require a full permutation of candidates. Returns (ranked, error)."""
    cand = [_norm_cause(c) for c in candidates]
    cand_set = set(cand)
    filtered: list[str] = []
    seen: set[str] = set()
    for item in ranked:
        n = _norm_cause(str(item))
        if n in cand_set and n not in seen:
            filtered.append(n)
            seen.add(n)
    if len(filtered) != len(cand) or set(filtered) != cand_set:
        missing = sorted(cand_set - set(filtered))
        return None, f"incomplete_permutation missing={missing}"
    return filtered, None


def glossary_for_candidates(candidates: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for c in candidates:
        key = _norm_cause(c)
        if key in CANDIDATE_GLOSSARY:
            out[key] = CANDIDATE_GLOSSARY[key]
        else:
            out[key] = f"Hypothesis class labeled {key}."
    return out


def _python() -> str:
    venv = ROOT / ".venv" / "bin" / "python"
    return str(venv) if venv.is_file() else sys.executable


def _git_sha() -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else "unknown"


def load_dotenv(path: Path | None = None) -> dict[str, str]:
    """Parse ``.env``; later duplicate keys win (matches common shell sourcing)."""
    env_path = path or (ROOT / ".env")
    loaded: dict[str, str] = {}
    if not env_path.is_file():
        return loaded
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip("'").strip('"')
        # Drop inline comments for unquoted values.
        if " #" in val and not (val.startswith('"') or val.startswith("'")):
            val = val.split(" #", 1)[0].rstrip()
        if key:
            loaded[key] = val
    return loaded


def apply_dotenv_for_llm() -> None:
    """Load LLM settings from ``.env`` (later duplicate keys win).

    Process env wins over ``.env`` when already set (so ``LLM_MODEL=… make …``
    still works). Does **not** silently remap model ids — fix ``.env`` instead.
    """
    loaded = load_dotenv()
    for key in (
        "LLM_PROVIDER",
        "LLM_MODEL",
        "LLM_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "LLM_BASE_URL",
        "LLM_TEMPERATURE",
    ):
        if key in os.environ and os.environ.get(key):
            continue
        if key in loaded and loaded[key]:
            os.environ[key] = loaded[key]
    model = (os.environ.get("LLM_MODEL") or "").strip()
    if not model or " " in model or model.lower() in {"fake-test", "default gemini api key"}:
        raise RuntimeError(
            "LLM_MODEL must be a real Gemini model id in .env "
            "(e.g. gemini-3.1-flash-lite-preview), not a placeholder"
        )
    provider = (os.environ.get("LLM_PROVIDER") or "").strip().lower()
    if provider in {"", "fake", "test", "none"}:
        raise RuntimeError(
            "LLM_PROVIDER must be gemini for live top-k runs; "
            "set LLM_PROVIDER=gemini in .env"
        )


def assert_snapshot_leak_free(snapshot: dict[str, Any], prompt_text: str) -> None:
    blob = json.dumps(snapshot, sort_keys=True) + "\n" + prompt_text
    lower = blob.lower()
    for marker in _FORBIDDEN_PROMPT_MARKERS:
        if marker.lower() in lower:
            raise AssertionError(f"GT/leak marker {marker!r} present in prompt material")


def build_sanitized_snapshot(definition: Any, catalog: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Telemetry-style snapshot: symptoms + observed effects. No GT fields."""
    injector = definition.injector_id
    plan = catalog.get(injector) or []
    observed: list[dict[str, Any]] = []
    for step in plan:
        service = str(step.get("service") or "")
        effects = dict(step.get("effects") or {})
        # Strip any accidental answer-key fields from effects.
        for bad in (
            "root_cause",
            "ground_truth",
            "answer_key",
            "actual_root_cause",
            "hypothesis_class",
        ):
            effects.pop(bad, None)
        observed.append({"service": service, "signals": effects})

    change_events: list[dict[str, Any]] = []
    change_feed: dict[str, list[dict[str, Any]]] = {}
    try:
        from faults.catalog import CHANGE_FEED as _CF

        change_feed = _CF
    except Exception:
        change_feed = {}
    feed = change_feed.get(injector)
    if feed:
        change_events = [dict(ev) for ev in feed]
    elif definition.seed_change_type:
        change_events.append(
            {
                "type": str(definition.seed_change_type),
                "note": "recent change observed in change feed",
            }
        )
    return {
        "incident_summary": "Users report elevated errors / latency in the commerce stack.",
        "symptom_services": list(definition.symptom_services),
        "observed_service_signals": observed,
        "change_events": change_events,
        "candidate_causes": [],  # filled by caller with closed set
    }


def score_topk(
    ranked: list[str],
    *,
    true_cause: str,
    k: int = TOP_K,
) -> dict[str, Any]:
    """Offline top-k hit against the true scenario catalog key."""
    normalized = [str(x).strip() for x in ranked if str(x).strip()]
    # Allow hyphen/underscore swaps from the model.
    def _norm(s: str) -> str:
        return s.strip().lower().replace("-", "_").replace(" ", "_")

    true_n = _norm(true_cause)
    ranked_n = [_norm(x) for x in normalized]
    hit_at: int | None = None
    for i, item in enumerate(ranked_n, start=1):
        if item == true_n:
            hit_at = i
            break
    top = ranked_n[:k]
    return {
        "true_cause": true_cause,
        "ranked_causes": normalized,
        "k": k,
        "hit": hit_at is not None and hit_at <= k,
        "rank": hit_at,
        "top_k": top,
    }


def build_prompt(snapshot: dict[str, Any], candidates: list[str]) -> tuple[str, str]:
    snap = dict(snapshot)
    cand = [_norm_cause(c) for c in candidates]
    snap["candidate_causes"] = list(cand)
    glossary = glossary_for_candidates(cand)
    user = (
        "You are ranking root-cause hypotheses for an injected-fault incident.\n"
        "Use only the telemetry snapshot and the candidate glossary.\n"
        "Do not invent services or signals.\n"
        "Return JSON with ranked_causes: an ordered list (best first) that is a "
        "FULL permutation of every key in candidate_causes (no omissions), plus a "
        "short rationale.\n\n"
        "Ranking rules:\n"
        "- Loud alert ≠ causal; prefer the service/mechanism that explains lasting symptoms.\n"
        "- Before blaming bad_deploy, check whether change_events.target_service matches "
        "the primary failing service; a deploy to a different service may be unrelated "
        "(innocent_deploy).\n"
        "- Rising alloc_mb_series / positive alloc_trend_mb_per_min ⇒ prefer memory_leak; "
        "do not dismiss a leak because absolute alloc_mb looks small.\n"
        "- If a ROLLBACK already appears and latency remains high, prefer "
        "rollback_ineffective / dependency_timeout over bad_deploy.\n"
        "- Modest error_rate with canary_percent set ⇒ consider canary_partial.\n"
        "- Older deploy age_minutes with gradual ramp ⇒ consider delayed_deploy.\n"
        "- Page-severity queue noise with quieter 401s elsewhere ⇒ consider red_herring.\n\n"
        f"CANDIDATE_GLOSSARY:\n{json.dumps(glossary, indent=2, sort_keys=True)}\n\n"
        f"SNAPSHOT:\n{json.dumps(snap, indent=2, sort_keys=True)}\n"
    )
    system = (
        "Closed-set root-cause ranking (topk-rca.v2). Output JSON only. "
        "ranked_causes MUST list every candidate_causes key exactly once, best first."
    )
    assert_snapshot_leak_free(snap, system + "\n" + user)
    assert_snapshot_leak_free({"glossary": glossary}, system + "\n" + user)
    return system, user


def _ensure_sys_path() -> None:
    for part in (
        ROOT / "adapters",
        ROOT / "scenario_runner",
        ROOT / "simulation",
        ROOT / "shared",
    ):
        s = str(part)
        if s not in sys.path:
            sys.path.insert(0, s)


def run_one(
    name: str,
    *,
    candidates: list[str],
    provider: Any,
) -> dict[str, Any]:
    from faults.catalog import CATALOG
    from incidentpilot_adapters.llm.protocol import LLMMessage, LLMRequest
    from incidentpilot_adapters.llm.validate import (
        StructuredOutputError,
        complete_structured,
    )
    from incidentpilot_scenario_runner.definitions import resolve_scenario_name

    definition = resolve_scenario_name(name)
    snapshot = build_sanitized_snapshot(definition, CATALOG)
    system, user = build_prompt(snapshot, candidates)
    request = LLMRequest(
        purpose="topk_rca_rank",
        messages=[
            LLMMessage(role="system", content=system),
            LLMMessage(role="user", content=user),
        ],
        response_model=RankResponse,
        prompt_version=PROMPT_VERSION,
    )
    validated = None
    last_err: str | None = None
    filtered: list[str] | None = None
    rationale = ""
    max_attempts = int(os.environ.get("LLM_RETRIES", "3"))
    for attempt in range(1, max_attempts + 1):
        try:
            validated = complete_structured(provider, request)
        except StructuredOutputError as exc:
            last_err = str(exc)[:500]
            validated = None
            break
        if validated.status == "succeeded" and validated.parsed is not None:
            parsed: RankResponse = validated.parsed  # type: ignore[assignment]
            filtered, perm_err = normalize_closed_ranking(
                list(parsed.ranked_causes), candidates
            )
            if filtered is not None:
                last_err = None
                rationale = (parsed.rationale or "")[:500]
                break
            last_err = perm_err
            # Incomplete ranking: retry (Pass D full-permutation contract).
            if attempt < max_attempts:
                time.sleep(min(15, 2**attempt))
                continue
            validated = None
            break
        err = validated.error_summary or validated.status
        last_err = err
        transient = validated.status == "timeout" or any(
            token in (err or "").lower()
            for token in ("503", "429", "high demand", "quota", "rate")
        )
        if validated.status in {"timeout", "failed"} and transient and attempt < max_attempts:
            time.sleep(min(15, 2 ** attempt))
            continue
        break
    if validated is None or filtered is None:
        return {
            "name": name,
            "scenario_key": definition.key,
            "provider": getattr(provider, "name", "unknown"),
            "model": os.environ.get("LLM_MODEL"),
            "status": "failed",
            "latency_ms": getattr(validated, "latency_ms", None) if validated else None,
            "error": last_err or "incomplete_permutation",
            "score": {
                "true_cause": definition.key,
                "ranked_causes": [],
                "k": TOP_K,
                "hit": False,
                "rank": None,
                "top_k": [],
            },
        }
    row: dict[str, Any] = {
        "name": name,
        "scenario_key": definition.key,
        "provider": validated.provider,
        "model": validated.model,
        "status": "succeeded",
        "latency_ms": validated.latency_ms,
        "error": None,
    }
    score = score_topk(filtered, true_cause=definition.key, k=TOP_K)
    row["score"] = score
    row["rationale"] = rationale
    return row


def render_md(payload: dict[str, Any]) -> str:
    totals = payload["totals"]
    lines = [
        "# Eval top-k matrix (R2 / #307)",
        "",
        f"Generated: `{payload['generated_at']}` · git `{payload['git_sha']}` · "
        f"LLM `{payload['llm_provider']}` / `{payload['llm_model']}` · k={payload['k']}",
        "",
        "Gemini closed-set ranking of injected-fault scenario keys from sanitized "
        "telemetry snapshots. GroundTruth is used **only** offline for scoring. "
        "This is separate from R1 Level-2 GroundTruth pin matrix "
        "(`docs/eval-results.md`).",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Scenarios run | **{totals['scenarios']}** |",
        f"| Top-{payload['k']} hits | **{totals['topk_hits']}/{totals['scenarios']}** |",
        f"| Misses / errors | {totals['misses']} |",
        "",
        "## Per scenario",
        "",
        "| NAME | True key | Rank | Top-k hit | Status |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in payload["rows"]:
        score = row["score"]
        rank = score.get("rank")
        rank_s = str(rank) if rank is not None else "—"
        hit = "pass" if score.get("hit") else "miss"
        lines.append(
            f"| `{row['name']}` | `{score['true_cause']}` | {rank_s} | {hit} | {row['status']} |"
        )
    lines.extend(
        [
            "",
            "## Resume-safe wording",
            "",
            f"- Ranked the true root cause in the top **{payload['k']}** for "
            f"**{totals['topk_hits']}** of **{totals['scenarios']}** injected faults "
            f"(`LLM_PROVIDER={payload['llm_provider']}`, closed-set hypothesis ranking).",
            "- Do **not** conflate with R1 dual-stage GroundTruth pins "
            "(`docs/eval-results.md`).",
            "",
            "## Regenerate",
            "",
            "```bash",
            "make eval-topk-matrix",
            "```",
            "",
            "Machine-readable: [eval-topk.json](eval-topk.json).",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    _ensure_sys_path()
    apply_dotenv_for_llm()

    from incidentpilot_adapters.llm.factory import resolve_llm_provider
    from incidentpilot_scenario_runner.definitions import resolve_scenario_name

    # Easy closed set stays 8 keys (hard tier uses eval_topk_hard with 13).
    candidates = [
        "bad_deploy",
        "dependency_timeout",
        "db_exhaustion",
        "memory_leak",
        "cpu_exhaustion",
        "queue_backlog",
        "bad_config",
        "cascading_failure",
    ]
    if len(candidates) != 8:
        print(f"expected 8 scenario keys, got {len(candidates)}: {candidates}", file=sys.stderr)
        return 2

    provider_name = (os.environ.get("LLM_PROVIDER") or "gemini").strip().lower()
    if provider_name in {"fake", "test", "none"}:
        print(
            "LLM_PROVIDER=fake cannot produce resume top-k numbers; "
            "set LLM_PROVIDER=gemini with LLM_API_KEY",
            file=sys.stderr,
        )
        return 3

    try:
        provider = resolve_llm_provider()
    except Exception as exc:  # noqa: BLE001
        print(f"failed to resolve LLM provider: {exc}", file=sys.stderr)
        return 4

    only_raw = (os.environ.get("ONLY") or "").strip()
    if only_raw:
        names = tuple(n.strip() for n in only_raw.split(",") if n.strip())
    else:
        names = SCENARIO_ORDER

    print(f"==> eval top-{TOP_K} matrix ({len(names)} scenarios)")
    print(f"    provider={provider_name} model={os.environ.get('LLM_MODEL')}")

    prior_by_name: dict[str, dict[str, Any]] = {}
    if only_raw and OUT_JSON.is_file():
        try:
            prior = json.loads(OUT_JSON.read_text(encoding="utf-8"))
            for row in prior.get("rows") or []:
                if isinstance(row, dict) and row.get("name"):
                    prior_by_name[str(row["name"])] = row
        except (json.JSONDecodeError, OSError):
            prior_by_name = {}

    new_rows: dict[str, dict[str, Any]] = {}
    for name in names:
        print(f"==> rank {name}")
        resolve_scenario_name(name)
        row = run_one(name, candidates=candidates, provider=provider)
        hit = row["score"].get("hit")
        print(f"    hit={hit} rank={row['score'].get('rank')} status={row['status']}")
        new_rows[name] = row
        # Pace calls to reduce 429s on free-tier keys.
        time.sleep(2)

    rows: list[dict[str, Any]] = []
    for name in SCENARIO_ORDER:
        if name in new_rows:
            rows.append(new_rows[name])
        elif name in prior_by_name:
            rows.append(prior_by_name[name])
        else:
            print(f"missing prior row for {name}; re-run full matrix", file=sys.stderr)
            return 5

    hits = sum(1 for r in rows if r["score"].get("hit"))
    misses = len(rows) - hits
    payload = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": _git_sha(),
        "llm_provider": provider_name,
        "llm_model": os.environ.get("LLM_MODEL") or "unknown",
        "k": TOP_K,
        "prompt_version": PROMPT_VERSION,
        "harness": "gemini_closed_set_topk",
        "note": (
            "Closed-set Gemini ranking from sanitized telemetry snapshots. "
            "GT used only offline. NOT the R1 Level-2 pin matrix."
        ),
        "candidates": candidates,
        "totals": {
            "scenarios": len(rows),
            "topk_hits": hits,
            "misses": misses,
        },
        "rows": rows,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    OUT_MD.write_text(render_md(payload), encoding="utf-8")
    print(f"wrote {OUT_JSON.relative_to(ROOT)}")
    print(f"wrote {OUT_MD.relative_to(ROOT)}")
    print(f"summary top-{TOP_K} hits={hits}/{len(rows)} misses={misses}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
