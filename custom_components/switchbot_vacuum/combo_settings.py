"""Validated global K10+ Pro Combo cleaning settings.

Version: 1.0; Status: Testing; Date: 2026-12-21
Criticality: Robot settings; Domain: SwitchBot Vacuum
Dependencies: Python standard library; Purpose: Preserve untouched app settings.
Change Log: Add suction and pass validation; Future: Wider hardware verification.
"""
from copy import deepcopy
from typing import Any

COMBO_SUCTION = {"Quiet": 1, "Standard": 2, "Strong": 3, "Max": 4}
COMBO_PASSES = {"1": 1, "2": 2}


def combo_mode(current: Any, changes: dict) -> dict:
    """Change only suction or passes while retaining mode and other fields."""
    if not isinstance(current, dict) or set(changes) - {"fan_level", "times"}:
        raise ValueError("Invalid Combo cleaning settings")
    result = deepcopy(current)
    result.update(changes)
    if (result.get("type") not in ("sweep", "mop")
            or type(result.get("fan_level")) is not int
            or result["fan_level"] not in COMBO_SUCTION.values()
            or type(result.get("times")) is not int
            or result["times"] not in COMBO_PASSES.values()):
        raise ValueError("Unsupported Combo cleaning settings")
    return result
