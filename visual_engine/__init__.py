"""P.A.I. Visual Intelligence Engine package (zero-cost local dual-GPU)."""
from __future__ import annotations

from visual_engine.config import (
    ZERO_COST_MODE,
    VisualEngineConfig,
    ZeroCostViolationError,
    assert_zero_cost,
    get_config,
)

__all__ = [
    "ZERO_COST_MODE",
    "VisualEngineConfig",
    "ZeroCostViolationError",
    "assert_zero_cost",
    "get_config",
]
