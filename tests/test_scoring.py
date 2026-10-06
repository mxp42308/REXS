from datetime import date

import pytest

from rexs.interpret import interpret
from rexs.models import Assessment, ScoreInput
from rexs.scoring import score_candidate
from tests.helpers import FixtureProvider, SAMPLE


def make():
    c=interpret(SAMPLE,FixtureProvider(),date(2026,10,6))
    r=c.requirements[0]
    r.priority='required'; r.needs_review=False; r.weight=1
    return c,r.id


def test_unknown_and_unsourced_unmet_never_exclude():
    c,key=make()
    for assessments in [[],[Assessment(requirement_id=key,status='unmet')],[Assessment(requirement_id=key,status='unknown',source_ids=['s1'])]]:
        r=score_candidate(ScoreInput(criteria=c,assessments=assessments))
        assert r['decision']=='agent_review' and not r['hard_failures']
        assert key in r['pending']


def test_supported_hard_failure_excludes():
    c,key=make()
    r=score_candidate(ScoreInput(criteria=c,assessments=[Assessment(requirement_id=key,status='unmet',source_ids=['verified-unit-page'])]))
    assert r['decision']=='excluded' and r['hard_failures']==[key]


def test_uncertain_hard_requirement_never_excludes():
    c,key=make(); c.requirements[0].needs_review=True
    r=score_candidate(ScoreInput(criteria=c,assessments=[Assessment(requirement_id=key,status='unmet',source_ids=['s1'])]))
    assert r['decision']=='agent_review'


def test_score_reports_coverage_and_never_confirms():
    c,key=make()
    r=score_candidate(ScoreInput(criteria=c,assessments=[Assessment(requirement_id=key,status='matched',source_ids=['s1'])]))
    assert r['preference_score']==100
    assert r['evidence_coverage']<100
    assert r['decision']=='agent_review'


def test_unknown_assessment_id_rejected():
    c,key=make()
    with pytest.raises(ValueError): score_candidate(ScoreInput(criteria=c,assessments=[Assessment(requirement_id='fake',status='matched')]))
