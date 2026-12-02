"""Shared domain command layer (split by domain).

API and workers must mutate domain state through these commands — not raw SQL
in adapters. Adapters are outbound integration clients only.

Submodules: ``incidents``, ``evidence``, ``remediation``, ``ai``.
This package root re-exports the public command API for stable imports.
"""

from __future__ import annotations

# ruff: noqa: I001
# Load order matters (ai imports incidents/evidence); do not alphabetize.
from incidentpilot_shared.domain.commands.incidents import *  # noqa: F403
from incidentpilot_shared.domain.commands.evidence import *  # noqa: F403
from incidentpilot_shared.domain.commands.remediation import *  # noqa: F403
from incidentpilot_shared.domain.commands.ai import *  # noqa: F403

__all__ = [n for n in globals() if not n.startswith("_")]
