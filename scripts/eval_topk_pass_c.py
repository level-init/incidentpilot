#!/usr/bin/env python3
"""Pass C / #314: generator suite + ablations + rule v1 vs v2 (+ optional Gemini).

Default: SKIP_GEMINI=1 offline baselines. Set SKIP_GEMINI=0 to rank a small
Gemini sample on full-ablation snapshots.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "docs" / "eval-topk-pass-c.json"
OUT_MD = ROOT / "docs" / "eval-topk-pass-c.md"

ABLATIONS = ("metrics_only", "metrics_plus_changes", "full")
EASY_CANDIDATES = (
    "bad_deploy",
    "dependency_timeout",
    "db_exhaustion",
    "memory_leak",
    "cpu_exhaustion",
    "queue_backlog",
    "bad_config",
    "cascading_failure",
)


def _load(name: str, rel: str) -> Any:
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _ensure_paths() -> None:
    for part in (
        ROOT / "adapters",
        ROOT / "scenario_runner",
        ROOT / "simulation",
        ROOT / "shared",
        ROOT / "scripts",
    ):
        s = str(part)
        if s not in sys.path:
            sys.path.insert(0, s)


def _hit(ranked: list[str], true: str, k: int = 3) -> tuple[bool, int | None]:
    def n(s: str) -> str:
        return s.strip().lower().replace("-", "_").replace(" ", "_")

    true_n = n(true)
    for i, item in enumerate(ranked, start=1):
        if n(item) == true_n:
            return i <= k, i
    return False, None


def _agg_hits(rows: list[dict[str, Any]], side: str) -> dict[str, Any]:
    ok = [r[side] for r in rows]
    n = len(ok)
    t1 = sum(1 for x in ok if x.get("hit1"))
    t3 = sum(1 for x in ok if x.get("hit3"))
    return {
        "n": n,
        "top1_hits": t1,
        "top3_hits": t3,
        "top1_rate": (t1 / n) if n else 0.0,
        "top3_rate": (t3 / n) if n else 0.0,
    }


def _score_suite(
    suite: list[dict[str, Any]],
    *,
    mode: str,
    gen: Any,
    v1: Any,
    v2: Any,
    candidates: list[str],
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for item in suite:
        snap = gen.apply_ablation(item["snapshot"], mode)
        r1 = v1.rank_rule_baseline(snap, candidates)
        r2 = v2.rank_rule_baseline(snap, candidates)
        h3_1, rank_1 = _hit(r1, item["true_cause"], 3)
        h3_2, rank_2 = _hit(r2, item["true_cause"], 3)
        rows.append(
            {
                "id": item["id"],
                "true_cause": item["true_cause"],
                "meta": item["meta"],
                "v1": {
                    "ranked_causes": r1,
                    "rank": rank_1,
                    "hit3": h3_1,
                    "hit1": rank_1 == 1,
                },
                "v2": {
                    "ranked_causes": r2,
                    "rank": rank_2,
                    "hit3": h3_2,
                    "hit1": rank_2 == 1,
                },
            }
        )
    return {
        "ablation": mode,
        "rule_v1": _agg_hits(rows, "v1"),
        "rule_v2": _agg_hits(rows, "v2"),
        "rows": rows,
    }


def render_md(payload: dict[str, Any]) -> str:
    lines = [
        "# Eval top-k Pass C (#314)",
        "",
        f"Generated: `{payload['generated_at']}` · git `{payload['git_sha']}`",
        "",
        f"Generator `{payload['generator_version']}` · seed `{payload['seed']}` · "
        f"{payload['n_per_class']} variants × {len(payload['candidates'])} classes "
        f"= **{payload['n_variants']}** snapshots.",
        "",
        "Compares frozen `rule_baseline.v1` vs trend-aware `rule_baseline.v2`. "
        "Do **not** retune v1. Gemini optional (`SKIP_GEMINI=0`).",
        "",
        "## Ablation (all variants)",
        "",
        "| Ablation | Rule v1 top-3 | Rule v2 top-3 | n |",
        "| --- | --- | --- | --- |",
    ]
    for block in payload["ablations"]:
        a = block["ablation"]
        v1 = block["rule_v1"]
        v2 = block["rule_v2"]
        lines.append(
            f"| `{a}` | **{v1['top3_rate']:.0%}** ({v1['top3_hits']}/{v1['n']}) | "
            f"**{v2['top3_rate']:.0%}** ({v2['top3_hits']}/{v2['n']}) | {v1['n']} |"
        )

    ml = payload["memory_leak_cohort"]
    lines.extend(
        [
            "",
            "## Memory-leak cohort (full ablation)",
            "",
            "New generated variants with `alloc_mb_series` / `alloc_trend_mb_per_min` "
            "(not the frozen easy 10× catalog snapshot).",
            "",
            "| Ranker | Top-1 | Top-3 | n |",
            "| --- | --- | --- | --- |",
            f"| Rule v1 | **{ml['v1']['top1_rate']:.0%}** "
            f"({ml['v1']['top1_hits']}/{ml['v1']['n']}) | "
            f"**{ml['v1']['top3_rate']:.0%}** "
            f"({ml['v1']['top3_hits']}/{ml['v1']['n']}) | {ml['v1']['n']} |",
            f"| Rule v2 | **{ml['v2']['top1_rate']:.0%}** "
            f"({ml['v2']['top1_hits']}/{ml['v2']['n']}) | "
            f"**{ml['v2']['top3_rate']:.0%}** "
            f"({ml['v2']['top3_hits']}/{ml['v2']['n']}) | {ml['v2']['n']} |",
            "",
            "## Random baseline",
            "",
            f"Analytic top-1 `{payload['random_baseline']['top1_analytic']:.1%}` · "
            f"top-3 `{payload['random_baseline']['topk_analytic']:.1%}` "
            f"(k=3 / {len(payload['candidates'])}).",
            "",
        ]
    )

    gem = payload.get("gemini") or {}
    if gem.get("n", 0):
        lines.extend(
            [
                "## Gemini sample (full ablation)",
                "",
                f"Model `{payload['llm']['model']}` · temp `{payload['llm']['temperature']}` · "
                f"n={gem['n']} (subset).",
                "",
                f"- Top-3 **{gem['top3_rate']:.0%}** ({gem['top3_hits']}/{gem['n']})",
                f"- Top-1 **{gem['top1_rate']:.0%}** ({gem['top1_hits']}/{gem['n']})",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "## Gemini sample",
                "",
                "Skipped (`SKIP_GEMINI=1`). Re-run with `SKIP_GEMINI=0` for a subset ranking.",
                "",
            ]
        )

    lines.extend(
        [
            "## Resume-safe wording",
            "",
            f"- Pass C generator (`{payload['generator_version']}`): on "
            f"**{payload['n_variants']}** seeded variants, rule v2 top-3 "
            f"**{payload['ablations'][-1]['rule_v2']['top3_rate']:.0%}** vs frozen v1 "
            f"**{payload['ablations'][-1]['rule_v1']['top3_rate']:.0%}** (full ablation).",
            f"- Memory-leak cohort: v2 top-3 **{ml['v2']['top3_rate']:.0%}** vs v1 "
            f"**{ml['v1']['top3_rate']:.0%}** after adding alloc trend signals.",
            "- Easy-tier Gemini repeats remain in `docs/eval-topk-repeats.md`; "
            "hard tier in `docs/eval-topk-hard.md`.",
            "",
            "## Limitations",
            "",
            "- Variants are synthetic sanitized snapshots (not live ScenarioRun pins).",
            "- Closed-set 8 labels; ablations strip change/trace fields only.",
            "- v2 is a deliberate Pass C fix; do not back-port into frozen v1.",
            "",
            "## Regenerate",
            "",
            "```bash",
            "make eval-topk-pass-c",
            "# optional Gemini subset:",
            "SKIP_GEMINI=0 make eval-topk-pass-c",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def _rank_gemini_snapshot(
    topk: Any,
    *,
    snapshot: dict[str, Any],
    candidates: list[str],
    provider: Any,
) -> dict[str, Any]:
    from incidentpilot_adapters.llm.protocol import LLMMessage, LLMRequest
    from incidentpilot_adapters.llm.validate import (
        StructuredOutputError,
        complete_structured,
    )

    system, user = topk.build_prompt(snapshot, candidates)
    request = LLMRequest(
        purpose="topk_rca_rank",
        messages=[
            LLMMessage(role="system", content=system),
            LLMMessage(role="user", content=user),
        ],
        response_model=topk.RankResponse,
        prompt_version=topk.PROMPT_VERSION,
    )
    max_attempts = int(os.environ.get("LLM_RETRIES", "3"))
    last_err: str | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            validated = complete_structured(provider, request)
        except StructuredOutputError as exc:
            return {"status": "failed", "error": str(exc)[:500], "ranked_causes": []}
        if validated.status == "succeeded" and validated.parsed is not None:
            ranked, perm_err = topk.normalize_closed_ranking(
                list(validated.parsed.ranked_causes), candidates
            )
            if ranked is None:
                last_err = perm_err
                if attempt < max_attempts:
                    time.sleep(min(15, 2**attempt))
                    continue
                return {
                    "status": "failed",
                    "error": perm_err,
                    "ranked_causes": [],
                }
            return {
                "status": "succeeded",
                "ranked_causes": ranked,
                "rationale": (getattr(validated.parsed, "rationale", None) or "")[:500],
                "model": getattr(validated, "model", None),
            }
        last_err = validated.error_summary or validated.status
        transient = validated.status == "timeout" or any(
            token in (last_err or "").lower()
            for token in ("503", "429", "high demand", "quota", "rate")
        )
        if transient and attempt < max_attempts:
            time.sleep(min(15, 2**attempt))
            continue
        break
    return {"status": "failed", "error": last_err, "ranked_causes": []}


def main() -> int:
    _ensure_paths()
    topk = _load("eval_topk_matrix", "scripts/eval_topk_matrix.py")
    repeats = _load("eval_topk_repeats", "scripts/eval_topk_repeats.py")
    gen = _load("scenario_generator_v1", "scripts/scenario_generator_v1.py")
    v1 = _load("rule_baseline_v1", "scripts/rule_baseline_v1.py")
    v2 = _load("rule_baseline_v2", "scripts/rule_baseline_v2.py")

    seed = int(os.environ.get("PASS_C_SEED", "314"))
    n_per = int(os.environ.get("PASS_C_N_PER_CLASS", "5"))
    gemini_n = int(os.environ.get("PASS_C_GEMINI_N", "8"))
    skip = os.environ.get("SKIP_GEMINI", "1") == "1"
    temperature = os.environ.get("LLM_TEMPERATURE", "0.2")
    os.environ["LLM_TEMPERATURE"] = temperature

    candidates = list(EASY_CANDIDATES)
    suite = gen.generate_suite(seed=seed, n_per_class=n_per, keys=tuple(candidates))
    print(
        f"==> Pass C generator={gen.GENERATOR_VERSION} seed={seed} "
        f"n={len(suite)} skip_gemini={int(skip)}",
        flush=True,
    )

    ablations = [
        _score_suite(suite, mode=mode, gen=gen, v1=v1, v2=v2, candidates=candidates)
        for mode in ABLATIONS
    ]
    for block in ablations:
        print(
            f"    ablation={block['ablation']}: "
            f"v1 top3={block['rule_v1']['top3_rate']:.0%} "
            f"v2 top3={block['rule_v2']['top3_rate']:.0%}",
            flush=True,
        )

    # Memory-leak cohort under full ablation (summarize without duplicating all rows).
    full_rows = ablations[-1]["rows"]
    ml_rows = [r for r in full_rows if r["true_cause"] == "memory_leak"]
    ml_payload = {
        "n": len(ml_rows),
        "v1": _agg_hits(ml_rows, "v1"),
        "v2": _agg_hits(ml_rows, "v2"),
        "ids": [r["id"] for r in ml_rows],
    }
    print(
        f"    memory_leak cohort: v1 top3={ml_payload['v1']['top3_rate']:.0%} "
        f"v2 top3={ml_payload['v2']['top3_rate']:.0%}",
        flush=True,
    )

    rnd = repeats.random_topk_rate(
        n_candidates=len(candidates), k=3, trials=100_000, seed=42
    )
    rnd["top1_analytic"] = 1.0 / len(candidates)
    rnd["topk_analytic"] = 3.0 / len(candidates)

    gemini_agg: dict[str, Any] = {
        "n": 0,
        "top1_hits": 0,
        "top3_hits": 0,
        "top1_rate": 0.0,
        "top3_rate": 0.0,
        "rows": [],
    }
    if not skip:
        topk.apply_dotenv_for_llm()
        from incidentpilot_adapters.llm.factory import resolve_llm_provider

        provider = resolve_llm_provider()
        sample = suite[:gemini_n]
        g_rows: list[dict[str, Any]] = []
        for item in sample:
            snap = gen.apply_ablation(item["snapshot"], "full")
            print(f"==> gemini {item['id']}", flush=True)
            out = _rank_gemini_snapshot(
                topk, snapshot=snap, candidates=candidates, provider=provider
            )
            ranked = out.get("ranked_causes") or []
            hit3, rank = _hit(ranked, item["true_cause"], 3)
            row = {
                "id": item["id"],
                "true_cause": item["true_cause"],
                "status": out.get("status"),
                "ranked_causes": ranked,
                "rank": rank if out.get("status") == "succeeded" else None,
                "hit3": hit3 if out.get("status") == "succeeded" else False,
                "hit1": (rank == 1) if out.get("status") == "succeeded" else False,
                "error": out.get("error"),
            }
            g_rows.append(row)
            print(
                f"    status={row['status']} hit3={row['hit3']} rank={row['rank']}",
                flush=True,
            )
            time.sleep(2)
        ok = [r for r in g_rows if r["status"] == "succeeded"]
        gemini_agg = {
            **_agg_hits(
                [{"g": {"hit1": r["hit1"], "hit3": r["hit3"]}} for r in ok],
                "g",
            ),
            "rows": g_rows,
        }

    # Compact ablations for JSON (drop per-row ranked lists under metrics_only /
    # metrics_plus_changes to keep artifact readable; keep full rows).
    compact_ablations: list[dict[str, Any]] = []
    for block in ablations:
        if block["ablation"] == "full":
            compact_ablations.append(block)
        else:
            compact_ablations.append(
                {
                    "ablation": block["ablation"],
                    "rule_v1": block["rule_v1"],
                    "rule_v2": block["rule_v2"],
                    "rows": [
                        {
                            "id": r["id"],
                            "true_cause": r["true_cause"],
                            "v1": {
                                "rank": r["v1"]["rank"],
                                "hit1": r["v1"]["hit1"],
                                "hit3": r["v1"]["hit3"],
                            },
                            "v2": {
                                "rank": r["v2"]["rank"],
                                "hit1": r["v2"]["hit1"],
                                "hit3": r["v2"]["hit3"],
                            },
                        }
                        for r in block["rows"]
                    ],
                }
            )

    payload = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": topk._git_sha(),
        "tier": "pass_c",
        "generator_version": gen.GENERATOR_VERSION,
        "seed": seed,
        "n_per_class": n_per,
        "n_variants": len(suite),
        "candidates": candidates,
        "llm": {
            "provider": os.environ.get("LLM_PROVIDER", "gemini"),
            "model": os.environ.get("LLM_MODEL", "unknown"),
            "temperature": float(temperature),
            "prompt_version": topk.PROMPT_VERSION,
            "skipped": skip,
        },
        "random_baseline": rnd,
        "ablations": compact_ablations,
        "memory_leak_cohort": ml_payload,
        "gemini": gemini_agg,
        "rules": {
            "v1": v1.RULES_VERSION,
            "v2": v2.RULES_VERSION,
        },
    }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    OUT_MD.write_text(render_md(payload), encoding="utf-8")
    print(f"wrote {OUT_JSON.relative_to(ROOT)}", flush=True)
    print(f"wrote {OUT_MD.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
