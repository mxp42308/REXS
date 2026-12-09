"""Live inventory scan: TinyFish page reads + heuristic unit extraction + 0–100 fit ranking."""
import re
import time
from collections import defaultdict
from datetime import date, datetime
from urllib.parse import urljoin, urlsplit

from .concessions import effective_rent
from .locations_align import desired_registry_labels
from .market_scope import filter_focus_to_chicago, in_search_market, is_chicago_proper
from .page_fetch import configured, fetch_pages
from .registry import load_registry, normalized, property_queue
from .scan_report import property_outcome
from .tinyfish_client import TinyFishError

INVENTORY_PATH = re.compile(
    r'(availab|vacanc|vacant|floor.?plan|floorplan|apartments?/|units?/|homes?/|pricing|inventory)',
    re.I,
)
SPECIALS_PATH = re.compile(r'(special|concession|offer|promo|incentive|deal)', re.I)
BLOCKED_INVENTORY = re.compile(r'(securecafe|rentcafe\.com/.*/(login|guestlogin|userlogin)|facebook\.com|instagram\.com|application_authentication|residentlogin)', re.I)
SPECIAL_HINT = re.compile(
    r'(?:'
    r'\d+\s*(?:weeks?|months?)\s*free'
    r'|free\s*(?:month|months?|rent)'
    r'|\$\s*[\d,]+\s*(?:off|toward|towards|gift)'
    r'|(?:move[\s-]?in|leasing)\s+special'
    r'|limited[\s-]?time'
    r'|net\s*effective'
    r'|look\s*and\s*lease'
    r'|waived\s+(?:admin|application|amenity|deposit|fee)'
    r'|(?:one|1)\s*month\s*(?:free|concession)'
    r'|concession'
    r'|special\s*offer'
    r'|promotional?\s+rate'
    r')',
    re.I,
)
PRICE = re.compile(r'\$\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{3,5})(?:\.\d{2})?')
# Explicit monthly rent cues beat bare dollar amounts (fees/deposits litter the same cards).
RENT_CUE = re.compile(
    r'(?:'
    r'(?:starting\s+at|from|rent(?:al)?|monthly|mo(?:nth)?\.?|/mo(?:nth)?|per\s+month|lease\s+rate)'
    r'\s*[:=]?\s*\$\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{3,5})(?:\.\d{2})?'
    r'|'
    r'\$\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{3,5})(?:\.\d{2})?\s*(?:[-–—to]+\s*\$\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{3,5})(?:\.\d{2})?)?\s*(?:/mo(?:nth)?|per\s+month|monthly)'
    r')',
    re.I,
)
RENT_RANGE = re.compile(
    r'\$\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{3,5})(?:\.\d{2})?\s*[-–—to]+\s*\$\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{3,5})(?:\.\d{2})?',
    re.I,
)
FEE_CONTEXT = re.compile(
    r'(application|admin(?:istrative)?|amenit(?:y|ies)|pet\s*fee|pet\s*deposit|parking|garage|'
    r'security\s*deposit|deposit|holding|move[\s-]?in\s*fee|trash|technology|valet|'
    r'package|storage|bike|key\s*fob|background|credit\s*check|non[\s-]?refundable|'
    r'concession|special|waived|fee\b)',
    re.I,
)
RENT_CONTEXT = re.compile(
    r'(rent|monthly|/mo|per\s*month|starting\s*at|lease|priced?\s*from|base\s*rent)',
    re.I,
)
BEDS = re.compile(r'\b(?:studio|convertible|(?:one|two|three|four|\d)\s*(?:bed(?:room)?s?|br))\b', re.I)
BATHS = re.compile(
    r'\b((?:\d+(?:\.\d+)?)|one|two|three|four)\s*(?:bath(?:room)?s?|ba)\b'
    r'|\b(?:bath(?:room)?s?|ba)\s*[:=]?\s*((?:\d+(?:\.\d+)?)|one|two|three|four)\b',
    re.I,
)
UNIT_NO = re.compile(r'(?:#|unit\s*)([A-Za-z]?\d{2,5}[A-Za-z]?)\b', re.I)
SQFT = re.compile(r'(\d{3,4})\s*(?:sq\.?\s*ft|sqft|SF)\b', re.I)
AVAIL_DATE = (
    r'\d{1,2}/\d{1,2}/\d{2,4}|'
    r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}(?:,?\s+\d{4})?'
)
AVAIL = re.compile(
    rf'\b(?:available(?:\s*:?\s*(?:now|{AVAIL_DATE}))?|'
    rf'now leasing|move[\s-]?in\s+ready|{AVAIL_DATE})\b', re.I,
)
UNIT_ROW = re.compile(r'^[ \t]*(?:#|Unit[ \t]+)[A-Za-z]?\d{2,5}[A-Za-z]?\b', re.I | re.M)
# DOM / URL cues for live inventory matrices (not marketing homepages).
AVAILABILITY_CUE = re.compile(
    r'(availab|vacanc|vacant|floor.?plan|unit.?list|unit.?grid|pricing|inventory|'
    r'lease.?now|apartments?-?available|homes?-?available|check.?availability)',
    re.I,
)
WORD_BEDS = {'studio': 0, 'convertible': 0, 'one': 1, 'two': 2, 'three': 3, 'four': 4}
WORD_BATHS = {'one': 1.0, 'two': 2.0, 'three': 3.0, 'four': 4.0}
# Floorplan marketing "$2,400 – $5,100" is not a real unit price.
FLOORPLAN_RANGE_RATIO = 1.2
# Chicago-ish monthly rent band. Below this is almost always a fee when unlabeled.
RENT_FLOOR = 900.0
RENT_CEILING = 12000.0


def inventory_ready():
    return configured()


def _abs(base, href):
    if not href:
        return None
    u = urljoin(base, href)
    p = urlsplit(u)
    if p.scheme not in ('http', 'https') or not p.netloc:
        return None
    return u


def discover_inventory_urls(homepage, links, max_urls=1):
    """Prefer public availability / vacancy / floorplan pages; skip login and social traps."""
    ranked = []
    for href in links or []:
        u = _abs(homepage, href)
        if not u or BLOCKED_INVENTORY.search(u):
            continue
        if not _same_property_host(homepage, u):
            continue
        path = urlsplit(u).path or '/'
        score = 0
        if INVENTORY_PATH.search(path) or INVENTORY_PATH.search(u):
            score += 5
        if re.search(r'availab|vacanc|vacant', path, re.I):
            score += 6
        if re.search(r'floor', path, re.I):
            score += 3
        if re.search(r'unit|pricing|inventory', path, re.I):
            score += 2
        if score:
            ranked.append((score, u))
    out, seen = [], set()
    for _, u in sorted(ranked, key=lambda x: (-x[0], x[1])):
        key = u.rstrip('/').casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(u)
        if len(out) >= max_urls:
            break
    if not out:
        out = [homepage]
    return out


def discover_specials_urls(homepage, links, max_urls=1):
    """Find specials / concessions / offers pages for rastreo."""
    ranked = []
    for href in links or []:
        u = _abs(homepage, href)
        if not u or BLOCKED_INVENTORY.search(u):
            continue
        path = urlsplit(u).path or '/'
        score = 0
        if SPECIALS_PATH.search(path) or SPECIALS_PATH.search(u):
            score += 6
        if re.search(r'concession|incentive|promo', path, re.I):
            score += 3
        if score:
            ranked.append((score, u))
    out, seen = [], set()
    home_key = homepage.rstrip('/').casefold()
    for _, u in sorted(ranked, key=lambda x: (-x[0], x[1])):
        key = u.rstrip('/').casefold()
        if key in seen or key == home_key:
            continue
        seen.add(key)
        out.append(u)
        if len(out) >= max_urls:
            break
    return out


def extract_specials(text, *, limit=6):
    """Scout current lease specials / concessions from page text."""
    if not text:
        return []
    found, seen = [], set()
    # Prefer whole lines that carry a specials cue.
    for raw in text.splitlines():
        line = re.sub(r'\s+', ' ', raw).strip(' -•*\t')
        if len(line) < 8 or len(line) > 180:
            continue
        if not SPECIAL_HINT.search(line):
            continue
        # Skip pure nav / legalese.
        if re.search(r'privacy|terms of|cookie|apply now$|schedule a tour$', line, re.I):
            continue
        key = line.casefold()
        if key in seen:
            continue
        seen.add(key)
        found.append(line)
        if len(found) >= limit:
            return found
    # Fallback: window around cue if line-splitting failed (dense HTML→text).
    if not found:
        for m in SPECIAL_HINT.finditer(text):
            a = max(0, m.start() - 40)
            b = min(len(text), m.end() + 80)
            snippet = re.sub(r'\s+', ' ', text[a:b]).strip(' -•*')
            if len(snippet) < 8:
                continue
            key = snippet.casefold()
            if key in seen:
                continue
            seen.add(key)
            found.append(snippet[:160])
            if len(found) >= limit:
                break
    return found


def _beds_from_text(chunk):
    m = BEDS.search(chunk)
    if not m:
        return None
    raw = re.sub(r'[\s-]+', ' ', m.group().casefold())
    if 'studio' in raw or 'convertible' in raw:
        return 0
    first = raw.split()[0]
    if first.isdigit():
        return int(first)
    return WORD_BEDS.get(first)


def _baths_from_text(chunk):
    m = BATHS.search(chunk or '')
    if not m:
        return None
    raw = (m.group(1) or m.group(2) or '').casefold()
    if raw in WORD_BATHS:
        return WORD_BATHS[raw]
    try:
        return float(raw)
    except ValueError:
        return None


def _is_floorplan_marketing_range(rent_min, rent_max) -> bool:
    if rent_min is None or rent_max is None:
        return False
    try:
        lo, hi = float(rent_min), float(rent_max)
    except (TypeError, ValueError):
        return False
    return hi > lo * FLOORPLAN_RANGE_RATIO


def harvest_availability_regions_from_html(html: str) -> str:
    """Pull text from HTML nodes whose id/class/aria look like availability/vacancy matrices."""
    if not html:
        return ''
    # Lightweight tag scan — Playwright also does a live DOM harvest; this covers cached HTML.
    pieces, seen = [], set()
    for m in re.finditer(
        r'<(?P<tag>section|div|table|ul|ol|main|article|aside)\b([^>]*?)>(?P<body>.*?)</(?P=tag)>',
        html,
        flags=re.I | re.S,
    ):
        attrs = m.group(2) or ''
        if not AVAILABILITY_CUE.search(attrs):
            continue
        text = _html_to_text_local(m.group('body'))
        if len(text) < 40 or len(text) > 80_000:
            continue
        key = text[:160].casefold()
        if key in seen:
            continue
        seen.add(key)
        pieces.append(text)
        if len(pieces) >= 8:
            break
    return '\n\n'.join(pieces)


def _html_to_text_local(html: str) -> str:
    text = re.sub(r'(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>', ' ', html or '')
    text = re.sub(r'(?i)<br\s*/?>', '\n', text)
    text = re.sub(r'(?i)</(p|div|li|h[1-6]|tr|td|th|section|article)>', '\n', text)
    text = re.sub(r'(?s)<[^>]+>', ' ', text)
    text = re.sub(r'&nbsp;', ' ', text)
    text = re.sub(r'[ \t]+\n', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = re.sub(r'[ \t]{2,}', ' ', text)
    return text.strip()


def _money(raw):
    return float(str(raw).replace(',', ''))


def _in_rent_band(n):
    return RENT_FLOOR <= n <= RENT_CEILING


def _snippet(chunk, start, end, pad=48):
    a = max(0, start - pad)
    b = min(len(chunk), end + pad)
    return re.sub(r'\s+', ' ', chunk[a:b]).strip()[:160]


def extract_rent(chunk):
    """Return (rent_min, rent_max, confidence, evidence_snippet) for monthly unit rent.

    Ignores application/admin/pet/parking/deposit fees that sit next to real rents.
    """
    if not chunk:
        return None, None, 0.0, None

    # A real $A–$B span wins over a "from $A" cue so the high end is kept.
    ranged = []
    for m in RENT_RANGE.finditer(chunk):
        lo, hi = _money(m.group(1)), _money(m.group(2))
        if not (_in_rent_band(lo) and _in_rent_band(hi)):
            continue
        if hi < lo:
            lo, hi = hi, lo
        if hi > lo * 3.5:
            continue
        window = chunk[max(0, m.start() - 48): m.end() + 48]
        if FEE_CONTEXT.search(window) and not RENT_CONTEXT.search(window):
            continue
        ranged.append((lo, hi, _snippet(chunk, m.start(), m.end())))
    spread = [row for row in ranged if row[1] > row[0]]
    if spread:
        lo = min(a for a, _, _ in spread)
        hi = max(b for _, b, _ in spread)
        ev = next(s for a, b, s in spread if a == lo)
        return lo, hi, 0.55, ev

    # 1) Explicit rent cues /mo are strongest.
    cued = []
    for m in RENT_CUE.finditer(chunk):
        window = chunk[max(0, m.start() - 40): m.end() + 24]
        if FEE_CONTEXT.search(window) and not re.search(r'starting\s+at|base\s*rent|\brent\b', window, re.I):
            continue
        nums = [_money(g) for g in m.groups() if g]
        nums = [n for n in nums if _in_rent_band(n)]
        if nums:
            cued.append((min(nums), max(nums), _snippet(chunk, m.start(), m.end())))
    if cued:
        lo = min(a for a, _, _ in cued)
        hi = max(b for _, b, _ in cued)
        ev = next(s for a, b, s in cued if a == lo)
        return lo, hi, 0.95, ev

    # 2) $A – $B ranges that look like monthly rent (both in band, not fee-framed).
    ranged = []
    for m in RENT_RANGE.finditer(chunk):
        lo, hi = _money(m.group(1)), _money(m.group(2))
        if not (_in_rent_band(lo) and _in_rent_band(hi)):
            continue
        if hi < lo:
            lo, hi = hi, lo
        # Wild spreads are usually fee+rent or marketing junk.
        if hi > lo * 3.5:
            continue
        window = chunk[max(0, m.start() - 48): m.end() + 48]
        if FEE_CONTEXT.search(window) and not RENT_CONTEXT.search(window):
            continue
        ranged.append((lo, hi, _snippet(chunk, m.start(), m.end())))
    if ranged:
        lo = min(a for a, _, _ in ranged)
        hi = max(b for _, b, _ in ranged)
        ev = next(s for a, b, s in ranged if a == lo)
        return lo, hi, 0.85, ev

    # 3) Bare $ amounts: keep only in-band dollars whose local context is not a fee.
    scored = []
    for m in PRICE.finditer(chunk):
        n = _money(m.group(1))
        if not _in_rent_band(n):
            continue
        window = chunk[max(0, m.start() - 56): m.end() + 56]
        if FEE_CONTEXT.search(window) and not RENT_CONTEXT.search(window):
            continue
        score = 1
        if RENT_CONTEXT.search(window):
            score += 3
        if BEDS.search(window) or SQFT.search(window) or UNIT_NO.search(window):
            score += 1
        scored.append((score, n, _snippet(chunk, m.start(), m.end())))
    if not scored:
        return None, None, 0.0, None
    scored.sort(key=lambda x: (-x[0], x[1]))
    best = [n for s, n, _ in scored if s == scored[0][0] or s >= 3]
    if not best:
        best = [n for _, n, _ in scored]
    # Prefer the cluster of higher-confidence amounts; drop lone outliers far below peers.
    best_sorted = sorted(best)
    if len(best_sorted) >= 2 and best_sorted[-1] >= best_sorted[0] * 3:
        best_sorted = [n for n in best_sorted if n >= best_sorted[-1] * 0.35]
    conf = 0.7 if scored[0][0] >= 3 else 0.45
    ev = next((s for sc, n, s in scored if n == best_sorted[0]), scored[0][2])
    return best_sorted[0], best_sorted[-1], conf, ev


def address_belongs_to_property(unit_address, property_meta) -> bool:
    """Drop cross-building leaks from multi-market management sites."""
    prop_addr = (property_meta or {}).get('address') or ''
    prop_name = (property_meta or {}).get('name') or ''
    if not unit_address:
        return True  # no conflicting address on card
    ua = normalized(unit_address)
    pa = normalized(prop_addr)
    if not ua:
        return True
    if pa and (pa in ua or ua in pa):
        return True
    # Street number + first token match
    prop_num = re.match(r'(\d+)', prop_addr or '')
    unit_num = re.match(r'(\d+)', str(unit_address))
    if prop_num and unit_num and prop_num.group(1) == unit_num.group(1):
        # Same street number on a different street is not the same building.
        def _street(addr):
            rest = re.sub(r'^\s*\d+\s*', '', str(addr or ''))
            m = re.match(r'(?:[NSEW]\.?\s+)?([A-Za-z]+)', rest)
            return m.group(1).casefold() if m else ''
        ps, us = _street(prop_addr), _street(unit_address)
        if ps and us and ps != us:
            return False
        return True
    # Explicitly different street numbers → reject
    if prop_num and unit_num and prop_num.group(1) != unit_num.group(1):
        # Allow if property name appears in unit address blob
        if prop_name and normalized(prop_name) and normalized(prop_name) in ua:
            return True
        return False
    return True


NEGATIVE_AVAIL = re.compile(
    r'\b(?:not\s+available|unavailable|sold\s+out|no\s+longer\s+available)\b',
    re.I,
)
LEASING_HOSTS = (
    'rentcafe.com', 'securecafe.com', 'realpage.com', 'entrata.com',
    'appfolio.com', 'yardi.com', 'knockrentals.com', 'apartments.com',
)


def _host(url: str) -> str:
    return urlsplit(url or '').netloc.casefold().removeprefix('www.')


def _same_property_host(homepage: str, url: str) -> bool:
    home = _host(homepage)
    host = _host(url)
    if not home or not host:
        return False
    if host == home or host.endswith('.' + home) or home.endswith('.' + host):
        return True
    return any(host == known or host.endswith('.' + known) for known in LEASING_HOSTS)


def source_domain_matches(unit) -> bool:
    """Reject units scraped from a different building's site.

    Known leasing platforms may host the target inventory. A lookalike domain
    (commodorerva.com vs livecommodore.com) does not.
    """
    site = _host((unit or {}).get('website_url') or '')
    src = _host((unit or {}).get('source_url') or (unit or {}).get('unit_url') or '')
    if not site or not src:
        return True
    if src == site or src.endswith('.' + site) or site.endswith('.' + src):
        return True
    if unit.get('extract_source') == 'network':
        from .property_source import configured_urls
        try:
            if unit.get('source_url') in configured_urls(unit.get('property_id')):
                return True
        except (TypeError, ValueError, AttributeError):
            pass
    return any(src == host or src.endswith('.' + host) for host in LEASING_HOSTS)


def _availability_chunks(text: str) -> list[str]:
    """Build tight card windows: prefer bed+price co-located lines (real availability rows)."""
    if not text:
        return []
    # One card per "Unit NNN" block so neighboring rows cannot share a price.
    unit_blocks = re.split(r'(?=(?:^|\n)\s*Unit\s+[A-Za-z]?\d+)', text)
    if len(unit_blocks) > 1:
        cards = []
        for block in unit_blocks:
            block = block.strip()
            if not block:
                continue
            if (PRICE.search(block) or RENT_CUE.search(block) or RENT_RANGE.search(block)) and (
                BEDS.search(block) or UNIT_NO.search(block)
            ):
                cards.append(block[:900])
        if cards:
            return cards
    chunks: list[str] = []
    # 1) Table / matrix style: short lines that already carry beds + $ together.
    for raw in text.splitlines():
        line = re.sub(r'\s+', ' ', raw).strip()
        if len(line) < 12 or len(line) > 220:
            continue
        if not PRICE.search(line) and not RENT_CUE.search(line):
            continue
        if not (BEDS.search(line) or UNIT_NO.search(line)):
            continue
        chunks.append(line)

    # 2) Heading cards (## Plan A …) — keep only if beds + rent sit in the same card.
    heading_chunks = re.split(r'(?=^#{2,3}\s+)', text, flags=re.M)
    has_headings = len(heading_chunks) > 1 or (heading_chunks and re.match(r'^#{2,3}\s+', heading_chunks[0] or ''))
    if has_headings:
        for c in heading_chunks:
            c = (c or '').strip()
            if not c:
                continue
            if BEDS.search(c) and (PRICE.search(c) or RENT_CUE.search(c)):
                chunks.append(c[:900])

    # 3) Tight windows around rent cues that also mention beds nearby.
    for m in list(RENT_CUE.finditer(text)) + list(RENT_RANGE.finditer(text)):
        a = max(0, m.start() - 100)
        b = min(len(text), m.end() + 100)
        window = text[a:b]
        if BEDS.search(window) or UNIT_NO.search(window):
            chunks.append(window)
    if not chunks:
        for m in PRICE.finditer(text):
            a = max(0, m.start() - 90)
            b = min(len(text), m.end() + 90)
            window = text[a:b]
            if BEDS.search(window) and (RENT_CONTEXT.search(window) or RENT_CUE.search(window)):
                chunks.append(window)
    return chunks


def parse_units_from_markdown(text, *, source_url, property_meta, floorplan_detail=False):
    """Extract units from availability-ish text: beds (+ baths) must sit with a real price.

    Marketing floorplan ranges ($2.4k–$5k) are kept only as low-confidence leads —
    they are not treated as a confirmed unit price.
    """
    if not text:
        return []
    rows = list(UNIT_ROW.finditer(text)) if floorplan_detail else []
    plan_beds = plan_baths = None
    if rows:
        specs = [line for line in text[:rows[0].start()].splitlines()
                 if BEDS.search(line) and (BATHS.search(line) or SQFT.search(line))]
        bedroom_counts = {_beds_from_text(line) for line in specs}
        if len(bedroom_counts) == 1:
            plan_beds = bedroom_counts.pop()
            plan_baths = _baths_from_text(specs[-1])
        boundaries = [row.start() for row in rows] + [len(text)]
        chunks = [text[start:end][:400] for start, end in zip(boundaries, boundaries[1:])]
    else:
        chunks = _availability_chunks(text)
    units = []
    for chunk in chunks:
        rent_min, rent_max, rent_conf, rent_ev = extract_rent(chunk)
        beds = _beds_from_text(chunk)
        baths = _baths_from_text(chunk)
        if beds is None and plan_beds is not None:
            beds = plan_beds
            if baths is None:
                baths = plan_baths
        unit_m = UNIT_NO.search(chunk)
        sqft_m = SQFT.search(chunk)
        # Hard rule: a shortlisted unit needs bedrooms + an in-band rent in the same card.
        if beds is None or rent_min is None:
            continue
        if rent_conf < 0.45:
            continue
        marketing_range = _is_floorplan_marketing_range(rent_min, rent_max)
        if marketing_range:
            # Keep both ends. A range is not an exact vacant-unit quote.
            rent_conf = min(rent_conf, 0.55)
            price_field = 'floorplan_range'
        else:
            price_field = 'page_text'
            if rent_max is None:
                rent_max = rent_min
        neg = NEGATIVE_AVAIL.search(chunk)
        avail_m = None if neg else AVAIL.search(chunk)
        title = None
        for line in chunk.splitlines():
            s = re.sub(r'^#{1,6}\s*', '', line).strip()
            if len(s) >= 2 and not s.startswith('$') and not s.startswith('*') and not s.startswith('|'):
                title = s[:120]
                break
        chunk_specials = extract_specials(chunk, limit=4)
        units.append({
            'property_id': property_meta['id'],
            'property_name': property_meta.get('name'),
            'location_label': property_meta.get('location_label'),
            'address': property_meta.get('address'),
            'city_from_address': property_meta.get('city_from_address'),
            'state_from_address': property_meta.get('state_from_address'),
            'floorplan': title,
            'unit_number': unit_m.group(1) if unit_m else None,
            'bedrooms': beds,
            'bathrooms': baths,
            'sqft': int(sqft_m.group(1)) if sqft_m else None,
            'rent_min': rent_min,
            'rent_max': rent_max,
            'rent_confidence': rent_conf,
            'price_url': source_url,
            'price_snippet': rent_ev,
            'price_field': price_field,
            'price_basis': 'range' if price_field == 'range' else 'exact',
            'availability': neg.group(0) if neg else (avail_m.group(0) if avail_m else None),
            'availability_state': 'unavailable' if neg else ('available' if avail_m else 'unknown'),
            'specials': chunk_specials,
            'unit_url': source_url,
            'floorplan_url': source_url,
            'source_url': source_url,
            'website_url': property_meta.get('website_url'),
            'maps_url': property_meta.get('maps_url'),
            'extract_source': 'html',
            'watch': False,
            'lat': property_meta.get('lat'),
            'lng': property_meta.get('lng'),
        })
    page_specials = extract_specials(text, limit=6)
    unique, seen = [], set()
    for u in units:
        if not address_belongs_to_property(u.get('address'), property_meta):
            continue
        key = (u['floorplan'], u['unit_number'], u['bedrooms'], u['bathrooms'], u['rent_min'], u['sqft'])
        if key in seen:
            continue
        seen.add(key)
        merged = list(u.get('specials') or [])
        have = {s.casefold() for s in merged}
        for s in page_specials:
            if s.casefold() in have:
                continue
            have.add(s.casefold())
            merged.append(s)
        u['specials'] = merged[:8]
        eff, concession = effective_rent(u.get('rent_min'), u['specials'], bedrooms=u.get('bedrooms'))
        u['effective_rent'] = eff
        u['concession_monthly'] = concession
        unique.append(u)
    return unique[:40]


def _attach_cached_coords(prop):
    """Attach lat/lng + broker map overlay (KML) or geocode disk cache (no network)."""
    try:
        from .property_map_kml import attach_map_overlay
        prop = attach_map_overlay(prop)
    except Exception:
        pass
    if prop.get('lat') is not None and prop.get('lng') is not None:
        return prop
    try:
        from .geocode_registry import coords_for_property
        hit = coords_for_property(prop)
        if hit and hit.get('lat') is not None:
            return {**prop, 'lat': hit['lat'], 'lng': hit['lng']}
    except Exception:
        pass
    addr = prop.get('address')
    if not addr:
        return prop
    try:
        from .geocode import _load_cache
        hit = _load_cache().get(normalized(addr))
        if hit and hit.get('lat') is not None:
            return {**prop, 'lat': hit['lat'], 'lng': hit['lng']}
    except Exception:
        pass
    return prop


def shortlist_properties(criteria):
    """City of Chicago buildings in aligned neighborhoods that have a website.

    Suburbs and Indiana never enter the inventory shortlist — Chicago only.
    """
    raw_focus = desired_registry_labels(criteria.locations)
    focus = filter_focus_to_chicago(raw_focus)
    dropped = [x for x in raw_focus if x not in focus]
    if not focus:
        msg = ['No Chicago neighborhood labels aligned to the property network.']
        if dropped:
            msg.append('Outside Chicago (dropped): ' + ', '.join(dropped))
        return [], [], msg
    queue = property_queue(load_registry(), focus, 0, 5000)
    by_label = defaultdict(list)
    skipped_out_of_market = 0
    focus_keys = {normalized(x) for x in focus}
    for p in queue['properties']:
        if p.get('priority') != 'focus_location' or not p.get('website_url'):
            continue
        # Hard scope: only scrape websites whose registry neighborhood is enabled.
        label = p.get('location_label') or ''
        if normalized(label) not in focus_keys:
            skipped_out_of_market += 1
            continue
        if not in_search_market(p) or not is_chicago_proper(p):
            skipped_out_of_market += 1
            continue
        by_label[label].append(_attach_cached_coords(p))
    # Round-robin across neighborhoods so one label cannot dominate scrape order.
    picked, idxs = [], {k: 0 for k in by_label}
    labels = sorted(by_label.keys())
    while True:
        progressed = False
        for label in labels:
            i = idxs[label]
            rows = by_label[label]
            if i < len(rows):
                picked.append(rows[i])
                idxs[label] = i + 1
                progressed = True
        if not progressed:
            break
    unmatched = list(queue.get('unmatched_focus_labels') or [])
    if dropped:
        unmatched.append('Outside Chicago (dropped from search): ' + ', '.join(dropped))
    if skipped_out_of_market:
        unmatched.append(f'{skipped_out_of_market} out-of-market buildings skipped (Chicago-only).')
    return picked, focus, unmatched


def _avail_date(text):
    m = re.search(r'(\d{1,2})/(\d{1,2})/(\d{2,4})', str(text or ''))
    if not m:
        return None
    month, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _apply_requirement_gates(unit, criteria, hard_failures, parts):
    """Mandatory brief items stay pending or fail. They never become a hard hit by omission."""
    move = getattr(criteria, 'move_in', None)
    if move is not None and getattr(move, 'relation', None) == 'by' and getattr(move, 'date', None):
        try:
            deadline = date.fromisoformat(str(move.date)[:10])
        except ValueError:
            deadline = None
        avail = _avail_date(unit.get('availability'))
        if deadline and avail and avail > deadline:
            hard_failures.append('move_in_after_deadline')
            parts.append((20, 0, f"Available {avail.isoformat()} is after the {deadline.isoformat()} move-in deadline."))

    laundry = str(unit.get('laundry') or '').casefold().replace('-', '_')
    if criteria.laundry == 'in_unit_required':
        if laundry in ('shared_only', 'shared', 'none', 'no'):
            hard_failures.append('laundry_required_unmet')
            parts.append((15, 0, 'In-unit laundry is required and this unit only has shared laundry.'))
        elif laundry not in ('in_unit', 'in_unit_washer', 'washer_dryer', 'washerdryer'):
            hard_failures.append('laundry_unconfirmed')
            parts.append((15, 0, 'In-unit laundry is required and is not confirmed for this unit.'))
    elif criteria.laundry == 'in_unit_preferred':
        parts.append((5, 55, 'In-unit laundry preferred; not verified on this page snippet.'))

    for req in getattr(criteria, 'requirements', None) or []:
        if getattr(req, 'priority', None) != 'required':
            continue
        topic = (getattr(req, 'topic', '') or '').casefold()
        desc = (getattr(req, 'description', '') or '').casefold()
        if topic != 'pets' and 'dog' not in desc and 'pet' not in desc:
            continue
        pets = unit.get('pets_allowed')
        if pets is False:
            hard_failures.append('pets_required_unmet')
            parts.append((15, 0, 'Pets are required and this unit does not allow them.'))
        elif pets is None:
            hard_failures.append('pets_unconfirmed')
            parts.append((15, 0, 'Pets are required and the pet policy is still unknown.'))


def score_unit(unit, criteria):
    """0–100 fit. Location, then price (with concessions). Soft prefs only after price clears.

    Hard over-budget is a gate — laundry/etc. do not get scored when price already fails.
    """
    from .budget_gate import hard_ceiling, unit_over_hard_max

    parts = []  # (weight, points_0_100, reason)
    hard_failures = []
    reasons = []

    parts.append((20, 100, f"Location shortlist: {unit.get('location_label') or 'matched neighborhood'}."))

    budget = criteria.budget
    listed = unit.get('rent_min')
    if unit.get('effective_rent') is None and listed is not None:
        eff, concession = effective_rent(listed, unit.get('specials') or [])
        unit['effective_rent'] = eff
        unit['concession_monthly'] = concession
    rent = unit.get('effective_rent') if unit.get('effective_rent') is not None else listed
    rent_conf = float(unit.get('rent_confidence') or (0.8 if listed is not None else 0.0))
    ceiling = hard_ceiling(criteria)
    raw_ceiling = budget.maximum.value if budget.maximum and budget.maximum.value is not None else None
    target = budget.target.value if budget.target and budget.target.value is not None else None
    flexible = budget.flexibility == 'flexible'

    # --- PRICE GATE (after location) ---
    if listed is not None and rent_conf < 0.5:
        parts.append((10, 35, f"Rent ${listed:,.0f} looks uncertain (possible fee/deposit noise)."))
    if listed is not None and unit.get('price_url'):
        snip = unit.get('price_snippet')
        cite = f"Price cited from {unit['price_url']}"
        if snip:
            cite += f' (“{snip[:90]}”)'
        parts.append((2, 100 if rent_conf >= 0.7 else 50, cite))
    if unit.get('concession_monthly'):
        parts.append((4, 100, f"Net-effective ~${rent:,.0f}/mo after concessions (~${unit['concession_monthly']:,.0f}/mo value)."))
    over_hard = unit_over_hard_max(unit, criteria)
    if ceiling is not None or target is not None or raw_ceiling is not None:
        if rent is None:
            hard_failures.append('rent_unknown')
            parts.append((40, 15, 'Monthly rent not found — cannot trust budget fit.'))
        elif over_hard:
            hard_failures.append('over_budget')
            parts.append((40, 0, f"Effective rent ${rent:,.0f} is over the maximum ${ceiling:,.0f} — skip."))
        elif ceiling is not None and rent <= ceiling:
            pts = 100 if rent_conf >= 0.7 else 70
            parts.append((40, pts, f"Effective rent from ${rent:,.0f} is within the maximum."))
        elif raw_ceiling is not None and rent <= raw_ceiling:
            pts = 100 if rent_conf >= 0.7 else 70
            parts.append((40, pts, f"Effective rent from ${rent:,.0f} is within the maximum."))
        elif target is not None and rent <= target:
            pts = 100 if rent_conf >= 0.7 else 70
            parts.append((40, pts, f"Effective rent from ${rent:,.0f} is at/under the target."))
        elif target is not None and rent <= target * 1.15:
            parts.append((40, 80 if rent_conf >= 0.7 else 55, f"Effective rent from ${rent:,.0f} is near the target."))
        elif raw_ceiling is not None and flexible and rent > raw_ceiling:
            parts.append((40, 55, f"Effective rent from ${rent:,.0f} is above the noted ceiling, but budget is flexible."))
        else:
            parts.append((40, 35, f"Effective rent from ${rent:,.0f} is above the preferred range."))
    elif rent is not None:
        parts.append((20, 70 if rent_conf >= 0.7 else 40, f"Rent observed from ${rent:,.0f}; brief had no dollar target."))
    else:
        hard_failures.append('rent_unknown')
        parts.append((25, 20, 'Monthly rent missing from the page extract.'))

    # Soft factors only if price did not hard-fail.
    if 'over_budget' not in hard_failures:
        beds_wanted = {u.bedrooms for u in criteria.unit_options}
        if beds_wanted:
            if unit.get('bedrooms') in beds_wanted:
                parts.append((20, 100, f"Bedrooms ({unit['bedrooms']}) match the brief."))
            elif unit.get('bedrooms') is None:
                hard_failures.append('bedroom_unknown')
                parts.append((20, 5, 'Bedroom count missing — cannot confirm the unit matches the brief.'))
            else:
                hard_failures.append('bedroom_mismatch')
                parts.append((20, 5, f"Bedrooms ({unit['bedrooms']}) conflict with accepted options {sorted(beds_wanted)}."))
        elif unit.get('bedrooms') is not None:
            parts.append((6, 70, f"Bedrooms observed ({unit['bedrooms']}); brief left unit type open."))

        # Bed/bath pairs. Unknown baths fail when every accepted option names a bath count.
        # (1 bed / 1 bath) or (2 bed / 2 bath) does not accept 1 bed / 2 bath.
        options = list(criteria.unit_options or [])
        if options and all(getattr(opt, 'bathrooms', None) is not None for opt in options):
            baths = unit.get('bathrooms')
            if baths is None:
                hard_failures.append('bathroom_unknown')
                parts.append((8, 0, 'Bathroom count is required and was not found on this unit.'))
            else:
                pair = (unit.get('bedrooms'), float(baths))
                accepted = {(opt.bedrooms, float(opt.bathrooms)) for opt in options}
                if pair in accepted:
                    parts.append((8, 100, f"Bed/bath {pair[0]}/{pair[1]:g} matches the brief."))
                else:
                    hard_failures.append('bed_bath_mismatch')
                    parts.append((8, 0, f"Bed/bath {pair[0]}/{pair[1]:g} is not one of the requested pairs."))
        else:
            baths_wanted = {opt.bathrooms for opt in options if opt.bathrooms is not None}
            if baths_wanted and unit.get('bathrooms') is not None:
                if unit.get('bathrooms') in baths_wanted:
                    parts.append((8, 100, f"Baths ({unit['bathrooms']}) match the brief."))
                else:
                    hard_failures.append('bathroom_mismatch')
                    parts.append((8, 10, f"Baths ({unit['bathrooms']}) conflict with accepted options {sorted(baths_wanted)}."))

        if unit.get('price_field') in ('floorplan_range', 'range') or unit.get('price_basis') == 'range' or _is_floorplan_marketing_range(unit.get('rent_min'), unit.get('rent_max')):
            hard_failures.append('price_not_unit_specific')
            parts.append((15, 10, 'Price is a range, not one vacant unit lease rate.'))

        _apply_requirement_gates(unit, criteria, hard_failures, parts)

        if unit.get('availability'):
            parts.append((8, 100, f"Availability cue: {unit['availability']}."))
        else:
            parts.append((8, 50, 'No clear availability date/status on the extracted card.'))

        specials = [s for s in (unit.get('specials') or []) if s]
        if specials:
            parts.append((6, 100, 'Specials/concessions spotted: ' + specials[0][:90]))
        else:
            parts.append((3, 50, 'No current specials detected on the scraped pages.'))
    else:
        reasons.append('Skipped soft prefs (laundry, etc.) — price already fails the hard max.')

    if unit.get('watch'):
        hard_failures.append('uncertain_scrape')
        parts.append((8, 40, unit.get('watch_reason') or 'Unconfirmed inventory — site hung or partial.'))

    total_w = sum(w for w, _, _ in parts) or 1
    score = sum(w * pts for w, pts, _ in parts) / total_w
    score = max(0.0, min(100.0, score))
    # Clear hard conflicts cannot look like strong fits even when location/availability are good.
    if hard_failures:
        score = min(score, 35.0)
    for _, _, reason in parts:
        reasons.append(reason)

    if hard_failures:
        tier = 'conflict'
    elif score >= 90 and rent is not None and rent_conf >= 0.7:
        tier = 'hard_hit'
    elif score >= 75:
        tier = 'strong'
    elif score >= 55:
        tier = 'promising'
    else:
        tier = 'low'
    if unit.get('watch'):
        tier = 'watch'
        score = min(score, 52.0)
    if score >= 90 and (rent is None or rent_conf < 0.7) and 'rent_unknown' not in hard_failures:
        score = min(score, 74.0)
        reasons.append('Held under hard-hit: rent confidence too low.')
        tier = 'promising' if score >= 55 else tier
    return {
        'tier': tier,
        'score': round(score, 1),
        'fit_score': round(score, 1),
        'reasons': reasons,
        'hard_failures': hard_failures,
        'is_hard_hit': score >= 90 and not hard_failures and rent is not None and rent_conf >= 0.7 and not unit.get('watch'),
        'effective_rent': unit.get('effective_rent'),
        'concession_monthly': unit.get('concession_monthly'),
        'watch': bool(unit.get('watch')),
        'watch_reason': unit.get('watch_reason'),
    }


# Only these extract paths can shortlist. Homepage marketing ("from $X") is never enough.
CONFIRMED_EXTRACT_SOURCES = frozenset({
    'network',
    'html_availability',
    'html',  # availability / floorplan page body (not homepage)
})
MIN_CONFIRMED_RENT_CONF = 0.85


def is_confirmed_unit(unit) -> bool:
    """True only when beds + price look like a real vacant-unit row, not marketing copy."""
    if not isinstance(unit, dict) or unit.get('watch'):
        return False
    if unit.get('bedrooms') is None:
        return False
    if unit.get('rent_min') is None:
        return False
    if float(unit.get('rent_confidence') or 0) < MIN_CONFIRMED_RENT_CONF:
        return False
    if unit.get('price_field') == 'floorplan_range' or _is_floorplan_marketing_range(
        unit.get('rent_min'), unit.get('rent_max')
    ):
        return False
    src = (unit.get('extract_source') or '').casefold()
    if src in ('html_home', 'watch', 'price_gate', 'cache_skip', 'memory_skip'):
        return False
    if src == 'memory' or src == 'cache':
        # Replays only if the prior scrape itself was confirmed inventory.
        if not unit.get('confirmed'):
            return False
    elif src not in CONFIRMED_EXTRACT_SOURCES:
        return False
    # Vacant-unit signal: a unit number and/or an availability date/status on the card.
    if not unit.get('unit_number') and not unit.get('availability'):
        return False
    if unit.get('availability_state') == 'unavailable':
        return False
    if unit.get('price_basis') == 'range' or unit.get('price_field') in ('range', 'floorplan_range'):
        return False
    return True


def rank_units(units, criteria):
    """Score + sort units; only confirmed beds+price inventory clears the shortlist."""
    from .budget_gate import unit_over_hard_max

    allowed = {normalized(x) for x in filter_focus_to_chicago(desired_registry_labels(criteria.locations))}
    beds_wanted = {u.bedrooms for u in (criteria.unit_options or [])}
    ranked = []
    for unit in units or []:
        # Ensure effective rent
        if unit.get('effective_rent') is None and unit.get('rent_min') is not None:
            eff, concession = effective_rent(
                unit.get('rent_min'), unit.get('specials') or [], bedrooms=unit.get('bedrooms'),
            )
            unit['effective_rent'] = eff
            unit['concession_monthly'] = concession
        # Never shortlist without a confirmed bedroom count + unit price.
        if not is_confirmed_unit(unit):
            continue
        # Hard price gate — do not surface as a hit / potential.
        if unit_over_hard_max(unit, criteria):
            continue
        # Bedroom gate: never shortlist unknown or wrong beds when the brief named unit types.
        if beds_wanted and unit.get('bedrooms') not in beds_wanted:
            continue
        label = unit.get('location_label') or ''
        if allowed and normalized(label) not in allowed:
            continue
        meta = {
            'id': unit.get('property_id'),
            'address': unit.get('address'),
            'name': unit.get('property_name'),
            'city_from_address': unit.get('city_from_address'),
            'state_from_address': unit.get('state_from_address'),
            'location_label': label,
        }
        if not is_chicago_proper(meta):
            continue
        if not address_belongs_to_property(unit.get('extracted_address') or unit.get('address'), meta):
            continue
        if not source_domain_matches(unit):
            continue
        fit = score_unit(unit, criteria)
        if fit.get('hard_failures'):
            continue
        ranked.append({**unit, **fit, 'confirmed': True})
    ranked.sort(key=lambda x: (
        -x['score'],
        x.get('effective_rent') if x.get('effective_rent') is not None else (x.get('rent_min') or 10**9),
        x.get('property_name') or '',
    ))
    return ranked


def _match_page(prop, pages):
    key = prop['website_url'].rstrip('/').casefold()
    by_request = {(p.get('url') or '').rstrip('/').casefold(): p for p in pages}
    by_final = {(p.get('final_url') or '').rstrip('/').casefold(): p for p in pages}
    page = by_request.get(key) or by_final.get(key)
    if page:
        return page
    want = urlsplit(prop['website_url']).netloc.casefold().removeprefix('www.')
    for candidate in pages:
        host = urlsplit(candidate.get('final_url') or candidate.get('url') or '').netloc.casefold().removeprefix('www.')
        if host == want or host.endswith('.' + want) or want.endswith('.' + host):
            return candidate
    return None


def scan_inventory(criteria, *, property_limit=6, property_offset=0):
    """Scrape a small wave of shortlisted sites so the UI can show results quickly."""
    if not inventory_ready():
        raise TinyFishError(
            'No inventory scraper is ready. Install Playwright Chromium (`uv run playwright install chromium`) '
            'or set INVENTORY_BACKEND=tinyfish with TINYFISH_API_KEY.',
            503,
        )
    all_props, focus, unmatched = shortlist_properties(criteria)
    total = len(all_props)
    offset = max(0, int(property_offset or 0))
    limit = max(1, min(int(property_limit or 6), 40))
    props = all_props[offset: offset + limit]
    next_offset = offset + len(props)
    coverage = {
        'focus_labels': focus,
        'unmatched_focus_labels': unmatched,
        'properties_selected': len(props),
        'properties_shortlisted_total': total,
        'property_offset': offset,
        'property_limit': limit,
        'next_offset': next_offset if next_offset < total else None,
        'has_more': next_offset < total,
        'pages_attempted': 0,
        'pages_readable': 0,
        'units_extracted': 0,
        'hard_hits': 0,
        'fetch_errors': [],
        'inventory_outcomes': [],
        'specials_pages_attempted': 0,
        'properties_with_specials': 0,
        'limitations': [
            'UI walks the full shortlist in batches and reports cumulative progress.',
            'Homepage + one availability/floorplan page always crawled when linked (deep inventory).',
            'Specials/concessions are scouted on the homepage and a dedicated specials page when linked (rastreo).',
            'Default fetch backend is local Playwright. Prefer /api/scan-jobs for async isolation + SSE.',
            'Login portals and social links are skipped.',
            'Network JSON preferred when available; HTML heuristics are fallback only.',
        ],
    }
    if not props:
        return {'coverage': coverage, 'matches': [], 'excluded': [], 'properties': [], 'hard_hits': []}

    units = []
    building_specials = {}  # property_id -> list[str]
    reports = {
        p['id']: {'property_id': p['id'], 'property': p, 'inventory_state': 'unverified',
                  'pages': [], 'fetch_errors': [], 'pages_attempted': 0, 'pages_readable': 0}
        for p in props
    }

    def record(prop, url, page, errors, stage):
        report = reports[prop['id']]
        checked_at = time.time()
        error = next((e for e in errors if e.get('url') == url), None)
        if not page and not error:
            error = {'url': url, 'state': 'failed', 'error': 'No response recorded'}
        deferred = bool(error and error.get('deferred'))
        report['pages_attempted'] += int(not deferred)
        report['pages_readable'] += int(bool(page))
        report['pages'].append({
            'url': url, 'stage': stage, 'final_url': page.get('final_url') if page else None,
            'observed_at': checked_at, 'deferred': deferred,
        })
        if error:
            report['fetch_errors'].append(error)
            if report['inventory_state'] not in ('blocked', 'rate_limited'):
                report['inventory_state'] = error.get('state') or 'failed'
                report['retry_at'] = error.get('retry_at')
        return checked_at

    home_units_by_prop = {}

    def _merge_specials(prop_id, more):
        if not more:
            return
        cur = building_specials.setdefault(prop_id, [])
        seen = {s.casefold() for s in cur}
        for s in more:
            key = s.casefold()
            if key in seen:
                continue
            seen.add(key)
            cur.append(s)

    for i in range(0, len(props), 10):
        batch = props[i:i + 10]
        home_urls = [p['website_url'] for p in batch]
        home_pages, home_errors = fetch_pages(
            home_urls,
            purpose='Extract apartment rents, bedrooms, availability, and current lease specials/concessions from Chicago property websites.',
        )
        coverage['pages_attempted'] += len(home_urls)
        coverage['pages_readable'] += len(home_pages)
        coverage['fetch_errors'].extend(home_errors)

        inv_followups = []
        specials_followups = []
        for prop in batch:
            page = _match_page(prop, home_pages)
            checked_at = record(prop, prop['website_url'], page, home_errors, 'homepage')
            if not page:
                continue
            text = page.get('text') or ''
            base = page.get('final_url') or prop['website_url']
            links = page.get('links') or []
            _merge_specials(prop['id'], extract_specials(text))
            home_units = parse_units_from_markdown(
                text,
                source_url=base,
                property_meta=prop,
            )
            home_units_by_prop[prop['id']] = [dict(unit, observed_at=checked_at) for unit in home_units]
            # Always deep-crawl one inventory URL when linked (P0: don't stop at homepage unit-like text).
            for u in discover_inventory_urls(base, links, max_urls=1):
                if u.rstrip('/').casefold() == prop['website_url'].rstrip('/').casefold():
                    continue
                inv_followups.append((prop, u))
            for u in discover_specials_urls(base, links, max_urls=1):
                specials_followups.append((prop, u))

        extra = inv_followups + specials_followups
        inv_found = set()
        if extra:
            pages, errors = fetch_pages(
                [u for _, u in extra],
                purpose='Extract available units and current lease specials/concessions for fit scoring.',
                ttl=0,
            )
            coverage['pages_attempted'] += len(extra)
            coverage['pages_readable'] += len(pages)
            coverage['specials_pages_attempted'] += len(specials_followups)
            coverage['fetch_errors'].extend(errors)
            page_by_url = {(p.get('url') or '').rstrip('/').casefold(): p for p in pages}
            page_by_final = {(p.get('final_url') or '').rstrip('/').casefold(): p for p in pages}
            inv_keys = {u.rstrip('/').casefold() for _, u in inv_followups}
            for prop, url in extra:
                page = page_by_url.get(url.rstrip('/').casefold()) or page_by_final.get(url.rstrip('/').casefold())
                is_listing = url.rstrip('/').casefold() in inv_keys
                checked_at = record(prop, url, page, errors, 'listing' if is_listing else 'specials')
                if not page:
                    continue
                text = page.get('text') or ''
                _merge_specials(prop['id'], extract_specials(text))
                if is_listing:
                    inv_found.add(prop['id'])
                    units.extend(
                        dict(unit, observed_at=checked_at)
                        for unit in parse_units_from_markdown(
                            text, source_url=page.get('final_url') or url, property_meta=prop,
                        )
                    )

        # Prefer inventory-page units; fall back to homepage cards only when deep crawl found nothing.
        for prop in batch:
            if prop['id'] in inv_found:
                continue
            units.extend(home_units_by_prop.get(prop['id']) or [])

    # Attach building-level specials onto every unit from that property.
    for unit in units:
        pid = unit.get('property_id')
        merged = list(unit.get('specials') or [])
        seen = {s.casefold() for s in merged}
        for s in building_specials.get(pid, []):
            if s.casefold() in seen:
                continue
            seen.add(s.casefold())
            merged.append(s)
        unit['specials'] = merged[:8]

    coverage['units_extracted'] = len(units)
    coverage['properties_with_specials'] = sum(1 for v in building_specials.values() if v)
    ranked = rank_units(units, criteria)
    hard_hits = [r for r in ranked if r.get('is_hard_hit')]
    coverage['hard_hits'] = len(hard_hits)
    observed_by_property = defaultdict(list)
    matches_by_property = defaultdict(list)
    for unit in units:
        if is_confirmed_unit(unit):
            observed_by_property[unit['property_id']].append(unit)
    for unit in ranked:
        matches_by_property[unit['property_id']].append(unit)
    for pid, report in reports.items():
        report['observed_units'] = observed_by_property[pid]
        report['specials'] = building_specials.get(pid, [])
        coverage['inventory_outcomes'].append(property_outcome(report, matches_by_property[pid]))
    return {
        'coverage': coverage,
        'matches': ranked,
        'hard_hits': hard_hits,
        'excluded': [r for r in ranked if r.get('hard_failures')],
        'properties': [{'id': p['id'], 'name': p.get('name'), 'location_label': p.get('location_label'), 'address': p.get('address'), 'website_url': p.get('website_url'), 'specials': building_specials.get(p['id'], [])} for p in props],
    }
