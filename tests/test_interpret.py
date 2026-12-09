from datetime import date

import pytest

from rexs.candidates import discover, locations, money, dates, unit_types
from rexs.interpret import interpret
from rexs.jev import ProviderError, plan_questions, validate_answers
from tests.helpers import FixtureProvider, SAMPLE


def test_sample_preserves_nuance_and_evidence():
    c=interpret(SAMPLE,FixtureProvider(),date(2026,10,6))
    assert c.budget.target.value==2000
    assert c.budget.maximum.value is None
    assert c.budget.flexibility=='flexible'
    assert c.budget.basis=='unspecified'
    assert c.move_in.date=='2026-10-15' and c.move_in.year_inferred and c.move_in.needs_review
    assert {u.bedrooms for u in c.unit_options}=={0,1}
    assert {l.name for l in c.locations}=={'Streeterville','Lakeview','Lincoln Park'}
    assert c.laundry=='shared_acceptable'
    assert next(f for f in c.features if f.id=='gym').priority=='optional'
    assert c.original_blurb==SAMPLE
    assert any('Wilson' in r.description for r in c.requirements)
    for r in c.requirements:
        assert c.original_blurb[r.evidence.start:r.evidence.end]==r.evidence.text
    for l in c.locations:
        assert c.original_blurb[l.evidence.start:l.evidence.end]==l.name


def test_low_confidence_does_not_create_hard_filter():
    c=interpret(SAMPLE,FixtureProvider({'gym_priority':{'choice':'required','confidence':.4}}),date(2026,10,6))
    f=next(f for f in c.features if f.id=='gym')
    assert f.priority=='required' and f.needs_review


def test_missing_dates_and_unusual_requirements_retained():
    text='Needs a soundproof music practice room. Move in sometime next spring.'
    c=interpret(text,FixtureProvider(),date(2026,10,6))
    assert c.move_in.date is None
    assert 'soundproof' in c.requirements[0].description
    assert c.original_blurb==text


def test_conflicting_budget_is_reviewed():
    c=interpret(SAMPLE,FixtureProvider({'budget_maximum':{'choice':'m0'}}),date(2026,10,6))
    assert c.budget.maximum.needs_review
    assert any('flexible budget' in n for n in c.review_notes)


def test_no_silent_year_rollover():
    c=interpret(SAMPLE,FixtureProvider(),date(2026,12,1))
    assert c.move_in.date=='2026-10-15'
    assert any('past' in n for n in c.review_notes)


def test_candidate_money_and_dates():
    assert [x.value for x in money('Rent $2.5k or 2,100 dollars, income $90,000.')]==[2500,2100,90000]
    assert dates('Move by Feb 30, 2027.',date(2026,10,6))[0].value['date'] is None
    assert dates('By 2027-01-15.',date(2026,10,6))[0].value['date']=='2027-01-15'
    assert unit_types('2 bed 2 bath or one bedroom')[0].value=={'bedrooms':2,'bathrooms':2.0}


def test_lowercase_neighborhoods_and_alternatives():
    text='A place in wicker park, logan square or lakeview.'
    c=locations(text)
    assert {x.value for x in c}=={'wicker park','logan square','lakeview'}
    assert all(text[x.evidence.start:x.evidence.end]==x.value for x in c)


def test_looking_at_lists_and_registry_labels():
    text='Looking at river north, fultpon market, loop, west loop. Close to the loop near wacker dr.'
    found={x.value.casefold() for x in locations(text)}
    assert {'river north','fultpon market','west loop','loop','wacker dr'} <= found
    assert all(text[x.evidence.start:x.evidence.end]==x.value for x in locations(text))


def test_mid_month_date_candidates():
    text='Moving Dec 1 - mid feb'
    values=dates(text,date(2026,11,15))
    assert [x.evidence.text for x in values]==['Dec 1','mid feb']
    assert values[0].value['date']=='2026-12-01'
    # No silent year rollover: mid feb uses the current Chicago year and stays reviewable.
    assert values[1].value=={'date':'2026-02-15','year_inferred':True}


@pytest.mark.parametrize('override',[
    {'choice':'invented_value'}, {'confidence':float('nan')}, {'confidence':True}, {'type':'noul'},
])
def test_bad_provider_answers_rejected(override):
    with pytest.raises(ProviderError): interpret(SAMPLE,FixtureProvider({'budget_target':override}),date(2026,10,6))


def test_invalid_score_rejected():
    with pytest.raises(ProviderError): interpret(SAMPLE,FixtureProvider({'gym_importance':{'score':4}}),date(2026,10,6))


def test_missing_provider_answers_rejected():
    with pytest.raises(ProviderError): validate_answers({},plan_questions(discover(SAMPLE,date(2026,10,6))))


def test_candidate_overflow_fails_without_truncation():
    with pytest.raises(ValueError,match='discarded'): discover('A room. '*40,date(2026,10,6))
