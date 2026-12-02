#!/usr/bin/env python3
"""Held-out RCA eval (#318) — run once against frozen topk-rca.v2 / pass-d tag.

Docs put the **held-out** table first, then the Pass D development summary.
Signal-matched rule (signals_v1) uses the same snapshot fields as the LLM.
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
OUT_JSON = ROOT / "docs" / "eval-topk-holdout.json"
OUT_MD = ROOT / "docs" / "eval-topk-holdout.md"
PASS_D_MD = ROOT / "docs" / "eval-topk-pass-d.md"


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


def _norm(s: str) -> str:
    return s.strip().lower().replace("-", "_").replace(" ", "_")


def _hit(
    ranked: list[str],
    true: str,
    k: int = 3,
    *,
    component_causes: list[str] | None = None,
) -> tuple[bool, int | None, str]:
    """Return (hit_at_k, rank_or_None, mode).

    Dual-cause: pass if ``true`` is in top-k **or** all ``component_causes``
    appear in top-k (credits both mechanisms without requiring the dual label).
    """
    true_n = _norm(true)
    ranked_n = [_norm(x) for x in ranked]
    label_rank: int | None = None
    for i, item in enumerate(ranked_n, start=1):
        if item == true_n:
            label_rank = i
            if i <= k:
                return True, i, "label"
            break
    if component_causes:
        comps = [_norm(c) for c in component_causes]
        top = set(ranked_n[:k])
        if comps and all(c in top for c in comps):
            positions = [ranked_n.index(c) + 1 for c in comps]
            return True, max(positions), "components"
    if label_rank is not None:
        return False, label_rank, "label"
    return False, None, "miss"


def _agg(rows: list[dict[str, Any]], side: str) -> dict[str, Any]:
    ok = [r[side] for r in rows if r.get(side)]
    timeouts = 0
    if side == "gemini":
        timeouts = sum(1 for r in rows if (r.get("gemini") or {}).get("status") == "timeout")
        ok = [r for r in ok if r.get("status") == "succeeded"]
    n = len(ok)
    t1 = sum(1 for x in ok if x.get("hit1"))
    t3 = sum(1 for x in ok if x.get("hit3"))
    out = {
        "n": n,
        "top1_hits": t1,
        "top3_hits": t3,
        "top1_rate": (t1 / n) if n else 0.0,
        "top3_rate": (t3 / n) if n else 0.0,
    }
    if side == "gemini":
        out["timeouts"] = timeouts
        out["attempted"] = len(rows)
    return out


def _rank_gemini(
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
    max_attempts = int(os.environ.get("LLM_RETRIES", "5"))
    last_err: str | None = None
    was_timeout = False
    for attempt in range(1, max_attempts + 1):
        try:
            validated = complete_structured(provider, request)
        except StructuredOutputError as exc:
            return {
                "status": "failed",
                "error": str(exc)[:500],
                "ranked_causes": [],
                "attempts": attempt,
            }
        if validated.status == "succeeded" and validated.parsed is not None:
            ranked, perm_err = topk.normalize_closed_ranking(
                list(validated.parsed.ranked_causes), candidates
            )
            if ranked is None:
                last_err = perm_err
                if attempt < max_attempts:
                    time.sleep(min(30, 2**attempt))
                    continue
                return {
                    "status": "failed",
                    "error": perm_err,
                    "ranked_causes": [],
                    "attempts": attempt,
                }
            return {
                "status": "succeeded",
                "ranked_causes": ranked,
                "rationale": (validated.parsed.rationale or "")[:500],
                "model": getattr(validated, "model", None),
                "attempts": attempt,
            }
        last_err = validated.error_summary or validated.status
        transient = validated.status == "timeout" or any(
            t in (last_err or "").lower()
            for t in ("503", "429", "high demand", "quota", "rate", "timeout", "timed out")
        )
        if "timeout" in (last_err or "").lower() or validated.status == "timeout":
            was_timeout = True
            print(
                f"    timeout on attempt {attempt}/{max_attempts}: {last_err}",
                flush=True,
            )
        if transient and attempt < max_attempts:
            time.sleep(min(30, 2**attempt))
            continue
        break
    status = "timeout" if was_timeout else "failed"
    return {
        "status": status,
        "error": last_err,
        "ranked_causes": [],
        "attempts": max_attempts,
    }


def render_md(payload: dict[str, Any]) -> str:
    g = payload["gemini"]
    s = payload["rule_signals"]
    v1 = payload["rule_v1"]
    rnd = payload["random_baseline"]
    n_cand = len(payload["candidates"])
    lines = [
        "# Held-out RCA eval (#318)",
        "",
        f"Generated: `{payload['generated_at']}` · git `{payload['git_sha']}` · "
        f"suite `{payload['suite']}` · frozen prompt `{payload['frozen_prompt']}` · "
        f"tag `{payload['frozen_tag']}`",
        "",
        "Answer keys were sealed in `docs/held-out-answer-keys-v1.json` **before** "
        "scoring. Prompt/code were not tuned against these cases.",
        "",
        "## Held-out results (primary)",
        "",
        f"Closed set size **{n_cand}** → random top-1 `{rnd['top1_analytic']:.1%}` · "
        f"top-3 `{rnd['topk_analytic']:.1%}` (k=3/{n_cand}).",
        "",
        "| Ranker | Top-1 | Top-3 | n |",
        "| --- | --- | --- | --- |",
        f"| Gemini (`{payload['llm']['model']}`) | "
        f"**{g['top1_rate']:.0%}** ({g['top1_hits']}/{g['n']}) | "
        f"**{g['top3_rate']:.0%}** ({g['top3_hits']}/{g['n']}) | {g['n']} "
        f"(timeouts={g.get('timeouts', 0)}) |",
        f"| Rule `{s['rules_version']}` (signal-matched) | "
        f"**{s['top1_rate']:.0%}** ({s['top1_hits']}/{s['n']}) | "
        f"**{s['top3_rate']:.0%}** ({s['top3_hits']}/{s['n']}) | {s['n']} |",
        f"| Rule `{v1['rules_version']}` (frozen easy loudness) | "
        f"**{v1['top1_rate']:.0%}** ({v1['top1_hits']}/{v1['n']}) | "
        f"**{v1['top3_rate']:.0%}** ({v1['top3_hits']}/{v1['n']}) | {v1['n']} |",
        f"| Random (analytic) | {rnd['top1_analytic']:.1%} | "
        f"{rnd['topk_analytic']:.1%} | — |",
        "",
        "### By tier",
        "",
        "| Tier | Gemini top-3 | Signals rule top-3 | n |",
        "| --- | --- | --- | --- |",
    ]
    for tier, block in payload["by_tier"].items():
        lines.append(
            f"| `{tier}` | **{block['gemini']['top3_rate']:.0%}** "
            f"({block['gemini']['top3_hits']}/{block['gemini']['n']}) | "
            f"**{block['rule_signals']['top3_rate']:.0%}** "
            f"({block['rule_signals']['top3_hits']}/{block['rule_signals']['n']}) | "
            f"{block['gemini']['n']} |"
        )
    lines.extend(
        [
            "",
            "### Per case",
            "",
            "| ID | True | Tier | Gemini rank / top-3 | Signals rule | v1 rule |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in payload["rows"]:
        lines.append(
            f"| `{row['id']}` | `{row['true_cause']}` | `{row['tier']}` | "
            f"{row['gemini'].get('rank') or '—'} / "
            f"{'pass' if row['gemini'].get('hit3') else 'miss'} | "
            f"{row['rule_signals'].get('rank') or '—'} / "
            f"{'pass' if row['rule_signals'].get('hit3') else 'miss'} | "
            f"{row['rule_v1'].get('rank') or '—'} / "
            f"{'pass' if row['rule_v1'].get('hit3') else 'miss'} |"
        )

    # Development (Pass D) second
    lines.extend(
        [
            "",
            "## Development results (Pass D) — secondary",
            "",
            "Tuned against the development set (prompt v2, leak trend, hard change feed). "
            "Not a generalization claim. Full write-up: "
            "[eval-topk-pass-d.md](eval-topk-pass-d.md).",
            "",
        ]
    )
    if PASS_D_MD.is_file():
        # Embed the before/after table section from Pass D doc if present.
        text = PASS_D_MD.read_text(encoding="utf-8")
        # Pull gates block roughly
        lines.append("```")
        lines.append(text.strip())
        lines.append("```")
    else:
        lines.append("_Pass D summary missing on this checkout._")

    lines.extend(
        [
            "",
            "## Method notes",
            "",
            "- Held-out closed set includes easy + Pass B hard + novel hard labels "
            f"({n_cand} keys); report random chance for **this** set, not easy's 37.5%.",
            "- `rule_baseline.v1` stays frozen (easy loudness); low hard/held-out scores "
            "are expected and are historical context only.",
            "- `rule_baseline.signals_v1` is the fair baseline: same signals as the LLM.",
            "- Do not retune `topk-rca.v2` from held-out misses without a new freeze tag.",
            "",
            "## Regenerate (once)",
            "",
            "```bash",
            "make eval-topk-holdout",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    _ensure_paths()
    topk = _load("eval_topk_matrix", "scripts/eval_topk_matrix.py")
    hold = _load("held_out_suite_v1", "scripts/held_out_suite_v1.py")
    v1 = _load("rule_baseline_v1", "scripts/rule_baseline_v1.py")
    sig = _load("rule_baseline_signals_v1", "scripts/rule_baseline_signals_v1.py")

    # Extend glossary for novel labels (suite authorship — before scoring).
    topk.CANDIDATE_GLOSSARY.update(hold.HOLDOUT_GLOSSARY)

    suite = hold.build_suite()
    candidates = hold.closed_set()
    n_cand = len(candidates)
    rnd = {
        "top1_analytic": 1.0 / n_cand,
        "topk_analytic": 3.0 / n_cand,
        "n_candidates": n_cand,
        "k": 3,
    }

    skip = os.environ.get("SKIP_GEMINI", "0") == "1"
    temperature = os.environ.get("LLM_TEMPERATURE", "0.2")
    os.environ["LLM_TEMPERATURE"] = temperature
    provider = None
    if not skip:
        topk.apply_dotenv_for_llm()
        from incidentpilot_adapters.llm.factory import resolve_llm_provider

        provider = resolve_llm_provider()
        print(
            f"==> held-out suite={hold.SUITE_VERSION} n={len(suite)} "
            f"candidates={n_cand} model={os.environ.get('LLM_MODEL')}",
            flush=True,
        )
    else:
        print(
            f"==> held-out SKIP_GEMINI=1 n={len(suite)} candidates={n_cand}",
            flush=True,
        )

    rows: list[dict[str, Any]] = []
    for item in suite:
        snap = item["snapshot"]
        comps = item.get("component_causes")
        r_sig = sig.rank_rule_baseline(snap, candidates)
        r_v1 = v1.rank_rule_baseline(snap, candidates)
        h3_s, rank_s, mode_s = _hit(
            r_sig, item["true_cause"], 3, component_causes=comps
        )
        h3_v, rank_v, mode_v = _hit(
            r_v1, item["true_cause"], 3, component_causes=comps
        )
        gem = {
            "status": "skipped",
            "ranked_causes": [],
            "rank": None,
            "hit3": False,
            "hit1": False,
            "hit_mode": None,
            "error": None,
        }
        if not skip and provider is not None:
            print(f"==> {item['id']} true={item['true_cause']}", flush=True)
            out = _rank_gemini(
                topk, snapshot=snap, candidates=candidates, provider=provider
            )
            ranked = out.get("ranked_causes") or []
            h3_g, rank_g, mode_g = _hit(
                ranked, item["true_cause"], 3, component_causes=comps
            )
            ok = out.get("status") == "succeeded"
            gem = {
                "status": out.get("status"),
                "ranked_causes": ranked,
                "rank": rank_g if ok else None,
                "hit3": h3_g if ok else False,
                "hit1": (mode_g == "label" and rank_g == 1) if ok else False,
                "hit_mode": mode_g if ok else None,
                "rationale": out.get("rationale"),
                "error": out.get("error"),
                "attempts": out.get("attempts"),
            }
            print(
                f"    gemini status={gem['status']} hit3={gem['hit3']} "
                f"mode={gem['hit_mode']} rank={gem['rank']} "
                f"signals hit3={h3_s} v1 hit3={h3_v}",
                flush=True,
            )
            time.sleep(2)
        else:
            print(
                f"==> {item['id']}: signals hit3={h3_s} v1 hit3={h3_v}",
                flush=True,
            )

        rows.append(
            {
                "id": item["id"],
                "true_cause": item["true_cause"],
                "tier": item["tier"],
                "component_causes": comps,
                "gemini": gem,
                "rule_signals": {
                    "ranked_causes": r_sig,
                    "rank": rank_s,
                    "hit3": h3_s,
                    "hit1": mode_s == "label" and rank_s == 1,
                    "hit_mode": mode_s,
                },
                "rule_v1": {
                    "ranked_causes": r_v1,
                    "rank": rank_v,
                    "hit3": h3_v,
                    "hit1": mode_v == "label" and rank_v == 1,
                    "hit_mode": mode_v,
                },
            }
        )

    by_tier: dict[str, Any] = {}
    for tier in sorted({r["tier"] for r in rows}):
        subset = [r for r in rows if r["tier"] == tier]
        by_tier[tier] = {
            "gemini": _agg(subset, "gemini"),
            "rule_signals": _agg(subset, "rule_signals"),
            "rule_v1": _agg(subset, "rule_v1"),
        }

    payload = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": topk._git_sha(),
        "suite": hold.SUITE_VERSION,
        "frozen_prompt": "topk-rca.v2",
        "frozen_tag": "pass-d",
        "candidates": candidates,
        "random_baseline": rnd,
        "llm": {
            "provider": os.environ.get("LLM_PROVIDER", "gemini"),
            "model": os.environ.get("LLM_MODEL", "unknown"),
            "temperature": float(temperature),
            "prompt_version": topk.PROMPT_VERSION,
            "skipped": skip,
        },
        "gemini": _agg(rows, "gemini"),
        "rule_signals": {
            "rules_version": sig.RULES_VERSION,
            **_agg(rows, "rule_signals"),
        },
        "rule_v1": {
            "rules_version": v1.RULES_VERSION,
            **_agg(rows, "rule_v1"),
        },
        "by_tier": by_tier,
        "rows": rows,
    }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    OUT_MD.write_text(render_md(payload), encoding="utf-8")
    print(f"wrote {OUT_JSON.relative_to(ROOT)}", flush=True)
    print(f"wrote {OUT_MD.relative_to(ROOT)}", flush=True)
    if not skip:
        print(
            f"summary held-out gemini top3={payload['gemini']['top3_rate']:.0%} "
            f"signals={payload['rule_signals']['top3_rate']:.0%} "
            f"v1={payload['rule_v1']['top3_rate']:.0%} "
            f"random={rnd['topk_analytic']:.1%}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
