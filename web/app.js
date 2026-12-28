'use strict';
const $ = id => document.getElementById(id);
const esc = val => String(val ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = n => new Intl.NumberFormat().format(n ?? 0);
const bytes = n => n < 1024 ? `${n} B` : n < 1048576 ? `${(n/1024).toFixed(1)} KB` : `${(n/1048576).toFixed(1)} MB`;
const val = id => String($(id).value ?? "").trim();
const pill = (text, tone='muted') => `<span class="pill pill-${tone}">${esc(text)}</span>`;
const btn = (text, act, id, danger=false) => `<button class="btn btn-small${danger?' btn-danger':''}" data-act="${act}" data-id="${esc(id)}">${esc(text)}</button>`;
const banner = (text, tone='warn') => `<div class="banner banner-${tone}">${esc(text)}</div>`;
const busyProgress = (id,label) => `<progress id="${id}" class="operation-progress" aria-label="${esc(label)}"></progress>`;
function showProgress(id,busy,label){const bar=$(id);if(label)bar.setAttribute('aria-label',label);bar.classList.toggle('hidden',!busy);}
const empty = text => `<div class="empty">${esc(text)}</div>`;
const table = (cols, rows) => `<div class="files-scroll"><table class="data"><thead><tr>${cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map(c=>`<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
const status = s => pill(s, ({installed:'ok',manual:'purple',partial:'warn',missing:'bad',damaged:'bad',ok:'ok',removed:'muted',matched:'accent'})[s] || 'muted');
const titles = {dashboard:['Dashboard','Installation and dependency status'], fresh:['Fresh Start','Clean setup checklist and manager data reset'], mods:['Installed mods','Verify files, review route usage, and manage installations'], install:['Install package','Review the file plan before changing RailWorks'], hub:['Hub','Remote mod catalogue, upload and dependency-aware install'], scanner:['Scanner','Scan RailWorks routes and scenarios from the GUI'],routes:['Routes & dependents','Imported scans are not a guarantee that a route will run'], missing:['Missing assets','Find unresolved blueprint references in saved scans'], keys:['License keys','For password-protected archives and vendor installers'], settings:['Settings','Choose the local game and library folders'], activity:['Activity','Recent manager operations']};
const state = {tab:'dashboard', plan:null, mods:[], routes:[], missing:[], keys:[], update:null, cfg:null, scanRoutes:[], selectedRoute:'', freshStart:false, launchedWithFresh:false, checklist:[], freshResult:null, registryStatus:null, registryError:'', registryResult:null, registryPending:false, linkKeyId:null, hub:{mods:[],modsError:'',loading:false,selectedId:null,plan:null,results:null,installing:false,localShas:new Set(),shasLoaded:false}};
function toast(text, kind='ok') {const node=document.createElement('div'); node.className=`toast ${kind}`; node.setAttribute('role','status'); node.textContent=text; $('toasts').append(node); setTimeout(()=>node.remove(),6500);}
class ApiResponseError extends Error {
  constructor(status,data){
    super(data?.error||`HTTP ${status}`);
    this.status=status;
    this.code=data?.ok===false&&typeof data.code==='string'?data.code:null;
  }
}
async function api(path, body, method=body===undefined?'GET':'POST', signal) {
  const opts={method,headers:{'X-TSC-Local':'1'}};
  if(signal)opts.signal=signal;
  if(method==='GET'&&(path==='diagnostics'||/^keys\/\d+$/.test(path)))opts.cache='no-store';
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
let stateLoadRequest=0;
async function refresh(){
  const request=++stateLoadRequest,d=await api('state');
  if(request!==stateLoadRequest)return;
  const s=d.summary; state.cfg=d.config;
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
let pageLoadGeneration=0;
async function tab(name){
  if(name!=='install'&&$('key-prompt-select'))closeModal();
  if(state.tab==='hub'&&name!=='hub'){
    hubView.browseEpoch++;clearHubDetailLoading();clearTrackedReview();
    if(state.hub.plan?.loading){state.hub.plan=null;renderHubPlan();}
  }
  if(state.tab==='routes'&&name!=='routes')resetRouteDetail();
  if(state.tab==='missing'&&name!=='missing')renderMissingDetails(false);
  state.tab=name; document.querySelectorAll('.tab').forEach(e=>e.classList.toggle('active',e.id===`tab-${name}`));document.querySelectorAll('[data-tab]').forEach(e=>e.classList.toggle('active',e.dataset.tab===name));
  [$('page-title').textContent,$('page-sub').textContent]=titles[name];
  const generation=++pageLoadGeneration,title=titles[name][0],pageStatus=$('page-load-status');
  const showLoad=!['hub','routes','missing'].includes(name); // These views announce their own load phases.
  pageStatus.textContent=showLoad?`Loading ${title}…`:'';
  showProgress('page-load-busy',showLoad,`Loading ${title}`);
  try{
    if(name==='fresh'||name==='dashboard')await refresh();
    if(name==='mods')await loadMods();
    if(name==='scanner')await loadScanner();
    if(name==='routes')await loadRoutes();
    if(name==='missing')await loadMissing();
    if(name==='keys')await loadKeys();
    if(name==='settings'){if(!state.cfg)await refresh();settings();await loadRegistry();}
    if(name==='activity')await Promise.all([loadDiagnostics(),api('activity').then(d=>{$('activity-body').innerHTML=activity(d.activity);})]);
    if(name==='install')await loadInstallKeys();
    if(name==='hub')await openHubTab();
    if(generation===pageLoadGeneration&&showLoad)pageStatus.textContent=`${title} ready.`;
  }catch(e){
    if(generation===pageLoadGeneration){if(showLoad)pageStatus.textContent=`${title} could not be loaded.`;throw e;}
  }finally{if(generation===pageLoadGeneration)showProgress('page-load-busy',false);}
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
let modsLoadRequest=0;
async function loadMods(){
  const request=++modsLoadRequest,d=await api(`mods${$('mods-show-removed').checked?'?removed=1':''}`);
  if(request===modsLoadRequest){state.mods=d.mods;renderMods();}
}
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
  syncInstallKeyCopy();
}
async function loadInstallKeys(){try{state.keys=(await api('keys')).keys||[];}catch(e){state.keys=[];throw Error('Stored license keys could not be loaded.');}finally{showInstallKeyError('');renderInstallKeys();}}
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
      <p class="muted small">A stored key is used to open password-protected archives (ZIP/7z/RAR). For a vendor installer (EXE) that asks for a serial, the manager cannot fill it in automatically: use Copy selected vendor key on the Install package screen and paste it into the installer. A stored key is sent to the local backend by id only; its value is never shown or stored in this page. A typed key is used once for this preview and is not saved.</p>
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
const hubView={mode:'browse',settingsPending:false,listGeneration:0,browseEpoch:0,catalogueLoaded:false,detailRequest:null,testing:false};
const tracked={generation:0,phase:'idle',modId:null,review:null,files:[],nextOffset:null,destination:'',pageLoading:false,scope:null,expiresAt:0,timer:null};
const trackedReviewWindow=5*60*1000; // Local upper bound; the backend enforces expiry too.
function hubSettings(){
  const cfg=state.cfg||{},s=cfg.settings||{};
  return {url:String(s.hub_url??cfg.hub_url??'').trim(),tokenSet:!!(s.hub_token_set??cfg.hub_token_set??false)};
}
function hubConfigured(){const h=hubSettings();return !!(h.url&&h.tokenSet);}
function hubDestination(value=hubSettings().url){
  try{
    if(typeof value!=='string')return '';
    const text=value.trim();
    if(!/^https?:\/\//i.test(text)||/[?#\\]/.test(text)||/[\s\u0000-\u001f\u007f]/.test(text))return '';
    const u=new URL(text);
    if(!/^https?:$/.test(u.protocol)||u.username||u.password||!u.hostname)return '';
    const authority=/^https?:\/\/([^/?#]+)/i.exec(text)?.[1]||'';
    if(!authority||authority.includes('@'))return '';
    const explicitPort=/(?::(\d+))$/.exec(authority)?.[1];
    const host=u.port||!explicitPort?u.host:`${u.hostname}:${Number(explicitPort)}`;
    return `${u.protocol}//${host}${u.pathname.replace(/\/+$/,'')}`;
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
  hubView.browseEpoch++;clearHubDetailLoading();
  hubView.mode=mode;renderHubMode();
  if(state.tab==='hub'&&mode==='browse'&&!hubView.catalogueLoaded)void loadHubMods();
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
  syncHubCatalogue();
}
function trackedScope(){
  const {url,tokenSet}=hubSettings();
  return JSON.stringify([url,tokenSet,state.cfg?.settings?.railworks_root||'']);
}
function syncHubPublicationControls(){
  const publishing=tracked.phase==='uploading', busy=publishing||hubView.settingsPending||state.hub.installing||hubView.testing;
  $('hub-save').disabled=busy;
  $('hub-forget').disabled=busy||!hubSettings().tokenSet;
  $('hub-test').disabled=busy||!hubConfigured();
  showProgress('hub-connection-busy',hubView.testing||hubView.settingsPending,hubView.testing?'Testing the Hub connection':'Saving Hub connection settings');
  showProgress('hub-tracked-busy',tracked.phase==='loading'||publishing||tracked.pageLoading,publishing?'Preparing and uploading the tracked package':tracked.pageLoading?'Loading the next tracked files':'Checking tracked files for review');
  const inPublish=state.tab==='hub'&&hubView.mode==='publish';
  const reviewControls=tracked.phase==='ready'||tracked.phase==='uploading';
  const complete=trackedFilesComplete();
  const rights=$('hub-tracked-rights');
  if(rights){
    if(tracked.phase!=='ready'||tracked.pageLoading||!complete)rights.checked=false;
    rights.disabled=busy||!inPublish||tracked.phase!=='ready'||tracked.pageLoading||!complete;
  }
  const upload=$('hub-tracked-upload');
  upload.classList.toggle('hidden',!reviewControls);
  upload.disabled=!inPublish||busy||tracked.phase!=='ready'||tracked.pageLoading||!complete||!hubConfigured()||!rights?.checked;
  $('hub-tracked-retry').classList.toggle('hidden',tracked.phase!=='error'||!tracked.modId);
  $('hub-tracked-retry').disabled=!inPublish||busy||!hubConfigured();
  $('hub-tracked-cancel').classList.toggle('hidden',!['loading','ready','error'].includes(tracked.phase));
  $('hub-tracked-go-mods').classList.toggle('hidden',['loading','ready','uploading'].includes(tracked.phase));
  renderTrackedFileProgress();
}
function trackedFilesComplete(){
  return !!tracked.review&&tracked.files.length===tracked.review.file_count;
}
function renderTrackedFileProgress(){
  const review=tracked.review,statusEl=$('hub-tracked-file-status');
  if(!review||!statusEl)return;
  const shown=tracked.files.length,total=review.file_count,complete=shown===total;
  const partial=`Showing ${fmt(shown)} of ${fmt(total)} tracked files.`;
  statusEl.textContent=complete?partial:`${partial} Show the remaining files before consenting; the upload would include all verified tracked files.`;
  const next=$('hub-tracked-next-files');
  if(next){
    const more=!complete&&tracked.nextOffset!=null;
    next.classList.toggle('hidden',!more);
    next.disabled=tracked.phase!=='ready'||tracked.pageLoading;
  }
}
function showTrackedStatus(message,focus=false){
  const status=$('hub-tracked-status');status.textContent=message;
  if(focus&&state.tab==='hub'&&hubView.mode==='publish')status.focus();
}
function clearTrackedReview(message='',focus=false,force=false){
  if(tracked.phase==='uploading'&&!force)return;
  clearTimeout(tracked.timer);tracked.timer=null;tracked.expiresAt=0;
  tracked.generation++;tracked.phase='idle';tracked.modId=null;tracked.review=null;tracked.files=[];tracked.nextOffset=null;tracked.destination='';tracked.pageLoading=false;tracked.scope=null;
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
  const list=tracked.files.map(file=>`<li>${esc(file)}</li>`).join('');
  box.innerHTML=`<h3 id="hub-tracked-review-title" tabindex="-1">${esc(review.name)}${review.version?` · ${esc(review.version)}`:''}</h3>
    <dl class="kv"><dt>Destination</dt><dd>${esc(tracked.destination)}</dd><dt>Tracked files</dt><dd>${fmt(review.file_count)}</dd><dt>Total file size</dt><dd>${bytes(review.total_bytes)}</dd></dl>
    ${list?`<ul id="hub-tracked-file-list" class="hub-review-files" aria-label="Tracked file paths" tabindex="0">${list}</ul>`:''}
    <p id="hub-tracked-file-status" class="muted small" role="status" aria-atomic="true" tabindex="-1"></p>
    <div class="btn-row"><button class="btn btn-small" id="hub-tracked-next-files" type="button">Show next files</button></div>
    <p>Only the mod’s verified tracked files will be packaged; this does not scan for other files or reuse the original installer. Anyone with access to this Hub may be able to download the package.</p>
    <label class="check"><input id="hub-tracked-rights" type="checkbox"> I am permitted to redistribute these files to this Hub.</label>`;
  box.classList.remove('hidden');
  $('hub-tracked-rights').addEventListener('change',syncHubPublicationControls);
  $('hub-tracked-next-files').addEventListener('click',run($('hub-tracked-next-files'),loadNextTrackedFiles));
  renderTrackedFileProgress();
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
    const dest=hubDestination(review?.destination);
    if(!review||Number(review.id)!==id||typeof review.review_id!=='string'||!/^[a-f0-9]{32}$/.test(review.review_id)||
      typeof review.destination!=='string'||!dest||dest!==hubDestination()||
      typeof review.name!=='string'||!Number.isSafeInteger(review.file_count)||review.file_count<=0||!Number.isSafeInteger(review.total_bytes)||review.total_bytes<0||
      !Array.isArray(review.files)||!review.files.every(file=>typeof file==='string')||review.files.length>review.file_count||
      (review.files_truncated!==undefined&&typeof review.files_truncated!=='boolean'))throw Error('The manager returned an invalid tracked-file review. Review the mod again.');
    let nextOffset=null;
    if(review.next_offset!=null){
      if(!Number.isSafeInteger(review.next_offset)||review.next_offset<review.files.length||review.next_offset>=review.file_count)throw Error('The manager returned an invalid tracked-file review. Review the mod again.');
      nextOffset=review.next_offset;
    }else if(review.files_truncated&&review.files.length<review.file_count){
      nextOffset=review.files.length;
    }
    if(review.files.length===review.file_count)nextOffset=null;
    else if(nextOffset==null)throw Error('The manager returned an incomplete tracked-file review. Review the mod again.');
    if(Date.now()>=expiresAt)throw Error('That upload review expired. Review the mod again.');
    tracked.phase='ready';tracked.review=review;tracked.files=review.files.slice();tracked.nextOffset=nextOffset;tracked.destination=dest;tracked.pageLoading=false;tracked.scope=scope;tracked.expiresAt=expiresAt;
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
async function loadNextTrackedFiles(){
  const review=tracked.review;
  if(tracked.phase!=='ready'||tracked.pageLoading||!review||tracked.nextOffset==null||trackedFilesComplete())return;
  const generation=tracked.generation,reviewId=review.review_id,offset=tracked.nextOffset,scope=tracked.scope;
  const stillCurrent=()=>tracked.generation===generation&&tracked.phase==='ready'&&tracked.review?.review_id===reviewId;
  tracked.pageLoading=true;syncHubPublicationControls();showTrackedStatus('Loading the next tracked files…',true);
  const loadingFocus=document.activeElement;
  try{
    const d=await api('hub/upload/tracked/files',{review_id:reviewId,offset});
    if(!stillCurrent())return;
    if(Date.now()>=tracked.expiresAt)throw Error('That upload review expired. Review the mod again.');
    if(scope!==trackedScope())throw Error('The Hub settings changed. Review the mod again.');
    if(!d||d.ok!==true||d.review_id!==reviewId||d.offset!==offset||d.file_count!==review.file_count||
      !Array.isArray(d.files)||!d.files.every(file=>typeof file==='string')||d.files.length>200)throw Error('The tracked file list changed. Review the mod again.');
    const shown=tracked.files.length+d.files.length;
    if(shown>review.file_count||(d.files.length===0&&shown<review.file_count))throw Error('The tracked file list changed. Review the mod again.');
    let nextOffset=null;
    if(d.next_offset!=null){
      if(!Number.isSafeInteger(d.next_offset)||d.next_offset<shown||d.next_offset>review.file_count)throw Error('The tracked file list changed. Review the mod again.');
      nextOffset=d.next_offset;
    }
    if(shown===review.file_count)nextOffset=null;
    else if(nextOffset==null||nextOffset<=offset||nextOffset>=review.file_count)throw Error('The tracked file list changed. Review the mod again.');
    tracked.files.push(...d.files);tracked.nextOffset=nextOffset;tracked.pageLoading=false;syncHubPublicationControls();
    const list=$('hub-tracked-file-list');
    if(list)for(const file of d.files){const li=document.createElement('li');li.textContent=file;list.append(li);}
    renderTrackedFileProgress();
    showTrackedStatus('Review ready. Check the files and confirm your redistribution rights before uploading.');
    if(document.activeElement===loadingFocus)$('hub-tracked-file-status')?.focus();
  }catch(e){
    if(!stillCurrent())return;
    tracked.pageLoading=false;
    const detail=e?.message&&[400,409].includes(e.status)?`${e.message} Review the mod again.`:'The tracked file list could not be loaded. Review the mod again.';
    invalidateTrackedReview(detail,true);
  }
}
async function uploadTrackedMod(){
  if(state.tab!=='hub'||hubView.mode!=='publish'||tracked.phase!=='ready'||tracked.pageLoading||!trackedFilesComplete()||!$('hub-tracked-rights')?.checked||$('hub-tracked-upload').disabled)return;
  const {review}=tracked;
  if(Date.now()>=tracked.expiresAt){invalidateTrackedReview('That upload review expired. Review the mod again.');return;}
  if(!hubConfigured()||tracked.scope!==trackedScope()){
    invalidateTrackedReview('The Hub settings changed. Review the destination again before uploading.');return;
  }
  clearTimeout(tracked.timer);tracked.timer=null;
  tracked.phase='uploading';tracked.review=null;tracked.scope=null;syncHubPublicationControls();
  showTrackedStatus('Preparing and uploading the confirmed tracked package. Wait here for the result.',true);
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
function syncHubCatalogue(){
  $('hub-mods-refresh').disabled=!hubConfigured()||state.hub.loading||hubView.settingsPending;
  showProgress('hub-catalogue-busy',state.hub.loading);
  const message=state.hub.loading?'Loading the Hub catalogue…':state.hub.modsError?'The Hub catalogue could not be loaded.':hubView.catalogueLoaded?`Hub catalogue loaded: ${fmt(state.hub.mods.length)} ready packages.`:'';
  if($('hub-catalogue-status').textContent!==message)$('hub-catalogue-status').textContent=message;
}
function renderHubMods(){
  syncHubCatalogue();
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
  else if(state.hub.loading)text='';
  else if(state.hub.modsError)text='Remote mods could not be loaded.';
  else if(!state.hub.mods.length)text='No packages are ready to install. To publish a tracked mod, start in Installed mods.';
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
  const box=$('hub-mod-detail'),plan=state.hub.plan;
  const busy=state.hub.installing||!!plan?.loading;
  const preview=box.querySelector('[data-act=hub-plan]');
  if(preview)preview.disabled=busy;
  const button=box.querySelector('[data-act=hub-install]');
  if(button)button.disabled=busy||!!(plan&&String(plan.modId)===button.dataset.id&&!plan.error&&!plan.installable);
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
    notUploaded.length?`Package${notUploaded.length===1?'':'s'} not yet uploaded: ${notUploaded.join(', ')}. Upload ${notUploaded.length===1?'it':'them'} from Installed mods, then refresh the plan.`:'',
    missing.length?`Missing dependencies: ${missing.join(', ')}. Add the missing dependencies from Installed mods, then refresh the plan.`:'',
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
function clearHubDetailLoading(message=''){
  hubView.detailRequest=null;
  showProgress('hub-detail-busy',false);
  $('hub-detail-status').textContent=message;
}
async function loadHubModRecord(id){
  const m=selectedHubMod();
  if(!m||m.localised_raw||m._detailLoaded)return;
  const pending={m};hubView.detailRequest=pending;
  const current=()=>hubView.detailRequest===pending&&selectedHubMod()===m;
  showProgress('hub-detail-busy',true);
  $('hub-detail-status').textContent='Loading additional mod details…';
  try{
    const d=await api(`hub/mods/${encodeURIComponent(id)}`);
    if(!current())return;
    const rec=d.mod||d;
    if(!rec||typeof rec!=='object')throw Error();
    const box=$('hub-mod-detail');
    const keepFocus=document.activeElement&&box.contains(document.activeElement);
    state.hub.mods[state.hub.mods.indexOf(m)]=normalizeHubMod({...m,...rec,_detailLoaded:true});
    clearHubDetailLoading('Remote mod details loaded.');
    renderHubDetail();if(keepFocus)focusHubDetailTitle();
  }catch{if(current())clearHubDetailLoading('Additional mod details could not be loaded. Catalogue information is still available.');}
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
  const summary=state.hub.installing?'Installing the confirmed Hub packages…':!plan?'':plan.loading?'Loading the dependency plan…':plan.error?'Dependency plan unavailable.':plan.closed?(plan.installable?'Dependency plan closed.':'Not installable. Preview the dependency plan for details.'):plan.installable?'Dependency plan ready.':'Not installable. Review the dependency blockers below.';
  if($('hub-plan-status').textContent!==summary)$('hub-plan-status').textContent=summary;
  if(!plan||plan.closed){box.classList.add('hidden');box.innerHTML='';return;}
  box.classList.remove('hidden');
  if(plan.loading){box.innerHTML=`<div class="card"><div class="card-head"><h2>Dependency plan</h2></div>${busyProgress('hub-plan-busy','Loading the dependency plan')}</div>`;return;}
  if(plan.error){box.innerHTML=`<div class="card"><div class="card-head"><h2>Dependency plan</h2>${pill('Unavailable','bad')}</div><div class="banner banner-bad">${esc(plan.error)}</div></div>`;return;}
  const busy=state.hub.installing;
  const rows=plan.mods.map((m,i)=>[String(i+1),m.selected?pill('Selected','accent'):pill('Dependency','muted'),`<div class="cell-main">${esc(m.name)}${m.state==='reserved'?` ${pill('Not yet uploaded','warn')}`:''}</div><div class="cell-sub mono">${esc(m.slug||'—')}</div>`,esc(m.version||'—'),bytes(m.size),m.installed===true?pill('Already installed','ok'):m.installed===false?'No':'—']);
  box.innerHTML=`<div class="card"><div class="card-head"><h2>Dependency plan${plan.name?` for ${esc(plan.name)}`:''}</h2>${plan.installable?pill('Installable','ok'):pill('Not installable','bad')}</div>
  ${blockers.map(text=>banner(text,'bad')).join('')}
  ${rows.length?table(['Order','Role','Mod','Version','Size','Already installed'],rows):empty('The plan did not list any mods.')}
  <p class="muted small">${plan.installable?'Dependencies install first and the selected mod last. A mod whose package SHA-256 is already installed locally is skipped. If one step fails, the install stops and earlier completed steps are not rolled back.':`${blockers.length?'':'The Hub reports that this plan is not installable. Refresh the plan to check again. '}Nothing will be downloaded yet.`}</p>
  <div class="btn-row"><button class="btn btn-primary" data-act="hub-install" data-id="${esc(plan.modId)}"${(!plan.installable||busy)?' disabled':''}${busy?' aria-busy="true"':''}>${busy?'Installing…':'Install with dependencies'}</button><button class="btn" data-act="hub-plan-close"${busy?' disabled':''}>Close plan</button></div>
  <div id="hub-install-progress">${busy?`<div class="banner">Installing in order: ${plan.mods.map(m=>esc(m.name)).join(' → ')}. Results for each mod appear below when the install finishes.</div>${busyProgress('hub-install-busy','Installing Hub packages')}`:''}</div></div>`;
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
  renderHubDetail();renderHubPlan();renderHubInstallResult();syncHubPublicationControls();
  try{
    const r=await apiStatus('hub/install',{id:m?m.id:id});
    const data=r.data||{};
    const result=(data.result&&typeof data.result==='object')?data.result:{};
    const results=Array.isArray(data.results)?data.results:(Array.isArray(result.mods)?result.mods:[]);
    if(r.status>=200&&r.status<300&&data.ok===true&&(Array.isArray(data.results)||Array.isArray(result.mods)))state.hub.results={results,error:''};
    else {const msg=data.error||'The Hub install result could not be confirmed. Check Installed mods before retrying.';state.hub.results={results,error:msg};toast(msg,'err');}
  }catch(e){
    const message='The Hub install result could not be confirmed. Check Installed mods before retrying.';
    state.hub.results={results:[],error:message};toast(message,'err');
  }finally{
    state.hub.installing=false;
    renderHubDetail();renderHubPlan();renderHubInstallResult();syncHubPublicationControls();
    await loadInstalledShas();
    if(state.hub.plan===plan&&!state.hub.installing){
      for(const mod of plan.mods){if(mod.sha256&&state.hub.localShas.has(String(mod.sha256).toLowerCase()))mod.installed=true;}
      renderHubPlan();
    }
    if(state.hub.results&&!state.hub.results.error&&state.hub.results.results.length)toast('Hub install finished. Check the per-mod results.');
  }
}
async function loadHubMods(){
  if(state.hub.loading||hubView.settingsPending)return;
  const h=hubSettings(),generation=++hubView.listGeneration;
  const current=()=>generation===hubView.listGeneration&&h.url===hubSettings().url&&h.tokenSet===hubSettings().tokenSet;
  if(!h.url||!h.tokenSet){state.hub.mods=[];state.hub.modsError='';state.hub.loading=false;renderHubMods();renderHubDetail();renderHubPlan();return;}
  state.hub.loading=true;renderHubMods();
  try{
    const d=await api('hub/mods');
    if(!current())return;
    const raw=Array.isArray(d)?d:Array.isArray(d.mods)?d.mods:(d.mods&&Array.isArray(d.mods.mods)?d.mods.mods:[]);
    clearHubDetailLoading();
    state.hub.mods=raw.map(normalizeHubMod).filter(m=>m.state==='ready');state.hub.modsError='';hubView.catalogueLoaded=true;
  }catch(e){
    if(!current())return;
    clearHubDetailLoading();
    state.hub.mods=[];hubView.catalogueLoaded=false;state.hub.modsError=e.message||'Could not load remote mods.';
  }finally{if(current())state.hub.loading=false;}
  renderHubMods();renderHubDetail();renderHubPlan();
}
async function openHubTab(){
  renderHubMode();renderHubConnection();
  if(hubView.mode==='browse')await loadHubMods();
}
async function mutateHubSettings(payload){
  if(hubView.settingsPending||hubView.testing||state.hub.installing||tracked.phase==='uploading')return false;
  invalidateTrackedReview('Review the Hub destination again after changing connection settings.',false);
  hubView.settingsPending=true;hubView.listGeneration++;hubView.browseEpoch++;
  state.hub.loading=false;hubView.catalogueLoaded=false;clearHubDetailLoading();
  if(state.hub.plan?.loading){state.hub.plan=null;renderHubPlan();}
  syncHubPublicationControls();syncHubCatalogue();
  $('hub-test-result').textContent='Saving Hub connection settings…';
  try{
    const d=await api('settings',payload);
    if(d.config)state.cfg=d.config;
    return true;
  }catch(e){$('hub-test-result').textContent='Hub connection settings could not be saved.';throw e;}
  finally{hubView.settingsPending=false;syncHubPublicationControls();syncHubCatalogue();}
}
async function saveHub(){
  const url=val('hub-url'),token=val('hub-token');
  if(url&&!hubDestination(url))throw Error('Enter a valid HTTP or HTTPS Hub URL without credentials, query, fragment or backslash.');
  const payload={hub_url:url};
  if(token)payload.hub_token=token;
  if(!await mutateHubSettings(payload))return;
  $('hub-token').value='';
  state.hub.mods=[];state.hub.modsError='';state.hub.selectedId=null;state.hub.plan=null;state.hub.results=null;
  $('hub-test-result').textContent=url?'Hub settings saved.':'Hub URL cleared.';
  renderHubConnection();renderHubMods();renderHubDetail();renderHubPlan();renderHubInstallResult();
  toast(url?'Hub settings saved.':'Hub URL cleared.');
  if(hubConfigured()&&hubView.mode==='browse'&&state.tab==='hub')await loadHubMods();
}
async function testHubConnection(){
  if($('hub-test').disabled)return;
  hubView.testing=true;syncHubPublicationControls();
  const box=$('hub-test-result');
  box.innerHTML='<div class="banner">Testing the hub connection…</div>';
  try{
    const d=await api('hub/test',{});
    box.innerHTML=`<div class="banner banner-ok">Connected to the hub${d.version?` — version ${esc(d.version)}`:''}.</div>`;
  }catch(e){
    box.innerHTML=`<div class="banner banner-bad">${esc(e.message||'The hub connection failed.')}</div>`;
  }finally{hubView.testing=false;syncHubPublicationControls();}
}
async function forgetHubToken(){
  if(!confirm('Forget the stored hub token? The hub URL stays saved, but you must enter the token again to use the hub.'))return;
  if(!await mutateHubSettings({hub_token_clear:true}))return;
  $('hub-token').value='';
  state.hub.mods=[];state.hub.modsError='';state.hub.selectedId=null;state.hub.plan=null;state.hub.results=null;
  $('hub-test-result').textContent='Stored Hub token removed.';
  renderHubConnection();renderHubMods();renderHubDetail();renderHubPlan();renderHubInstallResult();
  toast('Stored hub token removed.');
}
async function hubAction(a,id){
  if(state.tab!=='hub'||hubView.mode!=='browse'||state.hub.installing||hubView.settingsPending)return;
  if(a==='hub-mod'){
    if(hubView.detailRequest?.m===selectedHubMod()&&String(state.hub.selectedId)===String(id))return;
    clearHubDetailLoading();
    state.hub.selectedId=id;state.hub.plan=null;state.hub.results=null;
    markHubModSelection();renderHubDetail();renderHubPlan();renderHubInstallResult();focusHubDetailTitle();
    void loadHubModRecord(id);
  }
  if(a==='hub-plan'){if(state.hub.plan?.loading)return;state.hub.results=null;renderHubInstallResult();await loadHubPlan(id);}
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
 ${p.needs_run?banner('Only run an installer you trust. Use the vendor’s normal prompts for your serial: the manager cannot fill in a vendor installer automatically. If you need a key, select it and use Copy selected vendor key before starting the installer. Paste it yourself when prompted. Changes to existing files, registry entries, and files outside the game tree cannot be undone by this manager.'):''}
 <div class="grid-2 preview-meta"><label class="field">Name<input id="p-name" value="${esc(m.name)}"></label><label class="field">Version<input id="p-version" value="${esc(u?.version||p.detected.version||m.version)}"></label>
 <label class="field">Provider<input id="p-provider" value="${esc(m.provider)}"></label><label class="field">Product<input id="p-product" value="${esc(m.product)}"></label>
 <label class="field">Category<select id="p-category">${['freeware','payware'].map(c=>`<option ${c===m.category?'selected':''}>${c}</option>`).join('')}</select></label>
 <label class="field">Existing local key<select id="p-key"><option value="">None</option>${state.keys.map(k=>`<option value="${esc(k.id)}" ${(state.linkKeyId!=null?String(k.id)===String(state.linkKeyId):u&&k.id===m.key_id)?'selected':''}>${esc(k.label)}</option>`).join('')}</select></label></div>
 ${p.needs_run?'<div class="key-copy-row"><button class="btn" id="install-preview-copy-key" type="button" aria-describedby="install-preview-copy-key-hint" disabled>Copy selected vendor key</button><span id="install-preview-copy-key-hint" class="muted small">Select a stored vendor key first.</span></div>':''}
 <label class="field">Notes<textarea id="p-notes" rows="2">${esc(m.notes||'')}</textarea></label>
 <label class="check"><input id="p-license" type="checkbox" ${(p.license_required||m.license_required)?'checked':''}> Requires a vendor key</label>
 ${p.readme?`<details open><summary>${esc(p.readme_name||'Readme')}</summary><pre class="readme-box">${esc(p.readme)}</pre></details>`:''}
 ${p.docs?.filter(d=>d.binary).length?`<p>Open these documents from the original package: ${p.docs.filter(d=>d.binary).map(d=>esc(d.path)).join(', ')}</p>`:''}
 ${p.needs_run?'':`<label class="check"><input id="p-overwrite" type="checkbox" ${!activeInstallItem()&&state.cfg?.settings.overwrite_on_install==='1'?'checked':''}> Replace conflicting unowned files (with backups)</label>${table(['Source','Destination','Size','Current file'],p.files.slice(0,1200).map(f=>[esc(f.source),esc(f.target),bytes(f.size),f.conflict.blocked?pill('Blocked destination','bad'):f.conflict.exists?pill(f.conflict.owner||'Existing','warn'):'—']))}${p.files.length>1200?`<p>First 1,200 of ${fmt(p.files.length)} mapped files.</p>`:''}${p.excluded?.length?`<details><summary>${p.excluded.length} excluded files</summary>${table(['Name','Reason'],p.excluded.slice(0,150).map(f=>[esc(f.source),esc(f.reason)]))}</details>`:''}`}
 <div class="btn-row">${p.file_count||p.needs_run?btn(p.needs_run?'Run trusted installer':u?'Apply update':'Install','commit',''):''}${btn('Discard preview','cancel','')}</div></div>`;
 if(p.needs_run){
   $('p-key').addEventListener('change',syncInstallKeyCopy);
   $('install-preview-copy-key').addEventListener('click',()=>void copyInstallKey(true));
   syncInstallKeyCopy();
 }
}
/* Local install state is shared by single-file and queued installs. A queue item
   stores only its path and result, never its form options or credentials. */
const install={queue:[],index:0,source:'',generation:0,binding:null,previewing:false,committing:false,browsing:false,copying:false,runningVendor:false,previewGeneration:null,waitingKey:false,cancelRequested:false,notice:'',queueRender:'',discarding:Promise.resolve(),undiscarded:new Set(),seenTokens:new Set(),unverifiedSources:new Set()};
function selectedInstallKey(inPreview){
 if(inPreview&&!state.plan?.needs_run)return null;
 const selected=selectValue($(inPreview?'p-key':'install-key-select'));
 const key=state.keys.find(k=>selected===(inPreview?String(k.id):`k:${k.id}`));
 return key?.id??null;
}
function syncInstallKeyCopy(){
 const commit=$('install-plan').querySelector('[data-act=commit]');
 if(commit&&state.plan?.needs_run)commit.disabled=install.copying;
 for(const [id,inPreview] of [['install-copy-key',false],['install-preview-copy-key',true]]){
   const button=$(id);if(!button)continue;
   const keyId=selectedInstallKey(inPreview);
   button.disabled=keyId==null||install.copying||install.browsing||install.previewing||install.committing;
   const hint=install.runningVendor?'Copy the key before starting the vendor installer.':keyId==null?'Select a stored vendor key first.':install.copying?'Copying the selected key…':install.previewing||install.browsing?'Wait for the current package operation to finish.':'Paste it yourself when the vendor installer asks.';
   if($(`${id}-hint`).textContent!==hint)$(`${id}-hint`).textContent=hint;
 }
}
async function copyInstallKey(inPreview){
 const button=$(inPreview?'install-preview-copy-key':'install-copy-key'),keyId=selectedInstallKey(inPreview),generation=install.generation;
 if(state.tab!=='install'||!button||button.disabled||install.copying||install.browsing||install.previewing||install.committing||keyId==null)return;
 install.copying=true;syncInstallKeyCopy();
 const current=()=>state.tab==='install'&&button.isConnected&&generation===install.generation&&selectedInstallKey(inPreview)===keyId&&!install.browsing&&!install.previewing&&!install.committing;
 try{await copyKey(keyId,current);}catch{toast('Could not copy the selected vendor key.','err');}
 finally{install.copying=false;syncInstallKeyCopy();}
}
function activeInstallItem(){return install.queue[install.index]||null;}
function canRetryInstallItem(item){return item?.status==='failed'||item?.status==='expired';}
function setInstallSource(source){install.source=source;$('install-source').value=source;}
function clearInstallOptions(){
 for(const id of ['install-password','install-target','install-wrapper'])$(id).value='';
 setSelectValue($('install-encoding'),'');setSelectValue($('install-key-select'),'');state.linkKeyId=null;showInstallKeyError('');syncInstallKeyCopy();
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
 const previewBusy=install.previewing&&install.previewGeneration===install.generation&&!install.waitingKey;
 showProgress('install-operation-busy',install.committing||previewBusy,install.runningVendor?'Waiting for the confirmed vendor installer':install.committing?'Installing the confirmed package':'Building a package preview');
 syncInstallKeyCopy();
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
 $('install-result').classList.add('hidden');$('install-progress').textContent='';syncInstallControls();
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
 }
 syncInstallControls();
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
 install.previewing=true;install.previewGeneration=generation;install.notice='';if(item)item.status='ready';syncInstallControls();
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
       install.waitingKey=true;syncInstallControls();
       $('install-progress').textContent='Waiting for a vendor key.';
       const k=await askKey(e.message);
       install.waitingKey=false;
       if(!current())return;
       if(!k)throw Error('Key entry cancelled. No files were installed.');
       keyId=k.key_id??null;
       setSelectValue($('install-key-select'),keyId!=null?`k:${keyId}`:'');
       signature=installFormSignature();syncInstallControls();
       $('install-progress').textContent='Reading the package and building a preview…';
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
   install.previewing=false;install.waitingKey=false;install.previewGeneration=null;
   if(!current()&&/^(Reading|Waiting for a vendor key)/.test($('install-progress').textContent))$('install-progress').textContent='';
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
   invalidateInstallPreview();state.update=null;clearInstallOptions();renderPlan();syncInstallControls();
   $('install-progress').textContent='This preview was discarded. No files were installed from it.';
   if(item){item.status='ready';install.notice='';syncInstallControls();focusInstallQueue();}
   else $('install-analyze').focus();
   return;
 }
 const p=state.plan,u=state.update,binding=install.binding;
 if(a!=='commit'||!p||!binding||install.previewing||(p.needs_run&&install.copying))return;
 if(binding.generation!==install.generation||binding.signature!==installFormSignature()||val('install-password')){
   installOptionsChanged();return;
 }
 if(p.needs_run&&!confirm('Launch this vendor program on this computer? Only proceed if you trust the file.'))return;
 const body={token:p.token,name:val('p-name'),provider:val('p-provider'),product:val('p-product'),version:val('p-version'),category:val('p-category'),notes:val('p-notes'),license_required:$('p-license').checked,key_id:Number(selectValue($('p-key')))||null,overwrite:!!$('p-overwrite')?.checked,run_confirmed:p.needs_run,update_mod_id:u?.mod.id};
 // Consume the browser's confirmation synchronously, before the network call.
 const source=install.source;
 install.runningVendor=!!p.needs_run;
 install.committing=true;install.binding=null;state.plan=null;state.update=null;clearInstallOptions();
 renderPlan();syncInstallControls();
 $('install-result').classList.add('hidden');$('install-result').replaceChildren();
 $('install-progress').textContent=p.needs_run?'Waiting for the confirmed vendor installer. Paste the key yourself if prompted.':'Installing the confirmed package…';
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
 install.committing=false;install.runningVendor=false;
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
function renderRoutes(){
  const matches=search(state.routes,'routes-search',['name','route_id']);
  const emptyEl=$('routes-empty');
  if(state.routes.length)emptyEl.textContent='No routes match this search.';
  else emptyEl.innerHTML=rootWarning()||'No route scans yet. Use the Scanner tab, or import a TscRouteScanner state.json in Settings.';
  rows('routes-body','routes-empty',matches,r=>{
    const selected=state.selectedRoute===r.route_id;
    const flags=[r.missing_count?pill('Missing','bad'):'',r.unknown_count?pill('Unknown evidence','warn'):''].filter(Boolean).join(' ');
    return `<tr${selected?' class="selected"':''}><td><button type="button" class="btn btn-small route-cell" data-act="route" data-id="${esc(r.route_id)}"${selected?' aria-current="true"':''}>${esc(r.name)}</button><div class="cell-sub mono">${esc(r.route_id)}</div></td><td>${fmt(r.scans?.length)}</td><td>${fmt(r.asset_count)}</td><td>${fmt(r.missing_count)}</td><td>${flags||(r.asset_count?pill('No missing found','ok'):pill('No asset evidence'))}</td></tr>`;
  });
}
let scanInProgress=false,scanRoutesLoading=false,scanRootValid=false,scanRoutesRequest=0;
let savedScanRevision=0;
const SCAN_MAX_WAIT_MS=35*60*1000,SCAN_POLL_MS=600,SCAN_REQUEST_TIMEOUT_MS=30000,SCAN_CANCEL_REQUEST_TIMEOUT_MS=15000,SCAN_CANCEL_CONFIRM_MS=2*60*1000;
const SCAN_TERMINAL=new Set(['done','partial','cancelled','timeout','error']);
// The job id is kept after polling stops so the operator can cancel or check the same job.
const scanState={generation:0,jobId:'',watching:false,cancelRequested:false,terminal:''};
const scanJobActive=()=>!!scanState.jobId&&!scanState.terminal;
function syncScanStart(){
  const active=scanJobActive();
  $('scan-start').disabled=scanInProgress||scanRoutesLoading||!scanRootValid||active;
  const cancel=$('scan-cancel');
  if(cancel){
    cancel.classList.toggle('hidden',!active);
    cancel.disabled=!active||scanState.cancelRequested;
    cancel.textContent=scanState.cancelRequested?'Cancelling scan…':'Cancel scan';
    if(scanState.cancelRequested)cancel.setAttribute('aria-busy','true');else cancel.removeAttribute('aria-busy');
  }
  const check=$('scan-check'),showCheck=active&&!scanState.watching&&!scanInProgress;
  if(check){check.classList.toggle('hidden',!showCheck);check.disabled=!showCheck||scanState.cancelRequested;}
}
async function loadScanner(){
  const request=++scanRoutesRequest;
  scanRoutesLoading=true;syncScanStart();
  try{
    const d=await api('scanner/routes');
    if(request!==scanRoutesRequest)return;
    state.scanRoutes=d.routes||[];
    const pillEl=$('scanner-root-pill'),st=d.root_status||{};
    scanRootValid=!!st.valid;
    pillEl.className=`pill pill-${st.valid?'ok':'warn'}`;
    pillEl.textContent=st.valid?`RailWorks: ${String(st.path).split(/[\\/]/).filter(Boolean).pop()||'ready'}`:'RailWorks not valid';
    pillEl.title=(st.message||'')+(st.valid?`\nserz.exe: ${d.serz_available?'found':'not found'}`:'');
    $('scan-root-warning').innerHTML=st.valid?'':banner(st.message||'Set a valid RailWorks folder in Settings.');
    renderScanRoutes();
  }catch(e){if(request===scanRoutesRequest)throw e;}
  finally{if(request===scanRoutesRequest){scanRoutesLoading=false;syncScanStart();}}
}
function renderScanRoutes(){rows('scanner-routes-body','scanner-routes-empty',state.scanRoutes,r=>`<tr><td><input type="checkbox" class="scan-route-check" value="${esc(r.route_id)}" checked></td><td>${esc(r.name)}</td><td class="mono">${esc(r.route_id)}</td><td class="num">${fmt(r.scenarios)}</td><td>${r.last_scan?esc(r.last_scan):'Never'}${r.scanned?' '+pill('scanned','ok'):''}</td></tr>`);}
function scanCheck(all){document.querySelectorAll('.scan-route-check').forEach(x=>x.checked=all);}
function renderScanProgress(progress={}){
  const bar=$('scan-progress-bar'),{current,total,label}=progress;
  const measured=Number.isInteger(total)&&total>0&&Number.isInteger(current)&&current>=0&&current<=total;
  if(measured){bar.setAttribute('max',String(total));bar.setAttribute('value',String(current));}
  else{bar.removeAttribute('value');bar.removeAttribute('max');}
  const message=`${label||'Scanning RailWorks…'}${measured?` (${current} of ${total})`:''}`;
  if($('scan-progress-label').textContent!==message)$('scan-progress-label').textContent=message;
}
function scanWarnings(result){
  const warnings=result.warnings||[],count=result.warning_count??warnings.length;
  if(!warnings.length)return '';
  return `<details><summary>Warnings (${fmt(count)}${count>warnings.length?`, showing first ${fmt(warnings.length)}`:''})</summary><pre class="readme-box">${esc(warnings.join('\n'))}</pre></details>`;
}
function refreshSavedScanViews(){
  // Reads started before the terminal result may still contain the previous snapshot.
  const revision=++savedScanRevision;
  const tasks=[refresh(),loadScanner()];
  if(state.tab==='routes')tasks.push(loadRoutes());
  if(state.tab==='missing')tasks.push(loadMissing());
  if(state.tab==='mods')tasks.push(loadMods());
  void Promise.allSettled(tasks).then(updates=>{
    if(revision===savedScanRevision&&updates.some(update=>update.status==='rejected'))toast('Saved scans could not be refreshed in every view. Try Refresh.','err');
  });
}
async function scannerRequest(path,body,method=body===undefined?'GET':'POST',timeoutMs=SCAN_REQUEST_TIMEOUT_MS){
  // Per-request bound: a hung fetch is aborted instead of blocking the scan forever.
  const controller=typeof AbortController==='function'?new AbortController():null;
  const started=Date.now();let timer=null;
  const arm=()=>{if(!controller)return;const left=timeoutMs-(Date.now()-started);if(left<=0){controller.abort();return;}timer=setTimeout(arm,Math.min(left,250));};
  if(controller)timer=setTimeout(arm,Math.min(timeoutMs,250));
  try{return await api(path,body,method,controller?controller.signal:undefined);}
  catch(e){if(controller&&controller.signal.aborted)throw Error(`The scanner did not respond within ${Math.round(timeoutMs/1000)}s.`);throw e;}
  finally{if(timer)clearTimeout(timer);}
}
function renderScanTerminal(job){
  const state=job.state,r=job.result;
  if(state==='error'||state==='cancelled'||state==='timeout'){
    const labels={error:'Scan failed.',cancelled:'Scan cancelled.',timeout:'Scan timed out.'};
    const fallback={error:'The scan failed.',cancelled:'The scan was cancelled.',timeout:'The scan hit its time limit and was stopped.'};
    $('scan-progress-label').textContent=labels[state];
    showProgress('scan-progress-bar',false);
    $('scan-result').innerHTML=banner(job.error||fallback[state],state==='cancelled'?'warn':'bad');
    if(state!=='error')refreshSavedScanViews();
    return state;
  }
  const partial=state==='partial'||(state==='done'&&r?.partial===true);
  if(partial)renderScanProgress({label:'Scan incomplete'});else renderScanProgress(job.progress||{});
  if(!$('scan-progress-bar').hasAttribute('value'))showProgress('scan-progress-bar',false);
  const result=partial
    ?banner(`Scan incomplete: ${evidenceCount(r.saved_routes,'route')} saved, ${evidenceCount(r.skipped_routes,'route')} skipped. For skipped routes, previously saved evidence was kept where available and was not rechecked.${r.warning_count?` ${evidenceCount(r.warning_count,'warning')}.`:''}`)
    :banner(`Scan complete: ${r.routes} route(s), ${r.scenarios} scenario(s), ${fmt(r.files)} files, ${fmt(r.references)} references${r.warning_count?`, ${r.warning_count} warning(s)`:''}.`,'ok');
  $('scan-result').innerHTML=result+scanWarnings(r||{});
  refreshSavedScanViews();
  return state;
}
function endScanJob(job){
  scanState.terminal=job&&job.state?job.state:'lost';
  scanState.watching=false;scanState.cancelRequested=false;
  scanState.generation++;
  if(job&&SCAN_TERMINAL.has(job.state))renderScanTerminal(job);
  syncScanStart();
}
function loseScanJob(message){
  scanState.terminal='lost';scanState.watching=false;scanState.cancelRequested=false;
  scanState.generation++;
  showProgress('scan-progress-bar',false);
  $('scan-progress-label').textContent='Scan job no longer available.';
  $('scan-result').innerHTML=banner(`${message||'The scan job is no longer available on the server.'} Check saved scans before starting another scan.`,'bad');
  syncScanStart();
}
function scanWaitExpired(jobId,confirming){
  scanState.watching=false;scanState.cancelRequested=false;
  showProgress('scan-progress-bar',false);
  if(confirming){
    $('scan-progress-label').textContent='Cancellation not confirmed.';
    $('scan-result').innerHTML=banner(`The scanner did not confirm the cancellation of job ${jobId} within ${Math.round(SCAN_CANCEL_CONFIRM_MS/60000)} minutes. Job ${jobId} may still be running on the server. Use Cancel scan to try again, or Check scan status later.`,'warn');
  }else{
    $('scan-progress-label').textContent='Scan still running.';
    $('scan-result').innerHTML=banner(`The scan is still running after ${Math.round(SCAN_MAX_WAIT_MS/60000)} minutes, so the manager stopped waiting. Nothing was cancelled: job ${jobId} may still be running on the server. Use Cancel scan to stop it, then check Saved scans before starting another scan.`,'warn');
  }
  syncScanStart();
}
async function watchScanJob(mode='watch'){
  const jobId=scanState.jobId,generation=scanState.generation;
  const confirming=mode==='confirm';
  const deadline=Date.now()+(confirming?SCAN_CANCEL_CONFIRM_MS:SCAN_MAX_WAIT_MS);
  scanState.watching=true;syncScanStart();
  let lastLabel='';
  try{
    for(;;){
      if(generation!==scanState.generation||jobId!==scanState.jobId)return;
      if(Date.now()>=deadline){scanWaitExpired(jobId,confirming||scanState.cancelRequested);return;}
      let job;
      try{
        ({job}=await scannerRequest(`scanner/jobs/${jobId}`,undefined,'GET',Math.max(1000,Math.min(SCAN_REQUEST_TIMEOUT_MS,deadline-Date.now()))));
      }catch(e){
        if(generation!==scanState.generation||jobId!==scanState.jobId)return;
        if(e.status===404){loseScanJob(e.message);return;}
        $('scan-progress-label').textContent=`Scanner not responding. ${e.message}${scanState.cancelRequested?' Still waiting to confirm cancellation.':''}`;
        await new Promise(res=>setTimeout(res,Math.min(SCAN_POLL_MS*2,Math.max(0,deadline-Date.now()))));
        continue;
      }
      if(generation!==scanState.generation||jobId!==scanState.jobId)return;
      if(SCAN_TERMINAL.has(job.state)){endScanJob(job);return;}
      if(scanState.cancelRequested){
        renderScanProgress({label:'Cancellation requested; waiting for the scanner to confirm…'});
      }else{
        const pr=job.progress||{};
        renderScanProgress(pr);
        if(pr.label&&pr.label!==lastLabel){lastLabel=pr.label;$('scan-log').textContent+=pr.label+'\n';$('scan-log').scrollTop=$('scan-log').scrollHeight;}
      }
      await new Promise(res=>setTimeout(res,Math.min(SCAN_POLL_MS,Math.max(0,deadline-Date.now()))));
    }
  }finally{
    if(generation===scanState.generation){scanState.watching=false;syncScanStart();}
  }
}
async function cancelScan(){
  if(!scanJobActive()||scanState.cancelRequested)return;
  const jobId=scanState.jobId,generation=scanState.generation;
  scanState.cancelRequested=true;syncScanStart();
  renderScanProgress({label:'Requesting cancellation…'});
  let job=null,error=null;
  try{({job}=await scannerRequest(`scanner/jobs/${jobId}/cancel`,{},'POST',SCAN_CANCEL_REQUEST_TIMEOUT_MS));}
  catch(e){error=e;}
  if(generation!==scanState.generation||jobId!==scanState.jobId)return;
  if(error){
    scanState.cancelRequested=false;syncScanStart();
    $('scan-progress-label').textContent='Cancellation request failed.';
    $('scan-result').innerHTML=banner(`Cancellation could not be confirmed: ${error.message} The scan may still be running.`,'bad');
    return;
  }
  if(job&&SCAN_TERMINAL.has(job.state)){endScanJob(job);return;}
  if(!scanState.watching){void watchScanJob('confirm');return;}
  renderScanProgress({label:'Cancellation requested; waiting for the scanner to confirm…'});
  syncScanStart();
}
function checkScan(){
  if(!scanJobActive()||scanState.watching)return;
  scanState.cancelRequested=false;syncScanStart();
  renderScanProgress({label:'Checking scan status…'});
  void watchScanJob('watch');
}
async function startScan(){
  if(scanInProgress||$('scan-start').disabled)return;
  const ids=[...document.querySelectorAll('.scan-route-check:checked')].map(x=>x.value);
  if(!ids.length)throw Error('Select at least one route to scan.');
  scanInProgress=true;
  scanState.generation++;scanState.jobId='';scanState.terminal='';scanState.cancelRequested=false;scanState.watching=false;
  syncScanStart();
  $('scan-progress').classList.remove('hidden');showProgress('scan-progress-bar',true);
  $('scan-log-wrap').classList.remove('hidden');$('scan-log').textContent='';$('scan-result').replaceChildren();
  renderScanProgress({label:'Starting scanner…'});
  let jobStarted=false;
  try{
    const d=await scannerRequest('scanner/run',{route_ids:ids,include_scenarios:$('scan-include-scenarios').checked});
    jobStarted=true;
    if(!d.job_id)throw Error('The scanner did not return a job id.');
    scanState.jobId=String(d.job_id);
    syncScanStart();
    await watchScanJob('watch');
  }catch(e){
    showProgress('scan-progress-bar',false);
    $('scan-progress-label').textContent='Scan progress unavailable.';
    $('scan-result').innerHTML=banner(jobStarted?'The scan outcome could not be confirmed. Check saved scans before trying again.':e.message,'bad');
  }finally{scanInProgress=false;syncScanStart();}
}

const evidenceKinds={
  owned:['Owned / verified','ok','Present; one exact active tracked owner.'],
  ambiguous:['Ambiguous ownership','warn','Present; more than one exact active tracked owner.'],
  unmanaged:['Unmanaged files','muted','Present; no exact active tracked owner was established.'],
  missing:['Missing assets','bad','Not found in loose files or known .ap archives, whether tracked or not.'],
  unknown:['Unknown evidence','warn','Presence could not be verified; this is not counted as missing.'],
};
const routeView={listTask:null,listRevision:-1,detail:null,request:0,groups:[]};
const missingView={task:null,listRevision:-1,lookup:0,lookupBusy:false,expanded:false,matches:[]};
const routeFilters=['route-owner-filter','route-state-filter','route-scenario-filter'];
const missingFilters=['missing-route-filter','missing-owner-filter','missing-scenario-filter'];
const evidenceCount=(n,label)=>`${fmt(n)} ${label}${n===1?'':'s'}`;
const hasOwner=(item,id)=>(item.owner_mod_ids||[]).some(owner=>String(owner)===id);
const ownerNames=item=>Array.isArray(item.owner_mod_names)?item.owner_mod_names:[];
const scopeType=s=>s.scope_type||(s.aggregate?'aggregate':s.scenario_id?'scenario':'unknown');
const evidenceScopeKey=s=>JSON.stringify([s.route_id||'',scopeType(s),s.scenario_id||'']);
function scanScopeLabel(s){
  switch(scopeType(s)){
    case 'route':return 'Route scan';
    case 'scenario':return String(s.scope_name||s.scenario_id||'Scenario unknown').replace(/^Scenario:\s*/i,'');
    case 'aggregate':return 'All scenarios (scenario unknown)';
    case 'unknown_scenario':return 'Scenario unknown';
    default:return 'Unknown scan scope';
  }
}
function exactScopeLabel(s){
  if(!s.scope_type&&!s.aggregate&&!s.scenario_id&&s.scope_name)return `Saved label: ${s.scope_name}`;
  if(scopeType(s)==='scenario'&&s.scenario_id&&scanScopeLabel(s)!==s.scenario_id)return `${scanScopeLabel(s)} (${s.scenario_id})`;
  return scanScopeLabel(s);
}
function selectOptions(id,placeholder,options,selected=val(id)){
  $(id).innerHTML=`<option value=""${options.some(([value])=>String(value)===selected)?'':' selected'}>${esc(placeholder)}</option>`+options.map(([value,label])=>`<option value="${esc(value)}"${String(value)===selected?' selected':''}>${esc(label)}</option>`).join('');
}
function ownerOptions(items){
  const owners=new Map();
  for(const item of items)(item.owner_mod_ids||[]).forEach((id,i)=>{
    const label=ownerNames(item)[i];
    if(label)owners.set(String(id),label);
  });
  return [...owners].sort(([idA,a],[idB,b])=>a.localeCompare(b)||idA.localeCompare(idB));
}
function scopeOptions(scopes,showRoute=false){
  return [...new Map(scopes.filter(s=>s.route_id).map(s=>[evidenceScopeKey(s),showRoute?`${s.route_name||s.route_id} / ${scanScopeLabel(s)}`:scanScopeLabel(s)]))].sort((a,b)=>a[1].localeCompare(b[1])||a[0].localeCompare(b[0]));
}
function loadRoutes(){
  const revision=savedScanRevision;
  if(routeView.listTask&&routeView.listRevision===revision)return routeView.listTask;
  routeView.listRevision=revision;
  const refresh=$('routes-refresh'),selector=$('route-select'),message=$('routes-load-status');
  refresh.disabled=true;selector.disabled=true;message.textContent='Loading saved routes…';
  showProgress('routes-load-busy',true);
  routeView.listTask=(async()=>{
    try{
      const d=await api('routes');
      if(revision!==savedScanRevision)return;
      state.routes=d.routes||[];
      if(!state.routes.some(r=>r.route_id===state.selectedRoute))resetRouteDetail();
      selectOptions('route-select','Select a route',state.routes.map(r=>[r.route_id,r.name||r.route_id]),state.selectedRoute);
      renderRoutes();message.textContent=state.routes.length?`${evidenceCount(state.routes.length,'route')} loaded.`:'No saved routes to show.';
      if(state.selectedRoute&&state.tab==='routes')void openRoute(state.selectedRoute,true);
    }catch{
      if(revision===savedScanRevision)message.textContent='Saved routes could not be loaded. Try Refresh.';
    }finally{
      if(revision===routeView.listRevision){
        routeView.listTask=null;refresh.disabled=false;selector.disabled=!state.routes.length;
        showProgress('routes-load-busy',false);
      }
    }
  })();
  return routeView.listTask;
}
function markSelectedRoute(){
  for(const button of $('routes-body').querySelectorAll('[data-act=route]')){
    const selected=button.dataset.id===state.selectedRoute;
    button.closest('tr').classList.toggle('selected',selected);
    if(selected)button.setAttribute('aria-current','true');else button.removeAttribute('aria-current');
  }
  if(val('route-select')!==state.selectedRoute)$('route-select').value=state.selectedRoute;
}
function resetRouteDetail(){
  routeView.request++;routeView.detail=null;routeView.groups=[];state.selectedRoute='';
  const target=$('route-detail');target.innerHTML=empty('Select a route to see its asset evidence and dependent scopes.');
  target.removeAttribute('aria-busy');$('route-detail-filters').classList.add('hidden');
  $('route-detail-status').textContent='';showProgress('route-detail-busy',false);
  markSelectedRoute();
}
async function openRoute(id,force=false){
  if(state.tab!=='routes'||(!force&&id===state.selectedRoute&&
    (routeView.detail||$('route-detail').getAttribute('aria-busy')==='true')))return;
  if(!id){resetRouteDetail();return;}
  const request=++routeView.request,target=$('route-detail'),message=$('route-detail-status');
  const current=()=>state.tab==='routes'&&request===routeView.request;
  if(target.contains(document.activeElement))message.focus();
  state.selectedRoute=id;routeView.detail=null;routeView.groups=[];markSelectedRoute();
  $('route-detail-filters').classList.add('hidden');target.replaceChildren();target.setAttribute('aria-busy','true');
  const name=state.routes.find(r=>r.route_id===id)?.name||id;
  message.textContent=`Loading evidence for ${name}…`;showProgress('route-detail-busy',true);
  try{
    const detail=await api(`routes/${encodeURIComponent(id)}`);
    if(!current())return;
    routeView.detail=detail;
    const groups=detail.asset_groups||[],groupRows=groups.flatMap(group=>group.rows||[]),preserve=force?undefined:'';
    selectOptions('route-owner-filter','Any owner',ownerOptions(groups),preserve);
    selectOptions('route-state-filter','All states',Object.entries(evidenceKinds).map(([key,[label]])=>[key,label]),preserve);
    selectOptions('route-scenario-filter','All scopes',scopeOptions([...groupRows,...(detail.dependent_scopes||[])]),preserve);
    $('route-detail-filters').classList.toggle('hidden',!groups.length);
    renderRouteEvidence();message.textContent=`Route evidence loaded for ${detail.name||name}.`;
  }catch{
    if(current()){
      message.textContent='Route evidence could not be loaded. Select the route again or try Refresh.';
      target.innerHTML=`<button type="button" class="btn" data-act="route-retry">Retry route details</button>`;
    }
  }finally{
    if(current()){target.removeAttribute('aria-busy');showProgress('route-detail-busy',false);}
  }
}
function renderRouteEvidence(){
  const route=routeView.detail;
  if(!route)return;
  const target=$('route-detail'),[owner,kind,scope]=routeFilters.map(val),filtered=!!(owner||kind||scope);
  const title=`<h3>${esc(route.name||route.route_id)}</h3><p>${fmt(route.missing_count)} missing · ${route.unknown_count==null?'unknown count unavailable':`${fmt(route.unknown_count)} unknown`} · ${evidenceCount(route.asset_count,'unique reference')}</p>`;
  if(!Array.isArray(route.asset_groups)){
    routeView.groups=route.rows?.length?[route.rows]:[];
    target.innerHTML=title+empty('Grouped evidence is unavailable. Older scan rows do not establish verified ownership.')+
      (routeView.groups.length?routeDetailsControl('saved rows',0):'');
    return;
  }
  const relevant=new Map();
  const groups=route.asset_groups.flatMap(group=>{
    if(kind&&group.kind!==kind)return [];
    const items=(group.rows||[]).filter(row=>(!owner||hasOwner(row,owner))&&(!scope||evidenceScopeKey(row)===scope));
    if(!items.length)return [];
    const groupScopes=new Set(),assets=new Set();
    for(const row of items){
      const path=String(row.asset_path).toLowerCase().replace(/\\/g,'/');assets.add(path);
      if(!(row.owner_mod_ids||[]).length)continue;
      const key=evidenceScopeKey(row);groupScopes.add(key);
      if(!relevant.has(key))relevant.set(key,{assets:new Set(),owners:new Map()});
      const fact=relevant.get(key);fact.assets.add(path);
      (row.owner_mod_ids||[]).forEach((id,i)=>fact.owners.set(String(id),ownerNames(row)[i]));
    }
    return [{...group,rows:items,asset_count:filtered?assets.size:group.asset_count,
      dependent_count:filtered?groupScopes.size:group.dependent_count}];
  });
  routeView.groups=groups.map(group=>group.rows);
  const facts=(route.dependent_scopes||[]).flatMap(fact=>{
    if(!filtered)return [fact];
    const match=relevant.get(evidenceScopeKey(fact));
    return match?[{...fact,asset_count:match.assets.size,owner_mod_names:[...match.owners.values()].filter(Boolean)}]:[];
  });
  const summary=groups.map((group,i)=>{
    const [label,tone,description]=evidenceKinds[group.kind]||evidenceKinds.unknown;
    const name=group.kind==='owned'?(group.label||label):label;
    const owners=group.kind==='ambiguous'?`<p>${esc(ownerNames(group).join(', '))}</p>`:'';
    return `<section class="evidence-group"><h4>${esc(name)}${name!==label?' '+pill(label,tone):''}</h4>${owners}
      <p class="muted small">${esc(description)}</p><p>${evidenceCount(group.asset_count,'asset')} · ${evidenceCount(group.route_count,'route')} · ${evidenceCount(group.dependent_count,'dependent scope')}</p>
      ${routeDetailsControl(name,i)}</section>`;
  }).join('');
  const dependent=`<h4>Dependent scopes</h4><p class="muted small">These route or scenario scans reference assets with exact tracked owners. A tracked reference can still be missing.</p>`+
    (facts.length?table(['Route','Scenario / scope','Exact tracked owners','Assets'],facts.map(fact=>[esc(fact.route_name||fact.route_id),esc(scanScopeLabel(fact)),esc(ownerNames(fact).join(', ')||'—'),fmt(fact.asset_count)])):
      empty(filtered?'No dependent scopes match these filters.':'No exact dependents were established in the saved scans.'));
  target.innerHTML=title+(summary||empty(filtered?'No asset groups match these filters. Try a different owner, state or scope.':'No asset evidence was recorded for this route.'))+dependent;
  if(filtered)$('route-detail-status').textContent=`${evidenceCount(groups.length,'asset group')} match the filters.`;
  else $('route-detail-status').textContent=`Route evidence loaded for ${route.name||route.route_id}.`;
}
function routeDetailsControl(name,i){
  return `<button class="btn btn-small" type="button" data-act="evidence-details" data-id="${i}" aria-expanded="false" aria-controls="route-exact-${i}" aria-label="Details: ${esc(name)}">Details</button><div id="route-exact-${i}" class="evidence-exact hidden"></div>`;
}
function showExactRouteRows(button,i){
  const box=$(`route-exact-${i}`),items=routeView.groups[i];
  if(!box||!items)return;
  const expand=button.getAttribute('aria-expanded')!=='true';
  button.setAttribute('aria-expanded',String(expand));box.classList.toggle('hidden',!expand);
  if(!expand){box.replaceChildren();return;}
  box.innerHTML=table(['Asset path','Scenario / scope','Evidence state','Presence evidence','Exact tracked evidence'],items.map(row=>{
    const [label,tone]=evidenceKinds[row.evidence_state]||evidenceKinds.unknown;
    const proof=(row.owner_evidence||[]).map(f=>`<div>${esc(f.mod_name)} — ${f.match_kind==='archive_member'?'Archive member':f.match_kind==='reference_path'?'Exact path':'Tracked match'}: <span class="mono">${esc(f.matched_path)}</span></div>`).join('');
    const presence=row.presence_evidence;
    const found=[presence?.loose?'Loose file':'',...(presence?.archives||[]).map(path=>`<span class="mono">${esc(path)}</span>`)].filter(Boolean).join('<br>');
    const owners=ownerNames(row).join(', ')||(!row.evidence_state&&row.owner_mod_name?`Saved label (not verified): ${row.owner_mod_name}`:'—');
    return [`<span class="mono">${esc(row.asset_path)}</span>`,esc(exactScopeLabel(row)),
      row.evidence_state?pill(label,tone):status(row.state||'unknown'),found||'—',proof||esc(owners)];
  }));
  makeEvidenceTableScrollable(box,'Exact route asset paths');
}
function makeEvidenceTableScrollable(box,label){
  const scroll=box.querySelector('.files-scroll');
  if(scroll){scroll.tabIndex=0;scroll.setAttribute('role','region');scroll.setAttribute('aria-label',label);}
}
function missingScopes(item){
  return item.scopes?.length?item.scopes:(item.routes||[]).map(route_id=>({route_id,scope_type:'unknown'}));
}
function missingOwnerLabel(item){
  const names=ownerNames(item);
  return names.length?(names.length>1?`Ambiguous ownership: ${names.join(', ')}`:names[0]):'No exact tracked owner';
}
function renderMissingScenarios(matches){
  const groups=new Map();
  for(const {item,scopes} of matches)for(const scope of scopes){
    const key=evidenceScopeKey(scope);
    if(!groups.has(key))groups.set(key,{scope,assets:new Set()});
    groups.get(key).assets.add(item.asset_path);
  }
  rows('missing-scenario-body','missing-scenario-empty',[...groups].sort((a,b)=>a[0].localeCompare(b[0])),([key,{scope,assets}])=>
    `<tr><td>${esc(scanScopeLabel(scope))}</td><td>${esc(scope.route_name||scope.route_id)}</td><td class="num">${fmt(assets.size)}</td><td>${btn('Show assets','missing-scenario',key)}</td></tr>`);
}
function renderMissing(){
  resetMissingLookup();
  const [route,owner,scope]=missingFilters.map(val),q=val('missing-search').toLowerCase();
  const matches=state.missing.flatMap(item=>{
    if(owner&&!hasOwner(item,owner))return [];
    const scopes=missingScopes(item).filter(s=>(!route||s.route_id===route)&&(!scope||evidenceScopeKey(s)===scope));
    if((route||scope)&&!scopes.length)return [];
    if(q&&![item.asset_path,item.provider,item.product,...ownerNames(item),...scopes.flatMap(s=>[s.route_name,s.route_id,scanScopeLabel(s)])].some(value=>String(value||'').toLowerCase().includes(q)))return [];
    return [{item,scopes}];
  });
  missingView.matches=matches;renderMissingScenarios(matches);
  $('missing-summary').textContent=`${evidenceCount(matches.length,'unique missing asset')}${state.missing.length!==matches.length?` of ${fmt(state.missing.length)}`:''}.`;
  const emptyEl=$('missing-empty');emptyEl.classList.toggle('hidden',!!matches.length);
  if(!matches.length){
    if(state.missing.length)emptyEl.textContent='No missing assets match these filters.';
    else emptyEl.innerHTML=rootWarning()||'No missing assets reported. Scan RailWorks or import scanner results if you haven’t yet.';
  }
  $('missing-details-toggle').classList.toggle('hidden',!matches.length);
  renderMissingDetails(missingView.expanded&&!!matches.length);
}
function renderMissingDetails(expand){
  missingView.expanded=expand;
  $('missing-details-toggle').setAttribute('aria-expanded',String(expand));$('missing-details').classList.toggle('hidden',!expand);
  if(!expand){$('missing-body').replaceChildren();resetMissingLookup();return;}
  $('missing-body').innerHTML=missingView.matches.map(({item:m,scopes})=>`<tr><td class="mono">${esc(m.asset_path)}</td><td>${esc([m.provider,m.product].filter(Boolean).join(' / '))}</td><td>${pill('Missing asset','bad')}</td><td>${esc(missingOwnerLabel(m))}</td><td>${scopes.map(s=>`<div>${esc(s.route_name||s.route_id)} / ${esc(scanScopeLabel(s))}</div>`).join('')||'—'}</td><td>${fmt(m.ref_count)}</td><td>${btn('Find in library','find',m.asset_path)}</td></tr>`).join('');
}
function loadMissing(){
  const revision=savedScanRevision;
  if(missingView.task&&missingView.listRevision===revision)return missingView.task;
  missingView.listRevision=revision;
  const refresh=$('missing-refresh'),message=$('missing-load-status');
  resetMissingLookup();renderMissingDetails(false);
  refresh.disabled=true;missingFilters.forEach(id=>$(id).disabled=true);
  for(const id of ['missing-scope-card','missing-summary-card'])$(id).classList.add('hidden');
  message.textContent='Checking saved references for missing assets…';showProgress('missing-load-busy',true);
  missingView.task=(async()=>{
    try{
      const d=await api('missing');
      if(revision!==savedScanRevision)return;
      state.missing=d.missing||[];
      const scopes=state.missing.flatMap(missingScopes);
      const routes=[...new Map(scopes.map(s=>[s.route_id,s.route_name||s.route_id])).entries()].sort((a,b)=>a[1].localeCompare(b[1]));
      selectOptions('missing-route-filter','All routes',routes);
      selectOptions('missing-owner-filter','Any owner',ownerOptions(state.missing));
      selectOptions('missing-scenario-filter','All scopes',scopeOptions(scopes,true));
      renderMissing();
      for(const id of ['missing-scope-card','missing-summary-card'])$(id).classList.remove('hidden');
      message.textContent='Missing asset summary loaded.';
    }catch{
      if(revision===savedScanRevision)message.textContent='Missing assets could not be loaded. Try Refresh.';
    }finally{
      if(revision===missingView.listRevision){
        missingView.task=null;refresh.disabled=false;
        const unavailable=$('missing-summary-card').classList.contains('hidden');
        missingFilters.forEach(id=>$(id).disabled=unavailable||$(id).options.length<2);
        showProgress('missing-load-busy',false);
      }
    }
  })();
  return missingView.task;
}
function resetMissingLookup(){
  missingView.lookup++;missingView.lookupBusy=false;
  showProgress('missing-lookup-busy',false);$('missing-lookup-status').textContent='';
  for(const button of $('missing-body').querySelectorAll('[data-act=find]'))button.disabled=false;
}
async function lookupMissingAsset(id,button){
  if(missingView.lookupBusy||state.tab!=='missing'||!missingView.expanded)return;
  const generation=++missingView.lookup,message=$('missing-lookup-status');
  const current=()=>generation===missingView.lookup&&state.tab==='missing'&&missingView.expanded;
  missingView.lookupBusy=true;
  for(const other of $('missing-body').querySelectorAll('[data-act=find]'))other.disabled=true;
  message.textContent='Checking the local library for possible matches…';showProgress('missing-lookup-busy',true);
  try{
    const d=await api('library/provide',{asset_path:id});
    if(!current())return;
    message.textContent=d.providers.length?`${evidenceCount(d.providers.length,'possible library match')} found.`:'No library match found.';
    modal('Library matches','<p>These suggestions do not establish tracked ownership or install any files.</p>'+
      (d.warnings?.length?`<div class="banner banner-warn">${d.warnings.map(esc).join('<br>')}</div>`:'')+
      (d.providers.length?table(['Source','Archive member'],d.providers.map(p=>[esc(p.path),esc(p.entry||'—')])):empty('No matching file found in the configured library.')),button);
  }catch{
    if(current())message.textContent='Library matches could not be checked. Try again.';
  }finally{
    if(current()){
      missingView.lookupBusy=false;showProgress('missing-lookup-busy',false);
      for(const other of $('missing-body').querySelectorAll('[data-act=find]'))other.disabled=false;
    }
  }
}
async function loadKeys(){state.keys=(await api('keys')).keys;rows('keys-body','keys-empty',state.keys,k=>`<tr><td>${esc(k.label)}</td><td>${esc(k.section)}</td><td>••••••••</td><td>${esc(k.created_at)}</td><td>${btn('Copy','copy',k.id)}${btn('Remove','delete',k.id,true)}</td></tr>`);}
async function copyKey(id,current=()=>true){
  if(!id)throw Error('No key linked.');
  const {value}=await api(`keys/${id}`);
  if(!current())return;
  if(typeof value!=='string'||!value)throw Error('Key unavailable.');
  if(navigator.clipboard){
    try{await navigator.clipboard.writeText(value);toast('Key copied. Paste it into the vendor installer.');return;}catch{if(!current())return;}
  }
  const active=document.activeElement,field=document.createElement('textarea');
  field.className='clipboard-bridge';field.tabIndex=-1;
  field.value=value;document.body.append(field);
  try{field.select();if(!document.execCommand('copy'))throw Error('Clipboard unavailable.');}
  finally{field.remove();if(active?.isConnected)active.focus();}
  toast('Key copied. Paste it into the vendor installer.');
}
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
$('install-copy-key').addEventListener('click',()=>void copyInstallKey(false));
$('install-analyze').addEventListener('click',run(null,()=>preview()));action('install-plan',installAction);
$('install-queue-retry').addEventListener('click',run(null,()=>{if(canRetryInstallItem(activeInstallItem()))return preview(true);}));
$('install-queue-skip').addEventListener('click',skipInstallItem);$('install-queue-cancel').addEventListener('click',cancelInstallQueue);
for(const id of ['install-password','install-target','install-wrapper'])$(id).addEventListener('input',installOptionsChanged);
for(const id of ['install-key-select','install-encoding'])$(id).addEventListener('change',installOptionsChanged);
$('diagnostics-refresh').addEventListener('click',run(null,loadDiagnostics));$('diagnostics-download').addEventListener('click',run(null,downloadDiagnostics));
syncInstallControls();
$('hub-save').addEventListener('click',run(null,saveHub));
$('hub-test').addEventListener('click',run(null,testHubConnection));
$('hub-forget').addEventListener('click',run(null,()=>{if(!$('hub-forget').disabled)return forgetHubToken();}));
$('hub-mods-refresh').addEventListener('click',run(null,()=>{if(!$('hub-mods-refresh').disabled)return loadHubMods();}));
click('hub-mode-browse',()=>changeHubMode('browse'));click('hub-mode-publish',()=>changeHubMode('publish'));
click('hub-tracked-go-mods',async()=>{await tab('mods');if(state.tab==='mods')$('mods-search').focus();});
click('hub-tracked-cancel',()=>{if(['loading','ready','error'].includes(tracked.phase))clearTrackedReview('Review cancelled. Nothing was uploaded.',true);});
$('hub-tracked-retry').addEventListener('click',run(null,()=>reviewTrackedMod(tracked.modId)));
$('hub-tracked-upload').addEventListener('click',run(null,uploadTrackedMod));
$('hub-mods-search').addEventListener('input',renderHubMods);
action('hub-mods-body',hubAction);action('hub-mod-detail',hubAction);action('hub-plan',hubAction);
$('routes-refresh').addEventListener('click',loadRoutes);
$('scan-start').addEventListener('click',run(null,startScan));click('scan-select-all',()=>scanCheck(true));click('scan-select-none',()=>scanCheck(false));
$('scan-cancel').addEventListener('click',run(null,cancelScan));$('scan-check').addEventListener('click',run(null,checkScan));
$('routes-search').addEventListener('input',renderRoutes);
$('route-select').addEventListener('change',()=>void openRoute(val('route-select')));
action('routes-body',(_,id)=>openRoute(id));
for(const id of routeFilters)$(id).addEventListener('change',renderRouteEvidence);
$('route-detail').addEventListener('click',e=>{
  const button=e.target.closest('button[data-act]');
  if(!button)return;
  if(button.dataset.act==='route-retry')void openRoute(state.selectedRoute,true);
  if(button.dataset.act==='evidence-details')showExactRouteRows(button,Number(button.dataset.id));
});
$('missing-refresh').addEventListener('click',loadMissing);
$('missing-search').addEventListener('input',renderMissing);
for(const id of missingFilters)$(id).addEventListener('change',renderMissing);
action('missing-scenario-body',(_,id)=>{
  $('missing-scenario-filter').value=id;renderMissing();
  if(missingView.matches.length){renderMissingDetails(true);$('missing-details-toggle').focus();}
});
$('missing-details-toggle').addEventListener('click',()=>renderMissingDetails(!missingView.expanded&&!!missingView.matches.length));
action('missing-body',(_,id,button)=>lookupMissingAsset(id,button));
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
