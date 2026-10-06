"""Bounded candidate discovery. Never replace the source text with a guessed value."""
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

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


def dates(text, today):
    result = []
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
        except (ValueError, StopIteration):
            result.append(Candidate(f'd{len(result)}', evidence(text, *m.span()), {'date': None, 'year_inferred': inferred}))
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


def locations(text):
    # Broad discovery: Jev decides whether each span is a desired location or context.
    spans = [m.span() for m in re.finditer(r'\b[A-Z][a-z]+(?:[ -]+[A-Z][a-z]+){0,4}\b', text)]
    # Also keep lowercase location lists introduced by a location preposition.
    for m in re.finditer(r'\b(?:in|near|around)\s+([^.;\n]+)', text, re.I):
        for part in re.finditer(r'[^,]+', m[1]):
            s = part.group().strip()
            if not s: continue
            for item in re.finditer(r'[^,]+?(?=\s+or\s+|\s+and\s+|$)', s):
                v = re.sub(r'^(?:and|or)\s+', '', item.group().strip(), flags=re.I)
                if 1 <= len(v.split()) <= 5 and not re.search(r'\d|\b(?:with|by|budget|bedroom|building)\b', v, re.I):
                    a = m.start(1) + part.start() + part.group().index(s) + item.start() + item.group().index(v)
                    spans.append((a,a+len(v)))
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
