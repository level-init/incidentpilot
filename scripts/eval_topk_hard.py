#!/usr/bin/env python3
"""Pass B / #312: hard-tier top-k vs frozen rule_baseline.v1 + random.

Closed set = easy 8 + hard 5. Rule baseline stays frozen (v1) — hard keys only
appear via leftover candidate padding, so loudest-signal rules should miss.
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
OUT_JSON = ROOT / "docs" / "eval-topk-hard.json"
OUT_MD = ROOT / "docs" / "eval-topk-hard.md"

HARD_ORDER = (
    "innocent-deploy",
    "delayed-deploy",
    "canary-partial",
    "rollback-ineffective",
    "red-herring",
)
EASY_KEYS = (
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


def render_md(payload: dict[str, Any]) -> str:
    g = payload["gemini"]
    r = payload["rule_baseline"]
    rnd = payload["random_baseline"]
    lines = [
        "# Eval top-k hard tier (Pass B / #312; remeasured Pass D / #316)",
        "",
        f"Generated: `{payload['generated_at']}` · git `{payload['git_sha']}`",
        "",
        f"Model `{payload['llm']['model']}` · temp `{payload['llm']['temperature']}` · "
        f"prompt `{payload['llm']['prompt_version']}` · rule `{r['rules_version']}` (frozen).",
        "",
        "Hard scenarios are self-authored decoy cases. Closed set = easy 8 + hard 5.",
        "Pass D adds glossary + change-feed discriminators + full-permutation ranking.",
        "Do **not** retune rule_baseline.v1 against these results.",
        "",
        "## Overall (hard tier only)",
        "",
        "| Ranker | Top-1 | Top-3 | n |",
        "| --- | --- | --- | --- |",
        f"| Gemini | **{g['top1_rate']:.0%}** ({g['top1_hits']}/{g['n']}) | "
        f"**{g['top3_rate']:.0%}** ({g['top3_hits']}/{g['n']}) | {g['n']} |",
        f"| Rule `{r['rules_version']}` | **{r['top1_rate']:.0%}** "
        f"({r['top1_hits']}/{r['n']}) | **{r['top3_rate']:.0%}** "
        f"({r['top3_hits']}/{r['n']}) | {r['n']} |",
        f"| Random (analytic, k=3 / 13) | {rnd['top1_analytic']:.1%} | "
        f"{rnd['topk_analytic']:.1%} | — |",
        "",
        "## Per scenario",
        "",
        "| NAME | True | Gemini rank / top-3 | Rule rank / top-3 |",
        "| --- | --- | --- | --- |",
    ]
    for row in payload["rows"]:
        lines.append(
            f"| `{row['name']}` | `{row['true_cause']}` | "
            f"{row['gemini'].get('rank') or '—'} / "
            f"{'pass' if row['gemini'].get('hit3') else 'miss'} | "
            f"{row['rule'].get('rank') or '—'} / "
            f"{'pass' if row['rule'].get('hit3') else 'miss'} |"
        )
    lines.extend(
        [
            "",
            "## Resume-safe wording",
            "",
            f"- On a **hard** decoy tier ({g['n']} scenarios): Gemini top-3 "
            f"**{g['top3_rate']:.0%}** vs frozen rule **{r['top3_rate']:.0%}** "
            f"vs random **{rnd['topk_analytic']:.1%}** "
            f"(`{payload['llm']['model']}`).",
            "- Easy-tier repeats remain in `docs/eval-topk-repeats.md` (do not conflate).",
            "",
            "## Limitations",
            "",
            "- Hard faults are self-authored; closed-set still includes easy "
            "labels as distractors.",
            "- Single pass per hard scenario (not 10×).",
            "- Pass D summary: [eval-topk-pass-d.md](eval-topk-pass-d.md).",
            "",
            "## Regenerate",
            "",
            "```bash",
            "make eval-topk-hard",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    _ensure_paths()
    topk = _load("eval_topk_matrix", "scripts/eval_topk_matrix.py")
    rules = _load("rule_baseline_v1", "scripts/rule_baseline_v1.py")
    repeats = _load("eval_topk_repeats", "scripts/eval_topk_repeats.py")

    temperature = os.environ.get("LLM_TEMPERATURE", "0.2")
    os.environ["LLM_TEMPERATURE"] = temperature
    skip = os.environ.get("SKIP_GEMINI", "0") == "1"
    if not skip:
        topk.apply_dotenv_for_llm()

    from faults.catalog import CATALOG
    from incidentpilot_scenario_runner.definitions import (
        load_all_definitions,
        resolve_scenario_name,
    )

    defs = load_all_definitions()
    candidates = sorted({d.key for d in defs})
    if len(candidates) < 13:
        print(
            f"expected >=13 scenario keys (easy+hard), got {len(candidates)}: {candidates}",
            file=sys.stderr,
        )
        return 2

    n_cand = len(candidates)
    rnd = repeats.random_topk_rate(n_candidates=n_cand, k=3, trials=100_000, seed=42)
    # Analytic for unequal set size
    rnd["top1_analytic"] = 1.0 / n_cand
    rnd["topk_analytic"] = 3.0 / n_cand

    provider = None
    if not skip:
        from incidentpilot_adapters.llm.factory import resolve_llm_provider

        provider = resolve_llm_provider()
        print(
            f"==> hard tier top-k model={os.environ.get('LLM_MODEL')} "
            f"temp={temperature} candidates={n_cand}",
            flush=True,
        )
    else:
        print("==> SKIP_GEMINI=1 — rule/random only", flush=True)

    rows: list[dict[str, Any]] = []
    for name in HARD_ORDER:
        definition = resolve_scenario_name(name)
        snap = topk.build_sanitized_snapshot(definition, CATALOG)
        # Extra hard-tier context without leaking GT labels.
        snap["incident_summary"] = (
            "Users report elevated errors / latency. Investigate carefully: "
            "recent changes and loud alerts may be decoys."
        )
        ranked_rule = rules.rank_rule_baseline(snap, candidates)
        hit3_r, rank_r = _hit(ranked_rule, definition.key, 3)

        gem = {
            "status": "skipped",
            "ranked_causes": [],
            "rank": None,
            "hit3": False,
            "hit1": False,
            "rationale": "",
            "error": None,
        }
        if not skip and provider is not None:
            print(f"==> rank {name}", flush=True)
            out = topk.run_one(name, candidates=candidates, provider=provider)
            score = out.get("score") or {}
            ranked = score.get("ranked_causes") or []
            hit3_g, rank_g = _hit(ranked, definition.key, 3)
            gem = {
                "status": out.get("status"),
                "ranked_causes": ranked,
                "rank": rank_g if out.get("status") == "succeeded" else score.get("rank"),
                "hit3": hit3_g if out.get("status") == "succeeded" else False,
                "hit1": (rank_g == 1) if out.get("status") == "succeeded" else False,
                "rationale": (out.get("rationale") or "")[:500],
                "error": out.get("error"),
                "model": out.get("model"),
            }
            print(
                f"    gemini hit3={gem['hit3']} rank={gem['rank']} "
                f"rule hit3={hit3_r} rank={rank_r}",
                flush=True,
            )
            time.sleep(2)
        else:
            print(
                f"==> {name}: rule hit3={hit3_r} rank={rank_r}",
                flush=True,
            )

        rows.append(
            {
                "name": name,
                "true_cause": definition.key,
                "gemini": gem,
                "rule": {
                    "ranked_causes": ranked_rule,
                    "rank": rank_r,
                    "hit3": hit3_r,
                    "hit1": rank_r == 1,
                },
            }
        )

    def _agg(side: str) -> dict[str, Any]:
        if side == "gemini":
            ok = [r["gemini"] for r in rows if r["gemini"].get("status") == "succeeded"]
        else:
            ok = [r["rule"] for r in rows]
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

    payload = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": topk._git_sha(),
        "tier": "hard",
        "candidates": candidates,
        "easy_keys": list(EASY_KEYS),
        "llm": {
            "provider": os.environ.get("LLM_PROVIDER", "gemini"),
            "model": os.environ.get("LLM_MODEL", "unknown"),
            "temperature": float(temperature),
            "prompt_version": topk.PROMPT_VERSION,
        },
        "random_baseline": rnd,
        "rule_baseline": {
            "rules_version": rules.RULES_VERSION,
            **_agg("rule"),
        },
        "gemini": _agg("gemini"),
        "rows": rows,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    OUT_MD.write_text(render_md(payload), encoding="utf-8")
    print(f"wrote {OUT_JSON.relative_to(ROOT)}", flush=True)
    print(f"wrote {OUT_MD.relative_to(ROOT)}", flush=True)
    print(
        f"summary gemini top3={payload['gemini']['top3_rate']:.0%} "
        f"rule top3={payload['rule_baseline']['top3_rate']:.0%} "
        f"random={rnd['topk_analytic']:.1%}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
