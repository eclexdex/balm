"""Real Chromium, 390px. Real HTML/CSS/JS; mocked upstreams behind actual ASGI API.
No additional listening ports. No browser installation: reuse existing executable.
"""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect
from support import rig, case, ADMISSION
from runtime import STATUS_LABELS
from app import ROOT

executables=sorted(Path.home().joinpath('.cache/ms-playwright').glob('chromium*/**/chrome'))
if not executables:
    raise SystemExit('BLOCKED: no existing Chromium; no system install attempted')
results=[]
network=[]
errors=[]
os.environ.pop('INTERVIEW_UI_PATH',None)
with rig() as (app,client,store,feed), sync_playwright() as p:
    browser=p.chromium.launch(executable_path=str(executables[-1]),headless=True,
        args=['--disable-background-networking','--disable-component-update','--disable-default-apps','--no-first-run'])
    context=browser.new_context(viewport={'width':390,'height':844},device_scale_factor=1,is_mobile=True,has_touch=True,service_workers='block')
    page=context.new_page()
    page.on('request',lambda req:network.append(req.url))
    page.on('pageerror',lambda err:errors.append(str(err)))
    def router(route):
        req=route.request
        parsed=urlsplit(req.url)
        assert parsed.hostname=='127.0.0.1' and parsed.port==18913, 'Unexpected browser network destination'
        if parsed.path in ('/register','/me','/profile','/status','/start-interview','/logout'):
            headers={k:v for k,v in req.headers.items() if k in ('authorization','content-type')}
            response=client.request(req.method,parsed.path,headers=headers,content=req.post_data)
            route.fulfill(status=response.status_code,body=response.content,headers={'content-type':'application/json'})
        else:
            route.continue_()
    page.route('**/*',router)
    def layout(name):
        detail=page.evaluate('''() => {
          const controls=[...document.querySelectorAll('input,select,button,a.button')].filter(e=>e.getClientRects().length);
          const bad=controls.filter(e=>{const r=e.getBoundingClientRect();return r.width<24 || r.height<44 || r.right>innerWidth+1 || r.left < -1;}).map(e=>e.id||e.textContent);
          const small=[...document.querySelectorAll('input,select')].filter(e=>e.getClientRects().length && parseFloat(getComputedStyle(e).fontSize)<16).map(e=>e.id);
          return {viewport:innerWidth,scroll_width:document.documentElement.scrollWidth,body_font_px:parseFloat(getComputedStyle(document.body).fontSize),bad_controls:bad,small_inputs:small};
        }''')
        assert detail['viewport']==390 and detail['scroll_width']<=390, (name,detail)
        assert detail['body_font_px']>=16 and not detail['bad_controls'] and not detail['small_inputs'], (name,detail)
        detail['view']=name
        results.append(detail)
        page.screenshot(path=str(ROOT/'logs'/f'390-{name}.png'),full_page=True)
    page.goto('http://127.0.0.1:18913/',wait_until='networkidle')
    expect(page.locator('[data-page="welcome"]')).to_be_visible()
    layout('welcome')
    page.get_by_role('button',name='Begin the demo').click()
    layout('register')
    page.locator('#access-code').fill(ADMISSION)
    page.locator('#name').fill('SYN-'+'X'*56)
    page.locator('#email').fill('SYN-browser@example.invalid')
    page.get_by_role('button',name='Save and continue').click()
    expect(page.locator('[data-page="profile"]')).to_be_visible()
    expect(page.locator('#greeting')).to_contain_text('SYN-')
    layout('profile-first')
    page.locator('#birth-date').fill('1990-01-02')
    page.locator('#gender').select_option('other')
    page.get_by_role('button',name='Next: language').click()
    layout('profile-second')
    page.locator('#language').select_option('en')
    page.get_by_role('button',name='Save details',exact=True).click()
    expect(page.locator('[data-page="consent"]')).to_be_visible()
    href=page.locator('#consent-link').get_attribute('href')
    assert urlsplit(href).port==18910 and urlsplit(href).path=='/sign' and 'subject_ref=Patient' in href
    assert 'token' not in href.lower()
    layout('consent')
    page.get_by_role('button',name='Continue to interview').click()
    page.get_by_role('button',name='Open the interview').click()
    # ERRATA-2 §3 (post-integration honesty): with no consent recorded the door says the case
    # did not open ("A case opens only after permission... No case was opened."); when consent
    # exists but lacks interview scope it says no interview has started. Both are honest refusals.
    msg=page.locator('#message').inner_text()
    assert ('No interview has started' in msg or 'No case was opened' in msg
            or 'Nothing was opened' in msg), msg
    layout('interview-unavailable')
    ref=next(iter(store.patients))
    for n in [0,1,8]:
        rows=[case(ref,i,list(STATUS_LABELS)[i%len(STATUS_LABELS)]) for i in range(n)]
        rows.append(case('Patient/SYN-other-tenant',999,'resolved'))
        feed.body={'cases':rows,'total':len(rows)}
        if n==0:
            page.get_by_role('button',name='See your case').click()
        else:
            page.get_by_role('button',name='Refresh case history').click()
        expect(page.locator('.case-card')).to_have_count(n)
        if n==0:
            expect(page.locator('#case-summary')).to_have_text('No case yet — nothing has run.')
        else:
            expect(page.locator('#case-summary')).to_contain_text(str(n))
        assert 'SYN-other-tenant' not in page.locator('#case-list').inner_text()
        layout('status-'+str(n))
    feed.status=503
    page.get_by_role('button',name='Refresh case history').click()
    expect(page.locator('#case-summary')).to_have_text('Case history unavailable. No progress has been assumed.')
    expect(page.locator('.case-card')).to_have_count(0)
    layout('status-outage')
    feed.status=200
    page.reload(wait_until='networkidle')
    expect(page.locator('[data-page="status"]')).to_be_visible()
    expect(page.locator('.case-card')).to_have_count(8)
    page.get_by_role('button',name='End demo session').click()
    expect(page.locator('[data-page="welcome"]')).to_be_visible()
    assert page.evaluate('sessionStorage.getItem("balm-door-session")') is None
    assert not errors,errors
    assert all(urlsplit(u).hostname=='127.0.0.1' and urlsplit(u).port==18913 for u in network)
    version=browser.version
    browser.close()
report={'browser_version':version,'width_px':390,'views':results,'api_and_asset_requests':len(network),
    'third_party_requests':0,'js_errors':errors,'status_card_counts':[0,1,8],
    'upstream_mode':'real ASGI door + mocked Medplum and runtime; real served frontend',
    'registration_profile_consent_interview_error_logout':True,'session_reload':True}
(ROOT/'logs'/'browser-proof.json').write_text(json.dumps(report,indent=2)+'\n')
print('BROWSER PROOF:',json.dumps({'browser_version':version,'views_tested':len(results),'width_px':390,'status_card_counts':[0,1,8],'third_party_requests':0,'js_errors':0},sort_keys=True))
