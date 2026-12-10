"""Tuning parameters: the keys Home Assistant may change, and the safety rules.

Powston's REST ``training_parameters`` endpoint applies whatever it is sent. Its MCP
server, used by AI agents, adds guardrails, and this module applies the same ones
before anything is written:

* A percentage SOC setting moves at most ``SOC_MAX_STEP`` points per change. Larger
  moves have to be staged over several changes.
* ``EV_EXPORT_LIMIT`` follows that limit only when lowered (deeper vehicle
  discharge). Raising it protects more driving range, so it can move at once.
* Lowering the export price guide (``DEFAULT_EXPORT``) needs an explicit
  acknowledgment. MCP refuses only below an "advised band" that REST does not
  expose, so this is deliberately stricter: any decrease needs the acknowledgment.
* An SOC setting whose current value Powston does not report can't be stepped
  safely, so changing it is refused.

P2P windows, the overnight-load model (``OVERNIGHT_LOAD_*``) and ``regex_pattern``
(which disables Powston's validation) are deliberately not offered.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re
from typing import Any, Literal

SOC_MAX_STEP = 5
AUTO_TUNED_SCRIPT = "PowstonAutoTuned"

Rule = Literal["soc", "soc_lower", "export_guide"] | None


@dataclass(frozen=True)
class TuningKey:
    """One tunable parameter: its service field, Powston key, range and rule."""

    field: str
    api_key: str
    minimum: float
    maximum: float
    rule: Rule = None
    is_float: bool = False
    options: tuple[str, ...] = ()


TUNING_KEYS: tuple[TuningKey, ...] = (
    TuningKey("min_soc", "min_soc", 0, 100, "soc"),
    TuningKey("max_soc", "max_soc", 0, 100, "soc"),
    TuningKey("battery_soc_needed", "BATTERY_SOC_NEEDED", 0, 100, "soc"),
    TuningKey("battery_soc_ac", "BATTERY_SOC_AC", 0, 100, "soc"),
    TuningKey("always_import_soc", "ALWAYS_IMPORT_SOC", 0, 100, "soc"),
    TuningKey("c_rating", "c_rating", 0, 10),
    TuningKey("good_sun_hour", "GOOD_SUN_HOUR", 0, 100),
    TuningKey("default_export", "DEFAULT_EXPORT", 0, 100, "export_guide"),
    TuningKey("min_export_margin", "MIN_EXPORT_MARGIN", 0, 20),
    TuningKey("import_factor", "IMPORT_FACTOR", 0, 100, is_float=True),
    TuningKey(
        "grid_measure",
        "GRID_MEASURE",
        0,
        0,
        options=("ZERO_EXPORT_TO_CT", "ZERO_EXPORT_TO_LOAD"),
    ),
    TuningKey("ev_export_limit", "EV_EXPORT_LIMIT", 0, 100, "soc_lower"),
    TuningKey("ev_daytime_charge", "EV_DAYTIME_CHARGE", 0, 1),
    TuningKey("ev_daytime_charge_start_hour", "EV_DAYTIME_CHARGE_START_HOUR", 0, 23),
    TuningKey("ev_daytime_charge_max_price", "EV_DAYTIME_CHARGE_MAX_PRICE", 0, 200),
    TuningKey("ev_day_charge_kwh", "EV_DAY_CHARGE_KWH", 1, 100),
    TuningKey("ev_night_charge", "EV_NIGHT_CHARGE", 0, 1),
    TuningKey("ev_charge_kwh", "EV_CHARGE_KWH", 1, 100),
    TuningKey("ev_night_charge_start_hour", "EV_NIGHT_CHARGE_START_HOUR", 0, 23),
    TuningKey("ev_night_charge_end_hour", "EV_NIGHT_CHARGE_END_HOUR", 0, 23),
)

BY_FIELD: dict[str, TuningKey] = {k.field: k for k in TUNING_KEYS}
BY_API_KEY: dict[str, TuningKey] = {k.api_key: k for k in TUNING_KEYS}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt(value: Any) -> str:
    number = _number(value)
    if number is not None and number.is_integer():
        return str(int(number))
    return str(value)


def check_change(
    key: TuningKey, current: Any, new: Any, *, acknowledge_low_export: bool
) -> str | None:
    """Return why ``current`` -> ``new`` is refused, or None if it is allowed."""
    if key.rule is None:
        return None
    cur = _number(current)
    target = _number(new)
    if target is None:
        return f"{key.api_key}: {_fmt(new)} is not a number"
    if key.rule == "export_guide":
        if (cur is None or target < cur) and not acknowledge_low_export:
            was = "an unknown value" if cur is None else _fmt(cur)
            return (
                f"{key.api_key}: lowering the export price guide (from {was} to "
                f"{_fmt(target)} c/kWh) needs acknowledge_below_advised_guide. A sell "
                "floor read off a few weeks of prices rarely holds across seasons."
            )
        return None
    if cur is None:
        return (
            f"{key.api_key}: the current value isn't known (the PowstonAutoTuned script "
            "doesn't set it, so Powston reports only a default), so a safe step can't be "
            "checked. Set it on the Powston website, app.powston.com, first."
        )
    if key.rule == "soc_lower" and target >= cur:
        return None
    if abs(target - cur) > SOC_MAX_STEP:
        step = cur + SOC_MAX_STEP if target > cur else cur - SOC_MAX_STEP
        return (
            f"{key.api_key}: {_fmt(cur)} → {_fmt(target)} moves more than "
            f"{SOC_MAX_STEP} points. Change it in steps of at most {SOC_MAX_STEP} "
            f"(next: {_fmt(step)}) and watch how the battery behaves between steps."
        )
    return None


@dataclass
class TuningPlan:
    """The outcome of checking a set of requested changes."""

    changes: list[dict[str, Any]]
    errors: list[str]
    unchanged: list[str]

    @property
    def body(self) -> dict[str, Any]:
        """Only the changed keys, as Powston names them."""
        return {c["parameter"]: c["to"] for c in self.changes}


def plan_changes(
    current: dict[str, Any],
    requested: dict[str, Any],
    *,
    acknowledge_low_export: bool,
) -> TuningPlan:
    """Check ``requested`` (Powston key -> value) against ``current`` values."""
    plan = TuningPlan(changes=[], errors=[], unchanged=[])
    for api_key, new in requested.items():
        key = BY_API_KEY.get(api_key)
        if key is None:
            plan.errors.append(f"{api_key}: not a parameter Home Assistant can change")
            continue
        old = current.get(api_key)
        if old is not None and _number(old) is not None and _number(new) == _number(old):
            plan.unchanged.append(api_key)
            continue
        if old is not None and old == new:
            plan.unchanged.append(api_key)
            continue
        reason = check_change(key, old, new, acknowledge_low_export=acknowledge_low_export)
        if reason:
            plan.errors.append(reason)
            continue
        plan.changes.append({"parameter": api_key, "from": old, "to": new})
    return plan


def explicit_keys(script: str) -> set[str]:
    """Tuning keys the script assigns literally (`KEY = value` at the start of a line).

    Powston's GET reports these literals; for any other key it reports a schema
    default, which may not be the value in effect (live, 2026-12-10).
    """
    return {
        key
        for key in BY_API_KEY
        if re.search(rf"^[ \t]*{re.escape(key)}[ \t]*=(?!=)", script, re.MULTILINE)
    }


def only_explicit(current: dict[str, Any], scripts: Iterable[str]) -> dict[str, Any]:
    """Current values, with tracked keys no enabled script sets turned into unknowns.

    Keys this integration doesn't track (such as P2P windows) pass through.
    """
    explicit: set[str] = set()
    for script in scripts:
        explicit |= explicit_keys(script)
    return {k: (None if k in BY_API_KEY and k not in explicit else v) for k, v in current.items()}


def _is_auto_tuned(code: dict[str, Any]) -> bool:
    # Powston names the copy it creates "PowstonAutoTuned: <original name>".
    return str(code.get("name") or "").strip().startswith(AUTO_TUNED_SCRIPT)


def auto_tuned_in_effect(codes: Iterable[dict[str, Any]]) -> bool:
    """Whether an enabled PowstonAutoTuned script will act on tuning parameters.

    Powston reads and writes tuning parameters in the PowstonAutoTuned script. When
    another script is the enabled one, a GET returns that script's defaults and a
    POST edits a disabled script, so neither means anything.
    """
    return any(code.get("enabled") and _is_auto_tuned(code) for code in codes)


def enabled_script_names(codes: Iterable[dict[str, Any]]) -> list[str]:
    """Names of the enabled scripts, for messages."""
    return sorted({str(c.get("name") or "unnamed").strip() for c in codes if c.get("enabled")})


def not_in_effect_message(codes: Iterable[dict[str, Any]]) -> str:
    running = ", ".join(enabled_script_names(codes)) or "none"
    return (
        f"Powston applies tuning parameters to the {AUTO_TUNED_SCRIPT} script, but it "
        f"isn't the enabled script on this site (enabled: {running}). A change would "
        "have no effect, and the current values shown are Powston's defaults."
    )
