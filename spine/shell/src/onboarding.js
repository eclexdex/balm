// Lead-owned onboarding/live adapter. This is NOT any child's surface.
// INTAKE-WIRE (2026-11-03): the stage-3 intake step is dynamic on the LOCAL interview lane
// (spine-interview, loopback via the shell proxy). State machine + fallback live in intake-panel.js.
import {resetHistory} from './ask-panel.js';
import {mountIntake} from './intake-panel.js';
const SCOPES={
  interview:['Interview',"An AI interview assistant that runs on BALM's own servers (not a public cloud service) may ask about your health history and record your answers."],
  genome_analysis:['Genome analysis','BALM software may analyze your genetic data to look for variants related to your condition. Your case cannot start without this one.'],
  literature:['Literature search','Details of your case, without your name, may be used to search published medical research.'],
  results_display:['Results display','Findings may be shown to you and your care team in the BALM app, after a human has reviewed them.']
};
// real_self: exact scope string the consent lane offers to subject_mode=real registrations
// (spine-consent store.py SCOPES/REAL_CASE_REQUIRED; disclosure v0.2 catalogue text mirrored).
const REAL_SELF=['Consent as myself (real subject)','This confirms you are a real person consenting for yourself - not a synthetic test fixture - and that the case will run in real-subject mode under the BALM covenant (local-only analysis). A real case cannot start without this.'];
const MODE_COPY={
  synthetic:{banner:'Synthetic test mode. Use a SYN- name and SYN- email at example.invalid. No real names or health information.',disclosure:'Disclosure balm-consent-v0.2-subject-mode (synthetic lane). Test use only; no real health data.',interview:'Only made-up answers. The interview runs on the local model, not a public cloud.'},
  real:{banner:'Real-subject mode. Your case runs under the BALM covenant: analysis on local models only, nothing sent to a public cloud. The real_self consent below is required before a real case can start.',disclosure:'Disclosure balm-consent-v0.2-subject-mode. Real-subject case under the BALM covenant: local-model analysis only.',interview:'Your answers stay inside the local spine. The interview runs on the local model, not a public cloud.'}
};
function offeredScopes(mode){return mode==='real'?{...SCOPES,real_self:REAL_SELF}:SCOPES;}
const INTRO='BALM is a research case-review system. Software helps organize your case, and a human reviews every result before anything is shown to you. You choose which parts you allow, and you can say no to any of them.';
const WITHDRAW='You can withdraw this consent at any time. Withdrawal stops further use from that moment. The record that you consented, and that you withdrew, is kept and cannot be erased, so that every use can be audited.';
export async function mountOnboarding(ctx) {
  const {document:doc,state,escape:esc}=ctx;
  const $=id=>doc.getElementById(id);
  async function request(route,body) {
    let r;
    try { r=await ctx.api(ctx.apiBase+route,{method:body===undefined?'GET':'POST',headers:body===undefined?{}:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)}); }
    catch(e){ const err=new Error('We could not reach BALM. Nothing was saved. Please try again.'); err.httpStatus=0; throw err; }
    let obj;
    try { obj=await r.json(); }
    catch(e){ const err=new Error('We could not reach BALM. Nothing was saved. Please try again.'); err.httpStatus=r.status; throw err; }
    if(!r.ok){const err=new Error(typeof(obj.error||obj.detail)==='string'?(obj.error||obj.detail):`Request failed (${r.status})`); err.httpStatus=r.status; throw err;}
    return obj;
  }
  let me=null; let intakePanel=null;
  function consentPlain(record){
    if(!record)return 'No consent is saved yet.';
    if(record.status==='active')return (record.allowed||[]).includes('genome_analysis')?'Your consent is saved. BALM may start work on your case.':'Your consent is saved. BALM cannot start the case without genome analysis.';
    if(record.status==='revoked')return 'You withdrew your consent. BALM will not do any more work with it.';
    return 'No consent is saved yet.';
  }
  function message(id,text,error=false){const el=$(id);el.textContent=text;el.setAttribute('role',error?'alert':'status');}
  function guardLive(){if(state.mockMode){const err=new Error('Sample mode does not register, sign, or send answers. Switch to Live spine.'); err.sampleMode=true; throw err;}}
  async function action(button,fn,statusId,pending){button.disabled=true;if(pending)message(statusId,pending);try{guardLive();await fn();}catch(e){message(statusId,e.message,true);}finally{button.disabled=false;}}
  let subjectMode='synthetic';   // G-1: registration mode; server pins consent to this (readback-verified)
  function applyRegisterMode(mode){
    subjectMode=mode;
    const syn=mode==='synthetic';
    const nameIn=$('register-name'),emailIn=$('register-email'),call=$('register-callout');
    if(nameIn){
      const nameSpan=nameIn.closest('label')?.querySelector('span');
      if(nameSpan)nameSpan.textContent=syn?'Made-up subject name':'Your name (real subject)';
      nameIn.setAttribute('pattern',syn?'SYN-[A-Za-z0-9 _\\-]+':'[ -~]{5,64}');
      nameIn.setAttribute('placeholder',syn?'SYN-shell-demo':'Your real name');
    }
    if(emailIn){
      const emailSpan=emailIn.closest('label')?.querySelector('span');
      if(emailSpan)emailSpan.textContent=syn?'Made-up email':'Your email';
      emailIn.setAttribute('pattern',syn?'[Ss][Yy][Nn]-[A-Za-z0-9._+\\-]+@example\\.invalid':'[^@\\s]+@[^@\\s]+\\.[^@\\s]+');
      emailIn.setAttribute('placeholder',syn?'SYN-shell-demo@example.invalid':'you@example.org');
    }
    if(call){call.textContent=MODE_COPY[mode].banner;}
    const btn=$('register-submit');if(btn)btn.textContent=syn?'Create sample subject':'Register real subject';
    renderConsent(mode);renderInterview(mode);   // scope catalogue + copy follow the mode
  }
  $('register-mount').innerHTML=`<div class="panel"><p class="callout honest" id="register-callout">${esc(MODE_COPY.synthetic.banner)}</p><form id="register-form"><label class="field"><span>Subject mode</span><select id="register-mode"><option value="synthetic">Synthetic — made-up subject (default)</option><option value="real">Real — me, under covenant rails</option></select></label><label class="field"><span>Made-up subject name</span><input id="register-name" name="name" required minlength="5" maxlength="64" pattern="SYN-[A-Za-z0-9 _\\-]+" placeholder="SYN-shell-demo" autocomplete="off"></label><label class="field"><span>Made-up email</span><input id="register-email" name="email" required type="email" maxlength="72" pattern="[Ss][Yy][Nn]-[A-Za-z0-9._+\\-]+@example\\.invalid" placeholder="SYN-shell-demo@example.invalid" autocomplete="off"></label><label class="field"><span>Contact choice (no email is sent)</span><select id="register-contact"><option value="none">None</option><option value="portal">Portal</option><option value="email">Email preference only</option></select></label><button class="btn primary" type="submit" id="register-submit">Create sample subject</button></form><p id="register-status" role="status"></p><p id="connection-state"></p><button class="btn quiet" type="button" id="refresh-cases">Refresh my cases</button><div id="case-list"></div></div><div class="panel" id="records-panel"><h2>Add documents to your case</h2><p class="muted">Images (PNG/JPEG), PDF or DICOM. Each file is read by the records intake: the file type is taken from the file's own bytes, findings need voter agreement, and disagreements go to human review — nothing is silently confirmed. A slow image read (up to four minutes) is not an error.</p><label class="drop" id="records-drop"><input id="records-file" type="file" multiple accept=".png,.jpg,.jpeg,.pdf,.dcm,image/png,image/jpeg,application/pdf,application/dicom"><span>Choose files, or drop them here</span></label><p id="records-status" role="status"></p><ul id="records-results" class="filelist"></ul></div>`;
  $('register-mode').onchange=e=>applyRegisterMode(e.target.value);
  function renderConsent(mode){
    const offered=offeredScopes(mode);
    $('consent-mount').innerHTML=`<div class="panel"><h2>Consent to take part in BALM</h2><p>${esc(INTRO)}</p><p class="muted">${esc(MODE_COPY[mode].disclosure)}</p><form id="consent-form"><fieldset class="field"><legend>Choose each use you allow</legend>${Object.entries(offered).map(([key,[label,text]])=>`<label class="checkrow"><input type="checkbox" name="scope" value="${key}"><span><b>${label}</b> — ${esc(text)}</span></label>`).join('')}</fieldset><p>${esc(WITHDRAW)}</p><label class="field"><span>Type ${mode==='real'?'your name as':'your SYN-'} signature</span><input id="consent-signer" required ${mode==='real'?'':'pattern="SYN.*" '}maxlength="64" placeholder="${mode==='real'?'Your real name':'SYN-shell-demo'}" autocomplete="off"></label><label class="checkrow"><input id="esign-ack" type="checkbox" required><span>I agree to sign electronically. Typing my name below is my signature.</span></label><button type="submit" class="btn primary" id="consent-submit">Sign selected scopes</button></form><p id="consent-status" role="status"></p><div id="consent-receipt" class="hashes"></div><button type="button" class="btn quiet" id="consent-refresh">Check saved consent</button><button type="button" class="btn resin-o" id="consent-revoke" hidden>Withdraw this consent</button></div>`;
    $('consent-refresh').onclick=()=>action($('consent-refresh'),refreshConsent,'consent-status');
    $('consent-revoke').onclick=()=>{if(!window.confirm('Withdraw the saved consent? History will be kept.'))return;action($('consent-revoke'),async()=>{
      const id=state.consent.record?.consent_id;if(!id)throw new Error('No saved consent');
      await request('/consent/consent/'+encodeURIComponent(id)+'/revoke',{reason:'subject_request'});
      const record=await request('/consent/consent/'+encodeURIComponent(id));if(record.status!=='revoked')throw new Error('Withdrawal not confirmed');await refreshConsent();
    },'consent-status');};
    $('consent-form').onsubmit=e=>{e.preventDefault();action($('consent-submit'),async()=>{
      if(!me)throw new Error('Register first.');
      if(state.consent?.record?.status==='active'&&!window.confirm('You already signed. Signing again replaces your saved consent. Go on?'))return;
      const allowed=[...doc.querySelectorAll('input[name="scope"]:checked')].map(x=>x.value);
      if(!allowed.length)throw new Error('Choose at least one scope; nothing has been signed.');
      const result=await request('/consent/consent',{subject_ref:me.patient_ref,scope:Object.keys(offeredScopes(subjectMode)),allowed,signer_name:$('consent-signer').value,esign_ack:$('esign-ack').checked});
      const exact=await request('/consent/consent/'+encodeURIComponent(result.consent_id));
      if(exact.hash!==result.hash||exact.status!=='active'||exact.subject_ref!==me.patient_ref)throw new Error('Consent readback mismatch');
      if(subjectMode==='real'&&!allowed.includes('real_self'))throw new Error('A real case cannot start without the real_self consent. Nothing has been signed.');
      await refreshConsent();
      if(result.case?.case_id&&!state.caseId)ctx.setState({caseId:result.case.case_id});
      message('consent-status',`Signed. We saved your consent and checked it. ${consentPlain(state.consent.record)}`);
    },'consent-status');};
  }
  function renderInterview(mode){
    intakePanel=mountIntake({
      $,root:$('interview-mount'),esc,
      mode:()=>subjectMode,
      request,
      status:message,
      guard:async(fn,pending)=>{if(pending)message('interview-status',pending);guardLive();return await fn();},
      ensureConsent:async()=>{
        if(!me)throw new Error('Register first.');
        const consent=await refreshConsent();
        if(!consent.record?.allowed.includes('interview')||consent.record.status!=='active')throw new Error('An active interview consent is required.');
        return consent;
      },
      onResult:(result)=>ctx.setState({interview:result}),
      afterComplete:()=>{refreshCases().catch(()=>{});},
      onFallback:(rec)=>ctx.setState({intakeFallback:rec}),
      announce:(t)=>{const a=$('announce');if(a)a.textContent=t;},
    });
  }
  renderConsent('synthetic');
  renderInterview('synthetic');
  async function refreshCases(){
    if(!me)throw new Error('Register a subject first.');
    const data=await request('/runtime/cases');
    if(data.count!==data.cases.length)throw new Error('Case count mismatch; refusing partial list');
    $('case-list').replaceChildren();
    if(!data.cases.length){$('case-list').textContent='No case yet — nothing has run.';return;}
    for(const c of data.cases){const b=doc.createElement('button');b.type='button';b.className='btn quiet';b.textContent=`${c.case_id} · ${c.status}`;b.onclick=()=>{ctx.setState({caseId:c.case_id,case:c,source:'live',events:[],timeline:[],synthesis:null,askAnswer:null});loadTimeline(c.case_id);};$('case-list').append(b);}
  }
  async function refreshConsent(){
    if(!me)throw new Error('Register a subject first.');
    const [records,gate]=await Promise.all([request('/consent/consent?subject_ref='+encodeURIComponent(me.patient_ref)),request('/consent/gate/intake_complete?subject_ref='+encodeURIComponent(me.patient_ref))]);
    if(!Array.isArray(records))throw new Error('Invalid consent response');
    const record=records.filter(r=>r.status==='active').at(-1)||records.at(-1)||null;
    ctx.setState({consent:{record,gate}});
    message('consent-status',consentPlain(record));
    $('consent-status').title=gate.reason||'';
    $('consent-receipt').textContent=record?`${record.consent_id} · ${record.status}\nGranted: ${record.allowed.join(', ')}\nSigned: ${record.signed_ts}\nHash: ${record.hash}`:'No consent signed.';
    $('consent-revoke').hidden=!record||record.status!=='active';
    $('consent-submit').textContent=record?.status==='active'?'Replace my consent':'Sign selected scopes';
    const interviewActive=record?.status==='active'&&(record?.allowed||[]).includes('interview');
    if(!interviewActive&&intakePanel)intakePanel.onConsentChange(false);
    return {record,gate};
  }
  async function readMe(){
    const next=await request('/door/me');
    const nextMode=next.subject_mode||(next.synthetic_only===false?'real':'synthetic');
    if(next.synthetic_only!==(nextMode!=='real'))throw new Error('Subject mode readback mismatch');
    if(subjectMode!==nextMode){$('register-mode').value=nextMode;applyRegisterMode(nextMode);}
    if(me?.patient_ref!==next.patient_ref){
      intakePanel?.resetForSubject();resetHistory();
      ctx.setState({subject:next,caseId:null,case:null,runtimeStatus:null,source:'empty',lastError:null,events:[],timeline:[],synthesis:null,askAnswer:null,interview:null,intakeFallback:null,consent:{record:null,gate:{intake_complete:false,reason:'Not checked for this subject'}}});
      $('interview-message').textContent='';$('interview-status').textContent='';
    }
    me=next;$('connection-state').textContent=`Registered ${me.subject_id} · ${me.patient_ref}`;
    const title=doc.querySelector('.brand .case b'),id=doc.querySelector('.brand .cid');if(title)title.textContent=me.name;if(id)id.textContent=me.subject_id;
    const fict=doc.querySelector('.brand .case .fict');if(fict)fict.textContent=nextMode==='real'?'real subject · local rails':'synthetic';
    ctx.setState({subject:me});return me;
  }
  $('register-form').onsubmit=e=>{e.preventDefault();action($('register-submit'),async()=>{
    const result=await request('/door/register',{name:$('register-name').value,email:$('register-email').value,preferred_contact:$('register-contact').value,subject_mode:$('register-mode').value});
    const saved=await readMe();if(saved.patient_ref!==result.patient_ref)throw new Error('Subject readback mismatch');
    message('register-status','Saved and read back from the live record store.');$('consent-signer').value=saved.name;await refreshCases();await refreshConsent();ctx.setStage(2);
  },'register-status');};
  $('refresh-cases').onclick=()=>action($('refresh-cases'),refreshCases,'register-status');
  async function loadTimeline(caseId){
    // G-2: step-5 timeline shows this session's ingested points (RAM, shell-owned).
    try{
      const data=await request('/records/timeline?case_id='+encodeURIComponent(caseId));
      if(data&&data.case_id===caseId&&Array.isArray(data.points))ctx.setState({timeline:data.points});
    }catch(e){/* timeline fetch is best-effort; the per-file receipts already state what landed */}
  }
  function fileRow(name,ok,detail){
    const li=doc.createElement('li');li.className='file-row'+(ok?'':' bad');
    const b=doc.createElement('b');b.textContent=name;li.append(b);
    li.append(doc.createTextNode(ok?' — ':' — '));
    const span=doc.createElement('span');span.textContent=detail;li.append(span);
    return li;
  }
  function intakeDetail(res){
    const bits=[`${res.media_class} · ${res.confirmed_count??0} confirmed`];
    if(res.provisional_count)bits.push(`${res.provisional_count} preliminary`);
    if(res.needs_review_count)bits.push(`${res.needs_review_count} for review`);
    if(res.extractor)bits.push(String(res.extractor));
    return bits.join(' · ');
  }
  function safeDocId(name){
    let s=(name||'').replace(/[^A-Za-z0-9._-]+/g,'-').replace(/^[._-]/,'d$&').slice(0,64);
    return s||'doc';
  }
  async function uploadOne(file){
    const li=fileRow(file.name,true,'reading…');$('records-results').append(li);
    try{
      const r=await ctx.api(ctx.apiBase+'/records/intake?'+new URLSearchParams({case_id:state.caseId,doc_id:safeDocId(file.name)}).toString(),{method:'POST',headers:{'Content-Type':file.type||'application/octet-stream'},body:file});
      let obj=null;try{obj=await r.json();}catch(e){}
      if(!r.ok||!obj||obj.media_class===undefined)throw new Error((obj&&(obj.error||obj.detail))||`upload failed (${r.status})`);
      li.replaceWith(fileRow(file.name,true,intakeDetail(obj)));
      await loadTimeline(state.caseId);
    }catch(e){li.replaceWith(fileRow(file.name,false,e.message));}
  }
  async function runUploads(files){
    if(state.mockMode){message('records-status','Sample mode does not upload. Switch to Live spine.',true);return;}
    if(!me){message('records-status','Register first.',true);return;}
    if(!state.caseId){
      try{await refreshCases();}catch(e){}
      if(!state.caseId){message('records-status','No case yet — sign your consent first; the case is opened for you then.',true);return;}
    }
    const input=$('records-file');input.disabled=true;
    try{for(const f of files){message('records-status',`Reading ${f.name}… (a slow image read is not an error)`);await uploadOne(f);}
      message('records-status',files.length===1?'Done.':`Done — ${files.length} files.`);
    }finally{input.disabled=false;}
  }
  $('records-file').onchange=e=>{const files=[...e.target.files];e.target.value='';if(files.length)runUploads(files);};
  const drop=$('records-drop');
  drop.addEventListener('dragover',e=>{e.preventDefault();drop.classList.add('over');});
  drop.addEventListener('dragleave',()=>drop.classList.remove('over'));
  drop.addEventListener('drop',e=>{e.preventDefault();drop.classList.remove('over');const files=[...(e.dataTransfer?.files||[])];if(files.length)runUploads(files);});
  if(state.mockMode){message('register-status','Sample mode: fixture views only. Live writes are disabled.');message('consent-status','Sample mode: no legal consent has been signed.');return;}
  try{await readMe();await Promise.all([refreshCases(),refreshConsent()]);}catch(e){message('register-status',e.message);}
}
