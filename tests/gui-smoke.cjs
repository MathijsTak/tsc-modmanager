const {parseHTML}=require('linkedom');const {spawn}=require('node:child_process');const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
(async()=>{const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'tsc-dom-'));const game=path.join(tmp,'RailWorks'),pack=path.join(tmp,'Café Pack'),asset='Assets/Atelier/Pack/Café [v2].bin';fs.mkdirSync(path.join(game,'Assets'),{recursive:true});fs.mkdirSync(path.dirname(path.join(pack,asset)),{recursive:true});fs.writeFileSync(path.join(pack,asset),'expected');const server=spawn('python3',['-u','app.py','--port','0','--no-browser','--data',path.join(tmp,'data')],{stdio:['ignore','pipe','inherit']});try{const url=await new Promise((resolve,reject)=>{let text='';server.stdout.on('data',d=>{text+=d;const m=text.match(/http:\/\/127\.0\.0\.1:\d+\//);if(m)resolve(m[0]);});server.once('exit',n=>reject(Error(`server stopped ${n}`)));});
const {document,window}=parseHTML(fs.readFileSync('web/index.html','utf8'));const seen=[];
for(const e of document.querySelectorAll('input'))if(e.value===undefined)e.value='';for(const e of document.querySelectorAll('select'))if(e.value===undefined)Object.defineProperty(e,'value',{get:()=>e.querySelector('option')?.getAttribute('value')||e.querySelector('option')?.textContent||''});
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
const realFetch=fetch;
const fire=(el,type,init={})=>{const ev=new window.Event(type,{bubbles:true});for(const [k,v] of Object.entries(init))Object.defineProperty(ev,k,{value:v});el.dispatchEvent(ev);};
vm.runInNewContext(fs.readFileSync('web/app.js','utf8'),{document,setTimeout:(fn,ms)=>{const timer=setTimeout(fn,ms);timer.unref();return timer;},confirm:()=>true,fetch:async (resource,opts={})=>{const target=new URL(resource,url);
  if(target.pathname==='/api/fresh/reset'){const resetBody=JSON.parse(opts.body||'{}');resetCalls.push(resetBody);if(!resetBody.keep_settings){registrySavedRoot='';mockSettingsCleared=true;}if(holdReset)await new Promise(resolve=>{releaseReset=resolve;});if(resetFail)return {ok:false,status:resetFail.status,json:async()=>({ok:false,error:resetFail.error})};freshState={fresh_start:true,checklist:freshState.checklist.map((x,i)=>({...x,done:i===0?true:x.done}))};return {ok:true,status:200,json:async()=>({ok:true,...resetPayload})};}
  if(target.pathname==='/api/registry/status'){registryStatusCalls++;const body=registryStatusBody();if(registryOverride)Object.assign(body,registryOverride);return {ok:true,status:200,json:async()=>body};}
  if(target.pathname==='/api/registry/register'){registerCalls.push(JSON.parse(opts.body||'{}'));const rep=registerReply;return {ok:rep.status>=200&&rep.status<300,status:rep.status,json:async()=>rep.body};}
  const r=await realFetch(target,opts);
  if(target.pathname==='/api/settings'&&opts.method==='POST')mockSettingsCleared=false;
  if(target.pathname==='/api/state'){const d=await r.json();seen.push([resource,r.status]);const cfg=mockSettingsCleared?{...d.config,settings:{...d.config.settings,railworks_root:''},root_status:{...d.config.root_status,configured:false,valid:false,path:'',message:'No RailWorks folder saved yet.'}}:d.config;return {ok:r.ok,status:r.status,json:async()=>({...d,config:cfg,summary:{...d.summary,launched_with_fresh:launchedWithFresh,root:mockSettingsCleared?'':d.summary.root,root_status:cfg?.root_status||d.summary.root_status},fresh_start:freshState.fresh_start,checklist:freshState.checklist})};}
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
console.log('DOM/API smoke passed: all ten tabs, root status, settings, Manager data card and unchanged reset flow, RailWorks registry card/status/register/errors/escaping, nonmutating preview, accented install, masked dummy key, confirmed uninstall, Fresh Start tab/checklist, confirm gating, reset payload/response and modal error handling. Not a browser rendering test.');
}finally{server.kill();fs.rmSync(tmp,{recursive:true,force:true});}})().catch(e=>{console.error(e);process.exit(1);});
