"""Fault inject / reset via sim control API (E5)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import httpx


def _ensure_sim_path() -> None:
    root = Path(__file__).resolve().parents[2]
    sim = str(root / "simulation")
    if sim not in sys.path:
        sys.path.insert(0, sim)


def _load_sim_fault_modules() -> tuple[Any, Any, Any]:
    """Import simulation fault helpers (path set at runtime)."""
    _ensure_sim_path()
    from common.faults import control_base_url  # type: ignore[import-not-found]
    from faults.catalog import CATALOG, activation_plan  # type: ignore[import-not-found]

    return control_base_url, CATALOG, activation_plan


def activate_injector(injector_id: str) -> dict[str, Any]:
    control_base_url, catalog, activation_plan = _load_sim_fault_modules()

    if injector_id not in catalog:
        raise KeyError(f"unknown injector: {injector_id}")

    plan = activation_plan(injector_id)
    results = []
    with httpx.Client(timeout=5.0) as client:
        for step in plan:
            service = step["service"]
            url = f"{control_base_url(service).rstrip('/')}/v1/injectors/{injector_id}/activate"
            res = client.post(url, json={})
            res.raise_for_status()
            results.append(res.json())
    return {"injector": injector_id, "activated": results}


def reset_injectors() -> dict[str, Any]:
    control_base_url, _catalog, _activation_plan = _load_sim_fault_modules()

    targets = (
        "gateway",
        "auth",
        "checkout",
        "payment",
        "inventory",
        "notification",
    )
    results = []
    with httpx.Client(timeout=5.0) as client:
        for service in targets:
            url = f"{control_base_url(service).rstrip('/')}/v1/injectors/reset"
            try:
                res = client.post(url)
                res.raise_for_status()
                results.append(res.json())
            except httpx.HTTPError as exc:
                results.append({"service": service, "error": str(exc)})
    return {"reset": results}
