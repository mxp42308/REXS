"""Parse lease specials into net-effective monthly rent.

Formula (12-month lease):
  annual = base * 12
  net    = annual - (base * months_free)   # also weeks→months, $ off
  effective = net / 12
"""
import re

# 1.5 months free / 6 weeks free / free 2 months / 1.5 months off
MONTHS_FREE = re.compile(
    r'(?:'
    r'(\d+(?:\.\d+)?)\s*months?\s*(?:free|off|concession)'
    r'|'
    r'free\s*(\d+(?:\.\d+)?)\s*months?'
    r'|'
    r'(\d+(?:\.\d+)?)\s*mo(?:nth)?\.?\s*(?:free|off)'
    r')',
    re.I,
)
WEEKS_FREE = re.compile(r'(\d+(?:\.\d+)?)\s*weeks?\s*(?:free|off)', re.I)
DOLLARS_OFF = re.compile(
    r'\$\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{2,5})\s*(?:off|toward|towards)',
    re.I,
)
ONE_MONTH = re.compile(
    r'(?:one|a)\s*month\s*(?:free|off|concession)|(?:free|waived)\s*(?:one|a|1)?\s*month(?:\s*(?:of\s*)?rent)?',
    re.I,
)
HALF_MONTH = re.compile(r'(?:half|½|\.5)\s*months?\s*(?:free|off)', re.I)


def months_free_from_specials(specials) -> float:
    """Total months of free rent implied by specials lines (best single stack, not double-count)."""
    best = 0.0
    for raw in specials or []:
        line = str(raw)
        months = 0.0
        m = MONTHS_FREE.search(line)
        if m:
            months = float(next(g for g in m.groups() if g))
        elif HALF_MONTH.search(line):
            months = 0.5
        elif ONE_MONTH.search(line):
            months = 1.0
        else:
            w = WEEKS_FREE.search(line)
            if w:
                months = float(w.group(1)) / 4.345
        if months > best:
            best = months
    return best


def dollars_off_from_specials(specials) -> float:
    total = 0.0
    seen = set()
    for raw in specials or []:
        line = str(raw)
        m = DOLLARS_OFF.search(line)
        if not m:
            continue
        amt = float(m.group(1).replace(',', ''))
        key = round(amt, 2)
        if key in seen:
            continue
        seen.add(key)
        total += amt
    return total


def concession_monthly_value(specials, *, rent_min, term_months=12):
    """Monthly value of concessions averaged over the lease term."""
    if rent_min is None or rent_min <= 0:
        return 0.0
    term = max(1, int(term_months or 12))
    months = months_free_from_specials(specials)
    # Cap free-rent stack at half the term (marketing nonsense).
    months = min(months, term * 0.5)
    dollars = min(dollars_off_from_specials(specials), float(rent_min) * term * 0.5)
    # annual savings = rent*months + dollars; monthly = that / term
    return round((float(rent_min) * months + dollars) / term, 2)


def applicable_specials(specials, *, bedrooms=None):
    """Drop offers that must not change a verified quote.

    Net-effective lines are already in the price. Expired and studio-only
    offers do not apply to other bedroom counts.
    """
    kept = []
    for raw in specials or []:
        line = str(raw)
        low = line.casefold()
        if 'expired' in low or 'offer ended' in low or 'no longer valid' in low:
            continue
        if 'net effective' in low or 'effective rent' in low:
            continue
        if bedrooms not in (None, 0) and re.search(r'studio[\s-]*only|select studios', low):
            continue
        kept.append(line)
    return kept


def lease_term_months(specials, default=12) -> int:
    """Use a term named on the offer ('15-month lease') instead of assuming 12."""
    found = None
    for raw in specials or []:
        m = re.search(r'(\d{1,2})\s*[- ]months?\s+lease', str(raw), re.I)
        if not m:
            continue
        n = int(m.group(1))
        if 1 <= n <= 36:
            found = n
    return found or default


def effective_rent(rent_min, specials, *, term_months=12, bedrooms=None):
    """Net-effective monthly rent.

    base 2450, 1.5 months off, 12-mo lease:
      annual = 2450 * 12
      net    = annual - 2450 * 1.5
      eff    = net / 12
    """
    if rent_min is None:
        return None, 0.0
    specials = applicable_specials(specials, bedrooms=bedrooms)
    base = float(rent_min)
    term = lease_term_months(specials, default=max(1, int(term_months or 12)))
    months = min(months_free_from_specials(specials), term * 0.5)
    dollars = min(dollars_off_from_specials(specials), base * term * 0.5)
    annual = base * term
    net = annual - (base * months) - dollars
    eff = max(0.0, net / term)
    monthly_concession = round(base - eff, 2)
    return round(eff, 2), monthly_concession
