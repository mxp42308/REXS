"""Open registry websites and keep units that pass the four gates together.

The spreadsheet only names buildings and websites. Price, availability, and unit
type come from the page. A unit is eligible only when location, unit type, price,
and availability all pass. Other preferences change the order of that short list.
"""
import importlib.util
import os
import re
import ssl
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser
from urllib.request import Request, urlopen

import certifi

from .models import SearchCriteria
from .locations import location_match
from .registry import normalized

PIPELINE = Path(__file__).resolve().parents[1] / 'scripts' / 'apartment_pipeline.py'
UNAVAILABLE = re.compile(r'\b(unavailable|not available|rented|leased|waitlist|sold out|no availability|call for availability)\b', re.I)
NOW = re.compile(r'\b(available now|now|immediate|immediately)\b', re.I)
MONTHS = {name: index for index, name in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}
MONTHS.update({name: index for index, name in enumerate(['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december'], 1)})
MAX_PROPERTY_PAGES = 12
MAX_UNIT_PAGES = 40
DEFAULT_USER_AGENT = 'REXSResearchBot/0.1 (respectful apartment research; operated locally)'
ROBOTS_USER_AGENT = 'REXSResearchBot'
LEASING_HOST_SUFFIXES = (
    'securecafe.com', 'rentcafe.com', 'rentcafewebsite.com', 'entrata.com',
    'realpage.com', 'resman.pl', 'knockrentals.com',
)
PROPERTY_HINT = re.compile(r'floor-?plans?|availability|available-?units|availableunits|pricing-availability|amenit|features?|faqs?|community|parking', re.I)
UNIT_HINT = re.compile(r'/floorplans/unit-|/floor-plans/unit-|/units?[-/][^/]+', re.I)
SKIP_LINK = re.compile(r'privacy|terms|cookie|\bcontact\b|blog|career|instagram|facebook|twitter|linkedin|youtube|portal|login|sign-?in|\bapply\b|resident', re.I)
JUNK_LINE = re.compile(r'equal housing|privacy|copyright|all rights|read more|learn more|apply now|view (?:all|floor)|click here|cookie|skip to|\bmenu\b|sign in|resident portal', re.I)
STANDOUT_WORD = re.compile(r'window|view|ceiling|island|deck|terrace|cabana|peloton|boxing|fireplace|closet|shade|cabinet|shower|counter|floor|appliance|washer|pool|spa|garden|courtyard|lounge|cowork|parking|garage|bike|package|concierge|yoga|grill|balcony|brick|quartz|stainless', re.I)
# kind is unit or property. Specific phrases come before broader ones.
AMENITY_CATALOG = [
    (re.compile(r'in-?unit (?:washer|laundry)|washer(?:\s*/\s*|\s+and\s+)dryer|full-?size washer', re.I), 'In-unit washer/dryer', 'unit', True),
    (re.compile(r'stainless(?:\s+steel)? appliances', re.I), 'Stainless steel appliances', 'unit', False),
    (re.compile(r'wood(?:en)? flooring|hardwood floors?', re.I), 'Wood flooring', 'unit', False),
    (re.compile(r'quartz counter', re.I), 'Quartz countertops', 'unit', False),
    (re.compile(r'granite counter', re.I), 'Granite countertops', 'unit', False),
    (re.compile(r'floor-?to-?ceiling windows', re.I), 'Floor-to-ceiling windows', 'unit', True),
    (re.compile(r'kitchen island', re.I), 'Kitchen island', 'unit', True),
    (re.compile(r'private (?:patio|deck)', re.I), 'Private patio', 'unit', True),
    (re.compile(r'\bbalcon(?:y|ies)\b', re.I), 'Balcony', 'unit', False),
    (re.compile(r'\bdishwasher\b', re.I), 'Dishwasher', 'unit', False),
    (re.compile(r'walk-?in closet', re.I), 'Walk-in closet', 'unit', False),
    (re.compile(r'exposed brick', re.I), 'Exposed brick', 'unit', True),
    (re.compile(r'keyless entry|smart lock', re.I), 'Keyless entry', 'unit', False),
    (re.compile(r'roof(?:top)? pool', re.I), 'Rooftop pool', 'property', True),
    (re.compile(r'\b(?:swimming )?pool\b', re.I), 'Pool', 'property', False),
    (re.compile(r'\bgym\b|fitness (?:center|centre|studio)', re.I), 'Fitness center', 'property', False),
    (re.compile(r'roof(?:top)? deck|roof deck', re.I), 'Rooftop deck', 'property', True),
    (re.compile(r'co-?working', re.I), 'Coworking', 'property', False),
    (re.compile(r'\bconcierge\b', re.I), 'Concierge', 'property', False),
    (re.compile(r'package (?:room|lockers?)', re.I), 'Package room', 'property', False),
    (re.compile(r'bike storage|bicycle storage', re.I), 'Bike storage', 'property', False),
    (re.compile(r'pet[- ]friendly', re.I), 'Pet friendly', 'property', False),
    (re.compile(r'\bdoorman\b', re.I), 'Doorman', 'property', False),
    (re.compile(r'yoga studio', re.I), 'Yoga studio', 'property', True),
    (re.compile(r'\bcourtyard\b', re.I), 'Courtyard', 'property', False),
    (re.compile(r'grill(?:ing)? station|\bbbq\b', re.I), 'Grilling station', 'property', False),
    (re.compile(r'business center', re.I), 'Business center', 'property', False),
    (re.compile(r'resident lounge|(?:sky|roof) lounge', re.I), 'Resident lounge', 'property', False),
    (re.compile(r'laundry (?:room|facility|facilities)|on-?site laundry', re.I), 'Laundry in the building', 'property', False),
    (re.compile(r'\b(?:parking|garage)\b', re.I), 'Parking', 'property', False),
]


def _parser():
    spec = importlib.util.spec_from_file_location('apartment_pipeline', PIPELINE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.parse_html


parse_html = _parser()


class RobotsDenied(PermissionError):
    pass


class RobotsUnavailable(PermissionError):
    pass


class CircuitOpen(PermissionError):
    pass


class UnsupportedContentType(ValueError):
    pass


def _environment_number(name, default, minimum=0):
    try:
        return max(minimum, float(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return float(default)


class RespectfulFetcher:
    """Shared host pacing, robots policy, bounded retries and short-lived cache."""
    def __init__(
        self, opener=urlopen, sleeper=time.sleep, clock=time.monotonic,
        min_interval=None, cache_ttl=None, max_retries=1,
    ):
        self.opener = opener
        self.sleeper = sleeper
        self.clock = clock
        self.min_interval = (
            _environment_number('REXS_MIN_HOST_INTERVAL_SECONDS', 1.5)
            if min_interval is None else max(0, float(min_interval))
        )
        self.cache_ttl = (
            _environment_number('REXS_HTTP_CACHE_TTL_SECONDS', 300)
            if cache_ttl is None else max(0, float(cache_ttl))
        )
        self.max_retries = max(0, int(max_retries))
        self.user_agent = os.environ.get('REXS_USER_AGENT', DEFAULT_USER_AGENT).strip() or DEFAULT_USER_AGENT
        self.context = ssl.create_default_context(cafile=certifi.where())
        self.lock = threading.Lock()
        self.next_request_at = {}
        self.robots = {}
        self.cache = {}
        self.failures = {}
        self.circuit_until = {}

    @staticmethod
    def _origin(url):
        parsed = urlsplit(url)
        return f'{parsed.scheme.lower()}://{parsed.netloc.lower()}'

    @staticmethod
    def _key(url):
        parsed = urlsplit(url)
        query = [
            (key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
            if not key.casefold().startswith('utm_')
            and key.casefold() not in ('gclid', 'fbclid', 'msclkid')
        ]
        return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path or '/', urlencode(query), ''))

    def _reserve(self, origin):
        with self.lock:
            now = self.clock()
            scheduled = max(now, self.next_request_at.get(origin, now))
            self.next_request_at[origin] = scheduled + self.min_interval
        delay = scheduled - now
        if delay > 0:
            self.sleeper(delay)

    def _open(self, request, timeout):
        return self.opener(request, timeout=timeout, context=self.context)

    def _robots_allowed(self, url, timeout):
        origin = self._origin(url)
        with self.lock:
            entry = self.robots.get(origin)
            if entry and self.clock() - entry['cached_at'] > self.cache_ttl:
                self.robots.pop(origin, None)
                entry = None
        if entry is None:
            self._reserve(origin)
            robots_url = origin + '/robots.txt'
            request = Request(robots_url, headers={
                'User-Agent': self.user_agent,
                'Accept': 'text/plain',
            })
            policy = RobotFileParser()
            policy.set_url(robots_url)
            try:
                with self._open(request, timeout) as response:
                    raw = response.read(512_000).decode('utf-8', errors='replace')
                if raw.strip():
                    policy.parse(raw.splitlines())
                    entry = {'mode': 'policy', 'value': policy, 'detail': 'present'}
                else:
                    entry = {'mode': 'absent', 'value': True, 'detail': 'empty'}
            except HTTPError as error:
                if error.code in (404, 410):
                    entry = {
                        'mode': 'absent',
                        'value': True,
                        'detail': f'http_{error.code}',
                    }
                else:
                    entry = {
                        'mode': 'unavailable',
                        'value': False,
                        'detail': f'http_{error.code}',
                    }
            except (OSError, URLError, TimeoutError) as error:
                entry = {
                    'mode': 'unavailable',
                    'value': False,
                    'detail': type(error).__name__,
                }
            entry['cached_at'] = self.clock()
            with self.lock:
                self.robots[origin] = entry
        if entry['mode'] == 'unavailable':
            raise RobotsUnavailable(
                f'robots.txt could not be checked ({entry["detail"]}): {origin}'
            )
        if entry['mode'] == 'absent':
            return True
        return entry['value'].can_fetch(ROBOTS_USER_AGENT, url)

    def _retry_delay(self, error, attempt):
        header = error.headers.get('Retry-After') if getattr(error, 'headers', None) else None
        if header:
            if header.strip().isdigit():
                return min(30.0, float(header.strip()))
            try:
                when = parsedate_to_datetime(header)
                now = datetime.now(when.tzinfo or timezone.utc)
                return min(30.0, max(0.0, (when - now).total_seconds()))
            except (TypeError, ValueError, OverflowError):
                pass
        return min(30.0, 2.0 ** attempt)

    def _record_failure(self, origin):
        with self.lock:
            count = self.failures.get(origin, 0) + 1
            self.failures[origin] = count
            if count >= 3:
                self.circuit_until[origin] = self.clock() + 300

    def _record_success(self, origin):
        with self.lock:
            self.failures.pop(origin, None)
            self.circuit_until.pop(origin, None)

    def __call__(self, url, timeout=12, limit=2_000_000):
        key = self._key(url)
        origin = self._origin(key)
        now = self.clock()
        with self.lock:
            entry = self.cache.get(key)
            circuit_until = self.circuit_until.get(origin, 0)
        if circuit_until > now:
            raise CircuitOpen(f'Host paused after repeated failures: {origin}')
        if entry and now - entry['cached_at'] <= self.cache_ttl:
            result = dict(entry['result'])
            result['cache_origin'] = 'memory_cache'
            return result
        if not self._robots_allowed(key, timeout):
            raise RobotsDenied(f'robots.txt does not permit this path: {key}')
        headers = {
            'User-Agent': self.user_agent,
            'Accept': 'text/html,application/xhtml+xml,application/json,text/plain;q=0.8',
        }
        if entry and entry.get('etag'):
            headers['If-None-Match'] = entry['etag']
        if entry and entry.get('last_modified'):
            headers['If-Modified-Since'] = entry['last_modified']
        for attempt in range(self.max_retries + 1):
            self._reserve(origin)
            request = Request(key, headers=headers)
            try:
                with self._open(request, timeout) as response:
                    content_type = response.headers.get_content_type()
                    if content_type not in ('text/html', 'application/xhtml+xml', 'application/json', 'text/plain'):
                        raise UnsupportedContentType(content_type)
                    final_url = response.geturl()
                    if self._origin(final_url) != origin:
                        if not _allowed_crawl_url(final_url, key) or not self._robots_allowed(final_url, timeout):
                            raise RobotsDenied(f'Redirect target is not approved for crawling: {final_url}')
                    body = response.read(limit + 1)
                    result = {
                        'content': body[:limit],
                        'requested_url': url,
                        'final_url': final_url,
                        'http_status': getattr(response, 'status', None),
                        'content_type': content_type,
                        'fetched_at': datetime.now(timezone.utc).isoformat(),
                        'cache_origin': 'live_http',
                        'truncated': len(body) > limit,
                    }
                    cache_entry = {
                        'result': result,
                        'etag': response.headers.get('ETag'),
                        'last_modified': response.headers.get('Last-Modified'),
                        'cached_at': self.clock(),
                    }
                self._record_success(origin)
                if not result['truncated']:
                    with self.lock:
                        self.cache[key] = cache_entry
                        if len(self.cache) > 512:
                            oldest = min(self.cache, key=lambda item: self.cache[item]['cached_at'])
                            self.cache.pop(oldest, None)
                return result
            except HTTPError as error:
                if error.code == 304 and entry:
                    with self.lock:
                        entry['cached_at'] = self.clock()
                    result = dict(entry['result'])
                    result['cache_origin'] = 'conditional_http_304'
                    result['validated_at'] = datetime.now(timezone.utc).isoformat()
                    self._record_success(origin)
                    return result
                self._record_failure(origin)
                if error.code not in (429, 500, 502, 503, 504) or attempt >= self.max_retries:
                    raise
                self.sleeper(self._retry_delay(error, attempt))
            except UnsupportedContentType:
                raise
            except (OSError, URLError, TimeoutError):
                self._record_failure(origin)
                if attempt >= self.max_retries:
                    raise
                self.sleeper(min(30.0, 2.0 ** attempt))
        raise URLError('request retries exhausted')


_FETCHER = RespectfulFetcher()


def fetch_html(url, timeout=12, limit=2_000_000):
    return _FETCHER(url, timeout=timeout, limit=limit)


fetch_html.respectful = True


def location_keys(prop):
    label = prop.get('location_label') or ''
    return {normalized(x) for x in [label, prop.get('city_from_address'), *label.split('/')] if x}


def select_sites(registry, criteria: SearchCriteria):
    desired_names = [item.name for item in criteria.locations if item.role == 'desired']
    desired = {normalized(name) for name in desired_names}
    avoid = {normalized(item.name) for item in criteria.locations if item.role == 'avoid'}
    allow_nearby = not any(
        item.topic == 'location' and item.priority == 'required'
        for item in criteria.requirements
    )
    matched, missing_website = [], 0
    if not desired:
        return matched, missing_website
    for prop in registry['properties']:
        keys = location_keys(prop)
        if keys & avoid:
            continue
        if keys & desired:
            requested = next((name for name in desired_names if normalized(name) in keys), desired_names[0])
            match = {
                'type': 'spreadsheet_label',
                'requested_location': requested,
                'spreadsheet_location': prop.get('location_label'),
                'approximate_boundary_distance_miles': 0,
                'evidence': 'spreadsheet_location_label',
                'reason': 'Spreadsheet location label matches the requested location.',
            }
        else:
            match = location_match(prop, desired_names, allow_nearby=allow_nearby)
        if not match:
            continue
        candidate = dict(prop)
        candidate['location_match'] = match
        if not candidate.get('website_url'):
            missing_website += 1
            continue
        matched.append(candidate)
    matched.sort(key=lambda prop: (normalized(prop.get('name')), prop.get('id')))
    return matched, missing_website


def _date(value):
    if not isinstance(value, str):
        return None
    text = value.strip()
    head = text[:10]
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', head):
        try:
            return date.fromisoformat(head)
        except ValueError:
            return None
    for fmt in ('%m/%d/%Y', '%m/%d/%y'):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


RENT_UPSIDE = 150


def _ceiling(criteria: SearchCriteria):
    if criteria.budget.maximum.value is not None:
        stated, basis = float(criteria.budget.maximum.value), 'maximum'
    elif criteria.budget.target.value is not None:
        stated, basis = float(criteria.budget.target.value), 'target'
    else:
        return None, None
    # A fixed comparison benchmark is not permission to spend more. The small
    # research band is only used when the client explicitly allowed flexibility.
    upside = RENT_UPSIDE if criteria.budget.flexibility == 'flexible' else 0
    return stated + upside, basis


def _unit_price(obs):
    if obs.get('advertised_min') is not None:
        return float(obs['advertised_min'])
    if obs.get('advertised_max') is not None:
        return float(obs['advertised_max'])
    return None


def _unit_type_ok(obs, criteria: SearchCriteria):
    wanted = {option.bedrooms for option in criteria.unit_options}
    if not wanted:
        return False, 'unit_type_unspecified'
    if obs.get('bedrooms') not in wanted:
        return False, 'wrong_unit_type'
    return True, None


def _price_ok(obs, ceiling):
    if ceiling is None:
        return False, 'price_unspecified'
    price = _unit_price(obs)
    if price is None:
        return False, 'price_unknown'
    if price > ceiling:
        return False, 'over_budget'
    return True, None


def _display_dates(display, today, move_in):
    found = []
    for match in re.finditer(r'\b(20\d{2}-\d{2}-\d{2})\b', display):
        parsed = _date(match.group(1))
        if parsed:
            found.append(parsed)
    for match in re.finditer(r'\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b', display):
        month, day, year = int(match.group(1)), int(match.group(2)), match.group(3)
        if year is None:
            year = move_in.year
        else:
            year = int(year)
            if year < 100:
                year += 2000
        try:
            found.append(date(year, month, day))
        except ValueError:
            continue
    for match in re.finditer(r'\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+(\d{1,2})?\b', display, re.I):
        month = MONTHS[match.group(1).lower()[:3]]
        day = int(match.group(2) or 1)
        year = move_in.year
        try:
            parsed = date(year, month, day)
        except ValueError:
            continue
        if parsed < today.replace(day=1) and parsed.month < move_in.month:
            try:
                parsed = date(year + 1, month, day)
            except ValueError:
                continue
        found.append(parsed)
    return found


def _availability_ok(obs, criteria: SearchCriteria):
    display = str(obs.get('availability_display') or '')
    if UNAVAILABLE.search(display):
        return False, 'unavailable'
    if not criteria.move_in.date:
        return False, 'move_in_unspecified'
    try:
        target = date.fromisoformat(criteria.move_in.date)
    except ValueError:
        return False, 'move_in_unspecified'
    today = criteria.reference_date
    start, end = _date(obs.get('lease_start_min')), _date(obs.get('lease_start_max'))
    # A structured start after the move-in date is too late, even if the label also says available.
    if start and start > target:
        return False, 'too_late'
    if end and end < target:
        return False, 'window_closed'
    # Available now during October still fits a November 1 move-in.
    if NOW.search(display) and target >= today and not (start and start > target):
        return True, None
    mentioned = _display_dates(display, today, target)
    if start:
        mentioned.append(start)
    earliest = min(mentioned) if mentioned else None
    if earliest and earliest > target:
        return False, 'too_late'
    if earliest and earliest <= target:
        return True, None
    return False, 'availability_unknown'


def _unit_label(obs):
    bedrooms = obs.get('bedrooms')
    name = 'Studio' if bedrooms == 0 else f'{bedrooms} bedroom'
    baths = obs.get('bathrooms')
    if baths is not None:
        bath = int(baths) if float(baths).is_integer() else baths
        name += f' / {bath} bath'
    return name


def _secondary(obs, criteria: SearchCriteria, price, amenity_text=''):
    score = 0.0
    notes = []
    target = criteria.budget.target.value
    if target and price is not None and float(target) > 0:
        score += max(0.0, 1 - abs(price - float(target)) / float(target)) * 50
    blob = ' '.join([
        str(obs.get('floorplan') or ''),
        str(obs.get('availability_display') or ''),
        amenity_text,
    ]).casefold()
    for feature in criteria.features:
        if feature.priority not in ('required', 'preferred'):
            continue
        words = [word for word in re.findall(r"[a-z0-9']+", feature.description.casefold()) if len(word) > 4][:6]
        if words and any(word in blob for word in words):
            score += 15 if feature.priority == 'required' else 10
        elif len(notes) < 4:
            notes.append('Not seen on the pages read: ' + feature.description[:120])
    if 'in-unit washer/dryer' in blob:
        score += 12
    elif criteria.laundry == 'in_unit_required' and len(notes) < 4:
        notes.append('In-unit laundry was requested. The pages that were read do not confirm it.')
    elif 'laundry in the building' in blob and criteria.laundry == 'shared_acceptable':
        score += 8
    return round(score, 1), notes


def _clip(items, limit):
    seen = []
    folded = set()
    for item in items:
        text = ' '.join(str(item).split())
        key = text.casefold()
        if not text or key in folded:
            continue
        folded.add(key)
        seen.append(text)
        if len(seen) >= limit:
            break
    return seen


def _amenity_matches(text):
    units, props, standouts = [], [], []
    found = set()
    for pattern, label, kind, standout in AMENITY_CATALOG:
        if label in found or (label == 'Pool' and 'Rooftop pool' in found):
            continue
        if pattern.search(text or ''):
            found.add(label)
            (units if kind == 'unit' else props).append(label)
            if standout:
                standouts.append(label)
    return units, props, standouts


def _amenity_evidence(text, source_url, exact_unit=False):
    """Attach scope and source to amenity claims instead of treating page text as fact."""
    evidence = []
    compact = re.sub(r'\s+', ' ', text or '')
    universal = re.search(
        r'\b(every|each|all)\s+(?:apartment|unit|home)|'
        r'\b(?:our )?(?:apartments?|apartment homes?|residences?)\s+(?:feature|include|offer)',
        compact, re.I,
    )
    for pattern, label, kind, standout in AMENITY_CATALOG:
        match = pattern.search(compact)
        if not match:
            continue
        start, end = max(0, match.start() - 90), min(len(compact), match.end() + 90)
        snippet = compact[start:end].strip()
        if re.search(r'\bcoming soon\b', snippet, re.I):
            scope = 'future'
        elif kind == 'property':
            scope = 'building'
        elif exact_unit:
            scope = 'exact_unit'
        elif universal:
            scope = 'all_units'
        else:
            scope = 'select_units'
        evidence.append({
            'amenity': label,
            'kind': kind,
            'scope': scope,
            'source_url': source_url,
            'snippet': snippet[:240],
            'standout': standout,
        })
    return evidence


def _feature_line(line):
    text = ' '.join(str(line).split())
    if not (8 <= len(text) <= 80) or JUNK_LINE.search(text) or text.count('.') > 1:
        return None
    if re.search(r'https?://|@', text) or not STANDOUT_WORD.search(text):
        return None
    units, props, _standouts = _amenity_matches(text)
    labels = {item.casefold() for item in units + props}
    if text.casefold() in labels:
        return None
    if (units or props) and not re.search(r'boxing|peloton|cabana|floor-?to-?ceiling|whirlpool|skyline|fireplace', text, re.I):
        return None
    return text


def _assessment(gate_id, status, value, threshold, source, reason):
    return {
        'gate_id': gate_id,
        'status': status,
        'normalized_value': value,
        'client_threshold': threshold,
        'evidence_source': source,
        'reason': reason,
    }


def _evaluate_unit(
    obs, prop, criteria, ceiling, retrieved_at, unit_amenities=(),
    property_amenities=(), standouts=(), amenity_evidence=(), conflicts=(),
):
    wanted = sorted({option.bedrooms for option in criteria.unit_options})
    bedroom = obs.get('bedrooms')
    if not wanted or bedroom is None:
        type_status, type_reason = 'unverified', 'unit_type_unspecified' if not wanted else 'unit_type_unknown'
    elif bedroom in wanted:
        type_status, type_reason = 'matched', 'Requested bedroom count'
    else:
        type_status, type_reason = 'unmet', 'wrong_unit_type'
    price = _unit_price(obs)
    if ceiling is None or price is None:
        price_status, price_reason = 'unverified', 'price_unspecified' if ceiling is None else 'price_unknown'
    elif price <= ceiling:
        price_status, price_reason = 'matched', 'Advertised rent is within the research ceiling'
    else:
        price_status, price_reason = 'unmet', 'over_budget'
    avail_ok, avail_reason = _availability_ok(obs, criteria)
    availability_status = 'matched' if avail_ok else (
        'unverified' if avail_reason in ('move_in_unspecified', 'availability_unknown') else 'unmet'
    )
    verified_laundry = any(
        item.get('amenity') == 'In-unit washer/dryer'
        and item.get('scope') in ('exact_unit', 'all_units')
        for item in amenity_evidence
    )
    laundry_status = 'matched'
    laundry_reason = 'Not a hard requirement'
    if criteria.laundry == 'in_unit_required':
        laundry_status = 'matched' if verified_laundry else 'unverified'
        laundry_reason = (
            'Official exact-unit or all-unit evidence supports in-unit laundry'
            if verified_laundry else 'Required in-unit laundry lacks exact-unit or all-unit evidence'
        )
    location_info = prop.get('location_match') or {}
    assessments = [
        _assessment('location', 'matched', {
            'spreadsheet_location': prop.get('location_label'),
            'match_type': location_info.get('type', 'spreadsheet_label'),
            'boundary_distance_miles': location_info.get('approximate_boundary_distance_miles'),
        }, [item.name for item in criteria.locations if item.role == 'desired'],
                    prop.get('address'),
                    location_info.get('reason', 'Property came from the selected location set')),
        _assessment('unit_type', type_status, bedroom, wanted, obs.get('source_url') or obs.get('unit_url'), type_reason),
        _assessment('price', price_status, price, ceiling, obs.get('source_url') or obs.get('unit_url'), price_reason),
        _assessment('availability', availability_status, {
            'display': obs.get('availability_display'),
            'lease_start_min': obs.get('lease_start_min'),
            'lease_start_max': obs.get('lease_start_max'),
        }, criteria.move_in.date, obs.get('source_url') or obs.get('unit_url'), avail_reason or 'Requested date is supported'),
        _assessment('in_unit_laundry', laundry_status, verified_laundry, 'required' if criteria.laundry == 'in_unit_required' else 'not_required',
                    next((item.get('source_url') for item in amenity_evidence if item.get('amenity') == 'In-unit washer/dryer'), None),
                    laundry_reason),
    ]
    hard = assessments[:4] + ([assessments[4]] if criteria.laundry == 'in_unit_required' else [])
    unmet = next((item for item in hard if item['status'] == 'unmet'), None)
    pending = [item for item in hard if item['status'] == 'unverified']
    if unmet:
        decision = 'excluded'
        reason = unmet['reason']
    elif pending:
        decision = 'unverified'
        reason = pending[0]['reason']
    else:
        # The crawler has advertised rent, not complete recurring cost or a
        # requested-date leasing quote, so it cannot manufacture confirmation.
        decision = 'agent_review'
        reason = 'Primary gates pass; total recurring cost and requested-date quote remain unverified'
    price = _unit_price(obs)
    unit_amenities = _clip(unit_amenities, 8)
    property_amenities = _clip(property_amenities, 8)
    known = {item.casefold() for item in unit_amenities + property_amenities}
    standouts = [item for item in _clip(standouts, 8) if item.casefold() not in known][:4]
    amenity_text = ' '.join(unit_amenities + property_amenities + standouts)
    score, notes = _secondary(obs, criteria, price, amenity_text)
    if obs.get('advertised_max') is not None and ceiling is not None and float(obs['advertised_max']) > ceiling:
        notes = ['The advertised range extends above the price gate.', *notes][:4]
    return {
        'decision': decision,
        'decision_reason': reason,
        'property_id': prop.get('id'),
        'property_name': prop.get('name'),
        'location': prop.get('location_label'),
        'location_match': prop.get('location_match'),
        'address': prop.get('address'),
        'website': prop.get('website_url'),
        'unit_number': obs.get('unit_number'),
        'unit_type': _unit_label(obs),
        'floorplan': obs.get('floorplan'),
        'bedrooms': obs.get('bedrooms'),
        'bathrooms': obs.get('bathrooms'),
        'sqft': obs.get('sqft'),
        'price': price,
        'price_label': 'Advertised rent',
        'availability': obs.get('availability_display'),
        'lease_start_min': obs.get('lease_start_min'),
        'lease_start_max': obs.get('lease_start_max'),
        'unit_url': obs.get('unit_url'),
        'unit_amenities': unit_amenities,
        'property_amenities': property_amenities,
        'standouts': standouts,
        'secondary_score': score,
        'secondary_notes': notes,
        'retrieved_at': retrieved_at,
        'source_url': obs.get('source_url'),
        'link_kind': obs.get('link_kind') or ('unit_page' if obs.get('unit_url') else 'inventory_record'),
        'unit_locator': obs.get('unit_locator') or {'unit_number': obs.get('unit_number')},
        'adapter_id': obs.get('adapter_id'),
        'pricing_reflects_fees': obs.get('pricing_reflects_fees'),
        'pricing_date': obs.get('pricing_date'),
        'lease_term_months': obs.get('lease_term_months'),
        'amenity_evidence': list(amenity_evidence),
        'conflicts': list(conflicts),
        'gate_assessments': assessments,
        'unknowns': [
            *([item['reason'] for item in pending]),
            *(['All mandatory monthly fees and utilities', 'Requested-date rent quote'] if decision == 'agent_review' else []),
        ],
    }


def _host_key(value):
    host = (urlsplit(value).hostname or '').casefold().rstrip('.')
    return host[4:] if host.startswith('www.') else host


def _allowed_crawl_url(url, seed_url):
    parsed = urlsplit(url or '')
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        return False
    host, seed_host = _host_key(url), _host_key(seed_url)
    same_property = (
        host == seed_host or host.endswith('.' + seed_host)
        or seed_host.endswith('.' + host)
    )
    approved_leasing = any(host == suffix or host.endswith('.' + suffix) for suffix in LEASING_HOST_SUFFIXES)
    return same_property or approved_leasing


def _linked_pages(parsed, page_url, seed_url):
    property_pages, unit_pages = [], []
    for link in parsed.get('discovered_links') or []:
        url = (link.get('url') or '').split('#')[0]
        if not url or url.rstrip('/') == (page_url or '').rstrip('/'):
            continue
        if not _allowed_crawl_url(url, seed_url):
            continue
        path = urlsplit(url).path
        blob = path + ' ' + (link.get('label') or '')
        if SKIP_LINK.search(blob):
            continue
        if UNIT_HINT.search(path):
            unit_pages.append(url)
        elif PROPERTY_HINT.search(blob):
            property_pages.append(url)
    return _clip(property_pages, 20), _clip(unit_pages, 40)


def _page_rank(url):
    path = urlsplit(url).path.lower()
    if re.search(r'floor-?plan|availab|available', path):
        return 0
    if 'amenit' in path:
        return 1
    if 'feature' in path:
        return 2
    if 'faq' in path:
        return 3
    return 4


def _crawl_url(url):
    """Drop known trackers while preserving inventory, unit, date and page state."""
    if not url:
        return ''
    parsed = urlsplit(url)
    query = [
        (key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.casefold().startswith('utm_')
        and key.casefold() not in ('gclid', 'fbclid', 'msclkid')
    ]
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or '/', urlencode(query), ''))


def _identity_check(prop, visible_text):
    text = normalized(visible_text or '')
    name_words = [
        normalized(word) for word in re.findall(r'[A-Za-z0-9]+', prop.get('name') or '')
        if len(normalized(word)) >= 4 and normalized(word) not in ('apartments', 'residences')
    ]
    address = prop.get('address') or ''
    street_number = next(iter(re.findall(r'\b\d+\b', address)), None)
    address_words = [
        normalized(word) for word in re.findall(r'[A-Za-z]+', address)
        if len(normalized(word)) >= 4
        and normalized(word) not in ('street', 'avenue', 'boulevard', 'chicago', 'illinois')
    ]
    city = normalized(prop.get('city_from_address') or '')
    name_match = bool(name_words) and sum(word in text for word in name_words) >= max(1, len(name_words) - 1)
    address_match = bool(street_number and address_words) and street_number in text and address_words[0] in text
    city_match = bool(city) and city in text
    return {
        'name_match': name_match,
        'address_match': address_match,
        'city_match': city_match,
        'verified': address_match or (name_match and (city_match or not city)),
    }


def _read_page(fetch, url, retrieved_at):
    response = fetch(url)
    metadata = {}
    if isinstance(response, dict) and 'content' in response:
        metadata = response
        raw = response['content']
    else:
        raw = response
    if isinstance(raw, str):
        raw = raw.encode()
    final_url = metadata.get('final_url') or url
    fetched_at = metadata.get('fetched_at') or retrieved_at
    parsed = parse_html(raw, final_url, fetched_at)
    text = raw.decode('utf-8', errors='replace')
    text = re.sub(r'(?is)<(script|style)\b[^>]*>.*?</\1>', ' ', text)
    text = re.sub(r'(?is)<[^>]+>', ' ', text)
    parsed['visible_text'] = re.sub(r'\s+', ' ', text)[:60000]
    parsed['page_audit'] = {
        'requested_url': url,
        'final_url': final_url,
        'http_status': metadata.get('http_status', 200),
        'content_type': metadata.get('content_type', 'text/html'),
        'content_status': 'truncated' if metadata.get('truncated') else 'readable',
        'fetched_at': fetched_at,
        'cache_origin': metadata.get('cache_origin', 'injected_fixture'),
        'content_sha256': parsed.get('content_sha256'),
        'parser_version': parsed.get('parser_version'),
        'adapters_selected': parsed.get('adapters_selected') or [],
        'raw_unit_count': len(parsed.get('observations') or []),
    }
    return parsed


def _remember(parsed, bag):
    bag['observations'].extend(parsed.get('observations') or [])
    url = parsed.get('source_url') or ''
    if re.search(r'\bno (?:units?|apartments?|floor ?plans?) (?:are )?available\b', parsed.get('visible_text') or '', re.I):
        bag['explicit_empty'] = True
    bag['page_audits'].append(parsed.get('page_audit') or {})
    path = urlsplit(url).path
    units, props, standouts = _amenity_matches(parsed.get('visible_text') or '')
    evidence = _amenity_evidence(
        parsed.get('visible_text') or '', url, exact_unit=bool(UNIT_HINT.search(path)),
    )
    if UNIT_HINT.search(path):
        bag['unit_hits'].append((url.split('#')[0], units, props, standouts))
    else:
        bag['amenity_evidence'].extend(evidence)
        bag['shared_units'].extend(
            item['amenity'] for item in evidence
            if item['kind'] == 'unit' and item['scope'] == 'all_units'
        )
        bag['shared_props'].extend(
            item['amenity'] for item in evidence
            if item['kind'] == 'property' and item['scope'] == 'building'
        )
        bag['standouts'].extend(
            item['amenity'] for item in evidence
            if item['standout'] and item['scope'] != 'future'
        )
    if re.search(r'amenit|feature', path, re.I):
        for line in parsed.get('feature_lines') or []:
            feature = _feature_line(line)
            if feature:
                bag['standouts'].append(feature)
    for obs in parsed.get('observations') or []:
        unit_url = (obs.get('unit_url') or '').split('#')[0]
        if unit_url and _allowed_crawl_url(unit_url, bag['seed_url']):
            bag['unit_urls'].append(unit_url)
        elif unit_url:
            bag['external_links_skipped'] += 1
    more_property, more_units = _linked_pages(parsed, url, bag['seed_url'])
    bag['unit_urls'].extend(more_units)
    return more_property


def _observation_key(item):
    locator = item.get('unit_locator') or {}
    unit_id = locator.get('UnitID') if isinstance(locator, dict) else None
    if unit_id:
        return 'unit_id:' + str(unit_id)
    number = item.get('unit_number')
    if number is not None and str(number).strip():
        if item.get('adapter_id') == 'visible_markup' and re.search(
            r'\b(studio|\d+(?:\.\d+)?\s*(?:bed|br|bd))\b', str(number), re.I
        ):
            return (
                'visible:' + str(number).strip() + '|'
                + str(item.get('advertised_min')) + '|'
                + str(item.get('availability_display'))
            )
        return 'unit_number:' + str(number).strip()
    return 'url:' + str(item.get('unit_url') or '') + '|floorplan:' + str(item.get('floorplan') or '')


def _merge_observation(base, detail, detail_url=None):
    merged = dict(base)
    conflicts = list(base.get('conflicts') or [])
    authoritative = {
        'floorplan', 'bedrooms', 'bathrooms', 'sqft', 'advertised_min',
        'advertised_max', 'pricing_reflects_fees', 'pricing_date',
        'lease_term_months', 'availability_display', 'lease_start_min',
        'lease_start_max', 'leasing_options_url', 'unit_locator',
    }
    for key in authoritative:
        value = detail.get(key)
        if value is None or value == '':
            continue
        old = merged.get(key)
        if old is not None and old != '' and old != value and key in ('sqft', 'floorplan'):
            conflicts.append({
                'field': key,
                'inventory_value': old,
                'exact_unit_value': value,
                'source_url': detail_url or detail.get('source_url'),
            })
        merged[key] = value
    for key in ('unit_url', 'link_kind', 'adapter_id'):
        if detail.get(key):
            merged[key] = detail[key]
    merged['inventory_source_url'] = base.get('source_url') or base.get('inventory_source_url')
    merged['source_url'] = detail_url or detail.get('source_url') or merged.get('source_url')
    merged['conflicts'] = conflicts
    return merged


def _dedupe_observations(items):
    merged = {}
    for item in items:
        key = _observation_key(item)
        candidate = dict(item)
        candidate.setdefault('source_url', item.get('unit_url'))
        if key in merged:
            merged[key] = _merge_observation(merged[key], candidate)
        else:
            merged[key] = candidate
    return list(merged.values())


def _read_site(prop, fetch, retrieved_at, criteria, ceiling):
    bag = {
        'observations': [], 'shared_units': [], 'shared_props': [], 'standouts': [],
        'unit_hits': [], 'unit_urls': [], 'amenity_evidence': [], 'page_audits': [],
        'scheduled': [], 'explicit_empty': False, 'seed_url': prop['website_url'],
        'external_links_skipped': 0,
    }
    def attempt(url, purpose):
        url = url if purpose == 'seed' else _crawl_url(url)
        bag['scheduled'].append({'url': url, 'purpose': purpose})
        try:
            return _read_page(fetch, url, retrieved_at)
        except (OSError, URLError, TimeoutError, ValueError, TypeError, RecursionError) as error:
            if isinstance(error, RobotsDenied):
                content_status = 'robots_denied'
            elif isinstance(error, RobotsUnavailable):
                content_status = 'robots_unavailable'
            elif isinstance(error, CircuitOpen):
                content_status = 'circuit_open'
            elif isinstance(error, UnsupportedContentType):
                content_status = 'unsupported_content_type'
            elif isinstance(error, HTTPError):
                content_status = 'http_error'
            else:
                content_status = 'fetch_failure'
            bag['page_audits'].append({
                'requested_url': url,
                'final_url': None,
                'http_status': getattr(error, 'code', None),
                'content_status': content_status,
                'error': type(error).__name__,
                'error_detail': str(error),
                'adapters_selected': [],
                'raw_unit_count': 0,
            })
            return None
    parsed = attempt(prop['website_url'], 'seed')
    if parsed is None:
        seed_status = bag['page_audits'][-1].get('content_status', 'fetch_failure')
        return {
            'property': prop, 'error': seed_status, 'observations': [],
            'decisions': [], 'eligible': [], 'excluded': Counter(),
            'coverage': {
                'input_url': prop.get('website_url'), 'final_property_url': None,
                'final_verified_property_url': None,
                'identity_check': {'name_match': False, 'address_match': False, 'city_match': False, 'verified': False},
                'pages_scheduled': bag['scheduled'], 'pages_fetched': bag['page_audits'],
                'status': seed_status, 'adapter_selected': [],
                'raw_unit_count': 0, 'distinct_unit_count': 0,
                'enriched_unit_count': 0, 'counts_by_decision': {},
            },
        }
    identity = _identity_check(prop, parsed.get('visible_text') or '')
    seen = {_crawl_url(prop['website_url']).rstrip('/')}
    queue = _remember(parsed, bag)
    if not queue and not bag['observations']:
        origin = urlsplit(prop['website_url'])
        root = f'{origin.scheme}://{origin.netloc}'
        queue = [
            root + path for path in (
                '/floorplans/', '/floor-plans/', '/availableunits',
                '/availability/', '/amenities/', '/features/', '/faqs/',
            )
        ]
    queue = sorted(_clip((_crawl_url(item) for item in queue), MAX_PROPERTY_PAGES * 3), key=_page_rank)
    index = 0
    while index < len(queue) and index < MAX_PROPERTY_PAGES:
        url = _crawl_url(queue[index])
        index += 1
        if not url or url.rstrip('/') in seen:
            continue
        seen.add(url.rstrip('/'))
        extra = attempt(url, 'property_discovery')
        if extra is None:
            continue
        for more in _remember(extra, bag):
            normalized_url = _crawl_url(more)
            if normalized_url.rstrip('/') not in seen and normalized_url not in queue:
                queue.append(normalized_url)
    observations = _dedupe_observations(bag['observations'])
    if not observations:
        for url in _clip(bag['unit_urls'], MAX_UNIT_PAGES):
            url = _crawl_url(url)
            if url.rstrip('/') in seen:
                continue
            seen.add(url.rstrip('/'))
            extra = attempt(url, 'unit_discovery')
            if extra is None:
                continue
            _remember(extra, bag)
        observations = _dedupe_observations(bag['observations'])
    enriched = []
    opened_units = 0
    successful_enrichments = 0
    for original in observations:
        obs = dict(original)
        unit_url = _crawl_url(obs.get('unit_url'))
        extra_evidence = []
        extra_standouts = []
        type_ok, _type_reason = _unit_type_ok(obs, criteria)
        price_ok, price_reason = _price_ok(obs, ceiling)
        promising = type_ok and (price_ok or price_reason in ('price_unknown', 'price_unspecified'))
        if (
            promising and unit_url
            and _allowed_crawl_url(unit_url, prop['website_url'])
            and unit_url.rstrip('/') not in seen and opened_units < MAX_UNIT_PAGES
        ):
            opened_units += 1
            seen.add(unit_url.rstrip('/'))
            extra = attempt(unit_url, 'exact_unit_enrichment')
            if extra:
                successful_enrichments += 1
                extra_evidence = _amenity_evidence(extra.get('visible_text') or '', extra.get('source_url') or unit_url, exact_unit=True)
                _extra_units, _extra_props, extra_standouts = _amenity_matches(extra.get('visible_text') or '')
                for line in extra.get('feature_lines') or []:
                    feature = _feature_line(line)
                    if feature:
                        extra_standouts.append(feature)
                matches = [
                    item for item in extra.get('observations') or []
                    if str(item.get('unit_number') or '').strip() == str(obs.get('unit_number') or '').strip()
                ]
                if matches:
                    obs = _merge_observation(obs, matches[0], extra.get('source_url') or unit_url)
        unit_labels = [
            item['amenity'] for item in [*bag['amenity_evidence'], *extra_evidence]
            if item['kind'] == 'unit' and item['scope'] in ('all_units', 'exact_unit')
        ]
        property_labels = [
            item['amenity'] for item in [*bag['amenity_evidence'], *extra_evidence]
            if item['kind'] == 'property' and item['scope'] == 'building'
        ]
        card = _evaluate_unit(
            obs, prop, criteria, ceiling, retrieved_at,
            unit_labels, property_labels, [*bag['standouts'], *extra_standouts],
            [*bag['amenity_evidence'], *extra_evidence], obs.get('conflicts') or [],
        )
        enriched.append(card)
    counts = Counter(item['decision'] for item in enriched)
    excluded = Counter(
        item['decision_reason'] for item in enriched if item['decision'] == 'excluded'
    )
    readable = [page for page in bag['page_audits'] if page.get('content_status') in ('readable', 'truncated')]
    adapters = sorted({
        adapter for page in readable for adapter in page.get('adapters_selected') or []
    })
    explicit_empty = bag['explicit_empty']
    unfinished = max(0, len(queue) - index) + max(0, len(bag['unit_urls']) - opened_units)
    if observations:
        status = 'inventory_extracted'
    elif unfinished:
        status = 'inventory_not_reached'
    elif explicit_empty:
        status = 'genuinely_empty_inventory'
    elif readable and not adapters:
        status = 'parser_unsupported'
    else:
        status = 'missing_evidence'
    final_urls = [page.get('final_url') for page in readable if page.get('final_url')]
    coverage = {
        'input_url': prop.get('website_url'),
        'final_property_url': final_urls[0] if final_urls else None,
        'final_verified_property_url': final_urls[0] if final_urls and identity['verified'] else None,
        'identity_check': identity,
        'pages_scheduled': bag['scheduled'],
        'pages_fetched': bag['page_audits'],
        'status': status,
        'adapter_selected': adapters,
        'raw_unit_count': len(bag['observations']),
        'distinct_unit_count': len(observations),
        'enriched_unit_count': successful_enrichments,
        'counts_by_decision': dict(counts),
        'unfinished_queue_count': unfinished,
        'external_links_skipped': bag['external_links_skipped'],
        'crawl_policy': {
            'robots_txt_respected': bool(getattr(fetch, 'respectful', False)),
            'per_host_minimum_interval_seconds': _FETCHER.min_interval if getattr(fetch, 'respectful', False) else None,
            'property_page_cap': MAX_PROPERTY_PAGES,
            'unit_page_cap': MAX_UNIT_PAGES,
        },
    }
    return {
        'property': prop, 'observations': observations, 'decisions': enriched,
        'eligible': [item for item in enriched if item['decision'] == 'agent_review'],
        'excluded': excluded, 'coverage': coverage,
    }


def search_inventory(criteria, registry, fetch=None, limit=None, offset=0, mode='INTERNAL_REVIEW'):
    if mode not in ('CLIENT_READY', 'INTERNAL_REVIEW'):
        raise ValueError('Unsupported publication mode')
    fetch = fetch_html if fetch is None else fetch
    criteria = criteria if isinstance(criteria, SearchCriteria) else SearchCriteria.model_validate(criteria)
    sites, missing_website = select_sites(registry, criteria)
    ceiling, ceiling_basis = _ceiling(criteria)
    if limit is None:
        limit = max(len(sites) - offset, 0)
    batch = sites[offset:offset + limit]
    retrieved_at = datetime.now(timezone.utc).isoformat()
    eligible, decisions, excluded = [], [], Counter()
    failures, empty_pages, units_seen = 0, 0, 0
    property_coverage = []
    if batch:
        workers = min(12, len(batch))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            pages = list(pool.map(lambda prop: _read_site(prop, fetch, retrieved_at, criteria, ceiling), batch))
        for page in pages:
            if page.get('coverage'):
                property_coverage.append(page['coverage'])
            if page.get('error'):
                failures += 1
                continue
            observations = page['observations']
            if not observations:
                empty_pages += 1
                continue
            units_seen += len(observations)
            decisions.extend(page.get('decisions') or [])
            eligible.extend(
                item for item in page.get('decisions') or []
                if item['decision'] == 'confirmed_match'
                or (mode == 'INTERNAL_REVIEW' and item['decision'] == 'agent_review')
            )
            excluded.update(page['excluded'])
    eligible.sort(key=lambda unit: (-unit['secondary_score'], unit['price'] if unit['price'] is not None else 10**12, unit['property_name'] or '', unit['unit_number'] or ''))
    notes = [
        'Eligible units passed location, unit type, price, and availability together.',
        'Other preferences only order this list. They do not add a unit back.',
        'Amenities and standout features come from the floorplan, unit, and amenities pages that could be read.',
        'These are inventory observations for a Craft review draft, not confirmed matches.',
    ]
    if not any(item.role == 'desired' for item in criteria.locations):
        notes.append('No desired neighborhood was identified, so no property website was opened.')
    if ceiling_basis is not None and criteria.budget.flexibility == 'flexible':
        notes.append(f'Units up to ${RENT_UPSIDE} above the stated rent are included.')
    elif ceiling_basis is not None:
        notes.append('The stated amount is treated as fixed; no unapproved budget increase was added.')
    else:
        notes.append('No rent target or maximum was stated, so price could not pass and the short list is empty.')
    if missing_website:
        notes.append(f'{missing_website} buildings in these neighborhoods have no website to open.')
    if empty_pages:
        notes.append(f'{empty_pages} opened pages had no supported unit inventory. An empty page is not proof of no availability.')
    remaining = max(0, len(sites) - offset - len(batch))
    if remaining:
        notes.append(f'{remaining} matching websites were not opened in this pass.')
    return {
        'kind': 'inventory_search',
        'schema_version': '0.1.0',
        'mode': mode,
        'generated_at': retrieved_at,
        'gates': ['location', 'unit_type', 'price', 'availability'],
        'price_ceiling': ceiling,
        'price_ceiling_basis': ceiling_basis,
        'sites_in_location': len(sites),
        'sites_nearby_location': sum(
            (item.get('location_match') or {}).get('type') == 'nearby_edge'
            for item in sites
        ),
        'sites_address_aligned': sum(
            (item.get('location_match') or {}).get('type') == 'address_in_requested_area'
            for item in sites
        ),
        'sites_without_website': missing_website,
        'sites_searched': len(batch),
        'sites_remaining': remaining,
        'next_offset': offset + len(batch) if remaining else None,
        'fetch_failures': failures,
        'pages_without_units': empty_pages,
        'units_seen': units_seen,
        'eligible_count': len(eligible),
        'decision_counts': dict(Counter(item['decision'] for item in decisions)),
        'excluded_counts': dict(excluded),
        'eligible': eligible,
        'unit_decisions': decisions,
        'property_coverage': property_coverage,
        'notes': notes,
        'criteria': criteria.model_dump(mode='json'),
    }
