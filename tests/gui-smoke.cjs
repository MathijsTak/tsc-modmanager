const {parseHTML}=require('linkedom');const {spawn}=require('node:child_process');const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
(async()=>{const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'tsc-dom-'));const game=path.join(tmp,'RailWorks'),pack=path.join(tmp,'Café Pack'),asset='Assets/Atelier/Pack/Café [v2].bin';fs.mkdirSync(path.join(game,'Assets'),{recursive:true});fs.mkdirSync(path.dirname(path.join(pack,asset)),{recursive:true});fs.writeFileSync(path.join(pack,asset),'expected');const server=spawn('python3',['-u','app.py','--port','0','--no-browser','--data',path.join(tmp,'data')],{stdio:['ignore','pipe','inherit']});try{const url=await new Promise((resolve,reject)=>{let text='';server.stdout.on('data',d=>{text+=d;const m=text.match(/http:\/\/127\.0\.0\.1:\d+\//);if(m)resolve(m[0]);});server.once('exit',n=>reject(Error(`server stopped ${n}`)));});
const {document,window}=parseHTML(fs.readFileSync('web/index.html','utf8'));const seen=[];
for(const e of document.querySelectorAll('input'))if(e.value===undefined)e.value='';for(const e of document.querySelectorAll('select'))if(e.value===undefined)Object.defineProperty(e,'value',{get:()=>e.querySelector('option')?.getAttribute('value')||e.querySelector('option')?.textContent||'',set:v=>{const opts=[...e.options];opts.forEach(o=>{o.selected=false;o.removeAttribute('selected');});const hit=opts.find(o=>String(o.getAttribute('value')??o.textContent??'')===String(v));if(hit){hit.selected=true;hit.setAttribute('selected','');}}});
// Deterministic /api/state checklist + /api/fresh/reset fixtures so the GUI contract is tested independently of backend timing.
const freshChecklist=()=>[
  {id:'railworks_root_valid',label:'RailWorks folder is valid',done:false,target:'settings'},
  {id:'baseline_scan_done',label:'Baseline scan completed',done:false,target:'scanner'},
  {id:'library_root_configured',label:'Package library root configured',done:false,target:'settings'},
  {id:'no_legacy_adopted_mods',label:'No legacy adopted mods',done:false,target:'mods'},
  {id:'first_package_installed',label:'First package installed',done:false,target:'install'},
];
let freshState={fresh_start:false,checklist:freshChecklist()};
let launchedWithFresh=false,holdReset=false,releaseReset=null;
const resetCalls=[];let resetFail=null;
const resetPayload={archive_path:path.join(tmp,'data','archive-20261224-000000'),database_path:path.join(tmp,'data','modmanager.db'),kept_settings:true,kept_keys:false};
let registrySupported=true,registrySavedRoot=game,registryStatusCalls=0,registryOverride=null,registrySupportedReason='',mockSettingsCleared=false;
const registerCalls=[];let registerReply={status:200,body:{ok:true,install_path:game+'\\',exe_path:game+'\\RailWorks.exe',views:{'32':{ok:true},'64':{ok:true}},already_correct:false}};
const registryStatusBody=()=>({ok:true,supported:registrySupported,platform:'win32',install_path:game+'\\',exe_path:game+'\\RailWorks.exe',views:{'32':{ok:true,install_path:game+'\\',exe_path:game+'\\RailWorks.exe'},'64':{ok:false,error:'Access is denied'}},matches_saved_root:!!registrySavedRoot,exe_exists:true,needs_elevation:true,already_correct:false,error:registrySupported?'':(registrySupportedReason||'Registry is only supported on Windows.')});
// Sprint 6 fixtures: Hub tab and stored-key selectors. New endpoints are stubbed so the GUI
// contract is exercised independently of backend timing; existing endpoints still hit the real app.
const hubCalls=[],previewCalls=[],commitCalls=[],discardCalls=[],previewTokens=[],mockPlanNames=new Map();let browseReply='';
let hubUploadReply=null,holdUpload=false,releaseUpload=null,hubInstallReply=null,mockPlanSeq=0;
const hubMods=[
  {id:1,slug:'route',name:'Apeldoorn -> Amersfoort -> Utrecht',parsed_name:'Apeldoorn -> Amersfoort -> Utrecht',parsed_version:'2.0',version:'2.0',provider:'Fixture',product:'Routes',category:'freeware',size_bytes:2097152,state:'ready',sha256:'a'.repeat(64),localised_raw:'[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht',dependencies:[{slug:'assetpack',name:'Asset Pack',missing:false}]},
  {id:2,slug:'assetpack',name:'Asset Pack',version:'1.2',provider:'Fixture',product:'Assets',category:'freeware',size_bytes:1048576,state:'ready',sha256:'b'.repeat(64),localised_raw:'',dependencies:[]},
  {id:3,slug:'broken',name:'Broken Route',version:'1.0',provider:'Fixture',size_bytes:512,state:'reserved',sha256:'c'.repeat(64),localised_raw:'Broken Route',dependencies:[{slug:'ghost',name:'Ghost',missing:true}]},
];
const installFixture=(source,name)=>{const token='mock-plan-'+(++mockPlanSeq);mockPlanNames.set(token,{name});return {token,source,source_type:'zip',file_count:1,total_size:4,detected:{name,version:'1.0',provider:'Fixture',product:'Pack',category:'freeware'},warnings:[],needs_run:false,files:[{source:'Fixture/file.bin',target:'Assets/Fixture/file.bin',size:4,conflict:{exists:false,blocked:false,owner:''}}],excluded:[],docs:[],readme:'',readme_name:'',update:null,license_required:true};};
const jsonReply=(status,body)=>({ok:status>=200&&status<300,status,json:async()=>body});
const realFetch=fetch;
const fire=(el,type,init={})=>{const ev=new window.Event(type,{bubbles:true});for(const [k,v] of Object.entries(init))Object.defineProperty(ev,k,{value:v});el.dispatchEvent(ev);};
vm.runInNewContext(fs.readFileSync('web/app.js','utf8'),{document,Event:window.Event,clearTimeout,setTimeout:(fn,ms)=>{const timer=setTimeout(fn,ms);timer.unref();return timer;},confirm:()=>true,fetch:async (resource,opts={})=>{const target=new URL(resource,url);
  if(target.pathname==='/api/fresh/reset'){const resetBody=JSON.parse(opts.body||'{}');resetCalls.push(resetBody);if(!resetBody.keep_settings){registrySavedRoot='';mockSettingsCleared=true;}if(holdReset)await new Promise(resolve=>{releaseReset=resolve;});if(resetFail)return {ok:false,status:resetFail.status,json:async()=>({ok:false,error:resetFail.error})};freshState={fresh_start:true,checklist:freshState.checklist.map((x,i)=>({...x,done:i===0?true:x.done}))};return {ok:true,status:200,json:async()=>({ok:true,...resetPayload})};}
  if(target.pathname==='/api/registry/status'){registryStatusCalls++;const body=registryStatusBody();if(registryOverride)Object.assign(body,registryOverride);return {ok:true,status:200,json:async()=>body};}
  if(target.pathname==='/api/registry/register'){registerCalls.push(JSON.parse(opts.body||'{}'));const rep=registerReply;return {ok:rep.status>=200&&rep.status<300,status:rep.status,json:async()=>rep.body};}
  if(target.pathname==='/api/hub/test'){hubCalls.push({kind:'test'});return jsonReply(200,{ok:true,version:'0.6.0'});}
  if(target.pathname==='/api/hub/mods'&&(!opts.method||opts.method==='GET')){hubCalls.push({kind:'mods'});return jsonReply(200,{ok:true,mods:hubMods});}
  const hubPlanMatch=target.pathname.match(/^\/api\/hub\/mods\/([^/]+)\/plan$/);
  if(hubPlanMatch){const id=decodeURIComponent(hubPlanMatch[1]);hubCalls.push({kind:'plan',id});if(id==='3')return jsonReply(200,{ok:true,installable:false,mods:[{...hubMods[2]}],missing:[{slug:'ghost',name:'Ghost'}],cycle:[]});return jsonReply(200,{ok:true,installable:true,mods:[{id:2,slug:'assetpack',name:'Asset Pack',version:'1.2',size_bytes:1048576,installed:true},{id:1,slug:'route',name:'Apeldoorn -> Amersfoort -> Utrecht',version:'2.0',size_bytes:2097152,installed:false,selected:true}],missing:[],cycle:[]});}
  if(target.pathname==='/api/hub/install'){const body=JSON.parse(opts.body||'{}');hubCalls.push({kind:'install',body});const rep=hubInstallReply||{result:{mods:[{slug:'assetpack',name:'Asset Pack',status:'skipped',reason:'Already installed'},{slug:'route',name:'Apeldoorn -> Amersfoort -> Utrecht',status:'installed'}],installed:1,skipped:1,failed:0}};return jsonReply(200,{ok:true,...rep});}
  if(target.pathname==='/api/hub/upload'){const body=JSON.parse(opts.body||'{}');hubCalls.push({kind:'upload',body});if(holdUpload)await new Promise(resolve=>{releaseUpload=resolve;});const rep=hubUploadReply||{status:201,body:{ok:true,mod:{id:9,slug:'new-mod',name:body.name||'AssetPack'}}};return jsonReply(rep.status,rep.body);}
  if(target.pathname==='/api/localisation/parse'){const body=JSON.parse(opts.body||'{}');hubCalls.push({kind:'parse',body});const text=String(body.text||'');const version=(text.match(/\[v?(\d+(?:\.\d+)*)\]/i)||[])[1]||'';const name=text.replace(/^\s*\[[^\]]+\]\s*(?:->\s*)?/,'').replace(/\s*->\s*/g,' -> ').trim();return jsonReply(200,{ok:true,raw:text,english:name,language_used:'en',fallback_used:false,name,version,version_raw:version?'V'+version:'',segments:name?name.split(' -> '):[]});}
  if(target.pathname==='/api/install/preview'){const body=JSON.parse(opts.body||'{}');previewCalls.push(body);if(body.key_id!=null)return jsonReply(200,{ok:true,plan:{...installFixture(body.source,'Stored Key Route')}});if(typeof body.password==='string'&&body.password!=='')return jsonReply(200,{ok:true,plan:{...installFixture(body.source,'One-off Key Route')}});if(/Protected/i.test(String(body.source||'')))return jsonReply(400,{ok:false,error:'This package is password protected. Enter the vendor key or choose a stored key.'});}
  if(target.pathname==='/api/install/commit'){const body=JSON.parse(opts.body||'{}');if(String(body.token||'').startsWith('mock-plan-')){commitCalls.push(body);const meta=mockPlanNames.get(body.token)||{name:'Mock mod'};return jsonReply(200,{ok:true,result:{name:meta.name,status:'installed',copied:1,skipped:0,failed:[],warnings:[],log:'mock commit'}});}}
  if(target.pathname==='/api/install/preview'){const r=await realFetch(target,opts);try{const d=await r.clone().json();if(d.plan&&d.plan.token)previewTokens.push(d.plan.token);}catch(e){}return r;}
  if(target.pathname==='/api/install/discard'){const body=JSON.parse(opts.body||'{}');discardCalls.push(body.token);}
  if(target.pathname==='/api/browse')return jsonReply(200,{ok:true,path:browseReply});
  const r=await realFetch(target,opts);
  if(target.pathname==='/api/settings'&&opts.method==='POST')mockSettingsCleared=false;
  if(target.pathname==='/api/state'){const d=await r.json();seen.push([resource,r.status]);const base=mockSettingsCleared?{...d.config,settings:{...d.config.settings,railworks_root:''},root_status:{...d.config.root_status,configured:false,valid:false,path:'',message:'No RailWorks folder saved yet.'}}:d.config;const cfg=base;return {ok:r.ok,status:r.status,json:async()=>({...d,config:cfg,summary:{...d.summary,launched_with_fresh:launchedWithFresh,root:mockSettingsCleared?'':d.summary.root,root_status:cfg?.root_status||d.summary.root_status},fresh_start:freshState.fresh_start,checklist:freshState.checklist})};}
  seen.push([resource,r.status]);return r;},navigator:{clipboard:{writeText:async()=>{}}}});
const $=id=>document.getElementById(id); const click=(e)=>e.dispatchEvent(new window.Event('click',{bubbles:true})); const tab=id=>click(document.querySelector(`[data-tab=${id}]`));const set=(id,v)=>{$(id).value=v;};const wait=async(fn)=>{for(let j=0;j<500;j++){if(fn())return;await new Promise(r=>setTimeout(r,10));}throw Error(`Timed out; ${JSON.stringify(seen)}; ${$('toasts').textContent}`);};
const goTab=async id=>{for(let j=0;j<500;j++){const b=document.querySelector(`[data-tab=${id}]`);if(b&&!b.disabled){b.click();break;}await new Promise(r=>setTimeout(r,5));}await wait(()=>$(`tab-${id}`).classList.contains('active'));};
await wait(()=>$('stat-cards').children.length);
let freshFocus=null,settingsFocus=null;
$('fresh-reset-btn').focus=()=>{freshFocus='fresh-reset-btn';};
$('settings-remove-data').focus=()=>{settingsFocus='settings-remove-data';};tab('settings');set('set-root',game);click($('settings-save'));await wait(()=>$('root-pill').textContent.startsWith('RailWorks:'));
// Settings: Manager data card and RailWorks registry card (S5-02 / S5-03).
await wait(()=>registryStatusCalls>0&&/Match/.test($('registry-pill').textContent));
const dataBtn=$('settings-remove-data');assert(dataBtn,'Settings manager data button exists');assert.match(dataBtn.textContent,/Remove manager data/);
assert.equal($('settings-data-dir').textContent,path.join(tmp,'data'));assert.equal($('settings-db-path').textContent,path.join(tmp,'data','modmanager.db'));
const settingsText=$('tab-settings').textContent;assert.match(settingsText,/archive-<timestamp>/);assert.match(settingsText,/never deleted/i);assert.match(settingsText,/RailWorks game folder is untouched/i);
click(dataBtn);await wait(()=>!$('modal').classList.contains('hidden'));
assert.match($('modal-title').textContent,/Fresh Start reset/);assert.equal($('fresh-submit').disabled,true);
assert.equal(!!$('fresh-keep-settings').checked,false);assert.equal(!!$('fresh-keep-keys').checked,false);
assert.match($('modal').textContent,/does not uninstall or delete game files/i);
const preConfirm=$('fresh-confirm');preConfirm.value='fresh';preConfirm.dispatchEvent(new window.Event('input',{bubbles:true}));assert.equal($('fresh-submit').disabled,true);
fire(document,'keydown',{key:'Escape'});await wait(()=>$('modal').classList.contains('hidden'));assert.equal(resetCalls.length,0);assert.equal(settingsFocus,'settings-remove-data');
const registryCard=$('settings-registry-card');assert(registryCard,'Settings RailWorks registry card exists');
const registryText=registryCard.textContent;
assert.match(registryText,/RailWorks registry/);assert(registryText.includes('HKLM\\SOFTWARE\\Railsimulator.com\\RailWorks'));assert.match(registryText,/Install_Path/);assert.match(registryText,/EXE_Path/);assert.match(registryText,/UAC/);
assert.match(registryText,/RailWorks\.exe at registry Install_Path/);
assert.equal($('registry-install-path').textContent,game+'\\');assert.equal($('registry-exe-path').textContent,game+'\\RailWorks.exe');
assert.equal($('registry-source-view').textContent,'32-bit');assert.match($('registry-views').textContent,/32-bit: read/);assert.match($('registry-views').textContent,/64-bit: access denied/);
assert.match($('registry-elevation').textContent,/UAC/);assert.equal($('registry-exe-exists').textContent,'Yes');assert.equal($('registry-register').disabled,false);assert.match($('registry-pill').textContent,/Matches saved root/);
// Register: exact request payload, success banner and a status refresh.
const registryCallsBefore=registryStatusCalls;
click($('registry-register'));await wait(()=>registerCalls.length===1);
assert.deepEqual(registerCalls[0],{root:game,elevate:true});
await wait(()=>/Registry updated/.test($('registry-result').textContent));
assert.match($('registry-result').textContent,/Install_Path/);assert.equal($('registry-result').getAttribute('role'),'status');
await wait(()=>registryStatusCalls>registryCallsBefore);
// 501, 400 and 409 errors stay on the card and re-enable the button.
registerReply={status:501,body:{ok:false,error:'Registry support is only available on Windows.'}};
click($('registry-register'));await wait(()=>registerCalls.length===2);
await wait(()=>/not available on this platform/i.test($('registry-result').textContent));
assert.equal($('registry-result').getAttribute('role'),'alert');assert.match($('registry-result').textContent,/Windows/);assert.equal($('registry-register').disabled,false);
registerReply={status:400,body:{ok:false,error:'RailWorks.exe was not found in the saved RailWorks folder.'}};
click($('registry-register'));await wait(()=>registerCalls.length===3);
await wait(()=>/cannot be registered/i.test($('registry-result').textContent));
assert.match($('registry-result').textContent,/RailWorks\.exe was not found/);assert.equal($('registry-register').disabled,false);
registerReply={status:409,body:{ok:false,error:'A registry registration is already waiting for approval.'}};
click($('registry-register'));await wait(()=>registerCalls.length===4);
await wait(()=>/already in progress/i.test($('registry-result').textContent));
registerReply={status:200,body:{ok:true,install_path:game+'\\',exe_path:game+'\\RailWorks.exe',views:{'32':{ok:true},'64':{ok:true}},already_correct:false}};
// Unsupported platform: reason shown and the button disabled.
registrySupported=false;registrySupportedReason='Registry registration is only supported on Windows.';
await goTab('dashboard');await goTab('settings');
await wait(()=>/Not supported here/.test($('registry-pill').textContent));
assert.equal($('registry-register').disabled,true);assert.match($('registry-status-error').textContent,/only supported on Windows/);
registrySupported=true;registrySupportedReason='';
await goTab('dashboard');await goTab('settings');
await wait(()=>/Matches saved root/.test($('registry-pill').textContent));assert.equal($('registry-register').disabled,false);
// Windows registry read failure: reported without disabling a valid saved root.
registryOverride={supported:true,readable:false,status_error:'Could not read the registry (PermissionError).',error:'Could not read the registry (PermissionError).',views:{}};
await goTab('dashboard');await goTab('settings');
await wait(()=>$('registry-pill').textContent==='Status could not be read');
assert.equal($('registry-register').disabled,false);assert.match($('registry-status-error').textContent,/could not be read/i);assert.equal($('registry-views').textContent,'—');
// Legacy shape (supported:false on Windows for a read error) is treated the same way.
registryOverride={supported:false,platform:'win32',error:'Could not read the registry (PermissionError).',views:{}};
await goTab('dashboard');await goTab('settings');
await wait(()=>$('registry-pill').textContent==='Status could not be read');
assert.equal($('registry-register').disabled,false);
// Empty registry: labelled "Not set", not "Differs".
registryOverride={supported:true,readable:true,install_path:'',exe_path:'',views:{},matches_saved_root:false,already_correct:false,needs_elevation:true,exe_exists:false,status_error:null,error:null};
await goTab('dashboard');await goTab('settings');
await wait(()=>$('registry-pill').textContent==='Not set in registry');
assert.equal($('registry-install-path').textContent,'Not set');assert.match($('registry-matches').textContent,/Not set/);assert.equal($('registry-register').disabled,false);
// Already-correct values drive the pill and the elevation copy.
registryOverride={supported:true,readable:true,already_correct:true,needs_elevation:false,matches_saved_root:true};
await goTab('dashboard');await goTab('settings');
await wait(()=>$('registry-pill').textContent==='Already correct');
assert.match($('registry-elevation').textContent,/no UAC prompt needed/i);
registryOverride=null;
await goTab('dashboard');await goTab('settings');
await wait(()=>$('registry-pill').textContent==='Matches saved root');
// Server values are escaped: markup is shown as text, never as elements.
registryOverride={install_path:'<img src=x onerror=alert(1)>\\',exe_path:'<b>not-markup</b>'};
await goTab('dashboard');await goTab('settings');
await wait(()=>$('registry-install-path').textContent.includes('<img'));
assert.equal(registryCard.querySelector('img'),null);assert.equal(registryCard.querySelector('#registry-install-path b'),null);assert.equal($('registry-exe-path').textContent,'<b>not-markup</b>');
registryOverride=null;await goTab('dashboard');await goTab('settings');
await wait(()=>$('registry-install-path').textContent===game+'\\');
tab('install');set('install-source',pack);click($('install-analyze'));await wait(()=>document.querySelector('[data-act=commit]'));assert.equal(fs.existsSync(path.join(game,asset)),false);click(document.querySelector('[data-act=commit]'));await wait(()=>$('install-result').textContent.includes('1 copied / captured'));assert.equal(fs.readFileSync(path.join(game,asset),'utf8'),'expected');
tab('keys');await wait(()=>seen.some(([s])=>s==='/api/keys'));set('key-label','Dummy fixture');set('key-value','NOT-A-REAL-KEY');click($('key-add-btn'));await wait(()=>$('keys-body').textContent.includes('Dummy fixture'));assert(!document.body.textContent.includes('NOT-A-REAL-KEY'));
assert.match($('page-sub').textContent,/password-protected archives|vendor installers/);
tab('mods');await wait(()=>document.querySelector('[data-act=remove]'));click(document.querySelector('[data-act=remove]'));await wait(()=>document.querySelector('[data-act=confirm-remove]'));click(document.querySelector('[data-act=confirm-remove]'));await wait(()=>$('modal-body').textContent.includes('1 removed'));assert.equal(fs.existsSync(path.join(game,asset)),false);click($('modal-close'));
for(const n of ['scanner','routes','missing','activity','dashboard']){const count=seen.length;tab(n);await wait(()=>seen.length>count);}
assert(seen.every(([,n])=>n<400));
// Fresh Start tab presence and checklist rendering from /api/state.
const freshNav=document.querySelector('[data-tab="fresh"]');assert(freshNav,'Fresh Start nav tab exists');assert.match(freshNav.textContent,/Fresh Start/);
tab('fresh');await wait(()=>$('fresh-checklist').children.length===5);assert($('tab-fresh').classList.contains('active'));
const freshText=$('tab-fresh').textContent;assert.match(freshText,/optional/i);assert.match(freshText,/guide, not a gate/i);assert.match(freshText,/does not uninstall or delete game files/i);
assert.equal($('fresh-mode-pill').textContent,'Standard data');
assert.equal($('fresh-checklist').getAttribute('role'),'list');
assert.equal($('fresh-checklist').getAttribute('aria-labelledby'),'fresh-checklist-title');
assert.equal($('fresh-checklist-title').textContent,'Setup checklist');
let items=[...$('fresh-checklist').querySelectorAll('li')];assert.equal(items.length,5);
assert.deepEqual(items.map(li=>li.querySelector('[data-act=goto]').dataset.id),['settings','scanner','settings','mods','install']);
assert(items.every(li=>/Pending/.test(li.textContent)&&li.querySelector('[data-act=goto]')));
assert.match(items[0].textContent,/RailWorks folder is valid/);
// Checklist action switches to the target tab.
click(items[1].querySelector('[data-act=goto]'));await wait(()=>$('tab-scanner').classList.contains('active'));
tab('fresh');await wait(()=>$('fresh-checklist').children.length===5);
// Library checklist action lands on Settings with focus on the library roots field.
let focusedId=null;
$('set-root').focus=()=>{focusedId='set-root';};$('set-libs').focus=()=>{focusedId='set-libs';};
const libBtn=[...$('fresh-checklist').querySelectorAll('[data-item-id]')].find(b=>b.getAttribute('data-item-id')==='library_root_configured');
assert(libBtn,'library checklist button exposes its item id');
click(libBtn);await wait(()=>$('tab-settings').classList.contains('active')&&focusedId==='set-libs');
tab('fresh');await wait(()=>$('fresh-checklist').children.length===5);
// Reset modal: labelled dialog, typed-confirm gating, defaults, Escape closes without API.
click($('fresh-reset-btn'));await wait(()=>!$('modal').classList.contains('hidden'));
assert.equal($('modal').getAttribute('role'),'dialog');assert.equal($('modal').getAttribute('aria-modal'),'true');assert.equal($('modal').getAttribute('aria-labelledby'),'modal-title');
const modalText=$('modal').textContent;assert.match(modalText,/FRESH/);assert.match(modalText,/does not uninstall or delete game files/i);
assert.equal($('fresh-submit').disabled,true);assert.equal(!!$('fresh-keep-settings').checked,false);assert.equal(!!$('fresh-keep-keys').checked,false);
assert.equal($('fresh-confirm').getAttribute('aria-describedby'),'fresh-confirm-hint');
assert.equal($('fresh-confirm').getAttribute('autocapitalize'),'characters');
assert.equal($('fresh-error').getAttribute('role'),'alert');
assert.equal($('fresh-error').getAttribute('aria-live'),null);
const setConfirm=v=>{const el=$('fresh-confirm');el.value=v;el.dispatchEvent(new window.Event('input',{bubbles:true}));};
setConfirm('fresh');assert.equal($('fresh-submit').disabled,true);
setConfirm('FRESH ');assert.equal($('fresh-submit').disabled,true);
setConfirm('FRESH');assert.equal($('fresh-submit').disabled,false);
assert.equal(resetCalls.length,0);
fire(document,'keydown',{key:'Escape'});await wait(()=>$('modal').classList.contains('hidden'));assert.equal(resetCalls.length,0);assert.equal(freshFocus,'fresh-reset-btn');
// Submit: exact payload, response handling, archive path, refreshed state/checklist, tabs usable.
click($('fresh-reset-btn'));await wait(()=>!$('modal').classList.contains('hidden'));
setConfirm('FRESH');$('fresh-keep-settings').checked=true;click($('fresh-submit'));
await wait(()=>resetCalls.length===1&&$('modal').classList.contains('hidden'));
assert.equal(freshFocus,'fresh-reset-btn');
assert.deepEqual(resetCalls[0],{confirm:'FRESH',keep_settings:true,keep_keys:false});
await wait(()=>$('fresh-result').textContent.includes(resetPayload.archive_path));
assert.match($('fresh-result').textContent,/Kept settings: yes/);assert.match($('fresh-result').textContent,/Kept license keys: no/);
assert.match($('fresh-mode-pill').textContent,/Fresh Start data active \(clean database\)/);
assert.doesNotMatch($('fresh-mode-pill').textContent,/Launched with --fresh/);
await wait(()=>/Done/.test($('fresh-checklist').textContent));
// Pill wording distinguishes a --fresh launch from reset-made fresh data.
launchedWithFresh=true;tab('fresh');await wait(()=>$('fresh-mode-pill').textContent==='Launched with --fresh');
launchedWithFresh=false;tab('fresh');await wait(()=>/Fresh Start data active \(clean database\)/.test($('fresh-mode-pill').textContent));
// Reopening clears the previous success banner; pending reset locks controls and blocks a second POST.
holdReset=true;
click($('fresh-reset-btn'));await wait(()=>!$('modal').classList.contains('hidden'));
assert.equal($('fresh-result').textContent.trim(),'');
setConfirm('FRESH');$('fresh-keep-settings').checked=false;$('fresh-keep-keys').checked=true;
const beforePending=resetCalls.length;
click($('fresh-submit'));
await wait(()=>resetCalls.length===beforePending+1&&$('fresh-submit').getAttribute('aria-busy')==='true');
assert.equal($('fresh-submit').disabled,true);
assert.equal($('fresh-submit').textContent,'Resetting…');
assert.equal($('fresh-cancel').disabled,true);
assert.equal($('modal-close').disabled,true);
assert.equal($('modal').getAttribute('aria-busy'),'true');
// Retyping FRESH while pending must not re-enable submit or issue a second POST.
setConfirm('FRES');setConfirm('FRESH');
assert.equal($('fresh-submit').disabled,true);
click($('fresh-submit'));fire($('fresh-confirm'),'keydown',{key:'Enter'});
assert.equal(resetCalls.length,beforePending+1);
// Escape, backdrop and close button cannot dismiss while pending.
fire(document,'keydown',{key:'Escape'});click($('modal'));click($('modal-close'));
assert.equal($('modal').classList.contains('hidden'),false);
releaseReset();holdReset=false;releaseReset=null;
await wait(()=>$('modal').classList.contains('hidden'));
assert.deepEqual(resetCalls[resetCalls.length-1],{confirm:'FRESH',keep_settings:false,keep_keys:true});
assert.equal($('modal-close').disabled,false);
assert.equal($('modal').getAttribute('aria-busy'),null);
await wait(()=>$('fresh-result').textContent.includes('Reset complete'));
// Success banner can be dismissed.
click($('fresh-result').querySelector('[data-act=dismiss-result]'));
assert.equal($('fresh-result').textContent.trim(),'');
tab('dashboard');await wait(()=>$('tab-dashboard').classList.contains('active')&&$('stat-cards').children.length>0);
tab('fresh');await wait(()=>$('tab-fresh').classList.contains('active'));
// Error response stays in the modal; Cancel closes without another API call.
resetFail={status:409,error:'A scan job is still running. Wait for it to finish before resetting.'};
click($('fresh-reset-btn'));await wait(()=>!$('modal').classList.contains('hidden'));
setConfirm('FRESH');click($('fresh-submit'));
await wait(()=>resetCalls.length===3&&!$('fresh-error').classList.contains('hidden'));
assert.match($('fresh-error').textContent,/scan job is still running/i);assert.equal($('modal').classList.contains('hidden'),false);assert.equal($('fresh-submit').disabled,false);
assert.equal($('fresh-submit').textContent,'Archive data and reset');
assert.equal($('modal').getAttribute('aria-busy'),null);
await new Promise(r=>setTimeout(r,20));
assert.equal($('fresh-error').classList.contains('hidden'),false);
assert.equal($('modal').classList.contains('hidden'),false);
assert.match($('toasts').textContent,/scan job is still running/i);
click($('fresh-cancel'));await wait(()=>$('modal').classList.contains('hidden'));assert.equal(resetCalls.length,3);resetFail=null;
// Settings remove-data posts the unchanged reset payload and names the archive folder.
// Restore a saved root so the post-reset card transition is observable.
registrySavedRoot=game;
await goTab('settings');set('set-root',game);click($('settings-save'));
await wait(()=>$('root-pill').textContent.startsWith('RailWorks:')&&$('registry-pill').textContent==='Matches saved root');
await goTab('install');
const stateCallsBeforeSettings=seen.filter(([s])=>s==='/api/state').length,registryCallsBeforeSettings=registryStatusCalls;
await goTab('settings');
await wait(()=>registryStatusCalls>registryCallsBeforeSettings);
assert.equal(seen.filter(([s])=>s==='/api/state').length,stateCallsBeforeSettings);
click($('settings-remove-data'));await wait(()=>!$('modal').classList.contains('hidden'));
const settingsConfirm=$('fresh-confirm');assert.equal($('fresh-submit').disabled,true);
settingsConfirm.value='FRESH';settingsConfirm.dispatchEvent(new window.Event('input',{bubbles:true}));assert.equal($('fresh-submit').disabled,false);
const registryCallsBeforeReset=registryStatusCalls;settingsFocus=null;
click($('fresh-submit'));await wait(()=>resetCalls.length===4&&$('modal').classList.contains('hidden'));
assert.deepEqual(resetCalls[3],{confirm:'FRESH',keep_settings:false,keep_keys:false});
assert.equal(settingsFocus,'settings-remove-data');
await wait(()=>$('fresh-result').textContent.includes(resetPayload.archive_path));
assert.match($('toasts').textContent,/archive-20261224-000000/);
// After the reset the registry card must not stay stale against the cleared root.
await wait(()=>registryStatusCalls>registryCallsBeforeReset&&$('registry-pill').textContent==='No saved RailWorks folder');
assert.equal($('set-root').value,'');
assert.equal($('root-pill').textContent,'RailWorks not set');
assert.doesNotMatch($('registry-pill').textContent,/Matches saved root/);
assert.match($('registry-matches').textContent,/No saved RailWorks folder/);
assert.equal($('registry-register').disabled,true);
assert.match($('registry-status-error').textContent,/Save a valid RailWorks folder/);
// S6-04: stored-key selection in the install form and the key prompt.
assert.match($('install-key-hint').textContent,/password-protected archives/i);
assert.match($('install-key-hint').textContent,/cannot fill it in automatically/i);
assert.match($('install-key-hint').textContent,/License keys/);
const chooseOption=(sel,value)=>{const opts=[...sel.options];opts.forEach(o=>{o.selected=false;o.removeAttribute('selected');});for(const o of opts)if(o.value===value){o.selected=true;o.setAttribute('selected','');}};
const selVal=sel=>{const o=sel?[...sel.options].find(x=>x.selected):null;return o?String(o.value??''):'';};
await goTab('install');
await wait(()=>[...$('install-key-select').options].length>=2);
const keyOption=[...$('install-key-select').options].find(o=>/Dummy fixture/.test(o.textContent));
assert(keyOption,'the stored key is listed in the install form by label');
const dummyKeyId=Number(keyOption.value.slice(2));assert(dummyKeyId>0);
chooseOption($('install-key-select'),'k:'+dummyKeyId);
set('install-password','SHOULD-NOT-LEAVE');set('install-source','Conflict.zip');
const previewsBeforeConflict=previewCalls.length;
click($('install-analyze'));
await wait(()=>!$('install-key-error').classList.contains('hidden'));
assert.match($('install-key-error').textContent,/not both/i);
assert.equal(previewCalls.length,previewsBeforeConflict);
assert.equal(selVal($('install-key-select')),'k:'+dummyKeyId);
const pw=$('install-password');pw.value='';pw.dispatchEvent(new window.Event('input',{bubbles:true}));
assert($('install-key-error').classList.contains('hidden'));
// Stored-key preview from the form: key_id only, linked for commit, no value in the DOM.
set('install-source','Stored Key Route.zip');
click($('install-analyze'));
await wait(()=>document.querySelector('[data-act=commit]'));
const storedPreview=previewCalls[previewCalls.length-1];
assert.equal(storedPreview.key_id,dummyKeyId);assert.equal(storedPreview.password,undefined);
assert.equal(selVal($('install-key-select')),'k:'+dummyKeyId);
assert.equal(selVal($('p-key')),String(dummyKeyId));
assert(!document.body.textContent.includes('NOT-A-REAL-KEY'));
click(document.querySelector('[data-act=commit]'));
await wait(()=>commitCalls.length===1&&!document.querySelector('[data-act=commit]'));
await wait(()=>$('install-result').textContent.includes('Stored Key Route'));
assert.equal(commitCalls[0].key_id,dummyKeyId);
assert.equal(selVal($('install-key-select')),'');
assert(!document.body.textContent.includes('NOT-A-REAL-KEY'));
// Key prompt: stored key is the default, retries once, keeps the selection for commit.
set('install-source','Protected Stored.zip');
click($('install-analyze'));
await wait(()=>!$('modal').classList.contains('hidden')&&$('modal-title').textContent==='Vendor key required');
assert.match($('modal-body').textContent,/Dummy fixture/);
assert.match($('modal-body').textContent,/Type a new key\/password/);
assert.match($('modal-body').textContent,/password-protected archives/i);
assert.match($('modal-body').textContent,/Copy under License keys/);
assert.equal(selVal($('key-prompt-select')),'k:'+dummyKeyId);
const promptPreviews=previewCalls.length;
click($('key-prompt-ok'));
await wait(()=>$('modal').classList.contains('hidden')&&document.querySelector('[data-act=commit]'));
assert.equal(previewCalls.length,promptPreviews+1);
assert.equal(previewCalls[previewCalls.length-1].key_id,dummyKeyId);
assert.equal(selVal($('install-key-select')),'k:'+dummyKeyId);
click(document.querySelector('[data-act=commit]'));
await wait(()=>commitCalls.length===2&&!document.querySelector('[data-act=commit]'));
await wait(()=>$('install-result').textContent.includes('Stored Key Route'));
assert.equal(commitCalls[1].key_id,dummyKeyId);
// Key prompt: switch to a one-off value, empty submit is rejected, Enter retries with password only.
set('install-source','Protected One-off.zip');
click($('install-analyze'));
await wait(()=>!$('modal').classList.contains('hidden')&&$('modal-title').textContent==='Vendor key required');
chooseOption($('key-prompt-select'),'new');$('key-prompt-select').dispatchEvent(new window.Event('change',{bubbles:true}));
await wait(()=>!$('key-prompt-new').classList.contains('hidden'));
click($('key-prompt-ok'));
await wait(()=>!$('key-prompt-error').classList.contains('hidden'));
assert.match($('key-prompt-error').textContent,/Enter a key/i);
const newKey=$('key-prompt-input');newKey.value='ONE-OFF-SECRET';newKey.dispatchEvent(new window.Event('input',{bubbles:true}));
fire(newKey,'keydown',{key:'Enter'});
await wait(()=>$('modal').classList.contains('hidden')&&document.querySelector('[data-act=commit]'));
const oneOffPreview=previewCalls[previewCalls.length-1];
assert.equal(oneOffPreview.password,'ONE-OFF-SECRET');assert.equal(oneOffPreview.key_id,undefined);
assert.equal($('install-password').value,'');
assert.equal(selVal($('install-key-select')),'');
assert(!document.body.textContent.includes('ONE-OFF-SECRET'));
click(document.querySelector('[data-act=commit]'));
await wait(()=>commitCalls.length===3&&!document.querySelector('[data-act=commit]'));
await wait(()=>$('install-result').textContent.includes('One-off Key Route'));
assert.equal(commitCalls[2].key_id,null);
// Prompt cancel sends no request.
set('install-source','Protected Cancel.zip');
click($('install-analyze'));
await wait(()=>!$('modal').classList.contains('hidden'));
const previewsBeforeCancel=previewCalls.length;
click($('key-prompt-cancel'));
await wait(()=>$('modal').classList.contains('hidden'));
assert.equal(previewCalls.length,previewsBeforeCancel);
// S6-03: Hub tab connection, remote list, raw localisation detail, plan/install, upload.
assert.match(fs.readFileSync('web/style.css','utf8'),/input\[type="url"\]/);
await goTab('hub');
assert.equal($('page-title').textContent,'Hub');
assert.equal($('hub-status-pill').textContent,'Not configured');
assert.equal($('hub-test').disabled,true);
assert.match($('hub-mods-empty').textContent,/Save the hub URL and token/);
set('hub-url','http://hub.test:8088');set('hub-token','HUB-SECRET-TOKEN');
click($('hub-save'));
await wait(()=>$('hub-status-pill').textContent==='Configured');
await wait(()=>$('hub-mods-body').children.length===3);
const savedCfg=await (await realFetch(new URL('/api/settings',url),{headers:{'X-TSC-Local':'1'}})).json();
assert.equal(savedCfg.config.settings.hub_url,'http://hub.test:8088');
assert.equal(savedCfg.config.settings.hub_token_set,true);
assert(!JSON.stringify(savedCfg).includes('HUB-SECRET-TOKEN'));
assert.equal($('hub-token').value,'');assert.match($('hub-token').placeholder,/Stored/);
assert(!document.body.textContent.includes('HUB-SECRET-TOKEN'));
assert.equal($('hub-forget').disabled,false);
click($('hub-test'));
await wait(()=>/0\.6\.0/.test($('hub-test-result').textContent));
assert.match($('hub-test-result').textContent,/Connected/);
set('hub-mods-search','Broken');$('hub-mods-search').dispatchEvent(new window.Event('input',{bubbles:true}));
await wait(()=>$('hub-mods-body').children.length===1);
assert.match($('hub-mods-body').textContent,/Broken Route/);assert.match($('hub-mods-body').textContent,/1 missing/);
set('hub-mods-search','');$('hub-mods-search').dispatchEvent(new window.Event('input',{bubbles:true}));
await wait(()=>$('hub-mods-body').children.length===3);
let hubDetailFocused=null;
const headingProto=Object.getPrototypeOf(document.createElement('h2'));
const originalHeadingFocus=headingProto.focus;
headingProto.focus=function(){if(this.id==='hub-mod-detail-title')hubDetailFocused=this;return originalHeadingFocus.call(this);};
const firstHubRow=$('hub-mods-body').querySelector('tr[data-id="1"]');
assert(firstHubRow,'remote mod row exists');
assert.equal(firstHubRow.getAttribute('role'),null,'row keeps table row semantics');
assert.equal(firstHubRow.getAttribute('tabindex'),null,'row is not a focus stop');
assert.equal(firstHubRow.querySelectorAll('td').length,5,'remote mod row has five cells');
const firstSelect=firstHubRow.querySelector('button[data-act=hub-mod]');
assert(firstSelect,'remote mod row exposes an explicit Select button');
assert.equal(firstSelect.getAttribute('type'),'button');
assert.equal(firstSelect.textContent.trim(),'Select');
assert.match(firstSelect.getAttribute('aria-label'),/Apeldoorn/);
click(firstSelect);
await wait(()=>/\[V2\.0\]/.test($('hub-mod-detail').textContent));
assert.match($('hub-mod-detail').textContent,/Raw localised text/);
assert.match($('hub-mod-detail').textContent,/Parsed name: Apeldoorn -> Amersfoort -> Utrecht/);
assert.equal(firstHubRow.classList.contains('selected'),true,'selected row is marked without rebuilding the table');
assert.equal(firstSelect.getAttribute('aria-current'),'true');
assert(hubDetailFocused,'selecting a remote mod moves focus to the detail heading');
assert.match(hubDetailFocused.textContent,/Apeldoorn -> Amersfoort -> Utrecht/);
assert.equal(hubDetailFocused.getAttribute('tabindex'),'-1');
click($('hub-mod-detail').querySelector('[data-act=hub-plan]'));
await wait(()=>$('hub-plan').textContent.includes('Already installed'));
const planRows=[...$('hub-plan').querySelectorAll('tbody tr')];
assert.equal(planRows.length,2);
assert.match(planRows[0].textContent,/Dependency/);assert.match(planRows[0].textContent,/Asset Pack/);assert.match(planRows[0].textContent,/Already installed/);
assert.match(planRows[1].textContent,/Selected/);assert.match(planRows[1].textContent,/2\.0/);
click($('hub-plan').querySelector('[data-act=hub-install]'));
await wait(()=>$('hub-install-result').textContent.includes('Installation results'));
assert.deepEqual(hubCalls.find(x=>x.kind==='install').body,{id:1});
assert.match($('hub-install-result').textContent,/Installed 1, skipped 1/);
// Partial failure stays visible with per-mod detail.
hubInstallReply={result:{mods:[{slug:'assetpack',name:'Asset Pack',status:'installed'},{slug:'route',name:'Route',status:'failed',error:'Destination blocked.'}],installed:1,skipped:0,failed:1}};
click($('hub-plan').querySelector('[data-act=hub-install]'));
await wait(()=>/1 failed/.test($('hub-install-result').textContent));
assert.match($('hub-install-result').textContent,/not rolled back/);
assert.match($('hub-install-result').textContent,/Destination blocked/);
hubInstallReply=null;
// Missing dependency: plan is not installable and install is blocked.
click($('hub-mods-body').querySelector('button[data-act=hub-mod][data-id="3"]'));
await wait(()=>$('hub-mod-detail').textContent.includes('Ghost'));
assert.match(hubDetailFocused.textContent,/Broken Route/);
click($('hub-mod-detail').querySelector('[data-act=hub-plan]'));
await wait(()=>$('hub-plan').textContent.includes('Missing dependencies'));
assert.match($('hub-plan').textContent,/Not installable/);
assert.equal($('hub-plan').querySelector('[data-act=hub-install]').disabled,true);
// Localisation preview and upload with a dependency and progress.
set('hub-upload-path','C:\\Mods\\AssetPack.zip');
set('hub-upload-localised','[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht');
$('hub-upload-localised').dispatchEvent(new window.Event('input',{bubbles:true}));
await wait(()=>/Name: Apeldoorn -> Amersfoort -> Utrecht/.test($('hub-upload-parsed').textContent)&&/Version: 2\.0/.test($('hub-upload-parsed').textContent));
const depOption=[...$('hub-upload-deps').options].find(o=>o.value==='assetpack');assert(depOption);
chooseOption($('hub-upload-deps'),'assetpack');
holdUpload=true;
click($('hub-upload-btn'));
await wait(()=>!!releaseUpload&&!$('hub-upload-progress').classList.contains('hidden'));
assert.match($('hub-upload-progress').textContent,/Uploading AssetPack\.zip/);
assert.equal($('hub-upload-btn').disabled,true);
releaseUpload();holdUpload=false;releaseUpload=null;
await wait(()=>/Uploaded/.test($('hub-upload-result').textContent));
const uploadCall=[...hubCalls].reverse().find(x=>x.kind==='upload');
assert.deepEqual(uploadCall.body,{path:'C:\\Mods\\AssetPack.zip',dependencies:['assetpack'],localised:'[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht'});
assert.equal($('hub-upload-path').value,'');assert.equal($('hub-upload-localised').value,'');
assert.match($('hub-upload-parsed').textContent,/Paste a localisation fragment/);
assert.match($('hub-upload-localised-hint').textContent,/replaces the optional Name and Version fields/i);
assert.equal([...$('hub-upload-deps').options].filter(o=>o.selected).length,0,'dependency selection is cleared after a successful upload');
await wait(()=>!$('hub-upload-btn').disabled);
// 409 and 502 map to readable errors without a token or key value.
hubUploadReply={status:409,body:{ok:false,error:'A package with this SHA-256 already exists.'}};
set('hub-upload-path','C:\\Mods\\Dup.zip');click($('hub-upload-btn'));
await wait(()=>/Already on the hub/.test($('hub-upload-result').textContent));
assert.match($('hub-upload-result').textContent,/duplicate package/i);
await wait(()=>!$('hub-upload-btn').disabled);
hubUploadReply={status:502,body:{ok:false,error:'Connection refused.'}};
click($('hub-upload-btn'));
await wait(()=>/Hub unavailable/.test($('hub-upload-result').textContent));
hubUploadReply=null;
await wait(()=>!$('hub-upload-btn').disabled);
// Forget token: no remote list, no token rendered, URL retained.
click($('hub-forget'));
await wait(()=>$('hub-status-pill').textContent==='Token missing');
assert.equal($('hub-mods-body').children.length,0);
assert.match($('hub-mods-empty').textContent,/Save the hub URL and token/);
assert.match($('hub-conn-detail').textContent,/no token stored/);
assert.equal($('hub-test').disabled,true);
const forgottenCfg=await (await realFetch(new URL('/api/settings',url),{headers:{'X-TSC-Local':'1'}})).json();
assert.equal(forgottenCfg.config.settings.hub_token_set,false);
assert.equal(forgottenCfg.config.settings.hub_url,'http://hub.test:8088');
assert(!JSON.stringify(forgottenCfg).includes('HUB-SECRET-TOKEN'));
assert(!document.body.textContent.includes('HUB-SECRET-TOKEN'));
await goTab('hub');
assert($('tab-hub').classList.contains('active'));
// Regression: stale previews and update targets are cleared when the install source changes.
const mkPack=(name,rel,text)=>{const p=path.join(tmp,name);fs.mkdirSync(path.dirname(path.join(p,rel)),{recursive:true});fs.writeFileSync(path.join(p,rel),text);return p;};
const regAlpha=mkPack('Source Alpha','Assets/Preview/Alpha.bin','alpha');
const regBeta=mkPack('Source Beta','Assets/Preview/Beta.bin','beta');
const regBase=mkPack('Update Base Pack','Assets/Preview/Base.bin','base');
const regRepl1=mkPack('Update Replacement One','Assets/Preview/Base.bin','base v2');
const regRepl2=mkPack('Update Replacement Two','Assets/Preview/Base.bin','base v3');
await goTab('settings');set('set-root',game);click($('settings-save'));
await wait(()=>$('root-pill').textContent.startsWith('RailWorks:'));
await goTab('install');
set('install-source',regAlpha);click($('install-analyze'));
await wait(()=>$('p-name')&&$('p-name').value==='Source Alpha'&&document.querySelector('[data-act=commit]'));
const alphaToken=previewTokens[previewTokens.length-1];
assert(alphaToken,'real preview token captured');
set('install-source',regBeta);fire($('install-source'),'input');
await wait(()=>$('install-plan').classList.contains('hidden')&&discardCalls.includes(alphaToken));
assert.equal($('install-plan').textContent.trim(),'');
assert(!$('install-plan').textContent.includes('Source Alpha'));
click($('install-analyze'));
await wait(()=>$('p-name')&&$('p-name').value==='Source Beta'&&document.querySelector('[data-act=commit]'));
assert.doesNotMatch($('install-plan').textContent,/Source Alpha|Update target/);
const betaToken=previewTokens[previewTokens.length-1];
browseReply=regAlpha;click($('install-browse'));
await wait(()=>$('install-plan').classList.contains('hidden')&&discardCalls.includes(betaToken));
assert.equal($('install-source').value,regAlpha);
assert.equal($('install-plan').textContent.trim(),'');
set('install-source',regBase);click($('install-analyze'));
await wait(()=>$('p-name')&&$('p-name').value==='Update Base Pack'&&document.querySelector('[data-act=commit]'));
click(document.querySelector('[data-act=commit]'));
await wait(()=>$('install-result').textContent.includes('1 copied / captured'));
set('install-source',regRepl2);click($('install-analyze'));
await wait(()=>$('p-name')&&$('p-name').value==='Update Replacement Two'&&document.querySelector('[data-act=commit]'));
const staleToken=previewTokens[previewTokens.length-1];
assert(staleToken,'stale preview token captured');
await goTab('mods');
await wait(()=>$('mods-body').textContent.includes('Update Base Pack'));
const updateRowBtn=[...$('mods-body').querySelectorAll('[data-act=update]')].find(b=>b.closest('tr').textContent.includes('Update Base Pack'));
assert(updateRowBtn,'Update button for the installed base package');
click(updateRowBtn);
await wait(()=>$('tab-install').classList.contains('active')&&/Updating/.test($('install-plan').textContent)&&discardCalls.includes(staleToken));
assert.match($('install-plan').textContent,/Update Base Pack/);
assert.equal($('install-source').value,'');
set('install-source',regRepl1);click($('install-analyze'));
await wait(()=>document.querySelector('[data-act=commit]')&&/Update preview/.test($('install-plan').textContent)&&previewCalls[previewCalls.length-1].source===regRepl1);
assert.equal($('p-name').value,'Update Base Pack');
assert.match($('install-plan').textContent,/Update preview/);
assert.match($('install-plan').textContent,/Update target/);
assert.match($('install-plan').textContent,/Update Base Pack/);
assert.match(document.querySelector('[data-act=commit]').textContent,/Apply update/);
assert(previewCalls[previewCalls.length-1].update_mod_id>0);
const updateToken=previewTokens[previewTokens.length-1];
set('install-source',regRepl2);fire($('install-source'),'input');
await wait(()=>$('install-plan').classList.contains('hidden')&&discardCalls.includes(updateToken));
assert.equal($('install-plan').textContent.trim(),'');
click($('install-analyze'));
await wait(()=>$('p-name')&&$('p-name').value==='Update Replacement Two'&&document.querySelector('[data-act=commit]'));
assert.match($('install-plan').textContent,/Install preview/);
assert.doesNotMatch($('install-plan').textContent,/Update preview|Update target/);
assert.equal($('p-name').value,'Update Replacement Two');
assert.match(document.querySelector('[data-act=commit]').textContent,/^Install$/);
assert.equal(previewCalls[previewCalls.length-1].update_mod_id,undefined);
const pendingToken=previewTokens[previewTokens.length-1];
click(document.querySelector('[data-act=cancel]'));
await wait(()=>$('install-plan').classList.contains('hidden')&&discardCalls.includes(pendingToken));
console.log('DOM/API smoke passed: all eleven tabs, root status, settings, Manager data card and unchanged reset flow, RailWorks registry card/status/register/errors/escaping, nonmutating preview, stale preview/update-target clearing when the install source changes (typed and browsed) and on Begin update, update replacement flow, accented install, masked dummy key, confirmed uninstall, Fresh Start tab/checklist, confirm gating, reset payload/response and modal error handling, stored-key form/prompt selection with key_id-only requests, Hub connection/remote list/localisation preview/upload/plan/install with partial-failure results. Not a browser rendering test.');
}finally{server.kill();fs.rmSync(tmp,{recursive:true,force:true});}})().catch(e=>{console.error(e);process.exit(1);});
