"""Pass A / #308: crash-point outbox harness tests."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "crash_point_outbox.py"

psycopg = pytest.importorskip("psycopg")


def _load():
    for part in (
        ROOT / "shared",
        ROOT / "worker",
        ROOT / "remediation_worker",
        ROOT / "api",
        ROOT / "adapters",
        ROOT / "evaluator",
    ):
        s = str(part)
        if s not in sys.path:
            sys.path.insert(0, s)
    spec = importlib.util.spec_from_file_location("crash_point_outbox", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def cp():
    return _load()


def _db_ok(cp) -> bool:
    return cp._db_available()


def test_script_documents_five_points():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "cp1_rollback_before_commit" in text
    assert "cp2_durable_after_commit" in text
    assert "cp3_claim_before_signal" in text
    assert "cp4_signal_before_publish" in text
    assert "cp5_duplicate_ingress_and_signal" in text
    assert "crash-point-results" in text


def test_makefile_target():
    mk = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "crash-point-outbox" in mk


def test_cp1_cp2_cp3_and_cp5_ingress(cp):
    if not _db_ok(cp):
        pytest.skip("Postgres/outbox not reachable")
    r1 = cp.cp1_rollback_before_commit()
    assert r1["held"] is True
    r2 = cp.cp2_durable_after_commit()
    assert r2["held"] is True
    r3 = cp.cp3_claim_before_signal()
    assert r3["held"] is True
    # Ingress half of cp5 (Temporal half needs async env — covered in full harness)
    import uuid

    from incidentpilot_shared import try_begin_idempotent

    scope = "webhook:alertmanager"
    key = f"test-cp5-{uuid.uuid4().hex}"
    with psycopg.connect(cp._dsn()) as conn:
        assert try_begin_idempotent(conn, scope=scope, key=key) is True
        conn.commit()
    with psycopg.connect(cp._dsn()) as conn:
        assert try_begin_idempotent(conn, scope=scope, key=key) is False
        conn.commit()


@pytest.mark.asyncio
async def test_cp4_and_cp5_signal(cp):
    pytest.importorskip("temporalio")
    if not _db_ok(cp):
        pytest.skip("Postgres/outbox not reachable")
    r4 = await cp._cp4_signal_before_publish_async()
    assert r4["held"] is True
    r5 = await cp._cp5_duplicate_signal_async()
    assert r5["held"] is True
