#!/usr/bin/env python3
"""R2b: repeated top-k runs + random/rule baselines + determinism check.

Produces:
  docs/eval-topk-repeats.json
  docs/eval-topk-repeats.md
  docs/eval-topk-failure-notes.md

Env:
  REPEATS=10          per-fault Gemini repeats (default 10 → 80 runs)
  DETERMINISM_N=20    extra runs of one fault for ranking stability
  DETERMINISM_FAULT=memory-leak
  LLM_PROVIDER=gemini LLM_MODEL=… LLM_TEMPERATURE=0.2
  SKIP_GEMINI=1       baselines + docs only (no live calls)
  ONLY=name,name      subset of faults for Gemini (merge into prior JSON)
  FORCE_REFRESH=1     ignore prior Gemini slots and re-run all repeats
"""

from __future__ import annotations

import importlib.util
import json
import os
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "docs" / "eval-topk-repeats.json"
OUT_MD = ROOT / "docs" / "eval-topk-repeats.md"
OUT_NOTES = ROOT / "docs" / "eval-topk-failure-notes.md"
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
# Easy closed set stays size 8 even after Pass B hard definitions land in YAML.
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


def _load_module(name: str, path: Path) -> Any:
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


def random_topk_rate(
    *,
    n_candidates: int = 8,
    k: int = 3,
    trials: int = 100_000,
    seed: int = 42,
) -> dict[str, float]:
    """Monte Carlo top-k hit rate for uniform random rankings."""
    rng = random.Random(seed)
    hits1 = 0
    hitsk = 0
    labels = list(range(n_candidates))
    for _ in range(trials):
        order = labels[:]
        rng.shuffle(order)
        true = 0  # without loss of generality
        rank = order.index(true) + 1
        if rank == 1:
            hits1 += 1
        if rank <= k:
            hitsk += 1
    return {
        "trials": float(trials),
        "top1_rate": hits1 / trials,
        "topk_rate": hitsk / trials,
        "top1_analytic": 1.0 / n_candidates,
        "topk_analytic": k / n_candidates,
    }


def _hit_at(ranked: list[str], true: str, k: int) -> tuple[bool, int | None]:
    def norm(s: str) -> str:
        return s.strip().lower().replace("-", "_").replace(" ", "_")

    true_n = norm(true)
    for i, item in enumerate(ranked, start=1):
        if norm(item) == true_n:
            return (i <= k), i
    return False, None


def _aggregate_runs(runs: list[dict[str, Any]], *, k: int = 3) -> dict[str, Any]:
    ok = [r for r in runs if r.get("status") == "succeeded"]
    n = len(runs)
    n_ok = len(ok)
    top1 = sum(1 for r in ok if r.get("rank") == 1)
    topk = sum(1 for r in ok if r.get("hit_top3"))
    return {
        "runs": n,
        "succeeded": n_ok,
        "failed": n - n_ok,
        "top1_hits": top1,
        "top3_hits": topk,
        "top1_rate": (top1 / n_ok) if n_ok else 0.0,
        "top3_rate": (topk / n_ok) if n_ok else 0.0,
        "top1_of_planned": f"{top1}/{n}",
        "top3_of_planned": f"{topk}/{n}",
    }


def _failure_notes_md(payload: dict[str, Any]) -> str:
    lines = [
        "# Eval top-k failure notes (R2b)",
        "",
        f"Generated: `{payload['generated_at']}` · model `{payload['llm']['model']}` · "
        f"temp `{payload['llm']['temperature']}` · prompt `{payload['llm']['prompt_version']}`",
        "",
        "Template: what it ranked → why (rationale) → what we'd change.",
        "",
    ]
    misses = payload.get("failure_notes") or []
    if not misses:
        lines.append("No Gemini misses recorded in this run.")
        lines.append("")
        return "\n".join(lines)
    for note in misses:
        lines.extend(
            [
                f"## `{note['name']}` run {note['repeat']} — rank {note.get('rank')}",
                "",
                f"- **True cause:** `{note['true_cause']}`",
                f"- **Ranked:** {', '.join(f'`{x}`' for x in note.get('ranked_causes') or [])}",
                f"- **Top-3:** {', '.join(f'`{x}`' for x in note.get('top3') or [])}",
                f"- **Rationale:** {note.get('rationale') or '(none)'}",
                f"- **What we'd change:** {note.get('change')}",
                "",
            ]
        )
    return "\n".join(lines)


def _render_md(payload: dict[str, Any]) -> str:
    g = payload["gemini"]
    rule = payload["rule_baseline"]
    rnd = payload["random_baseline"]
    det = payload["determinism"]
    lines = [
        "# Eval top-k repeats (R2b)",
        "",
        f"Generated: `{payload['generated_at']}` · git `{payload['git_sha']}`",
        "",
        "## Config",
        "",
        f"- Model: `{payload['llm']['provider']}` / `{payload['llm']['model']}`",
        f"- Temperature: `{payload['llm']['temperature']}`",
        f"- Prompt version: `{payload['llm']['prompt_version']}`",
        f"- Repeats per fault: **{payload['repeats']}** (planned **{payload['repeats'] * 8}** Gemini calls)",
        f"- Rule baseline: `{rule['rules_version']}` (frozen; not tuned on LLM output)",
        "",
        "## Overall",
        "",
        "| Ranker | Top-1 | Top-3 | n (succeeded) |",
        "| --- | --- | --- | --- |",
        f"| Gemini | **{g['overall']['top1_rate']:.1%}** "
        f"({g['overall']['top1_hits']}/{g['overall']['succeeded']}) | "
        f"**{g['overall']['top3_rate']:.1%}** "
        f"({g['overall']['top3_hits']}/{g['overall']['succeeded']}) | "
        f"{g['overall']['succeeded']} |",
        f"| Rule `{rule['rules_version']}` | **{rule['overall']['top1_rate']:.1%}** "
        f"({rule['overall']['top1_hits']}/{rule['overall']['succeeded']}) | "
        f"**{rule['overall']['top3_rate']:.1%}** "
        f"({rule['overall']['top3_hits']}/{rule['overall']['succeeded']}) | "
        f"{rule['overall']['succeeded']} |",
        f"| Random (analytic) | {rnd['top1_analytic']:.1%} | {rnd['topk_analytic']:.1%} | — |",
        f"| Random (MC {int(rnd['trials'])}) | {rnd['top1_rate']:.1%} | {rnd['topk_rate']:.1%} | — |",
        "",
        "## Per fault (Gemini, k/10 style)",
        "",
        "| Fault | Top-1 | Top-3 | Failures |",
        "| --- | --- | --- | --- |",
    ]
    for name in SCENARIO_ORDER:
        row = g["per_fault"][name]
        lines.append(
            f"| `{name}` | {row['top1_hits']}/{row['succeeded']} "
            f"({row['top1_rate']:.0%}) | {row['top3_hits']}/{row['succeeded']} "
            f"({row['top3_rate']:.0%}) | {row['failed']} |"
        )
    lines.extend(
        [
            "",
            "## Per fault (rule baseline)",
            "",
            "| Fault | Top-1 hit | Top-3 hit | Rank |",
            "| --- | --- | --- | --- |",
        ]
    )
    for name in SCENARIO_ORDER:
        row = rule["per_fault"][name]
        lines.append(
            f"| `{name}` | {'yes' if row['top1'] else 'no'} | "
            f"{'yes' if row['top3'] else 'no'} | {row.get('rank') or '—'} |"
        )
    lines.extend(
        [
            "",
            "## Determinism check",
            "",
            f"Fault `{det['fault']}` × **{det['n']}** at temperature "
            f"`{payload['llm']['temperature']}`.",
            "",
            f"- Distinct rankings: **{det['distinct_rankings']}**",
            f"- Top-1 stable rate: **{det['top1_rate']:.1%}** "
            f"({det['top1_hits']}/{det['succeeded']})",
            f"- Top-3 stable rate: **{det['top3_rate']:.1%}** "
            f"({det['top3_hits']}/{det['succeeded']})",
            f"- Most common top-1: `{det.get('mode_top1')}`",
            "",
            "## Resume-safe wording (update only after this table exists)",
            "",
            f"- Closed-set RCA: top-3 hit rate of **{g['overall']['top3_rate']:.0%}** "
            f"across **{g['overall']['succeeded']}** runs "
            f"versus **{rule['overall']['top3_rate']:.0%}** for rule_baseline.v1 "
            f"and **{rnd['topk_analytic']:.1%}** random chance "
            f"(`{payload['llm']['model']}`, temp `{payload['llm']['temperature']}`, "
            f"`{payload['llm']['prompt_version']}`).",
            "",
            "## Limitations",
            "",
            "- Faults and answer keys are self-authored; 6-service simulation.",
            "- Closed-set ranking (8 labels), not open-ended diagnosis.",
            "- Rule baseline frozen from signal heuristics; may win on fingerprintable faults.",
            "",
            "Failure notes: [eval-topk-failure-notes.md](eval-topk-failure-notes.md).",
            "",
            "## Regenerate",
            "",
            "```bash",
            "make eval-topk-repeats",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def _change_suggestion(true: str, ranked: list[str], rationale: str) -> str:
    true_n = true.replace("-", "_")
    if true_n == "memory_leak":
        return (
            "Surface alloc/memory growth more explicitly in the snapshot "
            "(trend vs spike) and discourage cascade guesses when only one "
            "service shows a resource signal."
        )
    if ranked and ranked[0] in {"cascading_failure", "dependency_timeout"} and true_n not in {
        "cascading_failure",
        "dependency_timeout",
    }:
        return (
            "Tighten prompt: prefer single-service resource/error signatures "
            "over multi-service cascade stories when symptoms are local."
        )
    return (
        "Inspect signal salience in the snapshot; consider a held-out prompt "
        "revision after the full repeat table is frozen."
    )


def main() -> int:
    _ensure_paths()
    topk = _load_module("eval_topk_matrix", ROOT / "scripts" / "eval_topk_matrix.py")
    rules = _load_module("rule_baseline_v1", ROOT / "scripts" / "rule_baseline_v1.py")

    topk.apply_dotenv_for_llm()
    repeats = int(os.environ.get("REPEATS", "10"))
    det_n = int(os.environ.get("DETERMINISM_N", "20"))
    det_fault = os.environ.get("DETERMINISM_FAULT", "memory-leak").strip()
    skip_gemini = os.environ.get("SKIP_GEMINI", "0") == "1"
    temperature = os.environ.get("LLM_TEMPERATURE", "0.2")
    os.environ["LLM_TEMPERATURE"] = temperature

    from faults.catalog import CATALOG
    from incidentpilot_scenario_runner.definitions import resolve_scenario_name

    candidates = list(EASY_CANDIDATES)
    assert len(candidates) == 8

    # --- Random baseline (no Gemini) ---
    rnd = random_topk_rate(n_candidates=8, k=3, trials=100_000, seed=42)

    # --- Rule baseline on the same 8 snapshots (1 deterministic ranking each) ---
    rule_runs: list[dict[str, Any]] = []
    rule_per: dict[str, Any] = {}
    for name in SCENARIO_ORDER:
        definition = resolve_scenario_name(name)
        snap = topk.build_sanitized_snapshot(definition, CATALOG)
        ranked = rules.rank_rule_baseline(snap, candidates)
        hit3, rank = _hit_at(ranked, definition.key, 3)
        hit1 = rank == 1
        row = {
            "name": name,
            "true_cause": definition.key,
            "ranked_causes": ranked,
            "rank": rank,
            "top1": hit1,
            "top3": hit3,
            "status": "succeeded",
            "hit_top3": hit3,
        }
        rule_runs.append(row)
        rule_per[name] = row

    rule_overall_runs = [
        {
            "status": "succeeded",
            "rank": r["rank"],
            "hit_top3": r["top3"],
        }
        for r in rule_runs
    ]
    # Expand rule baseline to 80 "cases" = same ranking repeated 10× (deterministic).
    rule_expanded: list[dict[str, Any]] = []
    for r in rule_runs:
        for _ in range(repeats):
            rule_expanded.append(
                {"status": "succeeded", "rank": r["rank"], "hit_top3": r["top3"]}
            )
    rule_overall = _aggregate_runs(rule_expanded)

    # --- Gemini repeats ---
    gemini_by_fault: dict[str, list[dict[str, Any]]] = {n: [] for n in SCENARIO_ORDER}
    prior: dict[str, Any] = {}
    force_refresh = os.environ.get("FORCE_REFRESH", "0") == "1"
    if OUT_JSON.is_file() and not force_refresh:
        try:
            prior = json.loads(OUT_JSON.read_text(encoding="utf-8"))
            for name, runs in ((prior.get("gemini") or {}).get("runs") or {}).items():
                if name in gemini_by_fault and isinstance(runs, list):
                    gemini_by_fault[name] = runs
        except (json.JSONDecodeError, OSError):
            prior = {}
    elif force_refresh:
        print("==> FORCE_REFRESH=1 — ignoring prior Gemini slots", flush=True)

    only_raw = (os.environ.get("ONLY") or "").strip()
    only = {n.strip() for n in only_raw.split(",") if n.strip()} if only_raw else set()

    provider = None
    if not skip_gemini:
        from incidentpilot_adapters.llm.factory import resolve_llm_provider

        os.environ["LLM_PROVIDER"] = os.environ.get("LLM_PROVIDER") or "gemini"
        provider = resolve_llm_provider()
        print(
            f"==> Gemini repeats={repeats} model={os.environ.get('LLM_MODEL')} "
            f"temp={temperature}",
            flush=True,
        )

    for name in SCENARIO_ORDER:
        if skip_gemini:
            break
        if only and name not in only:
            continue
        definition = resolve_scenario_name(name)
        existing = gemini_by_fault.get(name) or []
        # Keep successful runs; re-fill up to `repeats`.
        kept = [r for r in existing if r.get("status") == "succeeded"][:repeats]
        gemini_by_fault[name] = kept
        need = repeats - len(kept)
        print(f"==> {name}: have {len(kept)}/{repeats}, need {need}", flush=True)
        attempts = 0
        max_attempts = need * 5
        while len(gemini_by_fault[name]) < repeats and attempts < max_attempts:
            attempts += 1
            repeat_idx = len(gemini_by_fault[name]) + 1
            print(f"    run {repeat_idx}/{repeats} (attempt {attempts})", flush=True)
            row = topk.run_one(name, candidates=candidates, provider=provider)
            if row.get("status") != "succeeded":
                print(
                    f"      status={row.get('status')} err={(row.get('error') or '')[:120]}",
                    flush=True,
                )
                time.sleep(5)
                continue
            score = row.get("score") or {}
            ranked = score.get("ranked_causes") or []
            hit3 = bool(score.get("hit"))
            rank = score.get("rank")
            entry = {
                "repeat": repeat_idx,
                "status": row.get("status"),
                "true_cause": definition.key,
                "ranked_causes": ranked,
                "rank": rank,
                "hit_top1": rank == 1,
                "hit_top3": hit3,
                "rationale": row.get("rationale") or "",
                "latency_ms": row.get("latency_ms"),
                "error": row.get("error"),
                "model": row.get("model") or os.environ.get("LLM_MODEL"),
            }
            gemini_by_fault[name].append(entry)
            print(
                f"      status={entry['status']} hit3={entry['hit_top3']} "
                f"rank={entry['rank']}",
                flush=True,
            )
            # Checkpoint runs so ONLY=/resume can continue after interrupts.
            OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
            partial = {
                "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "partial": True,
                "repeats": repeats,
                "llm": {
                    "provider": os.environ.get("LLM_PROVIDER", "gemini"),
                    "model": os.environ.get("LLM_MODEL", "unknown"),
                    "temperature": float(temperature),
                    "prompt_version": topk.PROMPT_VERSION,
                },
                "random_baseline": rnd,
                "rule_baseline": {
                    "rules_version": rules.RULES_VERSION,
                    "per_fault": {
                        n: {
                            "top1": rule_per[n]["top1"],
                            "top3": rule_per[n]["top3"],
                            "rank": rule_per[n]["rank"],
                            "ranked_causes": rule_per[n]["ranked_causes"],
                        }
                        for n in SCENARIO_ORDER
                    },
                    "overall": rule_overall,
                },
                "gemini": {"runs": gemini_by_fault},
                "determinism": {"fault": det_fault, "n": det_n, "runs": []},
                "failure_notes": [],
            }
            OUT_JSON.write_text(json.dumps(partial, indent=2) + "\n", encoding="utf-8")
            time.sleep(2)

    # Determinism check
    det_runs: list[dict[str, Any]] = []
    if not skip_gemini and provider is not None:
        print(f"==> determinism {det_fault} × {det_n}", flush=True)
        definition = resolve_scenario_name(det_fault)
        for i in range(1, det_n + 1):
            print(f"    det {i}/{det_n}", flush=True)
            row = topk.run_one(det_fault, candidates=candidates, provider=provider)
            score = row.get("score") or {}
            ranked = score.get("ranked_causes") or []
            det_runs.append(
                {
                    "repeat": i,
                    "status": row.get("status"),
                    "ranked_causes": ranked,
                    "rank": score.get("rank"),
                    "hit_top1": score.get("rank") == 1,
                    "hit_top3": bool(score.get("hit")),
                    "rationale": (row.get("rationale") or "")[:300],
                    "error": row.get("error"),
                }
            )
            time.sleep(2)
    elif prior.get("determinism", {}).get("runs"):
        det_runs = list(prior["determinism"]["runs"])

    # Aggregates
    per_fault_stats: dict[str, Any] = {}
    all_gemini: list[dict[str, Any]] = []
    failure_notes: list[dict[str, Any]] = []
    for name in SCENARIO_ORDER:
        runs = gemini_by_fault.get(name) or []
        stats = _aggregate_runs(
            [
                {
                    "status": r.get("status"),
                    "rank": r.get("rank"),
                    "hit_top3": r.get("hit_top3"),
                }
                for r in runs
            ]
        )
        per_fault_stats[name] = stats
        for r in runs:
            all_gemini.append(r)
            if r.get("status") == "succeeded" and not r.get("hit_top3"):
                failure_notes.append(
                    {
                        "name": name,
                        "repeat": r.get("repeat"),
                        "true_cause": r.get("true_cause"),
                        "ranked_causes": r.get("ranked_causes"),
                        "top3": (r.get("ranked_causes") or [])[:3],
                        "rank": r.get("rank"),
                        "rationale": r.get("rationale"),
                        "change": _change_suggestion(
                            str(r.get("true_cause") or ""),
                            list(r.get("ranked_causes") or []),
                            str(r.get("rationale") or ""),
                        ),
                    }
                )

    gemini_overall = _aggregate_runs(
        [
            {
                "status": r.get("status"),
                "rank": r.get("rank"),
                "hit_top3": r.get("hit_top3"),
            }
            for r in all_gemini
        ]
    )

    det_ok = [r for r in det_runs if r.get("status") == "succeeded"]
    ranking_keys = ["|".join(r.get("ranked_causes") or []) for r in det_ok]
    distinct = len(set(ranking_keys))
    top1_labels = [(r.get("ranked_causes") or [None])[0] for r in det_ok]
    mode_top1 = None
    if top1_labels:
        mode_top1 = max(set(top1_labels), key=top1_labels.count)
    det_stats = _aggregate_runs(
        [
            {
                "status": r.get("status"),
                "rank": r.get("rank"),
                "hit_top3": r.get("hit_top3"),
            }
            for r in det_runs
        ]
    )

    payload = {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": topk._git_sha(),
        "repeats": repeats,
        "llm": {
            "provider": os.environ.get("LLM_PROVIDER", "gemini"),
            "model": os.environ.get("LLM_MODEL", "unknown"),
            "temperature": float(temperature),
            "prompt_version": topk.PROMPT_VERSION,
        },
        "random_baseline": rnd,
        "rule_baseline": {
            "rules_version": rules.RULES_VERSION,
            "rules_spec": rules.RULES_SPEC,
            "per_fault": {
                n: {
                    "top1": rule_per[n]["top1"],
                    "top3": rule_per[n]["top3"],
                    "rank": rule_per[n]["rank"],
                    "ranked_causes": rule_per[n]["ranked_causes"],
                }
                for n in SCENARIO_ORDER
            },
            "overall": rule_overall,
            "note": (
                "Deterministic ranking per fault, scored as if repeated "
                f"{repeats}× for an 80-case comparison against Gemini."
            ),
        },
        "gemini": {
            "per_fault": per_fault_stats,
            "overall": gemini_overall,
            "runs": gemini_by_fault,
        },
        "determinism": {
            "fault": det_fault,
            "n": det_n,
            "runs": det_runs,
            "distinct_rankings": distinct,
            "mode_top1": mode_top1,
            **{k: det_stats[k] for k in (
                "succeeded",
                "failed",
                "top1_hits",
                "top3_hits",
                "top1_rate",
                "top3_rate",
            )},
        },
        "failure_notes": failure_notes,
    }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    OUT_MD.write_text(_render_md(payload), encoding="utf-8")
    OUT_NOTES.write_text(_failure_notes_md(payload), encoding="utf-8")
    print(f"wrote {OUT_JSON.relative_to(ROOT)}")
    print(f"wrote {OUT_MD.relative_to(ROOT)}")
    print(f"wrote {OUT_NOTES.relative_to(ROOT)}")
    print(
        f"summary gemini top3={gemini_overall['top3_rate']:.1%} "
        f"rule top3={rule_overall['top3_rate']:.1%} "
        f"random={rnd['topk_analytic']:.1%}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
