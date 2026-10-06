import hashlib
from pathlib import Path
from zipfile import ZipFile
from xml.sax.saxutils import escape

import pytest
from fastapi.testclient import TestClient

from rexs.app import app
from rexs.registry import REGISTRY_PATH, canonical_url, import_workbook, load_registry, property_queue, safe_url


SOURCE=REGISTRY_PATH.parent/'source/Personal Vault Chicagoland.xlsx'


def workbook(tmp_path,rows,hyperlinks=None,header=None):
    header=header or ['Property Name','Neighborhood','Website','Google Address','Google Maps Link']
    xml=[]
    for number,values in enumerate([header,*rows],1):
        cells=[]
        for col,value in zip('ABCDE',values):
            if value is not None:
                cells.append(f'<c r="{col}{number}" t="inlineStr"><is><t>{escape(value)}</t></is></c>')
        xml.append(f'<row r="{number}">{"".join(cells)}</row>')
    links='';rels=''
    if hyperlinks:
        links='<hyperlinks>'+''.join(f'<hyperlink ref="{ref}" r:id="r{i}"/>' for i,(ref,url) in enumerate(hyperlinks.items()))+'</hyperlinks>'
        rels='<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'+''.join(f'<Relationship Id="r{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" TargetMode="External" Target="{escape(url)}"/>' for i,(ref,url) in enumerate(hyperlinks.items()))+'</Relationships>'
    path=tmp_path/'properties.xlsx'
    with ZipFile(path,'w') as z:
        z.writestr('xl/workbook.xml','<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Properties" sheetId="1" r:id="r1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr('xl/worksheets/sheet1.xml',f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheetData>{"".join(xml)}</sheetData>{links}</worksheet>')
        if rels:z.writestr('xl/worksheets/_rels/sheet1.xml.rels',rels)
    return path


def test_master_coverage_and_integrity():
    r=load_registry();report=r['report']
    assert report['source_row_count']==report['imported_property_records']==1183
    assert report['location_label_count']==167
    assert report['missing_website_cells']==120
    assert report['usable_website_count']==1055
    assert report['website_review_needed']==8
    assert report['missing_addresses']==5
    assert report['missing_location_labels']==1
    assert r['source']['sha256']==hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    assert {p['source']['row'] for p in r['properties']}==set(range(2,1185))
    assert all(p['status']=='unverified_property' and p['inventory_status']=='not_inspected' for p in r['properties'])


def test_source_formulas_preserved_never_evaluated():
    r=load_registry()
    p=next(p for p in r['properties'] if p['source']['row']==165)
    assert p['source']['cells']['E']['formula'] is not None
    assert 'formula_preserved_not_evaluated' in p['flags']
    assert p['maps_url'] is None


def test_focus_keeps_all_properties_and_missing_sites():
    r=load_registry()
    q=property_queue(r,['Streeterville','Lakeview','Lincoln Park'],limit=1183)
    assert q['focus_count']==108
    assert q['total_retained']==len(q['properties'])==1183
    assert q['excluded_count']==0
    assert all(p['priority']=='focus_location' for p in q['properties'][:108])
    assert sum(p['website_url'] is None for p in q['properties'][:108])==11
    assert q['properties'][108]['priority']=='location_needs_review'
    assert q['next_offset'] is None


def test_pagination_covers_all_rows_without_duplicates():
    r=load_registry();ids=[];offset=0
    while offset is not None:
        q=property_queue(r,['Lake View'],offset=offset,limit=100)
        assert q['focus_count']==42
        ids.extend(p['id'] for p in q['properties']);offset=q['next_offset']
    assert len(ids)==len(set(ids))==1183


def test_unknown_location_never_empties_queue():
    q=property_queue(load_registry(),['Unlisted neighborhood'],limit=12)
    assert q['focus_count']==0 and q['total_retained']==1183
    assert q['unmatched_focus_labels']==['Unlisted neighborhood']
    assert len(q['properties'])==12


def test_combined_neighborhood_aliases_and_surrounding_states():
    q=property_queue(load_registry(),['Ravenswood'])
    assert q['focus_count']==9
    assert any(p['state_from_address']=='IN' and p['city_from_address'] for p in load_registry()['properties'])


def test_blank_fields_and_duplicate_rows_retained(tmp_path):
    source=workbook(tmp_path,[['Building',None,None,None,None],['Building',None,None,None,None]])
    r=import_workbook(source)
    assert len(r['properties'])==2
    assert len({p['id'] for p in r['properties']})==2
    assert r['report']['duplicate_identity_groups']==1
    assert all('website_discovery_needed' in p['flags'] for p in r['properties'])


def test_same_website_different_buildings_not_merged(tmp_path):
    source=workbook(tmp_path,[['A','Lakeview','https://manager.example/',None,None],['B','Lakeview','https://manager.example/',None,None]])
    r=import_workbook(source)
    assert len(r['properties'])==2
    assert r['report']['duplicate_identity_groups']==0


def test_text_and_hyperlink_conflict_preserved(tmp_path):
    source=workbook(tmp_path,[['A','Lakeview','https://one.example/','1 St, Chicago, IL 60601, USA',None]],{'C2':'https://two.example/'})
    p=import_workbook(source)['properties'][0]
    assert p['website_url'] is None
    assert p['website_candidates']==['https://one.example/','https://two.example/']
    assert p['source']['cells']['C']['value']=='https://one.example/'
    assert p['source']['hyperlinks']['C']=='https://two.example/'
    assert 'conflicting_website_links' in p['flags']


def test_ids_repeatable_on_reimport():
    actual=import_workbook(SOURCE)
    saved=load_registry()
    assert actual['properties']==saved['properties']
    assert actual['report']==saved['report']


def test_unsupported_headers_fail_instead_of_dropping_sheet(tmp_path):
    p=workbook(tmp_path,[['A','B']],header=['Unsupported','Other'])
    with pytest.raises(ValueError,match='silently skipped'): import_workbook(p)


def test_url_guard_and_meaningful_queries():
    assert safe_url('javascript:alert(1)') is None
    assert safe_url('https://user:secret@example.com/') is None
    assert safe_url('https://example.com/?access_token=private') is None
    assert canonical_url('https://EXAMPLE.com/?utm_source=test&unit=001&date=2026-10-15#unit-001')=='https://example.com/?unit=001&date=2026-10-15#unit-001'


def test_registry_routes_and_bounds():
    with TestClient(app) as client:
        r=client.get('/api/registry')
        assert r.status_code==200 and r.json()['report']['imported_property_records']==1183
        q=client.get('/api/properties',params=[('focus','Streeterville'),('focus','Lakeview'),('focus','Lincoln Park')]).json()
        assert q['focus_count']==108 and q['total_retained']==1183
        assert q['next_offset']==12
        assert client.get('/api/properties?limit=101').status_code==422
        assert client.get('/api/properties?offset=-1').status_code==422
        assert client.get('/api/properties',params=[('focus','x')]*21).status_code==422


def test_missing_registry_is_explicit_and_does_not_break_brief(monkeypatch):
    def missing():raise FileNotFoundError()
    monkeypatch.setattr('rexs.app.load_registry',missing)
    with TestClient(app) as client:
        r=client.get('/api/properties')
        assert r.status_code==503 and 'brief is still usable' in r.json()['detail']
        assert client.get('/api/health').status_code==200
