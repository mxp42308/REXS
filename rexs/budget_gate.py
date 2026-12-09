"""Hard budget gate: location first, then price (with concessions). Soft prefs wait."""
from __future__ import annotations

from .concessions import effective_rent

# Hidden slack is off. Extra room only when the user sets budget.tolerance.


def hard_ceiling(criteria) -> float | None:
    """Strict monthly max, or None if budget is flexible / unset / needs review."""
    budget = getattr(criteria, 'budget', None)
    if not budget:
        return None
    maximum = getattr(budget, 'maximum', None)
    if not maximum or maximum.value is None:
        return None
    if getattr(maximum, 'needs_review', False):
        return None
    if getattr(budget, 'flexibility', None) == 'flexible':
        return None
    try:
        return float(maximum.value)
    except (TypeError, ValueError):
        return None


def allow_up_to(criteria) -> float | None:
    """Max rent that still counts. Adds budget.tolerance only when the user set it."""
    ceiling = hard_ceiling(criteria)
    if ceiling is None:
        return None
    budget = getattr(criteria, 'budget', None)
    extra = getattr(budget, 'tolerance', None) if budget is not None else None
    if extra is None:
        extra = 0.0
    try:
        extra = float(extra)
    except (TypeError, ValueError):
        extra = 0.0
    return ceiling + max(0.0, extra)


def budget_basis(criteria) -> str:
    budget = getattr(criteria, 'budget', None)
    return getattr(budget, 'basis', None) or 'unspecified'


def unit_effective(unit, building_specials=None) -> float | None:
    listed = unit.get('rent_min') if isinstance(unit, dict) else None
    if listed is None:
        return None
    specs = list(unit.get('specials') or [])
    for s in building_specials or []:
        if s and s not in specs:
            specs.append(s)
    # Always recompute — cached effective_rent may ignore building-level specials.
    eff, concession = effective_rent(float(listed), specs, bedrooms=unit.get('bedrooms') if isinstance(unit, dict) else None)
    if isinstance(unit, dict):
        unit['effective_rent'] = eff
        unit['concession_monthly'] = concession
    return eff


def _rent_trusted(unit) -> bool:
    """Only trust prices that look like real monthly rent (not fee noise)."""
    if not isinstance(unit, dict):
        return False
    if unit.get('rent_min') is None:
        return False
    # Legacy/memory rows without confidence: still gate on price.
    if 'rent_confidence' not in unit or unit.get('rent_confidence') is None:
        return True
    return float(unit.get('rent_confidence') or 0.0) >= 0.7


def unit_over_hard_max(unit, criteria, building_specials=None) -> bool:
    """True when the comparable rent is over the hard maximum.

    Base-rent budgets compare the listed rent. Other bases use effective rent.
    Low-confidence rents never hard-fail — a fee scrape must not hide a building.
    """
    limit = allow_up_to(criteria)
    if limit is None:
        return False
    if not _rent_trusted(unit):
        return False
    if budget_basis(criteria) == 'base':
        listed = unit.get('rent_min') if isinstance(unit, dict) else None
        if listed is None:
            return False
        return float(listed) > limit
    eff = unit_effective(unit, building_specials)
    if eff is None:
        return False
    return eff > limit


def priced_units_all_over_max(units, criteria, building_specials=None) -> bool:
    """True when every trusted priced unit is over the stated maximum.

    Unknown-price and low-confidence rents do not trigger a skip.
    """
    limit = allow_up_to(criteria)
    if limit is None:
        return False
    priced = []
    for u in units or []:
        if not _rent_trusted(u):
            continue
        eff = unit_effective(u, building_specials)
        if eff is not None:
            priced.append(eff)
    if not priced:
        return False
    return min(priced) > limit


def memory_clearly_over_budget(mem: dict, criteria) -> bool:
    if not mem:
        return False
    return priced_units_all_over_max(mem.get('units') or [], criteria, mem.get('specials') or [])
