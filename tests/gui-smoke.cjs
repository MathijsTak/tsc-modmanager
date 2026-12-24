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
const realFetch=fetch;
const fire=(el,type,init={})=>{const ev=new window.Event(type,{bubbles:true});for(const [k,v] of Object.entries(init))Object.defineProperty(ev,k,{value:v});el.dispatchEvent(ev);};
vm.runInNewContext(fs.readFileSync('web/app.js','utf8'),{document,setTimeout:(fn,ms)=>{const timer=setTimeout(fn,ms);timer.unref();return timer;},confirm:()=>true,fetch:async (resource,opts={})=>{const target=new URL(resource,url);
  if(target.pathname==='/api/fresh/reset'){resetCalls.push(JSON.parse(opts.body||'{}'));if(holdReset)await new Promise(resolve=>{releaseReset=resolve;});if(resetFail)return {ok:false,status:resetFail.status,json:async()=>({ok:false,error:resetFail.error})};freshState={fresh_start:true,checklist:freshState.checklist.map((x,i)=>({...x,done:i===0?true:x.done}))};return {ok:true,status:200,json:async()=>({ok:true,...resetPayload})};}
  const r=await realFetch(target,opts);
  if(target.pathname==='/api/state'){const d=await r.json();seen.push([resource,r.status]);return {ok:r.ok,status:r.status,json:async()=>({...d,summary:{...d.summary,launched_with_fresh:launchedWithFresh},fresh_start:freshState.fresh_start,checklist:freshState.checklist})};}
  seen.push([resource,r.status]);return r;},navigator:{clipboard:{writeText:async()=>{}}}});
const $=id=>document.getElementById(id); const click=(e)=>e.dispatchEvent(new window.Event('click',{bubbles:true})); const tab=id=>click(document.querySelector(`[data-tab=${id}]`));const set=(id,v)=>{$(id).value=v;};const wait=async(fn)=>{for(let j=0;j<500;j++){if(fn())return;await new Promise(r=>setTimeout(r,10));}throw Error(`Timed out; ${JSON.stringify(seen)}; ${$('toasts').textContent}`);};
await wait(()=>$('stat-cards').children.length);tab('settings');set('set-root',game);click($('settings-save'));await wait(()=>$('root-pill').textContent.startsWith('RailWorks:'));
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
fire(document,'keydown',{key:'Escape'});await wait(()=>$('modal').classList.contains('hidden'));assert.equal(resetCalls.length,0);
// Submit: exact payload, response handling, archive path, refreshed state/checklist, tabs usable.
click($('fresh-reset-btn'));await wait(()=>!$('modal').classList.contains('hidden'));
setConfirm('FRESH');$('fresh-keep-settings').checked=true;click($('fresh-submit'));
await wait(()=>resetCalls.length===1&&$('modal').classList.contains('hidden'));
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
console.log('DOM/API smoke passed: all ten tabs, root status, settings, nonmutating preview, accented install, masked dummy key, confirmed uninstall, Fresh Start tab/checklist, confirm gating, reset payload/response and modal error handling. Not a browser rendering test.');
}finally{server.kill();fs.rmSync(tmp,{recursive:true,force:true});}})().catch(e=>{console.error(e);process.exit(1);});
