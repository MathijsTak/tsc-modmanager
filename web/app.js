'use strict';
const $ = id => document.getElementById(id);
const esc = val => String(val ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = n => new Intl.NumberFormat().format(n ?? 0);
const bytes = n => n < 1024 ? `${n} B` : n < 1048576 ? `${(n/1024).toFixed(1)} KB` : `${(n/1048576).toFixed(1)} MB`;
const val = id => String($(id).value ?? "").trim();
const pill = (text, tone='muted') => `<span class="pill pill-${tone}">${esc(text)}</span>`;
const btn = (text, act, id, danger=false) => `<button class="btn btn-small${danger?' btn-danger':''}" data-act="${act}" data-id="${esc(id)}">${esc(text)}</button>`;
const banner = (text, tone='warn') => `<div class="banner banner-${tone}">${esc(text)}</div>`;
const empty = text => `<div class="empty">${esc(text)}</div>`;
const table = (cols, rows) => `<div class="files-scroll"><table class="data"><thead><tr>${cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map(c=>`<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
const status = s => pill(s, ({installed:'ok',manual:'purple',partial:'warn',missing:'bad',damaged:'bad',ok:'ok',removed:'muted',matched:'accent'})[s] || 'muted');
const titles = {dashboard:['Dashboard','Installation and dependency status'], fresh:['Fresh Start','Clean setup checklist and manager data reset'], mods:['Installed mods','Verify files, review route usage, and manage installations'], install:['Install package','Review the file plan before changing RailWorks'], hub:['Hub','Remote mod catalogue, upload and dependency-aware install'], scanner:['Scanner','Scan RailWorks routes and scenarios from the GUI'],routes:['Routes & dependents','Imported scans are not a guarantee that a route will run'], missing:['Missing assets','Find unresolved blueprint references in saved scans'], keys:['License keys','For password-protected archives and vendor installers'], settings:['Settings','Choose the local game and library folders'], activity:['Activity','Recent manager operations']};
const state = {tab:'dashboard', plan:null, mods:[], routes:[], missing:[], keys:[], update:null, cfg:null, scanRoutes:[], missingGroups:[], missingScenarioFilter:'', selectedRoute:'', freshStart:false, launchedWithFresh:false, checklist:[], freshResult:null, registryStatus:null, registryError:'', registryResult:null, registryPending:false, linkKeyId:null, hub:{mods:[],modsError:'',loading:false,selectedId:null,plan:null,results:null,installing:false,parsed:null,parseSeq:0,localShas:new Set(),shasLoaded:false}};
function toast(text, kind='ok') {const node=document.createElement('div'); node.className=`toast ${kind}`; node.setAttribute('role','status'); node.textContent=text; $('toasts').append(node); setTimeout(()=>node.remove(),6500);}
class ApiResponseError extends Error {
  constructor(status,data){
    super(data?.error||`HTTP ${status}`);
    this.status=status;
    this.code=data?.ok===false&&typeof data.code==='string'?data.code:null;
  }
}
async function api(path, body, method=body===undefined?'GET':'POST') {
  const opts={method,headers:{'X-TSC-Local':'1'}};
  if(path==='diagnostics'&&method==='GET')opts.cache='no-store';
  if(body!==undefined) {opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body);}
  const r=await fetch(`/api/${path}`,opts); const d=await r.json(); if(!r.ok||d?.ok===false) throw new ApiResponseError(r.status,d); return d;
}
async function apiStatus(path, body) {
  const opts={method:body===undefined?'GET':'POST',headers:{'X-TSC-Local':'1'}};
  if(body!==undefined){opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(body);}
  const r=await fetch(`/api/${path}`,opts);
  let data=null;try{data=await r.json();}catch{}
  return {status:r.status,data:data||{}};
}
function run(button, fn) {return async (...args)=>{if(button?.disabled)return; if(button)button.disabled=true; try {await fn(...args);}catch(e){toast(e.message,'err');}finally{if(button)button.disabled=false;}};}
function click(id, fn){const b=$(id);b.addEventListener('click',run(b,fn));}
let modalReturnFocus=null;
function modal(title,html,returnFocus){
  if($('modal').classList.contains('hidden')) modalReturnFocus=returnFocus||document.activeElement||null;
  $('modal-title').textContent=title;$('modal-body').innerHTML=html;$('modal').classList.remove('hidden');$('modal-close').focus();
}
let modalCancel=null;
let freshResetPending=false;
function closeModal(force){
  if(freshResetPending&&!force)return;
  const wasOpen=!$('modal').classList.contains('hidden');
  $('modal').classList.add('hidden');$('modal').removeAttribute('aria-busy');$('modal-body').replaceChildren();
  const cancel=modalCancel;modalCancel=null;if(cancel)cancel();
  const target=modalReturnFocus;modalReturnFocus=null;
  if(wasOpen&&target&&target.isConnected&&typeof target.focus==='function')target.focus();
}
function shut(){closeModal();}
function action(id, fn){$(id).addEventListener('click',e=>{const b=e.target.closest('[data-act]');if(b)void run(b,()=>fn(b.dataset.act,b.dataset.id,b))();});}
function search(rows, id, keys){const q=val(id).toLowerCase();return q?rows.filter(r=>keys.some(k=>String(r[k]??'').toLowerCase().includes(q))):rows;}
function rows(id, emptyId, data, render){$(id).innerHTML=data.map(render).join('');$(emptyId).classList.toggle('hidden',!!data.length);}
function activity(items){return items.map(x=>`<tr><td>${esc(x.ts)}</td><td>${pill(x.level,x.level==='warn'?'warn':'muted')}</td><td>${esc(x.action)}</td><td>${esc(x.detail)}</td></tr>`).join('');}
// Mirror the local API enums; never display or download arbitrary strings or extra fields.
const diagnosticEvents=new Set(['preview','commit','discard','queue_skip','queue_cancel']);
const diagnosticOutcomes=new Set(['ok','failed','partial']);
const diagnosticReasons=new Set(['none','invalid_request','source_missing','preview_failed','rar_tool_missing','archive_password_required','archive_password_invalid','archive_timeout','archive_invalid','archive_unsafe','archive_limit','archive_staging_failed','rar_read','checksum_mismatch','plan_unavailable','commit_failed','files_failed','discard_failed','user_action']);
let diagnosticSnapshot=null, diagnosticLoad=0;
async function loadDiagnostics(){
  const seq=++diagnosticLoad, log=$('diagnostics-log'), statusEl=$('diagnostics-status'), download=$('diagnostics-download');
  diagnosticSnapshot=null;download.disabled=true;log.textContent='';log.classList.add('hidden');
  statusEl.textContent='Loading diagnostics…';
  try{
    const d=await api('diagnostics');
    if(seq!==diagnosticLoad)return;
    if(d.ok!==true||typeof d.version!=='string'||!/^\d{1,4}\.\d{1,4}\.\d{1,4}$/.test(d.version)||!Array.isArray(d.events))throw Error();
    const events=[];
    for(const row of d.events.slice(-200)){
      if(!row||typeof row.time!=='string'||!/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)$/.test(row.time)||!Number.isFinite(Date.parse(row.time)))continue;
      if(!diagnosticEvents.has(row.event)||!diagnosticOutcomes.has(row.outcome)||!diagnosticReasons.has(row.reason))continue;
      events.push({time:row.time,event:row.event,outcome:row.outcome,reason:row.reason});
    }
    let text=JSON.stringify({ok:true,version:d.version,events},null,2);
    // Projected values are ASCII, so code units equal UTF-8 bytes.
    while(text.length>64*1024){events.shift();text=JSON.stringify({ok:true,version:d.version,events},null,2);}
    diagnosticSnapshot=text;log.textContent=text;log.classList.remove('hidden');download.disabled=false;
    statusEl.textContent=events.length?`${events.length} diagnostic event${events.length===1?'':'s'}.`:'No diagnostic events recorded.';
  }catch{
    if(seq===diagnosticLoad)statusEl.textContent='Diagnostics are unavailable. Try refreshing the diagnostic log.';
  }
}
function downloadDiagnostics(){
  if(diagnosticSnapshot===null)return;
  const url=URL.createObjectURL(new Blob([diagnosticSnapshot],{type:'application/json'}));
  const link=document.createElement('a');link.href=url;link.setAttribute('download','tsc-diagnostics.json');
  document.body.append(link);
  try{link.click();}finally{link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}
}
async function refresh(){
  const d=await api('state'); const s=d.summary; state.cfg=d.config;
  const settings=d.config?.settings||{};
  state.freshStart=typeof d.fresh_start==='boolean'?d.fresh_start:(d.fresh_start===1||settings.fresh_start==='1'||settings.fresh_start===true);
  state.launchedWithFresh=s.launched_with_fresh===true;
  const rawChecklist=d.checklist!==undefined?d.checklist:(d.config?.checklist!==undefined?d.config.checklist:[]);
  state.checklist=Array.isArray(rawChecklist)?rawChecklist:(rawChecklist&&typeof rawChecklist==='object'?Object.entries(rawChecklist).map(([id,v])=>({id,...(v||{})})):[]);
  const root=$('root-pill'),rs=s.root_status||{};root.className=`pill pill-${rs.valid?'ok':'warn'}`;root.textContent=rs.valid?`RailWorks: ${String(s.root).split(/[\\/]/).filter(Boolean).pop()||'selected'}`:rs.configured?'RailWorks path invalid':'RailWorks not set';root.title=(rs.message||'')+(s.root?`\n${s.root}`:'');
  $('scanner-pill').textContent=`Scanner: ${fmt(s.scanner_scans)} saved scans`;
  for(const [id,n] of [['missing',s.missing_assets]]){const el=$(`nav-${id}-badge`);if(el){el.textContent=n;el.classList.toggle('hidden',!n);}}
  $('stat-cards').innerHTML=[['Tracked mods',s.mods],['Tracked files',s.tracked_files],['Routes scanned',s.routes],['Missing assets',s.missing_assets,s.missing_assets?'bad':'']].map(([l,n,c=''])=>`<div class="stat ${c}"><div class="stat-label">${l}</div><div class="stat-value">${fmt(n)}</div></div>`).join('');
  $('dash-activity').innerHTML=d.activity.length?`<table class="data"><tbody>${activity(d.activity.slice(0,6))}</tbody></table>`:empty('No activity yet.');
  $('broken-routes-count').textContent=`${s.routes_broken} with missing assets`;
  $('broken-routes').innerHTML=s.scanner_scans?(s.routes_broken?'<p>Open Routes to review missing dependencies.</p>':empty('No missing assets in the saved scans.')):empty('Use the Scanner tab to scan RailWorks routes, or import scanner results in Settings.');
  const resolved=d.config?.resolved||{};
  if($('settings-data-dir'))$('settings-data-dir').textContent=resolved.data_dir||'Unknown';
  if($('settings-db-path'))$('settings-db-path').textContent=resolved.db_path||'Unknown';
  renderFresh();
}
async function tab(name){
  if(name!=='install'&&$('key-prompt-select'))closeModal();
  if(state.tab==='hub'&&name!=='hub'){
    hubView.browseEpoch++;clearTrackedReview();
    if(state.hub.plan?.loading){state.hub.plan=null;renderHubPlan();}
  }
  state.tab=name; document.querySelectorAll('.tab').forEach(e=>e.classList.toggle('active',e.id===`tab-${name}`));document.querySelectorAll('[data-tab]').forEach(e=>e.classList.toggle('active',e.dataset.tab===name));
  [$('page-title').textContent,$('page-sub').textContent]=titles[name];
  if(name==='fresh')await refresh(); if(name==='mods')await loadMods(); if(name==='scanner')await loadScanner(); if(name==='routes')await loadRoutes();if(name==='missing')await loadMissing();if(name==='keys')await loadKeys();if(name==='settings'){if(!state.cfg)await refresh();settings();await loadRegistry();}if(name==='activity')await Promise.all([loadDiagnostics(),api('activity').then(d=>{$('activity-body').innerHTML=activity(d.activity);})]);if(name==='install')await loadInstallKeys();if(name==='hub')await openHubTab();if(name==='dashboard')await refresh();
}
const FRESH_TABS=['dashboard','fresh','mods','install','hub','scanner','routes','missing','keys','settings','activity'];
const FRESH_DEFAULT_TARGET={railworks_root_valid:'settings',baseline_scan_done:'scanner',library_root_configured:'settings',no_legacy_adopted_mods:'mods',first_package_installed:'install'};
const FRESH_ACTIONS={railworks_root_valid:'Open Settings',baseline_scan_done:'Open Scanner',library_root_configured:'Open Settings',no_legacy_adopted_mods:'Review mods',first_package_installed:'Install package'};
const FRESH_TARGET_ACTIONS={settings:'Open Settings',scanner:'Open Scanner',install:'Install package',mods:'View installed mods'};
function freshTarget(item){
  const raw=String(item.target||FRESH_DEFAULT_TARGET[item.id]||'dashboard').toLowerCase();
  if(raw==='library')return 'settings';
  return FRESH_TABS.includes(raw)?raw:'dashboard';
}
function freshActionLabel(item,target){return FRESH_ACTIONS[item.id]||FRESH_TARGET_ACTIONS[target]||'Open tab';}
function renderFresh(){
  const resolved=state.cfg?.resolved||{};
  const mode=$('fresh-mode-pill');
  mode.className=`pill pill-${state.launchedWithFresh||state.freshStart?'accent':'muted'}`;
  mode.textContent=state.launchedWithFresh?'Launched with --fresh':(state.freshStart?'Fresh Start data active (clean database)':'Standard data');
  $('fresh-data-dir').textContent=resolved.data_dir||'Unknown';
  $('fresh-db-path').textContent=resolved.db_path||'Unknown';
  const items=state.checklist||[];
  const done=items.filter(x=>x&&x.done).length;
  $('fresh-progress').textContent=items.length?`${done} of ${items.length} complete`:'';
  $('fresh-checklist').innerHTML=items.map(x=>{
    const target=freshTarget(x),label=freshActionLabel(x,target);
    const text=x.label||x.id||'Checklist step';
    return `<li class="checklist-item${x.done?' done':''}"><span class="checklist-state">${pill(x.done?'Done':'Pending',x.done?'ok':'warn')}</span><span class="checklist-label">${esc(text)}</span><button class="btn btn-small" data-act="goto" data-id="${esc(target)}" data-item-id="${esc(x.id||'')}" aria-label="${esc(label+': '+text)}">${esc(label)}</button></li>`;
  }).join('');
  $('fresh-checklist-empty').classList.toggle('hidden',!!items.length);
  $('fresh-notice').innerHTML=items.length&&done===items.length?banner('All checklist steps are complete. You can keep using the other tabs, or reset manager data for another clean start.','ok'):'';
  const r=state.freshResult;
  $('fresh-result').innerHTML=r?`<div class="banner banner-ok"><span role="status"><b>Reset complete.</b> Manager data was archived to <span class="mono">${esc(r.archive_path||'')}</span>. New database: <span class="mono">${esc(r.database_path||'')}</span>. Kept settings: ${r.kept_settings?'yes':'no'}. Kept license keys: ${r.kept_keys?'yes':'no'}.</span> ${btn('Dismiss','dismiss-result','')}</div>`:'';
}
async function gotoFreshTarget(id,itemId){
  const target=freshTarget({target:id});
  await tab(target);
  const focusMap={settings:'set-root',scanner:'scan-start',install:'install-source',mods:'mods-search'};
  const itemFocus={railworks_root_valid:'set-root',library_root_configured:'set-libs'};
  const focusId=itemFocus[itemId]||focusMap[target];
  const el=focusId?$(focusId):null;
  if(el&&!el.disabled&&typeof el.focus==='function')el.focus();
}
function freshSubmitState(){
  const submit=$('fresh-submit');if(!submit)return;
  submit.disabled=freshResetPending||$('fresh-confirm').value!=='FRESH';
}
function openFreshReset(returnFocus){
  if(!returnFocus||typeof returnFocus.focus!=='function')returnFocus=$('fresh-reset-btn');
  freshResetPending=false;
  state.freshResult=null;renderFresh();
  $('modal').removeAttribute('aria-busy');$('modal-close').disabled=false;
  modal('Fresh Start reset',`
    <div class="banner banner-bad"><b>This is not an uninstall.</b> Reset archives manager data only and does <b>not</b> uninstall or delete game files. Nothing in the RailWorks folder is changed.</div>
    <p>The current manager database, staging area, backups and trash are moved into a new <code>archive-&lt;timestamp&gt;</code> folder inside the data directory. A fresh empty database is then created. Archived data is kept until you remove it yourself.</p>
    <label class="field" for="fresh-confirm">Type <b>FRESH</b> (uppercase) to confirm
      <input id="fresh-confirm" type="text" autocomplete="off" autocapitalize="characters" spellcheck="false" aria-describedby="fresh-confirm-hint">
    </label>
    <p id="fresh-confirm-hint" class="muted small">The confirmation is case-sensitive and must match exactly.</p>
    <label class="check"><input type="checkbox" id="fresh-keep-settings"> Keep settings (carry over current settings; fresh-start remains set)</label>
    <label class="check"><input type="checkbox" id="fresh-keep-keys"> Keep license keys (carry over stored keys into the new database)</label>
    <div id="fresh-error" class="banner banner-bad hidden" role="alert"></div>
    <div class="btn-row" style="margin-top:14px">
      <button class="btn btn-danger" id="fresh-submit" disabled>Archive data and reset</button>
      <button class="btn" id="fresh-cancel">Cancel</button>
    </div>`,returnFocus||$('fresh-reset-btn'));
  $('fresh-confirm').focus();
  $('fresh-confirm').addEventListener('input',freshSubmitState);
  $('fresh-confirm').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();if(!$('fresh-submit').disabled)$('fresh-submit').click();}});
  $('fresh-submit').addEventListener('click',()=>{void submitFreshReset();});
  $('fresh-cancel').addEventListener('click',shut);
}
async function submitFreshReset(){
  if(freshResetPending)return;
  const confirm=$('fresh-confirm').value;
  if(confirm!=='FRESH')return;
  const err=$('fresh-error'),submit=$('fresh-submit'),cancel=$('fresh-cancel'),closeBtn=$('modal-close');
  freshResetPending=true;
  state.freshResult=null;renderFresh();
  err.textContent='';err.classList.add('hidden');
  freshSubmitState();
  submit.setAttribute('aria-busy','true');submit.textContent='Resetting…';
  $('modal').setAttribute('aria-busy','true');
  if(cancel)cancel.disabled=true;
  if(closeBtn)closeBtn.disabled=true;
  try{
    const d=await api('fresh/reset',{confirm,keep_settings:!!$('fresh-keep-settings').checked,keep_keys:!!$('fresh-keep-keys').checked});
    state.freshResult={archive_path:d.archive_path||'',database_path:d.database_path||'',kept_settings:!!d.kept_settings,kept_keys:!!d.kept_keys};
    freshResetPending=false;
    $('modal').removeAttribute('aria-busy');
    if(closeBtn)closeBtn.disabled=false;
    closeModal(true);
    toast(`Fresh Start reset complete. Manager data archived to ${d.archive_path||'the archive folder'}.`);
    await refresh();
    if(state.tab==='settings'){settings();await loadRegistry();}
  }catch(e){
    const msg=e.message||'Reset failed.';
    err.classList.remove('hidden');err.textContent=msg;
    toast(msg,'err');
    freshResetPending=false;
    $('modal').removeAttribute('aria-busy');
    submit.removeAttribute('aria-busy');submit.textContent='Archive data and reset';
    if(cancel)cancel.disabled=false;
    if(closeBtn)closeBtn.disabled=false;
    freshSubmitState();
    const confirmEl=$('fresh-confirm');
    if(!$('modal').classList.contains('hidden')&&confirmEl)confirmEl.focus();
  }
}
async function browse(id,kind='file'){const d=await api('browse',{kind});if(d.path)$(id).value=d.path;}
function renderMods(){rows('mods-body','mods-empty',search(state.mods,'mods-search',['name','provider','product','category','version','status']),m=>`<tr><td><div class="cell-main">${esc(m.name)}</div>${esc(m.version)}</td><td>${esc([m.provider,m.product].filter(Boolean).join(' / '))}</td><td>${esc(m.category)}</td><td>${status(m.status)}</td><td class="num">${fmt(m.present_files)} / ${fmt(m.tracked_files)}</td><td class="num">${fmt(m.dependents_count)}</td><td class="num">${fmt(m.missing_refs)}</td><td><div class="btn-row">${btn('Details','detail',m.id)}${m.status==='removed'?'':btn('Verify','verify',m.id)+btn('Update','update',m.id)+btn('Uninstall','remove',m.id,true)}</div></td></tr>`);}
async function loadMods(){state.mods=(await api(`mods${$('mods-show-removed').checked?'?removed=1':''}`)).mods;renderMods();}
async function detail(id){
  const d=await api(`mods/${id}`),m=d.mod; const k=(await api('keys')).keys;
  modal(m.name, `<dl class="kv"><dt>Source</dt><dd>${esc(m.source_path)}</dd><dt>Version</dt><dd>${esc(m.version||'Unknown')}</dd><dt>Backups</dt><dd>${d.backups.length}</dd></dl><h3>Route / scenario dependents</h3>${d.dependents.length?table(['Route','Scope','Exact'],d.dependents.map(x=>[esc(x.route_name),esc(x.aggregate?'All-scenarios aggregate':x.scenario_id||'Route'),x.aggregate?pill('Scenario unknown','warn'):'Yes'])):empty('No exact asset matches in saved scans.')}
  ${m.status==='installed'&&d.files.some(f=>['installed','preexisting','captured_changed'].includes(f.state))?`<div class="btn-row">${btn('Upload to Hub','publish-tracked',m.id)}</div><p class="muted small">Opens a review of the tracked files. Nothing is uploaded yet.</p>`:''}
  <h3>Files</h3>${table(['RailWorks-relative path','Tracking'],d.files.slice(0,1200).map(f=>[esc(f.rel_path),status(f.state)]))}
  ${d.files.length>1200?`<p>First 1,200 of ${fmt(d.files.length)} files.</p>`:''}
  <h3>${esc(m.readme_name||'Readme')}</h3>${d.readme_preview?`<pre class="readme-box">${esc(d.readme_preview)}</pre>`:empty('No text readme stored.')}
  <label class="field">Notes<textarea id="mod-notes" rows="3">${esc(m.notes)}</textarea></label>${btn('Save notes','notes',id)}
  <h3>License key reference</h3><select id="mod-key"><option value="">No key linked</option>${k.map(x=>`<option value="${x.id}" ${x.id===m.key_id?'selected':''}>${esc(x.label)}</option>`).join('')}</select>${btn('Link selected key','key',id)}${btn('Copy linked key','copy-linked',m.key_id||'')}
  ${d.keys.length?`<p class="muted small">Possible matches: ${d.keys.map(x=>esc(x.label)).join(', ')}. Verify before linking.</p>`:''}`);
}
async function beginUpdate(id, info={}){
 if(activeInstallItem()||install.committing||install.browsing)throw Error('Finish or cancel the current install queue before starting an update.');
 const generation=install.generation, m=(await api(`mods/${id}`)).mod;
 if(generation!==install.generation||activeInstallItem()||install.committing||install.browsing)return;
 invalidateInstallPreview();clearInstallOptions();install.queue=[];install.index=0;install.notice='';install.cancelRequested=false;
 state.update={...info,mod:m,boundSource:info.source||null};
 $('install-result').classList.add('hidden');setInstallSource(info.source||'');renderPlan();syncInstallControls();
 const openedGeneration=install.generation;
 await tab('install');if(state.tab==='install'&&openedGeneration===install.generation&&!install.browsing)$('install-source').focus();
}
async function modAction(a,id){
  if(a==='detail')return detail(id);
  if(a==='verify'){const {result:r}=await api(`mods/${id}/verify`,{});modal('Verify files',`<p>${r.ok} unchanged · ${r.missing} missing · ${r.modified} modified · ${r.files.filter(f=>f.status==='unreadable').length} unreadable</p>${table(['File','Status'],r.files.filter(f=>f.status!=='ok').map(f=>[esc(f.rel_path),status(f.status)]))}`);return loadMods();}
  if(a==='update')return beginUpdate(id);
  if(a==='remove'){const d=await api(`mods/${id}`);const n=d.dependents.length;modal(`Uninstall ${d.mod.name}?`,`${banner(n?`${n} saved route/scenario scopes reference files from this mod. Uninstalling may break them.`:'No exact dependents found in saved scans. This is not proof that nothing uses the mod.')}`+`<p>Modified and unowned files are kept. Backups of overwritten files are restored where possible.</p>${btn('Confirm uninstall','confirm-remove',id,true)}`);}
}
/* ---------- stored license key selectors (S6-04) ---------- */
function setSelectValue(sel,value){if(!sel)return;const opts=[...sel.options];const hit=opts.find(o=>o.value===String(value));opts.forEach(o=>{if(o!==hit){o.selected=false;o.removeAttribute('selected');}});if(hit){hit.selected=true;hit.setAttribute('selected','');}}
const selectValue=sel=>{if(!sel)return '';const hit=[...sel.options].find(o=>o.selected);return hit?String(hit.value??''):'';};
function renderInstallKeys(){
  const sel=$('install-key-select');if(!sel)return;
  const cur=selectValue(sel);
  sel.innerHTML='<option value="">No stored key</option>'+(state.keys||[]).map(k=>`<option value="k:${esc(k.id)}">${esc(k.label)}${k.section?` — ${esc(k.section)}`:''}</option>`).join('');
  setSelectValue(sel,[...sel.options].some(o=>o.value===cur)?cur:'');
}
async function loadInstallKeys(){try{state.keys=(await api('keys')).keys||[];}catch(e){}showInstallKeyError('');renderInstallKeys();}
function showInstallKeyError(message){const el=$('install-key-error');if(!el)return;if(message){el.textContent=message;el.classList.remove('hidden');}else{el.textContent='';el.classList.add('hidden');}}
function askKey(message){
  return new Promise(resolve=>{
    const keys=(state.keys||[]).slice();
    const options=keys.map(k=>`<option value="k:${esc(k.id)}">${esc(k.label)}${k.section?` — ${esc(k.section)}`:''}</option>`).join('')+'<option value="new">Type a new key/password</option>';
    const def=keys.length?`k:${keys[0].id}`:'new';
    modal('Vendor key required',`<p>${esc(message)}</p>
      <label class="field" for="key-prompt-select">Stored license key
        <select id="key-prompt-select">${options}</select>
      </label>
      <label class="field${keys.length?' hidden':''}" id="key-prompt-new" for="key-prompt-input">New key / password
        <input id="key-prompt-input" type="password" autocomplete="off">
      </label>
      <div id="key-prompt-error" class="banner banner-bad hidden" role="alert"></div>
      <p class="muted small">A stored key is used to open password-protected archives (ZIP/7z/RAR). For a vendor installer (EXE) that asks for a serial, the manager cannot fill it in automatically: use Copy under License keys and paste the key into the installer. A stored key is sent to the local backend by id only; its value is never shown or stored in this page. A typed key is used once for this preview and is not saved.</p>
      <div class="btn-row"><button class="btn btn-primary" id="key-prompt-ok">Use key</button><button class="btn" id="key-prompt-cancel">Cancel</button></div>`);
    let done=false;
    const finish=value=>{if(done)return;done=true;modalCancel=null;closeModal();resolve(value);};
    modalCancel=()=>finish('');
    const sel=$('key-prompt-select'),inp=$('key-prompt-input'),err=$('key-prompt-error');
    setSelectValue(sel,def);
    const sync=()=>{const isNew=selectValue(sel)==='new';$('key-prompt-new').classList.toggle('hidden',!isNew);if(isNew)inp.focus();};
    const submit=()=>{
      if(selectValue(sel)==='new'){
        const v=inp.value;
        if(!v.trim()){err.textContent='Enter a key/password, or choose a stored key.';err.classList.remove('hidden');inp.focus();return;}
        finish({password:v});
      } else finish({key_id:Number(selectValue(sel).slice(2))});
    };
    sel.addEventListener('change',()=>{err.classList.add('hidden');sync();});
    inp.addEventListener('input',()=>err.classList.add('hidden'));
    $('key-prompt-ok').addEventListener('click',submit);
    $('key-prompt-cancel').addEventListener('click',()=>{if(modalCancel)modalCancel();});
    sel.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();submit();}});
    inp.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();submit();}});
    if(keys.length)sel.focus();else sync();
  });
}

/* ---------- Hub browsing and publishing ---------- */
let hubParseTimer=null;
const hubView={mode:'browse',settingsPending:false,listGeneration:0,browseEpoch:0,rawUploading:false};
const tracked={generation:0,phase:'idle',modId:null,review:null,scope:null,expiresAt:0,timer:null};
const trackedReviewWindow=5*60*1000; // Local upper bound; the backend enforces expiry too.
function hubSettings(){
  const cfg=state.cfg||{},s=cfg.settings||{};
  return {url:String(s.hub_url??cfg.hub_url??'').trim(),tokenSet:!!(s.hub_token_set??cfg.hub_token_set??false)};
}
function hubConfigured(){const h=hubSettings();return !!(h.url&&h.tokenSet);}
function hubDestination(value=hubSettings().url){
  try{
    const u=new URL(value);
    if(!/^https?:$/.test(u.protocol)||u.username||u.password)return '';
    const authority=/^https?:\/\/([^/?#]+)/i.exec(value)?.[1]||'';
    const explicitPort=/(?::(\d+))$/.exec(authority)?.[1];
    return u.port||!explicitPort?u.host:`${u.hostname}:${Number(explicitPort)}`;
  }catch{return '';}
}
function renderHubMode(){
  for(const mode of ['browse','publish']){
    const selected=hubView.mode===mode,button=$(`hub-mode-${mode}`);
    button.setAttribute('aria-pressed',String(selected));button.classList.toggle('btn-primary',selected);
    $(`hub-${mode}-view`).classList.toggle('hidden',!selected);
  }
  syncHubPublicationControls();
}
function changeHubMode(mode){
  if(hubView.mode===mode)return;
  if(mode==='browse')clearTrackedReview();
  else if(state.hub.plan?.loading){state.hub.plan=null;renderHubPlan();}
  hubView.browseEpoch++;
  hubView.mode=mode;renderHubMode();
}
function renderHubConnection(){
  const {url,tokenSet}=hubSettings();
  const pillEl=$('hub-status-pill');
  if(pillEl){
    let tone='muted',text='Not configured';
    if(url&&tokenSet){tone='ok';text='Configured';}
    else if(url){tone='warn';text='Token missing';}
    else if(tokenSet){tone='warn';text='URL missing';}
    pillEl.className=`pill pill-${tone}`;pillEl.textContent=text;
  }
  $('hub-destination').textContent=`Destination: ${hubDestination()||'not set'}`;
  const detail=$('hub-conn-detail');
  if(detail)detail.textContent=url?(tokenSet?'Hub URL saved · token stored (never shown)':'Hub URL saved · no token stored'):(tokenSet?'A token is stored; enter the hub URL.':'Enter the hub URL and token, then save.');
  const urlEl=$('hub-url');
  if(urlEl&&document.activeElement!==urlEl)urlEl.value=url;
  const tok=$('hub-token');
  if(tok){tok.placeholder=tokenSet?'Stored — leave blank to keep':'Paste the hub API token';if(tokenSet)tok.value='';}
  syncHubPublicationControls();
  if($('hub-mods-refresh'))$('hub-mods-refresh').disabled=!(url&&tokenSet);
}
function trackedScope(){
  const {url,tokenSet}=hubSettings();
  return JSON.stringify([url,tokenSet,state.cfg?.settings?.railworks_root||'']);
}
function syncHubPublicationControls(){
  const publishing=tracked.phase==='uploading'||hubView.rawUploading, busy=publishing||hubView.settingsPending;
  $('hub-save').disabled=busy;
  $('hub-forget').disabled=busy||!hubSettings().tokenSet;
  $('hub-test').disabled=hubView.settingsPending||!hubConfigured();
  $('hub-upload-btn').disabled=busy||!hubConfigured()||hubView.mode!=='publish';
  const inPublish=state.tab==='hub'&&hubView.mode==='publish';
  const reviewControls=tracked.phase==='ready'||tracked.phase==='uploading';
  const rights=$('hub-tracked-rights');
  if(rights)rights.disabled=busy||!inPublish||tracked.phase!=='ready';
  const upload=$('hub-tracked-upload');
  upload.classList.toggle('hidden',!reviewControls);
  upload.disabled=!inPublish||busy||tracked.phase!=='ready'||!hubConfigured()||!rights?.checked;
  $('hub-tracked-retry').classList.toggle('hidden',tracked.phase!=='error'||!tracked.modId);
  $('hub-tracked-retry').disabled=!inPublish||busy||!hubConfigured();
  $('hub-tracked-cancel').classList.toggle('hidden',!['loading','ready','error'].includes(tracked.phase));
  $('hub-tracked-go-mods').classList.toggle('hidden',['loading','ready','uploading'].includes(tracked.phase));
}
function showTrackedStatus(message,focus=false){
  const status=$('hub-tracked-status');status.textContent=message;
  if(focus&&state.tab==='hub'&&hubView.mode==='publish')status.focus();
}
function clearTrackedReview(message='',focus=false,force=false){
  if(tracked.phase==='uploading'&&!force)return;
  clearTimeout(tracked.timer);tracked.timer=null;tracked.expiresAt=0;
  tracked.generation++;tracked.phase='idle';tracked.modId=null;tracked.review=null;tracked.scope=null;
  const box=$('hub-tracked-review');box.replaceChildren();box.classList.add('hidden');
  syncHubPublicationControls();showTrackedStatus(message,focus);
}
function invalidateTrackedReview(message,focus=true){
  if(!tracked.modId||tracked.phase==='uploading')return;
  const id=tracked.modId;clearTrackedReview();tracked.modId=id;tracked.phase='error';
  syncHubPublicationControls();showTrackedStatus(message,focus);
}
function renderTrackedReview(review){
  const box=$('hub-tracked-review');
  const list=review.files.map(file=>`<li>${esc(file)}</li>`).join('');
  box.innerHTML=`<h3 id="hub-tracked-review-title" tabindex="-1">${esc(review.name)}${review.version?` · ${esc(review.version)}`:''}</h3>
    <dl class="kv"><dt>Destination</dt><dd>${esc(hubDestination())}</dd><dt>Tracked files</dt><dd>${fmt(review.file_count)}</dd><dt>Total file size</dt><dd>${bytes(review.total_bytes)}</dd></dl>
    ${list?`<ul class="hub-review-files" aria-label="Tracked file paths" tabindex="0">${list}</ul>`:''}
    ${review.files_truncated?`<p class="muted small">Showing ${fmt(review.files.length)} of ${fmt(review.file_count)} tracked files. The upload includes all verified tracked files.</p>`:''}
    <p>Only the mod’s verified tracked files will be packaged; this does not scan for other files or reuse the original installer. Anyone with access to this Hub may be able to download the package.</p>
    <label class="check"><input id="hub-tracked-rights" type="checkbox"> I am permitted to redistribute these files to this Hub.</label>`;
  box.classList.remove('hidden');$('hub-tracked-rights').addEventListener('change',syncHubPublicationControls);
}
async function reviewTrackedMod(value,{fromDetails=false}={}){
  const id=Number(value);
  if(!Number.isSafeInteger(id)||id<=0||tracked.phase==='uploading'||hubView.settingsPending)return;
  if(!fromDetails&&(state.tab!=='hub'||hubView.mode!=='publish'||tracked.phase!=='error'))return;
  if(fromDetails){
    closeModal();changeHubMode('publish');void tab('hub').catch(()=>{});
    $('hub-tracked-title').focus();
  }
  clearTrackedReview();tracked.modId=id;
  if(!hubConfigured()||!hubDestination()){
    tracked.phase='error';syncHubPublicationControls();showTrackedStatus('Configure and save a valid Hub URL and token before reviewing an upload.',true);
    $('hub-connection-settings').open=true;return;
  }
  const generation=tracked.generation,scope=trackedScope(),expiresAt=Date.now()+trackedReviewWindow;
  tracked.phase='loading';syncHubPublicationControls();
  showTrackedStatus('Checking the tracked files for review…',!fromDetails);
  const stillCurrent=()=>tracked.generation===generation&&state.tab==='hub'&&hubView.mode==='publish';
  try{
    const {review}=await api('hub/upload/tracked/preview',{mod_id:id});
    if(!stillCurrent())return;
    if(scope!==trackedScope())throw Error('The Hub settings changed. Review the mod again.');
    const protocol=new URL(hubSettings().url).protocol;
    if(!review||Number(review.id)!==id||typeof review.review_id!=='string'||!/^[a-f0-9]{32}$/.test(review.review_id)||
      typeof review.destination!=='string'||/[/?#@\\]/.test(review.destination)||hubDestination(`${protocol}//${review.destination}`)!==hubDestination()||
      typeof review.name!=='string'||!Number.isSafeInteger(review.file_count)||review.file_count<=0||!Number.isSafeInteger(review.total_bytes)||review.total_bytes<0||
      !Array.isArray(review.files)||!review.files.every(file=>typeof file==='string'))throw Error('The manager returned an invalid tracked-file review. Review the mod again.');
    if(Date.now()>=expiresAt)throw Error('That upload review expired. Review the mod again.');
    tracked.phase='ready';tracked.review=review;tracked.scope=scope;tracked.expiresAt=expiresAt;
    tracked.timer=setTimeout(()=>{
      if(stillCurrent()&&tracked.phase==='ready'){
        const here=$('hub-tracked-review').contains(document.activeElement)||document.activeElement===$('hub-tracked-upload');
        invalidateTrackedReview('That upload review expired. Review the mod again.',here);
      }
    },expiresAt-Date.now());
    renderTrackedReview(review);syncHubPublicationControls();
    showTrackedStatus('Review ready. Check the files and confirm your redistribution rights before uploading.');
    if(!fromDetails&&document.activeElement===$('hub-tracked-status'))$('hub-tracked-review-title').focus();
  }catch(e){
    if(!stillCurrent())return;
    const focus=document.activeElement===$(fromDetails?'hub-tracked-title':'hub-tracked-status');
    tracked.phase='error';syncHubPublicationControls();showTrackedStatus(e.message||'The tracked files could not be reviewed.',focus);
  }
}
async function uploadTrackedMod(){
  if(state.tab!=='hub'||hubView.mode!=='publish'||tracked.phase!=='ready'||!$('hub-tracked-rights')?.checked||hubView.settingsPending||hubView.rawUploading)return;
  const {review}=tracked;
  if(Date.now()>=tracked.expiresAt){invalidateTrackedReview('That upload review expired. Review the mod again.');return;}
  if(!hubConfigured()||tracked.scope!==trackedScope()){
    invalidateTrackedReview('The Hub settings changed. Review the destination again before uploading.');return;
  }
  clearTimeout(tracked.timer);tracked.timer=null;
  tracked.phase='uploading';tracked.review=null;tracked.scope=null;syncHubPublicationControls();
  showTrackedStatus('Uploading the confirmed tracked files. You can check the result here when it finishes.',true);
  let r;
  try{r=await apiStatus('hub/upload/tracked',{review_id:review.review_id,confirm_rights:true});}
  catch{}
  if(r?.status>=200&&r.status<300&&r.data.ok===true&&r.data.mod){
    clearTrackedReview(`Uploaded ${review.name} to the Hub. The local install was not changed.`,true,true);
    toast('Tracked mod uploaded to the Hub.');void loadHubMods();
  }else{
    const id=tracked.modId;
    clearTrackedReview('',false,true);tracked.phase='error';tracked.modId=id;syncHubPublicationControls();
    const message=r?.data?.error||'The upload result could not be confirmed. Check the Hub listing before trying again.';
    showTrackedStatus(`${message} A new review and confirmation are required.`,true);
    if(state.tab!=='hub'||hubView.mode!=='publish')toast('Tracked upload did not report success. Check Hub → Publish.','err');
  }
}
function normalizeDep(d){
  if(d&&typeof d==='object')return {slug:String(d.slug??d.id??''),name:String(d.name??d.slug??''),missing:!!d.missing};
  return {slug:String(d??''),name:String(d??''),missing:false};
}
function normalizeHubMod(m){
  m=m||{};
  let deps=m.dependencies;
  if(typeof deps==='string'){try{deps=JSON.parse(deps);}catch(e){deps=[];}}
  if(!Array.isArray(deps))deps=[];
  return {...m,id:m.id??m.slug??'',slug:String(m.slug??m.id??''),name:String(m.name||m.parsed_name||m.slug||'Unnamed mod'),parsed_name:String(m.parsed_name??''),parsed_version:String(m.parsed_version??''),version:String(m.version||''),provider:String(m.provider||''),product:String(m.product||''),category:String(m.category||''),size:Number(m.size_bytes??m.size??0)||0,state:String(m.state||''),localised_raw:String(m.localised_raw??''),sha256:String(m.sha256??''),dependencies:deps.map(normalizeDep)};
}
function renderHubMods(){
  const box=$('hub-mods-body'),emptyEl=$('hub-mods-empty'),errEl=$('hub-mods-error');
  const h=hubSettings();
  if(errEl)errEl.innerHTML=state.hub.modsError?`<div class="banner banner-bad">${esc(state.hub.modsError)}</div>`:'';
  const q=val('hub-mods-search').toLowerCase();
  const list=(state.hub.mods||[]).filter(m=>!q||[m.name,m.slug,m.provider,m.product,m.category,m.version].some(x=>String(x).toLowerCase().includes(q)));
  if(box)box.innerHTML=list.map(m=>{
    const missing=m.dependencies.filter(d=>d.missing).length;
    const on=String(state.hub.selectedId)===String(m.id);
    return `<tr class="clickable${on?' selected':''}" data-act="hub-mod" data-id="${esc(m.id)}"><td><button class="btn btn-small select-btn" type="button" data-act="hub-mod" data-id="${esc(m.id)}" aria-label="Select ${esc(m.name)}"${on?' aria-current="true"':''}>Select</button><div class="cell-main">${esc(m.name)}</div><div class="cell-sub">${esc(m.version||'—')}${m.slug?` · ${esc(m.slug)}`:''}</div></td><td>${esc(m.provider||'—')}</td><td class="num">${bytes(m.size)}</td><td>${m.state?pill(m.state,m.state==='ready'?'ok':'warn'):'—'}</td><td>${m.dependencies.length?`${fmt(m.dependencies.length)}${missing?` ${pill(`${missing} missing`,'bad')}`:''}`:'—'}</td></tr>`;
  }).join('');
  if(!emptyEl)return;
  let text='';
  if(!h.url||!h.tokenSet)text='Save the hub URL and token, then refresh to list remote mods.';
  else if(state.hub.loading)text='Loading remote mods…';
  else if(state.hub.modsError)text='Remote mods could not be loaded.';
  else if(!state.hub.mods.length)text='No packages are ready to install. Use Publish to upload a package.';
  else if(!list.length)text='No remote mods match your search.';
  emptyEl.textContent=text;emptyEl.classList.toggle('hidden',!text);
}
function markHubModSelection(){
  const box=$('hub-mods-body');if(!box)return;
  for(const tr of box.querySelectorAll('tr[data-id]')){
    const on=String(tr.getAttribute('data-id'))===String(state.hub.selectedId);
    tr.classList.toggle('selected',on);
    const b=tr.querySelector('[data-act="hub-mod"]');
    if(b){if(on)b.setAttribute('aria-current','true');else b.removeAttribute('aria-current');}
  }
}
function focusHubDetailTitle(){const t=$('hub-mod-detail-title');if(t&&typeof t.focus==='function'){try{t.focus();}catch(e){}}}
function selectedHubMod(){return (state.hub.mods||[]).find(m=>String(m.id)===String(state.hub.selectedId))||null;}
function syncHubDetailInstall(){
  const button=$('hub-mod-detail').querySelector('[data-act=hub-install]');
  if(!button)return;
  const plan=state.hub.plan;
  button.disabled=state.hub.installing||!!(plan&&String(plan.modId)===button.dataset.id&&(plan.loading||!plan.error&&!plan.installable));
}
function hubDepChip(d){return pill(d.missing?`${d.name||d.slug} · missing`:(d.name||d.slug),d.missing?'bad':'muted');}
function renderHubDetail(){
  const box=$('hub-mod-detail');if(!box)return;
  const m=selectedHubMod();
  if(!m){state.hub.selectedId=null;box.innerHTML='<div class="empty">Select a remote mod to see its details, raw localisation text and dependency plan.</div>';return;}
  const busy=state.hub.installing;
  box.innerHTML=`<div class="card-head"><h2 id="hub-mod-detail-title" tabindex="-1">${esc(m.name)} ${m.version?pill(m.version,'accent'):''}</h2>${m.state?pill(m.state,m.state==='ready'?'ok':'warn'):''}</div>
  <dl class="kv"><dt>Slug</dt><dd class="mono">${esc(m.slug||'—')}</dd><dt>Provider / product</dt><dd>${esc([m.provider,m.product].filter(Boolean).join(' / ')||'—')}</dd><dt>Category</dt><dd>${esc(m.category||'—')}</dd><dt>Size</dt><dd>${bytes(m.size)}</dd><dt>SHA-256</dt><dd class="mono">${esc(m.sha256||'—')}</dd></dl>
  <h3>Raw localised text</h3>${m.localised_raw?`<pre class="readme-box">${esc(m.localised_raw)}</pre>`:'<p class="muted small">The hub list did not include localised text for this mod.</p>'}
  <p>Parsed name: <b>${esc(m.parsed_name||m.name||'—')}</b> · Parsed version: <b>${esc(m.parsed_version||m.version||'—')}</b></p>
  <h3>Dependencies</h3>${m.dependencies.length?`<div class="chip-row">${m.dependencies.map(hubDepChip).join('')}</div>`:'<p class="muted small">No dependencies recorded for this mod.</p>'}
  <div class="btn-row" style="margin-top:12px">
    <button class="btn btn-primary" data-act="hub-plan" data-id="${esc(m.id)}"${busy?' disabled':''}>Preview dependency plan</button>
    <button class="btn" data-act="hub-install" data-id="${esc(m.id)}" aria-describedby="hub-plan-status"${busy?' disabled aria-busy="true"':''}>${busy?'Installing…':'Install with dependencies'}</button>
  </div>`;
  syncHubDetailInstall();
}
function normalizePlanResponse(d,modId){
  const p=(d&&d.plan)||d||{};
  const mods=Array.isArray(p.mods)?p.mods.map((x,i)=>{
    const sha=String(x.sha256??'').toLowerCase();
    const flag=x.installed===true||x.already_installed===true||x.installed===1;
    const notFlag=x.installed===false||x.already_installed===false||x.installed===0;
    const installed=sha&&state.hub.localShas.has(sha)?true:(flag?true:(notFlag?false:null));
    return {...x,id:x.id??x.mod_id??'',slug:String(x.slug??x.mod_slug??''),name:String(x.name||x.display_name||x.slug||'Unnamed mod'),version:String(x.version||''),size:Number(x.size_bytes??x.size??0)||0,sha256:sha,installed,state:String(x.state||''),selected:x.selected===true,index:i};
  }):[];
  if(mods.length&&!mods.some(x=>x.selected)){const hit=mods.find(x=>String(x.id)===String(modId));if(hit)hit.selected=true;else mods[mods.length-1].selected=true;}
  const missing=Array.isArray(p.missing)?p.missing:[],cycle=Array.isArray(p.cycle)?p.cycle:[];
  const notUploaded=mods.filter(m=>m.state==='reserved').map(m=>m.name);
  return {installable:p.installable!==false&&!notUploaded.length&&!missing.length&&!cycle.length,mods,missing,cycle,notUploaded,error:'',modId:String(modId),name:hubModLabel(modId)};
}
function hubModLabel(id){const m=(state.hub.mods||[]).find(x=>String(x.id)===String(id));return m?m.name:String(id);}
const planLabel=x=>x&&typeof x==='object'?String(x.name||x.slug||x.id||''):String(x??'');
const planSlug=x=>x&&typeof x==='object'?String(x.slug||x.name||x.id||''):String(x??'');
function hubPlanBlockers(plan){
  const missing=plan.missing.map(planLabel).filter(Boolean),cycle=plan.cycle.map(planSlug).filter(Boolean);
  const notUploaded=plan.notUploaded||[];
  return [
    notUploaded.length?`Package${notUploaded.length===1?'':'s'} not yet uploaded: ${notUploaded.join(', ')}. Upload ${notUploaded.length===1?'it':'them'} in Hub → Publish, then refresh the plan.`:'',
    missing.length?`Missing dependencies: ${missing.join(', ')}. Add the missing dependencies in Hub → Publish, then refresh the plan.`:'',
    cycle.length?`Dependency cycle: ${cycle.join(' → ')}. Ask a Hub maintainer to correct the dependency links, then refresh the plan.`:''
  ].filter(Boolean);
}
async function loadInstalledShas(){
  try{
    const d=await api('mods');
    state.hub.localShas=new Set((d.mods||[]).map(m=>String(m.source_sha256||'').toLowerCase()).filter(Boolean));
  }catch(e){state.hub.localShas=new Set();}
  state.hub.shasLoaded=true;
}
async function loadHubModRecord(id){
  const m=selectedHubMod();
  if(!m||m.localised_raw||m._detailTried)return;
  const epoch=hubView.browseEpoch;
  m._detailTried=true;
  try{
    const d=await api(`hub/mods/${encodeURIComponent(id)}`);
    if(epoch!==hubView.browseEpoch){m._detailTried=false;return;}
    const rec=d.mod||d;
    if(rec&&typeof rec==='object'){
      const idx=(state.hub.mods||[]).findIndex(x=>String(x.id)===String(id));
      if(idx>=0){
        const box=$('hub-mod-detail');
        const keepFocus=!!(box&&document.activeElement&&box.contains(document.activeElement));
        state.hub.mods[idx]=normalizeHubMod({...state.hub.mods[idx],...rec});
        renderHubDetail();
        if(keepFocus)focusHubDetailTitle();
      }
    }
  }catch(e){}
}
async function loadHubPlan(id){
  const epoch=hubView.browseEpoch;
  const pending={loading:true,modId:String(id),mods:[],missing:[],cycle:[],installable:false};
  state.hub.plan=pending;
  renderHubPlan();
  const current=()=>state.hub.plan===pending&&epoch===hubView.browseEpoch;
  try{
    if(!state.hub.shasLoaded)await loadInstalledShas();
    if(!current())return null;
    const d=await api(`hub/mods/${encodeURIComponent(id)}/plan`);
    if(!current())return null;
    state.hub.plan=normalizePlanResponse(d,id);
  }catch(e){
    if(!current())return null;
    state.hub.plan={error:e.message||'Could not load the dependency plan.',modId:String(id),mods:[],missing:[],cycle:[],installable:false};
  }
  renderHubPlan();return state.hub.plan;
}
function renderHubPlan(){
  const box=$('hub-plan');if(!box)return;
  const plan=state.hub.plan;
  syncHubDetailInstall();
  const blockers=plan&&!plan.loading&&!plan.error?hubPlanBlockers(plan):[];
  const summary=!plan?'':plan.loading?'Loading the dependency plan…':plan.error?'Dependency plan unavailable.':plan.closed?(plan.installable?'Dependency plan closed.':'Not installable. Preview the dependency plan for details.'):plan.installable?'Dependency plan ready.':'Not installable. Review the dependency blockers below.';
  if($('hub-plan-status').textContent!==summary)$('hub-plan-status').textContent=summary;
  if(!plan||plan.closed){box.classList.add('hidden');box.innerHTML='';return;}
  box.classList.remove('hidden');
  if(plan.loading){box.innerHTML='<div class="card"><div class="card-head"><h2>Dependency plan</h2></div><p class="muted"><span class="spinner"></span>Loading the dependency plan…</p></div>';return;}
  if(plan.error){box.innerHTML=`<div class="card"><div class="card-head"><h2>Dependency plan</h2>${pill('Unavailable','bad')}</div><div class="banner banner-bad">${esc(plan.error)}</div></div>`;return;}
  const busy=state.hub.installing;
  const rows=plan.mods.map((m,i)=>[String(i+1),m.selected?pill('Selected','accent'):pill('Dependency','muted'),`<div class="cell-main">${esc(m.name)}${m.state==='reserved'?` ${pill('Not yet uploaded','warn')}`:''}</div><div class="cell-sub mono">${esc(m.slug||'—')}</div>`,esc(m.version||'—'),bytes(m.size),m.installed===true?pill('Already installed','ok'):m.installed===false?'No':'—']);
  box.innerHTML=`<div class="card"><div class="card-head"><h2>Dependency plan${plan.name?` for ${esc(plan.name)}`:''}</h2>${plan.installable?pill('Installable','ok'):pill('Not installable','bad')}</div>
  ${blockers.map(text=>banner(text,'bad')).join('')}
  ${rows.length?table(['Order','Role','Mod','Version','Size','Already installed'],rows):empty('The plan did not list any mods.')}
  <p class="muted small">${plan.installable?'Dependencies install first and the selected mod last. A mod whose package SHA-256 is already installed locally is skipped. If one step fails, the install stops and earlier completed steps are not rolled back.':`${blockers.length?'':'The Hub reports that this plan is not installable. Refresh the plan to check again. '}Nothing will be downloaded yet.`}</p>
  <div class="btn-row"><button class="btn btn-primary" data-act="hub-install" data-id="${esc(plan.modId)}"${(!plan.installable||busy)?' disabled':''}${busy?' aria-busy="true"':''}>${busy?'Installing…':'Install with dependencies'}</button><button class="btn" data-act="hub-plan-close"${busy?' disabled':''}>Close plan</button></div>
  <div id="hub-install-progress">${busy?`<div class="banner"><span class="spinner"></span>Installing in order: ${plan.mods.map(m=>esc(m.name)).join(' → ')}. Results for each mod appear below when the install finishes.</div>`:''}</div></div>`;
}
function renderHubInstallResult(){
  const box=$('hub-install-result');if(!box)return;
  const r=state.hub.results;
  if(!r){box.classList.add('hidden');box.innerHTML='';return;}
  box.classList.remove('hidden');
  const rows=Array.isArray(r.results)?r.results:[];
  const tone=s=>{s=String(s||'').toLowerCase();return s==='installed'?'ok':s==='skipped'?'accent':'bad';};
  const tableRows=rows.map((x,i)=>[String(i+1),`<div class="cell-main">${esc(x.name||x.slug||x.id||'—')}</div>${x.slug&&x.name?`<div class="cell-sub mono">${esc(x.slug)}</div>`:''}`,pill(String(x.status||'unknown'),tone(x.status)),esc(x.error||x.detail||x.message||x.reason||'')]);
  if(r.error){
    box.innerHTML=`<div class="card-head"><h2>Install with dependencies</h2>${pill('Failed','bad')}</div><div class="banner banner-bad">${esc(r.error)}</div>${rows.length?table(['Order','Mod','Result','Detail'],tableRows):''}`;
    return;
  }
  if(!rows.length){box.innerHTML=`<div class="card-head"><h2>Installation result</h2>${pill('Finished','ok')}</div>${banner(r.message||'The hub install finished.','ok')}`;return;}
  const count=s=>rows.filter(x=>String(x.status||'').toLowerCase()===s).length;
  const failed=[...rows].reverse().find(x=>String(x.status||'').toLowerCase()==='failed');
  const installed=count('installed'),skipped=count('skipped'),nFailed=count('failed');
  box.innerHTML=`<div class="card-head"><h2>Installation results</h2>${nFailed?pill(`${nFailed} failed`,'bad'):pill('Complete','ok')}</div>
  ${nFailed?banner(`Installation stopped at the first failure. ${installed} installed, ${skipped} skipped. Earlier successful installs were not rolled back.${failed?` Failed at: ${failed.name||failed.slug||failed.id||'unknown'}${failed.error?` — ${failed.error}`:''}.`:''}`,'bad'):banner(`Installed ${installed}, skipped ${skipped} already-installed.`,'ok')}
  ${table(['Order','Mod','Result','Detail'],tableRows)}`;
}
async function installHubMod(id){
  if(state.hub.installing||state.hub.plan?.loading)return;
  const epoch=hubView.browseEpoch;
  let plan=state.hub.plan&&String(state.hub.plan.modId)===String(id)&&!state.hub.plan.error&&!state.hub.plan.loading?state.hub.plan:null;
  if(!plan)plan=await loadHubPlan(id);
  if(!plan||plan.error||plan.loading||state.hub.installing||epoch!==hubView.browseEpoch)return;
  if(!plan.installable){syncHubDetailInstall();toast('This mod is not installable. See the dependency plan for details.','err');return;}
  const deps=Math.max(0,plan.mods.length-1);
  const name=hubModLabel(id);
  if(!confirm(`Install ${name}${deps?` and ${deps} dependenc${deps===1?'y':'ies'}`:''}? Dependencies install first; packages already installed locally are skipped.`))return;
  const m=(state.hub.mods||[]).find(x=>String(x.id)===String(id));
  plan.closed=false;
  state.hub.installing=true;state.hub.results=null;
  renderHubDetail();renderHubPlan();renderHubInstallResult();
  try{
    const r=await apiStatus('hub/install',{id:m?m.id:id});
    const data=r.data||{};
    const result=(data.result&&typeof data.result==='object')?data.result:{};
    const results=Array.isArray(data.results)?data.results:(Array.isArray(result.mods)?result.mods:[]);
    if(r.status>=200&&r.status<300&&data.ok!==false)state.hub.results={results,error:''};
    else {const msg=data.error||`HTTP ${r.status}`;state.hub.results={results,error:msg};toast(msg,'err');}
  }catch(e){
    state.hub.results={results:[],message:'',error:e.message||'The hub install failed.'};
    toast(e.message||'The hub install failed.','err');
  }finally{
    state.hub.installing=false;
    await loadInstalledShas();
    if(state.hub.plan&&!state.hub.plan.loading&&!state.hub.plan.error)for(const mod of state.hub.plan.mods){if(mod.sha256&&state.hub.localShas.has(String(mod.sha256).toLowerCase()))mod.installed=true;}
    renderHubDetail();renderHubPlan();renderHubInstallResult();
    if(state.hub.results&&!state.hub.results.error&&state.hub.results.results.length)toast('Hub install finished. Check the per-mod results.');
  }
}
function renderHubUploadDeps(){
  const sel=$('hub-upload-deps');if(!sel)return;
  const chosen=new Set([...sel.options].filter(o=>o.selected).map(o=>o.value));
  const mods=(state.hub.mods||[]).slice().sort((a,b)=>a.name.localeCompare(b.name));
  sel.innerHTML=mods.map(m=>`<option value="${esc(m.slug)}">${esc(m.name)}${m.version?` (${esc(m.version)})`:''} — ${esc(m.slug)}</option>`).join('');
  const opts=[...sel.options];opts.forEach(o=>{o.selected=false;o.removeAttribute('selected');});
  for(const o of opts)if(chosen.has(o.value)){o.selected=true;o.setAttribute('selected','');}
}
function resetHubParsed(){state.hub.parsed=null;const el=$('hub-upload-parsed');if(el)el.textContent='Paste a localisation fragment to preview the parsed name and version before uploading.';}
function clearHubUploadDeps(){const sel=$('hub-upload-deps');if(!sel)return;for(const o of [...sel.options]){o.selected=false;o.removeAttribute('selected');}}
function renderHubParsed(p){
  const el=$('hub-upload-parsed');if(!el)return;
  if(!p){el.textContent='Paste a localisation fragment to preview the parsed name and version before uploading.';return;}
  let html=`<span class="hub-parsed-line">Parsed from the localisation fragment — Name: <b>${esc(p.name||'—')}</b> · Version: <b>${esc(p.version||'—')}</b></span>`;
  if(p.language_used)html+=` ${pill(`language: ${p.language_used}`,p.fallback_used?'warn':'muted')}`;
  if(p.fallback_used)html+=` ${pill('English fallback','warn')}`;
  if(p.version_raw)html+=` <span class="muted small">version as written: ${esc(p.version_raw)}</span>`;
  el.innerHTML=html;
}
async function parseHubLocalised(){
  const text=$('hub-upload-localised').value;
  const seq=++state.hub.parseSeq;
  const el=$('hub-upload-parsed');
  if(!text.trim()){state.hub.parsed=null;resetHubParsed();return;}
  el.textContent='Parsing the localisation fragment…';
  try{
    const d=await api('localisation/parse',{text});
    if(seq!==state.hub.parseSeq)return;
    const p=d.parsed||d.result||d;state.hub.parsed=p;renderHubParsed(p);
  }catch(e){
    if(seq!==state.hub.parseSeq)return;
    state.hub.parsed=null;el.textContent=`Could not parse the fragment: ${e.message}`;
  }
}
async function loadHubMods(){
  const h=hubSettings(),generation=++hubView.listGeneration;
  const current=()=>generation===hubView.listGeneration&&h.url===hubSettings().url&&h.tokenSet===hubSettings().tokenSet;
  if(!h.url||!h.tokenSet){state.hub.mods=[];state.hub.modsError='';state.hub.loading=false;renderHubMods();renderHubDetail();renderHubPlan();renderHubUploadDeps();return;}
  state.hub.loading=true;renderHubMods();
  try{
    const d=await api('hub/mods');
    if(!current())return;
    const raw=Array.isArray(d)?d:Array.isArray(d.mods)?d.mods:(d.mods&&Array.isArray(d.mods.mods)?d.mods.mods:[]);
    state.hub.mods=raw.map(normalizeHubMod).filter(m=>m.state==='ready');state.hub.modsError='';
  }catch(e){
    if(!current())return;
    state.hub.mods=[];state.hub.modsError=e.message||'Could not load remote mods.';
  }finally{if(current())state.hub.loading=false;}
  renderHubMods();renderHubDetail();renderHubPlan();renderHubUploadDeps();
}
async function openHubTab(){
  renderHubMode();renderHubConnection();renderHubUploadDeps();
  if(state.hub.parsed)renderHubParsed(state.hub.parsed);
  await loadInstalledShas();
  await loadHubMods();
}
async function mutateHubSettings(payload){
  if(hubView.settingsPending||hubView.rawUploading||tracked.phase==='uploading')return false;
  invalidateTrackedReview('Review the Hub destination again after changing connection settings.',false);
  hubView.settingsPending=true;hubView.listGeneration++;hubView.browseEpoch++;state.hub.loading=false;syncHubPublicationControls();
  try{
    const d=await api('settings',payload);
    if(d.config)state.cfg=d.config;
    return true;
  }finally{hubView.settingsPending=false;syncHubPublicationControls();}
}
async function saveHub(){
  const url=val('hub-url'),token=val('hub-token');
  if(url&&!hubDestination(url))throw Error('Enter a valid HTTP or HTTPS Hub URL without credentials.');
  const payload={hub_url:url};
  if(token)payload.hub_token=token;
  if(!await mutateHubSettings(payload))return;
  $('hub-token').value='';
  state.hub.mods=[];state.hub.modsError='';state.hub.selectedId=null;state.hub.plan=null;state.hub.results=null;
  $('hub-test-result').innerHTML='';
  renderHubConnection();renderHubMods();renderHubDetail();renderHubPlan();renderHubInstallResult();renderHubUploadDeps();resetHubParsed();
  toast(url?'Hub settings saved.':'Hub URL cleared.');
  if(hubConfigured())await loadHubMods();
}
async function testHubConnection(){
  const box=$('hub-test-result');
  box.innerHTML='<div class="banner">Testing the hub connection…</div>';
  try{
    const d=await api('hub/test',{});
    box.innerHTML=`<div class="banner banner-ok">Connected to the hub${d.version?` — version ${esc(d.version)}`:''}.</div>`;
  }catch(e){
    box.innerHTML=`<div class="banner banner-bad">${esc(e.message||'The hub connection failed.')}</div>`;
  }
}
async function forgetHubToken(){
  if(!confirm('Forget the stored hub token? The hub URL stays saved, but you must enter the token again to use the hub.'))return;
  if(!await mutateHubSettings({hub_token_clear:true}))return;
  $('hub-token').value='';
  state.hub.mods=[];state.hub.modsError='';state.hub.selectedId=null;state.hub.plan=null;state.hub.results=null;
  $('hub-test-result').innerHTML='';
  renderHubConnection();renderHubMods();renderHubDetail();renderHubPlan();renderHubInstallResult();renderHubUploadDeps();
  toast('Stored hub token removed.');
}
async function uploadHubPackage(){
  if(state.tab!=='hub'||hubView.mode!=='publish'||hubView.rawUploading||hubView.settingsPending||tracked.phase==='uploading')return;
  const prog=$('hub-upload-progress'),res=$('hub-upload-result');
  const pathValue=val('hub-upload-path');
  if(!pathValue)throw Error('Choose a local package path first.');
  if(!hubConfigured())throw Error('Save the hub URL and token before uploading.');
  const payload={path:pathValue};
  for(const [key,id] of [['name','hub-upload-name'],['version','hub-upload-version'],['provider','hub-upload-provider'],['product','hub-upload-product'],['category','hub-upload-category']]){const v=val(id);if(v)payload[key]=v;}
  const deps=[...$('hub-upload-deps').options].filter(o=>o.selected).map(o=>o.value).filter(Boolean);
  if(deps.length)payload.dependencies=deps;
  const localised=$('hub-upload-localised').value;
  if(localised.trim())payload.localised=localised;
  hubView.rawUploading=true;syncHubPublicationControls();
  res.innerHTML='';
  if(prog){prog.classList.remove('hidden');prog.innerHTML=`<span class="spinner"></span>Uploading ${esc(pathValue.split(/[\\/]/).pop()||'package')} to the hub…`;}
  try{
    const r=await apiStatus('hub/upload',payload);
    if(r.status>=200&&r.status<300&&r.data&&r.data.ok!==false){
      const mod=r.data.mod||r.data.result||{};
      const label=mod.name||payload.name||payload.path.split(/[\\/]/).pop();
      res.innerHTML=`<div class="banner banner-ok">Uploaded <b>${esc(label)}</b>${mod.slug?` (${esc(mod.slug)})`:''} to the hub.</div>`;
      for(const id of ['hub-upload-path','hub-upload-name','hub-upload-version','hub-upload-provider','hub-upload-product','hub-upload-category','hub-upload-localised'])$(id).value='';
      clearHubUploadDeps();$('hub-upload-options').open=false;
      state.hub.parseSeq++;resetHubParsed();
      await loadHubMods();
      toast('Package uploaded to the hub.');
    }else{
      const msg=(r.data&&r.data.error)||`HTTP ${r.status}`;
      let text=msg;
      if(r.status===409)text=`Already on the hub (duplicate package): ${msg}`;
      else if(r.status===502)text=`Hub unavailable: ${msg}`;
      else if(r.status===400)text=`Upload rejected: ${msg}`;
      res.innerHTML=`<div class="banner banner-bad">${esc(text)}</div>`;
      toast(text,'err');
    }
  }catch(e){
    res.innerHTML=`<div class="banner banner-bad">${esc(e.message||'Upload failed.')}</div>`;
    throw e;
  }finally{
    if(prog){prog.classList.add('hidden');prog.innerHTML='';}
    hubView.rawUploading=false;syncHubPublicationControls();
  }
}
async function hubAction(a,id){
  if(state.tab!=='hub'||hubView.mode!=='browse')return;
  if(a==='hub-mod'){
    state.hub.selectedId=id;state.hub.plan=null;state.hub.results=null;
    markHubModSelection();renderHubDetail();renderHubPlan();renderHubInstallResult();focusHubDetailTitle();
    void loadHubModRecord(id);
  }
  if(a==='hub-plan'){state.hub.results=null;renderHubInstallResult();await loadHubPlan(id);}
  if(a==='hub-plan-close'){
    if(state.hub.plan)state.hub.plan.closed=true;
    renderHubPlan();
    const opener=$('hub-mod-detail').querySelector('[data-act=hub-plan]:not([disabled])');
    if(opener)opener.focus();else focusHubDetailTitle();
  }
  if(a==='hub-install'){await installHubMod(id);}
}

function renderPlan(){
 const box=$('install-plan'),p=state.plan,u=state.update;
 box.classList.toggle('hidden',!p&&!u);
 if(!p){box.innerHTML=u?`<div class="card">Updating <b>${esc(u.mod.name)}</b>. Choose the replacement package. ${btn('Cancel update','cancel','')}</div>`:'';return;}
 const m=u?.mod||p.detected, conflicts=p.files.filter(f=>f.conflict.exists).length;
 box.innerHTML=`<div class="card"><div class="card-head"><h2 id="install-preview-title" tabindex="-1">${u?'Update preview':'Install preview'}</h2>${pill(p.source_type,'accent')}</div>
 <p class="muted mono">${esc(p.source)} → ${esc(state.cfg?.settings.railworks_root||'RailWorks not selected')}</p><p>${fmt(p.file_count)} mapped files · ${bytes(p.total_size)} · ${fmt(conflicts)} existing paths</p>${p.update?`<p>Update target: <b>${esc(p.update.name)}</b> (installed ${esc(p.update.installed_version||'unknown')} → ${esc(p.update.new_version||'unknown')})</p>${p.update.withdraw.length?`<details><summary>${p.update.withdraw.length} old file(s) will be withdrawn after a successful copy</summary>${table(['Withdrawn path'],p.update.withdraw.map(x=>[esc(x)]))}</details>`:''}`:''}
 ${p.warnings.map(w=>banner(w)).join('')}
 ${p.needs_run?banner('Only run an installer you trust. Use the vendor’s normal prompts for your serial: the manager cannot fill in a vendor installer automatically. Copy the key under License keys and paste it when the installer asks. Changes to existing files, registry entries, and files outside the game tree cannot be undone by this manager.'):''}
 <div class="grid-2 preview-meta"><label class="field">Name<input id="p-name" value="${esc(m.name)}"></label><label class="field">Version<input id="p-version" value="${esc(u?.version||p.detected.version||m.version)}"></label>
 <label class="field">Provider<input id="p-provider" value="${esc(m.provider)}"></label><label class="field">Product<input id="p-product" value="${esc(m.product)}"></label>
 <label class="field">Category<select id="p-category">${['freeware','payware'].map(c=>`<option ${c===m.category?'selected':''}>${c}</option>`).join('')}</select></label>
 <label class="field">Existing local key<select id="p-key"><option value="">None</option>${state.keys.map(k=>`<option value="${k.id}" ${(state.linkKeyId!=null?String(k.id)===String(state.linkKeyId):u&&k.id===m.key_id)?'selected':''}>${esc(k.label)}</option>`).join('')}</select></label></div>
 <label class="field">Notes<textarea id="p-notes" rows="2">${esc(m.notes||'')}</textarea></label>
 <label class="check"><input id="p-license" type="checkbox" ${(p.license_required||m.license_required)?'checked':''}> Requires a vendor key</label>
 ${p.readme?`<details open><summary>${esc(p.readme_name||'Readme')}</summary><pre class="readme-box">${esc(p.readme)}</pre></details>`:''}
 ${p.docs?.filter(d=>d.binary).length?`<p>Open these documents from the original package: ${p.docs.filter(d=>d.binary).map(d=>esc(d.path)).join(', ')}</p>`:''}
 ${p.needs_run?'':`<label class="check"><input id="p-overwrite" type="checkbox" ${!activeInstallItem()&&state.cfg?.settings.overwrite_on_install==='1'?'checked':''}> Replace conflicting unowned files (with backups)</label>${table(['Source','Destination','Size','Current file'],p.files.slice(0,1200).map(f=>[esc(f.source),esc(f.target),bytes(f.size),f.conflict.blocked?pill('Blocked destination','bad'):f.conflict.exists?pill(f.conflict.owner||'Existing','warn'):'—']))}${p.files.length>1200?`<p>First 1,200 of ${fmt(p.files.length)} mapped files.</p>`:''}${p.excluded?.length?`<details><summary>${p.excluded.length} excluded files</summary>${table(['Name','Reason'],p.excluded.slice(0,150).map(f=>[esc(f.source),esc(f.reason)]))}</details>`:''}`}
 <div class="btn-row">${p.file_count||p.needs_run?btn(p.needs_run?'Run trusted installer':u?'Apply update':'Install','commit',''):''}${btn('Discard preview','cancel','')}</div></div>`;
}
/* Local install state is shared by single-file and queued installs. A queue item
   stores only its path and result, never its form options or credentials. */
const install={queue:[],index:0,source:'',generation:0,binding:null,previewing:false,committing:false,browsing:false,cancelRequested:false,notice:'',queueRender:'',discarding:Promise.resolve(),undiscarded:new Set(),seenTokens:new Set(),unverifiedSources:new Set()};
function activeInstallItem(){return install.queue[install.index]||null;}
function canRetryInstallItem(item){return item?.status==='failed'||item?.status==='expired';}
function setInstallSource(source){install.source=source;$('install-source').value=source;}
function clearInstallOptions(){
 for(const id of ['install-password','install-target','install-wrapper'])$(id).value='';
 setSelectValue($('install-encoding'),'');setSelectValue($('install-key-select'),'');state.linkKeyId=null;showInstallKeyError('');
}
function installOverrides(){return {asset_root:val('install-target'),strip_prefix:val('install-wrapper'),zip_encoding:selectValue($('install-encoding'))};}
function installFormSignature(){
 return JSON.stringify([val('install-source'),installOverrides(),state.update?.mod.id,state.update?.sha256,selectValue($('install-key-select'))]);
}
function discardInstallToken(token){
 if(!token)return install.discarding;
 install.undiscarded.add(token);
 install.discarding=install.discarding.then(async()=>{
   try{await api('install/discard',{token});install.undiscarded.delete(token);}catch{}
 });
 return install.discarding;
}
async function waitForInstallCleanup(){
 await install.discarding;
 for(const token of install.undiscarded)await discardInstallToken(token);
 return install.undiscarded.size===0;
}
function invalidateInstallPreview(){
 install.generation++;
 const token=state.plan?.token;
 state.plan=null;install.binding=null;state.linkKeyId=null;
 if($('key-prompt-select'))closeModal();
 void discardInstallToken(token);renderPlan();
}
function syncInstallControls(){
 const item=activeInstallItem(),busy=install.committing||install.browsing;
 $('install-source').readOnly=!!item||busy;
 $('install-browse').disabled=!!item||busy;
 $('install-analyze').disabled=busy||install.previewing||canRetryInstallItem(item);
 for(const id of ['install-key-select','install-password','install-target','install-wrapper','install-encoding'])$(id).disabled=busy;
 const labels={waiting:'Not yet attempted',ready:'Ready to preview',review:'Preview ready',failed:'Preview failed',expired:'Preview unavailable — not installed',skipped:'Skipped',cancelled:'Cancelled / not attempted',installed:'Installed',manual:'Installer completed',partial:'Partially installed',uncertain:'Check install result before trying again'};
 $('install-queue').classList.toggle('hidden',!install.queue.length);
 const queueRender=JSON.stringify([install.index,install.committing,install.queue]);
 if(install.queueRender!==queueRender){
   install.queueRender=queueRender;
   const list=$('install-queue-list');list.replaceChildren();
   for(const entry of install.queue){
     const li=document.createElement('li'),result=document.createElement('span');
     li.textContent=entry.source;
     if(entry===item){li.setAttribute('aria-current','step');li.setAttribute('tabindex','-1');}
     result.className='queue-item-result muted';result.textContent=` — ${entry===item&&install.committing?'Installing…':labels[entry.status]}`;
     li.append(result);list.append(li);
   }
 }
 $('install-queue-retry').disabled=!canRetryInstallItem(item)||busy||install.previewing;
 $('install-queue-skip').disabled=!item||busy;
 $('install-queue-cancel').disabled=!item||install.cancelRequested;
 const message=install.notice||(item?`Package ${install.index+1} of ${install.queue.length}: ${labels[item.status]}.`:'');
 if($('install-queue-status').textContent!==message)$('install-queue-status').textContent=message;
}
function focusInstallQueue(){
 if(state.tab==='install')($('install-queue-list').querySelector('[aria-current="step"]')||$('install-queue-title')).focus();
}
function setQueuePackage(){
 state.update=null;clearInstallOptions();
 const item=activeInstallItem();if(item)item.status='ready';
 $('install-progress').textContent='';
 setInstallSource(item?.source||'');syncInstallControls();focusInstallQueue();
}
function recordQueueDecision(event){void api('diagnostics',{event}).catch(()=>{});}
function cancelInstallQueue(){
 if(!activeInstallItem()||install.cancelRequested)return;
 recordQueueDecision('queue_cancel');install.cancelRequested=true;
 if(install.committing){
   for(const item of install.queue.slice(install.index+1))item.status='cancelled';
   install.notice='Remaining packages cancelled. The confirmed install is still in progress; cancellation cannot undo it.';
   syncInstallControls();focusInstallQueue();return;
 }
 invalidateInstallPreview();
 for(const item of install.queue.slice(install.index))item.status='cancelled';
 install.index=install.queue.length;install.notice='Queue cancelled. Completed installs were not rolled back.';
 setQueuePackage();
}
function skipInstallItem(){
 const item=activeInstallItem();if(!item||install.committing||install.browsing)return;
 invalidateInstallPreview();item.status='skipped';install.index++;recordQueueDecision('queue_skip');
 install.notice=activeInstallItem()?`Package ${install.index} skipped. Package ${install.index+1} of ${install.queue.length} is ready to preview.`:'Queue complete. Last package skipped.';
 setQueuePackage();
}
function sourceChanged(){
 if(activeInstallItem()||install.committing||install.browsing){$('install-source').value=install.source;return;}
 const source=val('install-source');if(source===install.source)return;
 install.source=source;
 if(state.update?.boundSource&&state.update.boundSource!==source)state.update=null;
 invalidateInstallPreview();clearInstallOptions();
 $('install-result').classList.add('hidden');$('install-progress').textContent='';
}
async function browseInstallPackages(){
 if(activeInstallItem()||install.committing||install.browsing)return;
 const generation=install.generation;
 install.browsing=true;syncInstallControls();
 try{
   const d=await api('browse',{kind:'files'});
   if(generation!==install.generation||state.tab!=='install')return;
   const paths=Array.isArray(d.paths)?[...new Set(d.paths.filter(p=>typeof p==='string'&&p.trim()))]:[];
   if(!paths.length)return;
   invalidateInstallPreview();clearInstallOptions();$('install-result').classList.add('hidden');$('install-progress').textContent='';
   install.queue=[];install.index=0;install.cancelRequested=false;install.notice='';
   if(paths.length===1){
     if(state.update?.boundSource&&state.update.boundSource!==paths[0])state.update=null;
     setInstallSource(paths[0]);renderPlan();
   }else{
     install.queue=paths.map(source=>({source,status:'waiting'}));setQueuePackage();renderPlan();
   }
 }finally{install.browsing=false;syncInstallControls();}
}
function installOptionsChanged(){
 showInstallKeyError('');
 if((state.plan||install.previewing)&&!install.committing){
   invalidateInstallPreview();
   const item=activeInstallItem();if(item){item.status='ready';install.notice='Package options changed. Build a fresh preview before installing.';}
   $('install-progress').textContent='Package options changed. Build a fresh preview before installing.';
   syncInstallControls();
 }
}
async function preview(retry=false){
 const item=activeInstallItem();
 if(install.previewing||install.committing||install.browsing||(canRetryInstallItem(item)&&!retry))return;
 const source=item?.source||val('install-source');
 if(!source)throw Error('Choose a package or folder first.');
 if(install.unverifiedSources.has(source))throw Error('The previous install may have changed files. Check Installed mods and the game before reloading this page to try again.');
 const stored=selectValue($('install-key-select')),typed=val('install-password');
 if(stored&&typed){
   const msg='Choose a stored license key or type a one-off key/password, not both.';
   showInstallKeyError(msg);$('install-password').focus();throw Error(msg);
 }
 if(state.update?.boundSource&&state.update.boundSource!==source)state.update=null;
 if(state.update)state.update.boundSource=source;
 install.source=source;invalidateInstallPreview();showInstallKeyError('');
 const generation=install.generation, current=()=>generation===install.generation&&item===activeInstallItem()&&source===(activeInstallItem()?.source||val('install-source'));
 const base={source,expected_sha256:state.update?.sha256||'',overrides:installOverrides(),update_mod_id:state.update?.mod.id};
 let signature=installFormSignature();
 let keyId=stored?Number(stored.slice(2)):null;
 install.previewing=true;install.notice='';if(item)item.status='ready';syncInstallControls();
 $('install-progress').textContent='Reading the package and building a preview…';
 // A typed password is single-use; the request closure is scoped to this attempt.
 $('install-password').value='';
 const request=choice=>api('install/preview',{...base,...(choice||(keyId!=null?{key_id:keyId}:{password:typed}))});
 try{
   if(!await waitForInstallCleanup())throw Error('Could not discard the previous preview. Retry cleanup before creating a fresh preview.');
   if(!current())return;
   let d;
   try{d=await request();}catch(e){
     if(!current())return;
     if(/key|password|encrypt/i.test(e.message)&&!typed&&state.tab==='install'&&$('modal').classList.contains('hidden')){
       const k=await askKey(e.message);
       if(!current())return;
       if(!k)throw Error('Key entry cancelled. No files were installed.');
       keyId=k.key_id??null;
       setSelectValue($('install-key-select'),keyId!=null?`k:${keyId}`:'');
       signature=installFormSignature();
       d=await request(k);
     }else throw e;
   }
   const token=typeof d.plan?.token==='string'?d.plan.token:'';
   const duplicate=install.seenTokens.has(token);if(token)install.seenTokens.add(token);
   if(!current()){await discardInstallToken(token);return;}
   if(signature!==installFormSignature()||val('install-password')){
     await discardInstallToken(token);
     throw Error('Package options changed. Create a fresh preview before installing.');
   }
   if(duplicate){await discardInstallToken(token);throw Error('The manager returned a previously used preview. Retry to create a fresh one.');}
   if(!token)throw Error('The manager did not return a valid preview.');
   state.plan=d.plan;state.linkKeyId=keyId;
   install.binding={generation,signature};
   if(item)item.status='review';
   $('install-result').classList.add('hidden');$('install-progress').textContent='Preview ready. Review the plan before installing.';renderPlan();
   if(state.tab==='install')$('install-preview-title').focus();
 }catch(e){
   if(!current())return;
   if(item)item.status='failed';
   $('install-progress').textContent=`Preview failed. ${e.message}`;
   if(!item)toast(e.message,'err');
 }finally{
   install.previewing=false;
   if(!current()&&$('install-progress').textContent.startsWith('Reading'))$('install-progress').textContent='';
   syncInstallControls();
   if(current()&&item?.status==='failed'&&state.tab==='install')$('install-queue-retry').focus();
 }
}
function renderInstallResult(r){
 $('install-result').classList.remove('hidden');$('install-result').innerHTML=`<div class="card"><h2>${esc(r.name)}: ${esc(r.status)}</h2><p>${r.copied} copied / captured · ${r.skipped} skipped · ${r.failed.length} failures</p>${(r.warnings||[]).map(w=>banner(w)).join('')}<pre class="readme-box">${esc(r.log)}</pre></div>`;
}
async function installAction(a){
 if(install.committing||install.browsing)return;
 const item=activeInstallItem();
 if(a==='cancel'){
   invalidateInstallPreview();state.update=null;clearInstallOptions();renderPlan();
   $('install-progress').textContent='This preview was discarded. No files were installed from it.';
   if(item){item.status='ready';install.notice='';syncInstallControls();focusInstallQueue();}
   else $('install-analyze').focus();
   return;
 }
 const p=state.plan,u=state.update,binding=install.binding;
 if(a!=='commit'||!p||!binding||install.previewing)return;
 if(binding.generation!==install.generation||binding.signature!==installFormSignature()||val('install-password')){
   installOptionsChanged();return;
 }
 if(p.needs_run&&!confirm('Launch this vendor program on this computer? Only proceed if you trust the file.'))return;
 const body={token:p.token,name:val('p-name'),provider:val('p-provider'),product:val('p-product'),version:val('p-version'),category:val('p-category'),notes:val('p-notes'),license_required:$('p-license').checked,key_id:Number(selectValue($('p-key')))||null,overwrite:!!$('p-overwrite')?.checked,run_confirmed:p.needs_run,update_mod_id:u?.mod.id};
 // Consume the browser's confirmation synchronously, before the network call.
 const source=install.source;
 install.committing=true;install.binding=null;state.plan=null;state.update=null;clearInstallOptions();renderPlan();syncInstallControls();
 $('install-result').classList.add('hidden');$('install-result').replaceChildren();
 $('install-progress').textContent='Installing the confirmed package…';
 if(state.tab==='install')$('install-progress').focus();
 let outcome='uncertain',message='';
 try{
   const {result:r}=await api('install/commit',body);
   if(!r||!Array.isArray(r.failed))throw Error();
   renderInstallResult(r);
   if(r.status==='installed'||r.status==='manual') {outcome=r.status;message=r.status==='installed'?'Package installed.':'Vendor installer completed. Review the result.';}
   else if(r.status==='partial'){outcome='partial';message='Package only partially installed. Review the result and check Installed mods before trying again.';}
   else{outcome='failed';message='Install did not complete. Review the result and check Installed mods before trying again.';}
 }catch(e){
   if(e instanceof ApiResponseError&&e.status===404&&e.code==='install_plan_unavailable'){
     outcome='expired';message=item?'The preview expired or is unavailable. No files were installed. Retry preview or skip this package.':'The preview expired or is unavailable. No files were installed. Analyse the package again.';
     if(!item&&u){state.update=u;renderPlan();}
   }else{
     message='Install outcome could not be confirmed. Check Installed mods and the game before trying again. No automatic retry was sent.';
     void discardInstallToken(p.token);
   }
   if(!item||outcome!=='expired'){
     $('install-result').classList.remove('hidden');$('install-result').innerHTML=banner(message,'bad');
   }
 }
 if(outcome==='uncertain'||outcome==='partial'||outcome==='failed')install.unverifiedSources.add(source);
 install.committing=false;
 $('install-progress').textContent=message;
 if(item){
   item.status=outcome==='failed'?'uncertain':outcome;
   if(outcome==='expired'&&!install.cancelRequested){
     install.notice=message;syncInstallControls();
     if(state.tab==='install')$('install-queue-retry').focus();
     return;
   }
   install.index++;
   if(install.cancelRequested){install.index=install.queue.length;install.notice=`${message} Remaining packages cancelled; completed installs were not rolled back.`;}
   else if(outcome==='uncertain'||outcome==='partial'||outcome==='failed'){
     for(const remaining of install.queue.slice(install.index))remaining.status='cancelled';
     install.index=install.queue.length;install.notice=`${message} Queue stopped; remaining packages were not attempted.`;
   }else install.notice=activeInstallItem()?`${message} Package ${install.index+1} of ${install.queue.length} is ready to preview.`:`${message} Queue complete.`;
   setQueuePackage();
 }else{syncInstallControls();if(state.tab==='install')$('install-analyze').focus();}
 await refresh();
}
function rootWarning(){const rs=state.cfg?.root_status||{};return rs.valid?'':banner(rs.message||'RailWorks folder is not valid. Set it in Settings.','warn');}
function renderRoutes(){rows('routes-body','routes-empty',search(state.routes,'routes-search',['name','route_id']),r=>`<tr class="clickable${state.selectedRoute===r.route_id?' selected':''}" data-act="route" data-id="${esc(r.route_id)}" tabindex="0" role="button"><td><div class="route-cell">${esc(r.name)}</div><div class="cell-sub mono">${esc(r.route_id)}</div></td><td>${fmt(r.scans.length)}</td><td>${fmt(r.asset_count)}</td><td>${fmt(r.missing_count)}</td><td>${r.missing_count?pill('Missing','bad'):pill('No missing found','ok')}</td></tr>`);}
async function loadScanner(){
  const d=await api('scanner/routes');state.scanRoutes=d.routes||[];
  const pillEl=$('scanner-root-pill'),st=d.root_status||{};
  pillEl.className=`pill pill-${st.valid?'ok':'warn'}`;
  pillEl.textContent=st.valid?`RailWorks: ${String(st.path).split(/[\\/]/).filter(Boolean).pop()||'ready'}`:'RailWorks not valid';
  pillEl.title=(st.message||'')+(st.valid?`\nserz.exe: ${d.serz_available?'found':'not found'}`:'');
  $('scan-start').disabled=!st.valid;
  $('scan-root-warning').innerHTML=st.valid?'':banner(st.message||'Set a valid RailWorks folder in Settings.');
  renderScanRoutes();
}
function renderScanRoutes(){rows('scanner-routes-body','scanner-routes-empty',state.scanRoutes,r=>`<tr><td><input type="checkbox" class="scan-route-check" value="${esc(r.route_id)}" checked></td><td>${esc(r.name)}</td><td class="mono">${esc(r.route_id)}</td><td class="num">${fmt(r.scenarios)}</td><td>${r.last_scan?esc(r.last_scan):'Never'}${r.scanned?' '+pill('scanned','ok'):''}</td></tr>`);}
function scanCheck(all){document.querySelectorAll('.scan-route-check').forEach(x=>x.checked=all);}
async function startScan(){
  try{
    const ids=[...document.querySelectorAll('.scan-route-check:checked')].map(x=>x.value);
    if(!ids.length)throw Error('Select at least one route to scan.');
    const d=await api('scanner/run',{route_ids:ids,include_scenarios:$('scan-include-scenarios').checked});
    $('scan-progress').classList.remove('hidden');$('scan-log-wrap').classList.remove('hidden');$('scan-log').textContent='';$('scan-result').innerHTML='';$('scan-progress-bar').style.width='0%';
    let lastLabel='';
    for(;;){
      const {job}=await api(`scanner/jobs/${d.job_id}`),pr=job.progress||{};
      $('scan-progress-bar').style.width=(pr.total?Math.round(100*pr.current/pr.total):0)+'%';
      $('scan-progress-label').textContent=`${pr.label||''} (${pr.current||0}/${pr.total||0})`;
      if(pr.label&&pr.label!==lastLabel){lastLabel=pr.label;$('scan-log').textContent+=pr.label+'\n';$('scan-log').scrollTop=$('scan-log').scrollHeight;}
      if(job.state==='done'){
        const r=job.result;
        $('scan-result').innerHTML=`<div class="banner banner-ok">Scan complete: ${r.routes} route(s), ${r.scenarios} scenario(s), ${fmt(r.files)} files, ${fmt(r.references)} references${r.warning_count?`, ${r.warning_count} warning(s)`:''}.</div>`+(r.warnings?.length?`<details><summary>Warnings (${r.warning_count}${r.warning_count>r.warnings.length?`, showing first ${r.warnings.length}`:''})</summary><pre class="readme-box">${esc(r.warnings.join('\n'))}</pre></details>`:'');
        toast('Scan complete.');await refresh();await loadScanner();return;
      }
      if(job.state==='error')throw Error(job.error||'Scan failed');
      await new Promise(res=>setTimeout(res,600));
    }
  }catch(e){$('scan-result').innerHTML=banner(e.message,'bad');throw e;}
}

async function loadRoutes(){state.routes=(await api('routes')).routes;$('routes-empty').innerHTML=rootWarning()||'No route scans yet. Use the Scanner tab, or import a TscRouteScanner state.json in Settings.';renderRoutes();}
async function openRoute(id){state.selectedRoute=id;renderRoutes();const r=await api(`routes/${encodeURIComponent(id)}`);$('route-detail').innerHTML=`<h2>${esc(r.name)}</h2><p>${fmt(r.missing_count)} missing unique paths in saved scans.</p>${table(['Asset','Scan','State','Tracked mod'],r.rows.slice(0,1000).map(x=>[esc(x.asset_path),esc(x.scope_name),status(x.state),esc(x.owner_mod_name||'—')]))}${r.rows.length>1000?`<p>First 1,000 of ${fmt(r.rows.length)} references.</p>`:''}`;}
function scopeLabel(s){
  if(s.aggregate)return `${s.route_name||s.route_id} — all scenarios (scenario unknown)`;
  return s.scenario_id?`${s.route_name||s.route_id} / ${String(s.scope_name||s.scenario_id).replace(/^Scenario:\s*/,'')}`:(s.route_name||s.route_id);
}
function renderMissingScenarios(){
  const groups=new Map();
  for(const m of state.missing||[])for(const s of (m.scopes||[])){
    if(!s.scenario_id)continue;
    const key=`${s.route_id}||${s.scenario_id}`;let g=groups.get(key);
    if(!g){g={key,route_id:s.route_id,route_name:s.route_name||s.route_id,scenario_id:s.scenario_id,scenario_name:String(s.scope_name||s.scenario_id).replace(/^Scenario:\s*/,''),assets:new Set()};groups.set(key,g);}
    g.assets.add(m.asset_path);
  }
  state.missingGroups=[...groups.values()].sort((a,b)=>a.scenario_name.localeCompare(b.scenario_name)||a.route_name.localeCompare(b.route_name));
  rows('missing-scenario-body','missing-scenario-empty',state.missingGroups,g=>`<tr><td>${esc(g.scenario_name)}</td><td>${esc(g.route_name)} <span class="muted mono small">${esc(g.route_id)}</span></td><td class="num">${g.assets.size}</td><td>${btn('Show assets','missing-scenario',g.key)}</td></tr>`);
  const sel=$('missing-scenario-filter'),cur=state.missingScenarioFilter||'';
  sel.innerHTML='<option value="">All scenarios</option>'+state.missingGroups.map(g=>`<option value="${esc(g.key)}" ${g.key===cur?'selected':''}>${esc(g.route_name)} / ${esc(g.scenario_name)}</option>`).join('');
  if(cur&&!state.missingGroups.some(g=>g.key===cur)){state.missingScenarioFilter='';sel.value='';}
}
function missingMatches(m){
  const q=(val('missing-search')||'').toLowerCase();
  if(q&&!['asset_path','provider','product','owner_mod_name'].some(k=>String(m[k]??'').toLowerCase().includes(q))&&!(m.scopes||[]).some(s=>scopeLabel(s).toLowerCase().includes(q)))return false;
  if(state.missingScenarioFilter&&!(m.scopes||[]).some(s=>s.scenario_id&&`${s.route_id}||${s.scenario_id}`===state.missingScenarioFilter))return false;
  return true;
}
function renderMissing(){
  rows('missing-body','missing-empty',(state.missing||[]).filter(missingMatches),m=>`<tr><td class="mono">${esc(m.asset_path)}</td><td>${esc([m.provider,m.product].filter(Boolean).join(' / '))}</td><td>${status(m.state)}</td><td>${(m.scopes||[]).length?(m.scopes||[]).map(s=>`<div>${esc(scopeLabel(s))}</div>`).join(''):(m.routes||[]).map(esc).join('<br>')}</td><td>${fmt(m.ref_count)}</td><td>${btn('Find in library','find',m.asset_path)}</td></tr>`);
}

async function loadMissing(){state.missing=(await api('missing')).missing;$('missing-empty').innerHTML=rootWarning()||(state.cfg&&!state.cfg.resolved?'Import scans to check for missing assets.':'No missing assets reported. Scan RailWorks or import scanner results if you haven’t yet.');renderMissingScenarios();renderMissing();}
async function loadKeys(){state.keys=(await api('keys')).keys;rows('keys-body','keys-empty',state.keys,k=>`<tr><td>${esc(k.label)}</td><td>${esc(k.section)}</td><td>••••••••</td><td>${esc(k.created_at)}</td><td>${btn('Copy','copy',k.id)}${btn('Remove','delete',k.id,true)}</td></tr>`);}
async function copyKey(id){if(!id)throw Error('No key linked.');const d=await api(`keys/${id}`);if(navigator.clipboard)await navigator.clipboard.writeText(d.value);else{const e=document.createElement('textarea');e.value=d.value;document.body.append(e);e.select();const copied=document.execCommand('copy');e.remove();if(!copied)throw Error('Clipboard unavailable.');}toast('Key copied. Paste it into the vendor installer.');}
function settings(){const s=state.cfg.settings,r=state.cfg.resolved;const rs=state.cfg.root_status||{};const st=$('set-root-status');if(st){st.className='small root-status '+(rs.valid?'ok':'bad');st.textContent=(rs.message||'')+(rs.path?' — '+rs.path:'');}let libs=[];try{libs=JSON.parse(s.library_roots);}catch{};for(const [id,v] of Object.entries({'set-root':s.railworks_root,'set-libs':libs.join('\n'),'set-7z':s.sevenzip_path,'set-scanner':r.scanner_state_path,'set-keys':s.keys_file,'set-retries':s.max_retries,'set-delay':s.retry_delay,'set-timeout':s.exe_timeout}))$(id).value=v||'';$('set-overwrite').checked=s.overwrite_on_install==='1';$('set-trash').checked=s.trash_on_uninstall==='1';$('settings-info').textContent=`Data: ${r.data_dir} · 7-Zip: ${r.sevenzip||'not detected'}`;}
async function save(){const d=await api('settings',{railworks_root:val('set-root'),library_roots:val('set-libs'),sevenzip_path:val('set-7z'),scanner_state_path:val('set-scanner'),keys_file:val('set-keys'),max_retries:val('set-retries'),retry_delay:val('set-delay'),exe_timeout:val('set-timeout'),overwrite_on_install:$('set-overwrite').checked?'1':'0',trash_on_uninstall:$('set-trash').checked?'1':'0'});state.cfg=d.config;settings();toast(d.warnings.length?d.warnings.join(' · '):'Settings saved.',d.warnings.length?'err':'ok');await refresh();if(state.tab==='settings')await loadRegistry();}
function registryViewName(key){
  const name=String(key??'');
  if(name==='32'||/32/i.test(name))return '32-bit';
  if(name==='64'||/64/i.test(name))return '64-bit';
  return name||'view';
}
function registryViewsHtml(st){
  const views=st?.views;
  if(!views)return '<span class="muted">No registry data</span>';
  const entries=Array.isArray(views)?views.map((v,i)=>[v?.view??v?.name??String(i),v]):Object.entries(views);
  if(!entries.length)return '<span class="muted">No registry data</span>';
  return entries.map(([key,v])=>{
    const ok=v?.ok===true;
    const detail=ok?'':(v?.error?` — ${esc(v.error)}`:'');
    let label='readable',tone='ok';
    if(!ok){
      const low=String(v?.error||'').toLowerCase();
      if(/not present|not found|cannot find|does not exist|no such/.test(low)){label='not present';tone='muted';}
      else if(/denied|permission|access/.test(low)){label='access denied';tone='warn';}
      else {label='unreadable';tone='warn';}
    }
    return pill(`${registryViewName(key)}: ${label}`,tone)+detail;
  }).join(' ');
}
function registrySourceView(st){
  if(st?.source_view)return registryViewName(st.source_view);
  const views=st?.views,install=String(st?.install_path||'').toLowerCase();
  if(!views||!install)return '';
  const entries=Array.isArray(views)?views.map((v,i)=>[v?.view??v?.name??String(i),v]):Object.entries(views);
  for(const [key,v] of entries){
    if(v?.ok&&v.install_path&&String(v.install_path).toLowerCase()===install)return registryViewName(key);
  }
  return '';
}
function renderRegistryResult(){
  const el=$('registry-result');if(!el)return;
  const r=state.registryResult;
  if(!r){el.className='hidden';el.innerHTML='';return;}
  if(r.kind==='ok'){
    el.className='';el.setAttribute('role','status');
    el.innerHTML=`<div class="banner banner-ok"><b>Registry updated.</b> Install_Path: <span class="mono">${esc(r.install_path||'')}</span> · EXE_Path: <span class="mono">${esc(r.exe_path||'')}</span>${r.already_correct?' Values were already correct.':''}</div>`;
  } else {
    el.className='';el.setAttribute('role','alert');
    el.innerHTML=banner(r.message||'Registry registration failed.','bad');
  }
}
function registryReadState(st){
  if(!st)return 'unknown';
  if(st.supported===true){
    if(st.readable===false||st.status_error)return 'unreadable';
    return 'ok';
  }
  // Older backends report a Windows read failure as supported:false with an error.
  const platform=String(st.platform||'').toLowerCase(),err=String(st.error||'');
  if(/^win/.test(platform)&&!/only (available|supported) on Windows/i.test(err))return 'unreadable';
  return 'unsupported';
}
function registryElevationText(st,mode,savedRoot,validRoot){
  if(!st)return '—';
  if(mode==='unsupported')return 'Not available on this platform';
  if(mode==='unreadable')return 'Unknown — registry status could not be read';
  if(!savedRoot||!validRoot)return 'Save a RailWorks folder first';
  if(st.already_correct||!st.needs_elevation)return 'Values already correct — no UAC prompt needed';
  return 'Registering will ask for a UAC prompt';
}
function renderRegistry(){
  const st=state.registryStatus,mode=state.registryError?'unavailable':registryReadState(st);
  const savedRoot=state.cfg?.settings?.railworks_root||'',validRoot=state.cfg?.root_status?.valid===true;
  const pillEl=$('registry-pill');
  let tone='muted',text='Not checked';
  if(mode==='unavailable'){tone='bad';text='Unavailable';}
  else if(mode==='unsupported'){tone='warn';text='Not supported here';}
  else if(mode==='unreadable'){tone='warn';text='Status could not be read';}
  else if(st){
    if(!savedRoot){tone='muted';text='No saved RailWorks folder';}
    else if(!validRoot){tone='warn';text='Saved folder not valid';}
    else if(!st.install_path){tone='muted';text='Not set in registry';}
    else if(st.already_correct){tone='ok';text='Already correct';}
    else if(st.matches_saved_root){tone='ok';text='Matches saved root';}
    else {tone='warn';text='Differs from saved root';}
  }
  if(pillEl){pillEl.className=`pill pill-${tone}`;pillEl.textContent=text;}
  const set=(id,value)=>{const el=$(id);if(el)el.textContent=value;};
  const readable=mode==='ok';
  set('registry-install-path',readable?(st.install_path||'Not set'):'—');
  set('registry-exe-path',readable?(st.exe_path||'Not set'):'—');
  set('registry-source-view',readable?(registrySourceView(st)||'—'):'—');
  set('registry-platform',st?(st.platform||'unknown'):'—');
  set('registry-elevation',registryElevationText(st,mode,savedRoot,validRoot));
  set('registry-exe-exists',readable?(st.exe_exists===undefined?'—':(st.exe_exists?'Yes':'No')):'—');
  if($('registry-matches')){
    let matchHtml='—';
    if(st){
      if(mode==='unsupported')matchHtml=pill('Not available','muted');
      else if(mode==='unreadable')matchHtml=pill('Unknown','muted');
      else if(!savedRoot)matchHtml=pill('No saved RailWorks folder','muted');
      else if(!validRoot)matchHtml=pill('Saved folder not valid','warn');
      else if(!st.install_path)matchHtml=pill('Not set','muted');
      else matchHtml=pill(st.already_correct||st.matches_saved_root?'Yes':'No',st.already_correct||st.matches_saved_root?'ok':'warn');
    }
    $('registry-matches').innerHTML=matchHtml;
  }
  if($('registry-views'))$('registry-views').innerHTML=readable?registryViewsHtml(st):'—';
  const notes=[];
  if(mode==='unavailable')notes.push(banner(state.registryError,'bad'));
  else if(mode==='unsupported')notes.push(banner(st?.error||'Registry registration is only available on Windows.','warn'));
  else if(mode==='unreadable'){
    const detail=st?.status_error||st?.error||'';
    notes.push(banner(`Registry status could not be read — you can still register if the saved RailWorks folder is valid.${detail?` (${detail})`:''}`,'warn'));
  }
  if(mode!=='unsupported'&&(!savedRoot||!validRoot))notes.push(banner('Save a valid RailWorks folder in Settings before registering a registry path.','warn'));
  if($('registry-status-error'))$('registry-status-error').innerHTML=notes.join('');
  const register=$('registry-register');
  if(register){
    register.disabled=!(mode!=='unsupported'&&savedRoot&&validRoot&&!state.registryPending);
    register.textContent=state.registryPending?'Waiting for Windows approval…':'Register RailWorks path (admin)';
    if(state.registryPending)register.setAttribute('aria-busy','true');else register.removeAttribute('aria-busy');
    if(mode==='unsupported')register.title=st?.error||'Registry registration is not supported on this platform.';
    else if(!savedRoot||!validRoot)register.title='Save a valid RailWorks folder in Settings first.';
    else register.removeAttribute('title');
  }
  const refreshBtn=$('registry-refresh');
  if(refreshBtn)refreshBtn.disabled=state.registryPending;
}
async function loadRegistry(){
  if(!$('settings-registry-card'))return;
  state.registryError='';
  if(!state.registryStatus){const pillEl=$('registry-pill');if(pillEl){pillEl.className='pill pill-muted';pillEl.textContent='Checking…';}}
  try{
    const {status,data}=await apiStatus('registry/status');
    if(status!==200)throw Error(data?.error||`HTTP ${status}`);
    const st=data?.status&&typeof data.status==='object'?data.status:data;
    if(!st||typeof st!=='object')throw Error('The server did not return registry status.');
    state.registryStatus=st;
  }catch(e){
    state.registryStatus=null;
    state.registryError=e.message||'Registry status could not be read.';
  }
  renderRegistry();renderRegistryResult();
}
async function registerRegistry(){
  if(state.registryPending)return;
  const root=state.cfg?.settings?.railworks_root||'',validRoot=state.cfg?.root_status?.valid===true;
  if(!root||!validRoot)throw Error('Save a valid RailWorks folder in Settings first.');
  state.registryPending=true;state.registryResult=null;
  renderRegistry();renderRegistryResult();
  try{
    const {status,data}=await apiStatus('registry/register',{root,elevate:true});
    if(status>=200&&status<300&&data&&data.ok!==false){
      const r=data.result&&typeof data.result==='object'?data.result:data;
      state.registryResult={kind:'ok',install_path:r.install_path||'',exe_path:r.exe_path||'',already_correct:!!r.already_correct};
      toast('RailWorks registry updated for the saved path.');
    } else {
      const prefix=status===501?'Registry registration is not available on this platform. ':status===409?'A registration is already in progress. ':status===400?'The saved RailWorks folder cannot be registered. ':'';
      const message=prefix+(data?.error||`HTTP ${status}`);
      state.registryResult={kind:'err',code:status,message};
      toast(message,'err');
    }
  }catch(e){
    const message=e.message||'Registry registration failed.';
    state.registryResult={kind:'err',code:0,message};
    toast(message,'err');
  }finally{
    state.registryPending=false;
    renderRegistry();renderRegistryResult();
    try{await loadRegistry();}catch{}
  }
}
async function importScans(){const d=await api('scanner/import',{path:val('set-scanner')});toast(`${d.scans} scans and ${d.assets} asset rows imported.`);await refresh();}
async function reviewLibrary(mode='structure'){const {result:r}=await api('library/scan',{adopt:false,match_mode:mode});if(r.error)throw Error([...(r.warnings||[]),r.error].join(' '));modal('Review existing library matches',`<p>Match by the folder structure under Assets/Content. Byte-identical files are strong matches; path-only matches share the installed path but differ in content. This does not prove exclusive ownership of existing game files.</p>${(r.warnings||[]).map(w=>banner(w)).join('')}${table(['Folder','Status','Identical bytes','Path only'],r.items.map(x=>[esc(x.folder),status(x.status),fmt(x.content_files??x.found_files),fmt(x.path_only_files??0)]))}${r.items.some(x=>x.status==='found')?`<label class="check"><input type="checkbox" id="lib-structure" ${mode==='structure'?'checked':''}> Include path-only matches (same folder structure, different bytes)</label><label class="check"><input type="checkbox" id="lib-owned"> Take ownership of these already-installed files (Uninstall removes them; manager trash setting applies)</label>${btn('Register matching mods','adopt','')}`:''}`);const cb=$('lib-structure');if(cb)cb.addEventListener('change',()=>void run(null,()=>reviewLibrary(cb.checked?'structure':'content'))());}
$('nav').addEventListener('click',e=>{const b=e.target.closest('[data-tab]');if(b)void run(b,()=>tab(b.dataset.tab))();});
document.querySelectorAll('[data-quick]').forEach(b=>b.addEventListener('click',run(b,async()=>{const n=b.dataset.quick;if(n==='library'){await tab('settings');await reviewLibrary();}else await tab(n);})));
click('refresh-all',async()=>{await refresh();if(state.tab!=='dashboard')await tab(state.tab);});click('modal-close',shut);$('modal').addEventListener('click',e=>{if(e.target===$('modal'))shut();});
click('fresh-reset-btn',()=>openFreshReset($('fresh-reset-btn')));click('fresh-refresh',async()=>{await refresh();});action('fresh-checklist',(a,id,b)=>{if(a==='goto')return gotoFreshTarget(id,b?.dataset.itemId);});action('fresh-result',(a)=>{if(a==='dismiss-result'){state.freshResult=null;renderFresh();}});
function modalFocusable(){return [...$('modal').querySelectorAll('button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),a[href],[tabindex]:not([tabindex="-1"])')].filter(el=>!el.closest('.hidden'));}
document.addEventListener('keydown',e=>{
  if($('modal').classList.contains('hidden'))return;
  if(e.key==='Escape'){e.preventDefault();shut();return;}
  if(e.key==='Tab'){
    const f=modalFocusable();
    if(!f.length){e.preventDefault();return;}
    const first=f[0],last=f[f.length-1],cur=document.activeElement;
    if(e.shiftKey&&(cur===first||!$('modal').contains(cur))){e.preventDefault();last.focus();}
    else if(!e.shiftKey&&(cur===last||!$('modal').contains(cur))){e.preventDefault();first.focus();}
  }
});
click('mods-refresh',loadMods);$('mods-search').addEventListener('input',renderMods);$('mods-show-removed').addEventListener('change',run(null,loadMods));action('mods-body',modAction);
$('install-browse').addEventListener('click',run(null,browseInstallPackages));
$('install-source').addEventListener('input',sourceChanged);
$('install-analyze').addEventListener('click',run(null,()=>preview()));action('install-plan',installAction);
$('install-queue-retry').addEventListener('click',run(null,()=>{if(canRetryInstallItem(activeInstallItem()))return preview(true);}));
$('install-queue-skip').addEventListener('click',skipInstallItem);$('install-queue-cancel').addEventListener('click',cancelInstallQueue);
for(const id of ['install-password','install-target','install-wrapper'])$(id).addEventListener('input',installOptionsChanged);
for(const id of ['install-key-select','install-encoding'])$(id).addEventListener('change',installOptionsChanged);
$('diagnostics-refresh').addEventListener('click',run(null,loadDiagnostics));$('diagnostics-download').addEventListener('click',run(null,downloadDiagnostics));
syncInstallControls();
$('hub-save').addEventListener('click',run(null,saveHub));
click('hub-test',testHubConnection);
$('hub-forget').addEventListener('click',run(null,()=>{if(!$('hub-forget').disabled)return forgetHubToken();}));
click('hub-mods-refresh',loadHubMods);
click('hub-mode-browse',()=>changeHubMode('browse'));click('hub-mode-publish',()=>changeHubMode('publish'));
click('hub-tracked-go-mods',async()=>{await tab('mods');if(state.tab==='mods')$('mods-search').focus();});
click('hub-tracked-cancel',()=>{if(['loading','ready','error'].includes(tracked.phase))clearTrackedReview('Review cancelled. Nothing was uploaded.',true);});
$('hub-tracked-retry').addEventListener('click',run(null,()=>reviewTrackedMod(tracked.modId)));
$('hub-tracked-upload').addEventListener('click',run(null,uploadTrackedMod));
$('hub-mods-search').addEventListener('input',renderHubMods);
action('hub-mods-body',hubAction);action('hub-mod-detail',hubAction);action('hub-plan',hubAction);
$('hub-upload-localised').addEventListener('input',()=>{clearTimeout(hubParseTimer);hubParseTimer=setTimeout(()=>void run(null,parseHubLocalised)(),250);});
$('hub-upload-btn').addEventListener('click',run(null,uploadHubPackage));
click('routes-refresh',loadRoutes);click('scan-start',startScan);click('scan-select-all',()=>scanCheck(true));click('scan-select-none',()=>scanCheck(false));$('routes-search').addEventListener('input',renderRoutes);action('routes-body',(_,id)=>openRoute(id));$('routes-body').addEventListener('keydown',e=>{if((e.key==='Enter'||e.key===' ')&&e.target.closest('tr[data-act]')){e.preventDefault();e.target.closest('tr[data-act]').click();}});
click('missing-refresh',loadMissing);$('missing-search').addEventListener('input',renderMissing);$('missing-scenario-filter').addEventListener('change',()=>{state.missingScenarioFilter=val('missing-scenario-filter');renderMissing();});action('missing-scenario-body',(_,id)=>{state.missingScenarioFilter=id;$('missing-scenario-filter').value=id;renderMissing();});action('missing-body',async(_,id)=>{const d=await api('library/provide',{asset_path:id});modal('Library matches',(d.warnings?.length?`<div class="banner banner-warn">${d.warnings.map(esc).join('<br>')}</div>`:'')+(d.providers.length?table(['Source','Archive member'],d.providers.map(p=>[esc(p.path),esc(p.entry||'—')])):empty('No matching file found in the configured library.')));});
click('keys-import-browse',()=>browse('keys-import-path'));click('keys-import-btn',async()=>{const d=await api('keys/import',{path:val('keys-import-path')});toast(`${d.imported} entries read.`);await loadKeys();});click('key-add-btn',async()=>{await api('keys',{label:val('key-label'),value:val('key-value')});$('key-value').value='';await loadKeys();});action('keys-body',async(a,id)=>{if(a==='copy')return copyKey(id);if(confirm('Remove this key from the local manager database?')){await api(`keys/${id}`,undefined,'DELETE');await loadKeys();}});

document.querySelectorAll('[data-browse]').forEach(b=>b.addEventListener('click',run(b,()=>browse(b.dataset.target,b.dataset.browse))));click('settings-save',save);click('settings-import-scanner',importScans);click('settings-library',()=>reviewLibrary());
click('settings-remove-data',()=>openFreshReset($('settings-remove-data')));
$('registry-register').addEventListener('click',()=>{void registerRegistry().catch(e=>toast(e.message,'err'));});
$('registry-refresh').addEventListener('click',()=>{void loadRegistry();});
action('modal-body',async(a,id)=>{
 if(a==='publish-tracked'&&state.tab==='mods')return reviewTrackedMod(id,{fromDetails:true});
 if(a==='notes'){await api(`mods/${id}/notes`,{notes:val('mod-notes')});toast('Notes saved.');}
 if(a==='key'){await api(`mods/${id}/key`,{key_id:Number(val('mod-key'))||null});await detail(id);}
 if(a==='copy-linked')return copyKey(id);
 if(a==='confirm-remove'){const {result:r}=await api(`mods/${id}/uninstall`,{});modal('Uninstall result',`<p>${r.removed} removed · ${r.restored} restored · ${r.skipped.length} kept · ${r.errors.length} errors</p><pre class="readme-box">${esc([...r.skipped,...r.errors].map(x=>`${x.path}: ${x.reason||x.status}`).join('\n')+'\n'+r.log)}</pre>`);await refresh();await loadMods();}
 if(a==='adopt'){const {result:r}=await api('library/scan',{adopt:true,match_mode:$('lib-structure')?.checked?'structure':'content',owned:!!$('lib-owned')?.checked});if(r.error)throw Error(r.error);toast(`${r.adopted} matching mods registered.`);shut();await refresh();}
});
void run(null,refresh)();
