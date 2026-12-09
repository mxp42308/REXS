import json
from datetime import date

import httpx2
import pytest
from typesafe_sdk import TypeSafeClient

from rexs.candidates import discover
from rexs.jev import JevProvider, ProviderError
from tests.helpers import FixtureProvider, SAMPLE


def test_real_sdk_wire_contract_with_mock_transport(monkeypatch):
    # Uses the actual SDK serializer and response models; no paid API calls.
    c=discover(SAMPLE,date(2026,10,6))
    all_answers,_,_=FixtureProvider().interpret(SAMPLE,c)
    calls=[]
    def handle(request):
        assert str(request.url)=='https://api.typesafe.ai/v1/systemone'
        assert request.headers['Authorization']=='Bearer fixture-key'
        body=json.loads(request.content)
        assert body['model']=='jev-latest' and body['state']['client_notes']==SAMPLE
        calls.append(set(body['questions']))
        return httpx2.Response(200,json={'model':'jev-fixture','usage':{'input_tokens':10,'output_tokens':3},'answers':{k:all_answers[k] for k in body['questions']}})
    def factory(**kwargs):
        return TypeSafeClient(**kwargs,transport=httpx2.MockTransport(handle))
    monkeypatch.setenv('TYPESAFE_API_KEY','fixture-key')
    monkeypatch.setattr('rexs.jev.TypeSafeClient',factory)
    answers,model,usage=JevProvider().interpret(SAMPLE,c)
    assert set(answers)==set(all_answers)
    assert len(calls)>1
    assert model=='jev-fixture'
    assert usage['input_tokens']==10*len(calls)


@pytest.mark.parametrize('status',[401,403,429,500])
def test_sdk_errors_are_sanitized(monkeypatch,status):
    def factory(**kwargs):
        return TypeSafeClient(**kwargs,transport=httpx2.MockTransport(lambda request:httpx2.Response(status,json={'detail':'fixture-key should never appear'})))
    monkeypatch.setenv('TYPESAFE_API_KEY','fixture-key')
    monkeypatch.setattr('rexs.jev.TypeSafeClient',factory)
    c=discover(SAMPLE,date(2026,10,6))
    with pytest.raises(ProviderError) as e: JevProvider().interpret(SAMPLE,c)
    assert 'fixture-key' not in str(e.value)


def test_decimal_does_not_break_source_sentence():
    c=discover('Budget is $2.5k. Wants a 1.5 bath.',date(2026,10,6))
    assert c['sentences'][0].value=='Budget is $2.5k.'
