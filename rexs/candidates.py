"""Bounded candidate discovery. Never replace the source text with a guessed value."""
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from .models import Evidence


@dataclass
class Candidate:
    id: str
    evidence: Evidence
    value: object


def evidence(text, start, end):
    return Evidence(text=text[start:end], start=start, end=end)


def clauses(text):
    # Sentence/semicolon boundaries preserve all non-whitespace content, including newlines.
    result = []
    edges=[m.end() for m in re.finditer(r'[!?;]|\.(?=\s|$)|\n+',text)]
    start=0
    for end in [*edges,len(text)]:
        a, b = start,end
        start=end
        while a < b and text[a].isspace(): a += 1
        while b > a and text[b-1].isspace(): b -= 1
        if a < b:
            result.append(Candidate(f's{len(result)}', evidence(text, a, b), text[a:b]))
    if not result:
        result = [Candidate('s0', evidence(text, 0, len(text)), text)]
    if len(result) > 36:
        raise ValueError('Please keep the notes to 36 sentences or fewer. No notes were discarded.')
    return result


MONEY = re.compile(r'(?<![\w/])(?:\$\s*)?\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?(?:\s*[kK])?|(?<![\w/])\$\s*\d+(?:\.\d{1,2})?(?:\s*[kK])?|(?<![\w/])\d+(?:\.\d{1,2})?\s*[kK]\b|(?<![\w/])\d{3,6}(?:\.\d{1,2})?\b')


def money(text):
    result = []
    for m in MONEY.finditer(text):
        s = m.group().strip().replace('$', '').replace(',', '').replace(' ', '')
        mult = 1000 if s.lower().endswith('k') else 1
        if mult == 1000: s = s[:-1]
        amount = float(Decimal(s) * mult)
        if amount > 0:
            result.append(Candidate(f'm{len(result)}', evidence(text, *m.span()), amount))
    return result


MONTHS = ['january','february','march','april','may','june','july','august','september','october','november','december']
MONTH_PATTERN = '|'.join(x[:3] + '(?:' + x[3:] + ')?' if len(x) > 3 else x for x in MONTHS)
DATE = re.compile(r'\b(?:\d{4}-\d{2}-\d{2}|(?:'+MONTH_PATTERN+r')\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|\d{1,2}/\d{1,2}(?:/\d{2,4})?)\b', re.I)
MONTHISH = re.compile(r'\b(?:(early|mid(?:dle)?|late)\s+)?('+MONTH_PATTERN+r')\.?(?:\s+(\d{4}))?\b', re.I)


def dates(text, today):
    result = []
    covered = []
    for m in DATE.finditer(text):
        s = m.group()
        inferred = False
        try:
            if re.fullmatch(r'\d{4}-\d{2}-\d{2}', s):
                d = date.fromisoformat(s)
            elif '/' in s:
                parts = list(map(int, s.split('/')))
                year = parts[2] if len(parts) == 3 else today.year
                inferred = len(parts) == 2
                if year < 100: year += 2000
                d = date(year, parts[0], parts[1])
            else:
                parts = re.search(r'([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?', s)
                month = next(i+1 for i,x in enumerate(MONTHS) if x.startswith(parts[1].lower()))
                inferred = parts[3] is None
                d = date(int(parts[3]) if parts[3] else today.year, month, int(parts[2]))
            result.append(Candidate(f'd{len(result)}', evidence(text, *m.span()), {'date': d.isoformat(), 'year_inferred': inferred}))
            covered.append(m.span())
        except (ValueError, StopIteration):
            result.append(Candidate(f'd{len(result)}', evidence(text, *m.span()), {'date': None, 'year_inferred': inferred}))
            covered.append(m.span())
    for m in MONTHISH.finditer(text):
        a, b = m.span()
        if any(a < cb and ca < b for ca, cb in covered):
            continue
        qualifier = (m[1] or '').lower()
        month_name = m[2]
        year_raw = m[3]
        try:
            month = next(i+1 for i,x in enumerate(MONTHS) if x.startswith(month_name.lower()))
            inferred = year_raw is None
            year = int(year_raw) if year_raw else today.year
            day = 1 if qualifier.startswith('early') or not qualifier else 15 if qualifier.startswith('mid') else 28
            d = date(year, month, day)
            result.append(Candidate(f'd{len(result)}', evidence(text, a, b), {'date': d.isoformat(), 'year_inferred': inferred}))
            covered.append((a, b))
        except (ValueError, StopIteration):
            result.append(Candidate(f'd{len(result)}', evidence(text, a, b), {'date': None, 'year_inferred': True}))
            covered.append((a, b))
    return result


WORDS = {'one':1,'two':2,'three':3,'four':4,'five':5,'six':6}
UNIT = re.compile(r'\bstudio\b|\b(\d{1,2}|one|two|three|four|five|six)[ -]*(?:bedrooms?|beds?|br)\b(?:\s*(?:[/,]|and|with)?\s*(\d+(?:\.5)?|one|two|three)[ -]*(?:bathrooms?|baths?|ba)\b)?', re.I)


def unit_types(text):
    result=[]
    for m in UNIT.finditer(text):
        beds = 0 if m.group().lower() == 'studio' else WORDS.get(m[1].lower(), m[1])
        baths = None if m[2] is None else float(WORDS.get(m[2].lower(), m[2]))
        result.append(Candidate(f'u{len(result)}', evidence(text, *m.span()), {'bedrooms':int(beds),'bathrooms':baths}))
    return result


LOCATION_LIST = re.compile(
    r'\b(?:looking\s+(?:at|in|around)|close\s+to|near|around|within|in)\s+'
    r'(.+?)(?=(?:\s+(?:looking\s+(?:at|in|around)|close\s+to|near|around|within)\b)|[.;\n]|$)',
    re.I,
)
LOCATION_NOISE = re.compile(
    r'\d|\b(?:with|by|budget|bedroom|building|laundry|washer|dryer|unit|place|reviews?|landlords?|walk|min|mins|minutes?|state|lux|luxury|package|amenities?)\b',
    re.I,
)


@lru_cache(maxsize=1)
def registry_location_labels():
    path = Path(__file__).resolve().parents[1] / 'data' / 'property-registry.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return ()
    labels = set()
    for prop in data.get('properties', []):
        label = prop.get('location_label')
        if not isinstance(label, str) or not label.strip():
            continue
        for part in re.split(r'\s*/\s*', label):
            part = part.strip()
            if part:
                labels.add(part)
                if part.casefold().startswith('the '):
                    labels.add(part[4:].strip())
    return tuple(sorted(labels, key=lambda x: (-len(x), x.casefold())))


def _looks_like_registry_place(span_text):
    from .locations_align import resolve_registry_label
    return resolve_registry_label(span_text) is not None


def locations(text):
    # Prefer property-network labels and list phrasing; Jev still judges role.
    spans = []
    # Known registry labels (canonical + "The X" stripped variants are handled in the label list).
    for label in registry_location_labels():
        for m in re.finditer(r'\b' + re.escape(label) + r'\b', text, re.I):
            spans.append(m.span())
    # Lowercase / mixed lists introduced by location phrasing ("looking at", "close to", "in").
    for m in LOCATION_LIST.finditer(text):
        for part in re.finditer(r'[^,]+', m[1]):
            raw_part = part.group()
            s = raw_part.strip()
            if not s:
                continue
            part_rel = raw_part.casefold().find(s.casefold())
            if part_rel < 0:
                continue
            for item in re.finditer(r'.+?(?=\s+or\s+|\s+and\s+|$)', s, re.I):
                local = item.group().strip()
                if not local:
                    continue
                v = re.sub(r'^(?:and|or|the)\s+', '', local, flags=re.I)
                v = re.sub(r'\s+', ' ', v).strip(' .,')
                if not (1 <= len(v.split()) <= 5) or LOCATION_NOISE.search(v):
                    continue
                if re.match(r'^(?:works|wants|looking|moving|close|prefer|needs?)\b', v, re.I):
                    continue
                local_rel = item.group().casefold().find(v.casefold())
                if local_rel < 0:
                    continue
                a = m.start(1) + part.start() + part_rel + item.start() + local_rel
                spans.append((a, a + len(v)))
    # Title-case spans only when they resolve to the property network (drops "Looking", "Wants").
    for m in re.finditer(r'\b[A-Z][a-z]+(?:[ -]+[A-Z][a-z]+){0,4}\b', text):
        if _looks_like_registry_place(m.group()):
            spans.append(m.span())
    unique=[]; seen=set()
    for a,b in sorted(set(spans)):
        v = text[a:b]
        if v.casefold() not in seen:
            seen.add(v.casefold()); unique.append(Candidate(f'l{len(unique)}', evidence(text,a,b),v))
    if len(unique) > 50:
        raise ValueError('These notes contain too many location candidates. Please shorten the notes; nothing was discarded.')
    return unique


def discover(text, today):
    return {'sentences': clauses(text), 'money':money(text), 'dates':dates(text,today), 'units':unit_types(text), 'locations':locations(text)}
