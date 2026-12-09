"""Run against the local app. Results use an explicit fixture, never live Jev."""
import json
import os
import sys
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright
from rexs.interpret import interpret
from tests.helpers import FixtureProvider,SAMPLE

criteria=interpret(SAMPLE,FixtureProvider(),date(2026,10,6)).model_dump(mode='json')
with TemporaryDirectory(prefix='rexs-browser-') as tmp, sync_playwright() as p:
    options={'headless':True}
    executable=os.environ.get('REXS_CHROMIUM_PATH') or ('/usr/bin/chromium' if Path('/usr/bin/chromium').is_file() else None)
    if executable: options['executable_path']=executable
    browser=p.chromium.launch(**options)
    page=browser.new_page(viewport={'width':1440,'height':1100})
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.goto('http://127.0.0.1:8000')
    assert page.locator('textarea').count()==1
    page.wait_for_function("() => document.getElementById('registry-caption').textContent.includes('1,183')")
    page.get_by_role('button',name='Try an example').click()
    assert page.locator('#blurb').input_value()==SAMPLE
    health=page.request.get('http://127.0.0.1:8000/api/health').json()
    if not health['jev_key_configured']:
        page.get_by_role('button',name='Create search brief').click()
        page.wait_for_function("() => document.getElementById('status').classList.contains('error')")
        assert 'environment settings' in page.locator('#status').inner_text()
        assert page.locator('#blurb').input_value()==SAMPLE
    page.route('**/api/interpret',lambda route:route.fulfill(status=200,content_type='application/json',body=json.dumps(criteria)))
    page.get_by_role('button',name='Create search brief').click()
    page.locator('#results').wait_for(state='visible')
    assert 'No hard ceiling specified' in page.locator('#summary').inner_text()
    assert 'Streeterville' in page.locator('#summary').inner_text()
    page.wait_for_function("() => document.getElementById('property-summary').textContent.includes('108 properties')")
    assert page.locator('#properties article').count()==12
    assert 'All 1,183 remain' in page.locator('#property-summary').inner_text()
    page.get_by_role('button',name='Show more properties').click()
    page.wait_for_function("() => document.querySelectorAll('#properties article').length === 24")
    with page.expect_download() as d:
        page.get_by_role('button',name='Download JSON').click()
    target=Path(tmp)/'criteria.json'
    d.value.save_as(target)
    assert json.loads(target.read_text())['original_blurb']==SAMPLE
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    # Ensure source text never becomes executable HTML.
    injected=json.loads(json.dumps(criteria))
    injected['requirements'][0]['description']='<img src=x onerror="window.xss=1">'
    page.unroute('**/api/interpret')
    page.route('**/api/interpret',lambda route:route.fulfill(status=200,content_type='application/json',body=json.dumps(injected)))
    page.get_by_role('button',name='Create search brief').click()
    page.locator('#results').wait_for(state='visible')
    assert page.locator('#requirements img').count()==0
    assert page.evaluate('window.xss') is None
    page.locator('#blurb').fill('A new client needs an apartment.')
    assert not page.locator('#results').is_visible()
    assert not errors,errors
    browser.close()
print('Browser smoke passed: single input, key handling, mocked Jev results, real registry/focus/pagination, download, mobile layout, safe text, stale results. Live Jev was not tested.')
