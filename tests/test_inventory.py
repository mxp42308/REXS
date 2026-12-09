from rexs.inventory import (
    discover_inventory_urls,
    discover_specials_urls,
    extract_rent,
    extract_specials,
    parse_units_from_markdown,
    score_unit,
)
from rexs.models import Budget, Evidence, Location, MoveIn, SearchCriteria, UnitOption, Value


SAMPLE_MD = """
## Plan B

1 Bedroom

#2603

$2,810 - $5,100

Available

**Total SQFT:
601**

Apply Now
"""

FEE_NOISE_MD = """
## Unit 1204

2 Bedroom · 980 sqft

$50 application fee
$250 admin fee
Parking $175 /mo
Security deposit $2,000

Starting at $2,450/mo

Available now
"""

SPECIALS_MD = """
## Specials

Limited-time move-in special: 6 weeks free on 12-month leases
$500 off first month
Application fee waived through March

## Unit 1204
1 Bedroom
Starting at $2,450/mo
Available now
"""


def _criteria(**kwargs):
    base = dict(
        generated_at='2026-11-15T00:00:00-06:00',
        reference_date='2026-11-15',
        original_blurb='Looking in River North with in unit laundry.',
        provider='test',
        model='test',
        budget=Budget(),
        move_in=MoveIn(),
        unit_options=[],
        locations=[Location(name='River North', role='desired', evidence=Evidence(text='River North', start=0, end=11), confidence=1, needs_review=False)],
        requirements=[],
        features=[],
        laundry='in_unit_preferred',
        laundry_needs_review=False,
        scoring_policy={},
        review_notes=[],
        usage={'input_tokens':0,'output_tokens':0},
        judgments={},
    )
    base.update(kwargs)
    return SearchCriteria(**base)


def test_discover_skips_securecafe_and_prefers_availability():
    urls = discover_inventory_urls('https://369grand.com', [
        'https://369grand.com/gallery',
        'https://369grand.securecafe.com/onlineleasing/369-grand/guestlogin.aspx',
        'https://369grand.com/availability',
        'https://facebook.com/rent.onni',
        'https://369grand.com/floorplans',
    ])
    assert all('securecafe' not in u and 'facebook' not in u for u in urls)
    assert urls[0].endswith('/availability')
    assert len(urls) == 1  # one follow-up page max per building


def test_parse_units_from_markdown():
    units = parse_units_from_markdown(
        SAMPLE_MD,
        source_url='https://369grand.com/availability',
        property_meta={'id':'p1','name':'369 Grand','location_label':'River North','address':'369 W Grand','website_url':'https://369grand.com'},
    )
    assert len(units) >= 1
    u = units[0]
    assert u['bedrooms'] == 1
    assert u['unit_number'] == '2603'
    assert u['rent_min'] == 2810
    assert u['availability']
    # Wide $2,810–$5,100 is floorplan marketing, not a vacant-unit lease rate.
    assert u['price_field'] == 'floorplan_range'
    assert u['rent_confidence'] < 0.7


def test_parse_availability_row_keeps_concrete_unit_price():
    text = """
Availability
Unit 1204 · 1 Bed · 1 Bath · 680 SF · $2,450 /mo · Available Now
Unit 0802 · 2 Bed · 2 Bath · $3,200 /mo · 12/01/2026
"""
    units = parse_units_from_markdown(
        text,
        source_url='https://example.com/availability',
        property_meta={'id': 'p3', 'name': 'Row Co', 'location_label': 'West Loop', 'address': '1 W Loop', 'website_url': 'https://example.com'},
    )
    assert len(units) >= 2
    one = next(u for u in units if u['bedrooms'] == 1)
    assert one['rent_min'] == 2450
    assert one['bathrooms'] == 1
    assert one['price_field'] != 'floorplan_range'
    assert one['rent_confidence'] >= 0.7


def test_extract_rent_ignores_fees_and_deposits():
    lo, hi, conf, ev = extract_rent(FEE_NOISE_MD)
    assert lo == 2450
    assert hi == 2450
    assert conf >= 0.9
    assert ev and '2450' in ev.replace(',', '')


def test_parse_prefers_monthly_rent_over_fee_noise():
    units = parse_units_from_markdown(
        FEE_NOISE_MD,
        source_url='https://example.com/availability',
        property_meta={'id':'p2','name':'Fee Trap','location_label':'West Loop','address':'1 W Loop','website_url':'https://example.com'},
    )
    assert units
    assert units[0]['rent_min'] == 2450
    assert units[0]['rent_confidence'] >= 0.9
    assert units[0]['price_url'] == 'https://example.com/availability'
    assert units[0]['price_snippet']


def test_extract_specials_rastreo():
    specials = extract_specials(SPECIALS_MD)
    assert any('6 weeks free' in s.lower() or 'weeks free' in s.lower() for s in specials)
    assert any('500' in s for s in specials)


def test_discover_specials_urls():
    urls = discover_specials_urls('https://example.com', [
        'https://example.com/gallery',
        'https://example.com/specials',
        'https://example.com/floorplans',
        'https://example.securecafe.com/login',
    ])
    assert urls and urls[0].endswith('/specials')


def test_parse_units_include_chunk_specials():
    units = parse_units_from_markdown(
        SPECIALS_MD,
        source_url='https://example.com/availability',
        property_meta={'id':'p3','name':'Promo Place','location_label':'River North','address':'1 N State','website_url':'https://example.com'},
    )
    assert units
    assert units[0].get('specials')


def test_score_scale_is_0_to_100_and_ranks_conflicts_low():
    c = _criteria(budget=Budget(
        maximum=Value(value=2000, confidence=1, needs_review=False),
        flexibility='fixed',
        flexibility_needs_review=False,
    ))
    unit = {'bedrooms':1,'rent_min':2810,'availability':'Available','location_label':'River North'}
    fit = score_unit(unit, c)
    assert 0 <= fit['score'] <= 100
    assert fit['score'] < 50
    assert 'over_budget' in fit['hard_failures']
    assert fit['is_hard_hit'] is False


def test_score_high_when_constraints_match():
    ev = Evidence(text='1 bedroom', start=0, end=9)
    c = _criteria(
        unit_options=[UnitOption(bedrooms=1, bathrooms=None, evidence=ev, confidence=1, needs_review=False)],
        budget=Budget(maximum=Value(value=3500, confidence=1, needs_review=False), flexibility='fixed', flexibility_needs_review=False),
        laundry='unspecified',
        laundry_needs_review=True,
    )
    fit = score_unit({'bedrooms':1,'rent_min':2500,'availability':'Available','location_label':'River North'}, c)
    assert fit['score'] >= 90
    assert fit['is_hard_hit'] is True
