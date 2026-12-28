const {parseHTML}=require('linkedom');const {spawn}=require('node:child_process');const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
(async()=>{const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'tsc-dom-'));const game=path.join(tmp,'RailWorks'),pack=path.join(tmp,'Café Pack'),asset='Assets/Atelier/Pack/Café [v2].bin';fs.mkdirSync(path.join(game,'Assets'),{recursive:true});fs.mkdirSync(path.dirname(path.join(pack,asset)),{recursive:true});fs.writeFileSync(path.join(pack,asset),'expected');const server=spawn('python3',['-u','app.py','--port','0','--no-browser','--data',path.join(tmp,'data')],{stdio:['ignore','pipe','inherit']});try{const url=await new Promise((resolve,reject)=>{let text='';server.stdout.on('data',d=>{text+=d;const m=text.match(/http:\/\/127\.0\.0\.1:\d+\//);if(m)resolve(m[0]);});server.once('exit',n=>reject(Error(`server stopped ${n}`)));});
const {document,window}=parseHTML(fs.readFileSync('web/index.html','utf8'));const seen=[];
for(const e of document.querySelectorAll('input'))if(e.value===undefined)e.value='';for(const e of document.querySelectorAll('select'))if(e.value===undefined)Object.defineProperty(e,'value',{get:()=>{const option=e.querySelector('option[selected]')||e.querySelector('option');return option?.getAttribute('value')??option?.textContent??'';},set:v=>{const opts=[...e.options];opts.forEach(o=>{o.selected=false;o.removeAttribute('selected');});const hit=opts.find(o=>String(o.getAttribute('value')??o.textContent??'')===String(v));if(hit){hit.selected=true;hit.setAttribute('selected','');}}});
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
const hubCalls=[],previewCalls=[],commitCalls=[],allCommitCalls=[],discardCalls=[],previewTokens=[],mockPlanNames=new Map();let browseReply=[];
const browseCalls=[],diagnosticCalls=[],downloadClicks=[],downloadBlobs=[];
let diagnosticReply=null,previewOverride=null,commitOverride=null;
let trackedPreviewOverride=null,trackedUploadOverride=null,trackedFilesOverride=null,clockOffset=0;
const localDate=class extends Date{static now(){return Date.now()+clockOffset;}};
const localURL=class extends URL{
  static createObjectURL(blob){downloadBlobs.push(blob);return `blob:synthetic/${downloadBlobs.length}`;}
  static revokeObjectURL(){}
};
const copiedKeyIds=[],clipboardWrites=[];let keyReadHold=null;
let hubInstallReply=null,hubPlanOverride=null,mockPlanSeq=0;
let catalogueHold=null,planHold=null,hubInstallHold=null,hubDetailHold=null;
let scanStub=false,scanStarts=0,scanPolls=0,allowScanFinish=null;
let scanJobOverride=null,scanRoutesOverride=null,savedRoutesOverride=null;
let scanHang=false,scanCancelCalls=0,scanCancelReply=null;
let evidenceStub=false,routeDetailHold=null,missingHold=null,libraryHold=null;
const evidencePath=leaf=>`Assets/Fixture/Shared/${leaf}.bin`;
const fixtureScope=(type,id='',route='fixture-a')=>({route_id:route,route_name:route==='fixture-a'?'Fixture A':'Fixture B',scope_type:type,scenario_id:id,aggregate:type==='aggregate',scope_name:id?'Scenario: Night':''});
const routeScope=fixtureScope('route'),nightScope=fixtureScope('scenario','night'),aggregateScope=fixtureScope('aggregate'),unknownScope=fixtureScope('unknown_scenario'),otherScope=fixtureScope('scenario','night','fixture-b');
const fixtureOwners={1:'Alpha & Co',2:'Beta'};
const evidenceRow=(kind,leaf,scope,ids=[])=>({...scope,asset_path:evidencePath(leaf),provider:'Fixture',product:'Shared',evidence_state:kind,presence:kind==='missing'?'missing':kind==='unknown'?'unknown':'present',presence_evidence:{loose:kind==='ambiguous'||kind==='unmanaged',archives:leaf==='owned'?['Assets/Fixture/Shared/Pack.ap']:[]},owner_mod_ids:ids,owner_mod_names:ids.map(id=>fixtureOwners[id]),owner_evidence:ids.map(id=>({mod_id:id,mod_name:fixtureOwners[id],match_kind:leaf==='owned'?'archive_member':'reference_path',matched_path:leaf==='owned'?'Assets/Fixture/Shared/Pack.ap':evidencePath(leaf)}))});
const fixtureGroup=(kind,id,label,items)=>{const ids=[...new Set(items.flatMap(row=>row.owner_mod_ids))];return {kind,state:kind,group_id:id,label,owner_mod_ids:ids,owner_mod_names:ids.map(id=>fixtureOwners[id]),asset_count:new Set(items.map(row=>row.asset_path)).size,route_count:1,dependent_count:new Set(items.filter(row=>row.owner_mod_ids.length).map(row=>row.scope_type)).size,rows:items};};
const assetGroups=[
  fixtureGroup('owned','mod:1',fixtureOwners[1],[evidenceRow('owned','owned',routeScope,[1]),evidenceRow('owned','owned',nightScope,[1])]),
  fixtureGroup('ambiguous','ambiguous:1,2','Ambiguous ownership: Alpha & Co, Beta',[evidenceRow('ambiguous','<shared>',aggregateScope,[1,2])]),
  fixtureGroup('unmanaged','unmanaged','Unmanaged files',[evidenceRow('unmanaged','free',nightScope)]),
  fixtureGroup('missing','missing','Missing assets',[evidenceRow('missing','tracked-missing',nightScope,[2]),evidenceRow('missing','untracked-missing',unknownScope)]),
  fixtureGroup('unknown','unknown','Presence unknown',[evidenceRow('unknown','unknown',routeScope)]),
];
const fixtureRoutes=[{route_id:'fixture-a',name:'Fixture A',scans:[],asset_count:6,missing_count:2,unknown_count:1},{route_id:'fixture-b',name:'Fixture B',scans:[],asset_count:1,missing_count:1,unknown_count:0}];
const fixtureRouteDetail={...fixtureRoutes[0],asset_groups:assetGroups,rows:assetGroups.flatMap(group=>group.rows),dependent_scopes:[{...routeScope,state:'dependent',owner_mod_ids:[1],owner_mod_names:[fixtureOwners[1]],asset_count:1},{...nightScope,state:'dependent',owner_mod_ids:[1,2],owner_mod_names:Object.values(fixtureOwners),asset_count:2},{...aggregateScope,state:'dependent',owner_mod_ids:[1,2],owner_mod_names:Object.values(fixtureOwners),asset_count:1}]};
const fixtureMissing=[...assetGroups.find(group=>group.kind==='missing').rows,evidenceRow('missing','other-missing',otherScope)].map(row=>({...row,ref_count:1,routes:[row.route_id],scopes:[row]}));
const hubMods=[
  {id:1,slug:'route',name:'Apeldoorn -> Amersfoort -> Utrecht',parsed_name:'Apeldoorn -> Amersfoort -> Utrecht',parsed_version:'2.0',version:'2.0',provider:'Fixture',product:'Routes',category:'freeware',size_bytes:2097152,state:'ready',sha256:'a'.repeat(64),localised_raw:'[V2.0] -> Apeldoorn -> Amersfoort -> Utrecht',dependencies:[{slug:'assetpack',name:'Asset Pack',missing:false}]},
  {id:2,slug:'assetpack',name:'Asset Pack',version:'1.2',provider:'Fixture',product:'Assets',category:'freeware',size_bytes:1048576,state:'ready',sha256:'b'.repeat(64),localised_raw:'',dependencies:[]},
  {id:3,slug:'broken',name:'Broken Route',version:'1.0',provider:'Fixture',size_bytes:512,state:'ready',sha256:'c'.repeat(64),localised_raw:'Broken Route',dependencies:[{slug:'ghost',name:'Ghost',missing:true}]},
  {id:4,slug:'unfinished',name:'Incomplete reservation',version:'1.0',provider:'Fixture',size_bytes:512,state:'reserved',sha256:'d'.repeat(64),dependencies:[]},
];
const installFixture=(source,name)=>{const token='mock-plan-'+(++mockPlanSeq);mockPlanNames.set(token,{name});return {token,source,source_type:'zip',file_count:1,total_size:4,detected:{name,version:'1.0',provider:'Fixture',product:'Pack',category:'freeware'},warnings:[],needs_run:false,files:[{source:'Fixture/file.bin',target:'Assets/Fixture/file.bin',size:4,conflict:{exists:false,blocked:false,owner:''}}],excluded:[],docs:[],readme:'',readme_name:'',update:null,license_required:true};};
const jsonReply=(status,body)=>({ok:status>=200&&status<300,status,json:async()=>body});
const realFetch=fetch;
const fire=(el,type,init={})=>{const ev=new window.Event(type,{bubbles:true});for(const [k,v] of Object.entries(init))Object.defineProperty(ev,k,{value:v});el.dispatchEvent(ev);};
vm.runInNewContext(fs.readFileSync('web/app.js','utf8'),{document,Event:window.Event,AbortController,URL:localURL,Date:localDate,Blob,clearTimeout,setTimeout:(fn,ms)=>{const timer=setTimeout(fn,ms);timer.unref();return timer;},confirm:()=>true,fetch:async (resource,opts={})=>{const target=new URL(resource,url);assert.equal(target.origin,new URL(url).origin,'UI may only contact its local backend');
  if(target.pathname==='/api/fresh/reset'){const resetBody=JSON.parse(opts.body||'{}');resetCalls.push(resetBody);if(!resetBody.keep_settings){registrySavedRoot='';mockSettingsCleared=true;}if(holdReset)await new Promise(resolve=>{releaseReset=resolve;});if(resetFail)return {ok:false,status:resetFail.status,json:async()=>({ok:false,error:resetFail.error})};freshState={fresh_start:true,checklist:freshState.checklist.map((x,i)=>({...x,done:i===0?true:x.done}))};return {ok:true,status:200,json:async()=>({ok:true,...resetPayload})};}
  if(target.pathname==='/api/registry/status'){registryStatusCalls++;const body=registryStatusBody();if(registryOverride)Object.assign(body,registryOverride);return {ok:true,status:200,json:async()=>body};}
  if(target.pathname==='/api/registry/register'){registerCalls.push(JSON.parse(opts.body||'{}'));const rep=registerReply;return {ok:rep.status>=200&&rep.status<300,status:rep.status,json:async()=>rep.body};}
  if(target.pathname==='/api/hub/test'){hubCalls.push({kind:'test'});return jsonReply(200,{ok:true,version:'0.7.0'});}
  if(target.pathname==='/api/hub/mods'&&(!opts.method||opts.method==='GET')){hubCalls.push({kind:'mods'});await catalogueHold?.();return jsonReply(200,{ok:true,mods:hubMods});}
  const hubPlanMatch=target.pathname.match(/^\/api\/hub\/mods\/([^/]+)\/plan$/);
  if(hubPlanMatch){const id=decodeURIComponent(hubPlanMatch[1]);hubCalls.push({kind:'plan',id});await planHold?.();if(hubPlanOverride)return jsonReply(200,hubPlanOverride);if(id==='3')return jsonReply(200,{ok:true,installable:false,mods:[{...hubMods[2]}],missing:[{slug:'ghost',name:'Ghost'}],cycle:[]});return jsonReply(200,{ok:true,installable:true,mods:[{id:2,slug:'assetpack',name:'Asset Pack',version:'1.2',size_bytes:1048576,installed:true},{id:1,slug:'route',name:'Apeldoorn -> Amersfoort -> Utrecht',version:'2.0',size_bytes:2097152,installed:false,selected:true}],missing:[],cycle:[]});}
  if(target.pathname==='/api/hub/install'){const body=JSON.parse(opts.body||'{}');hubCalls.push({kind:'install',body});await hubInstallHold?.();const rep=hubInstallReply||{result:{mods:[{slug:'assetpack',name:'Asset Pack',status:'skipped',reason:'Already installed'},{slug:'route',name:'Apeldoorn -> Amersfoort -> Utrecht',status:'installed'}],installed:1,skipped:1,failed:0}};return jsonReply(200,{ok:true,...rep});}
  if(target.pathname==='/api/hub/mods/2'){hubCalls.push({kind:'detail',id:2});await hubDetailHold?.();return jsonReply(200,{ok:true,mod:{...hubMods[1],localised_raw:'Synthetic late detail'}});}
  if(savedRoutesOverride&&target.pathname==='/api/routes')return jsonReply(200,{ok:true,routes:await savedRoutesOverride()});
  if(evidenceStub&&target.pathname==='/api/routes')return jsonReply(200,{ok:true,routes:fixtureRoutes});
  if(evidenceStub&&target.pathname==='/api/routes/fixture-a'){const reply=await routeDetailHold?.();return reply||jsonReply(200,{ok:true,...fixtureRouteDetail});}
  if(evidenceStub&&target.pathname==='/api/routes/fixture-b')return jsonReply(200,{ok:true,...fixtureRoutes[1],rows:[{asset_path:evidencePath('legacy-only'),scope_name:'Saved Night label',owner_mod_name:'Legacy candidate',state:'missing'}]});
  if(evidenceStub&&target.pathname==='/api/missing'){const reply=await missingHold?.();return reply||jsonReply(200,{ok:true,missing:fixtureMissing});}
  if(evidenceStub&&target.pathname==='/api/library/provide'){await libraryHold?.();return jsonReply(200,{ok:true,providers:[{path:'Synthetic library candidate.zip',entry:evidencePath('tracked-missing')}]});}
  if(scanStub&&target.pathname==='/api/scanner/routes'){
    const routes=await scanRoutesOverride?.()||[{route_id:'synthetic-route',name:'Synthetic route',scenarios:2}];
    return jsonReply(200,{ok:true,routes,root_status:{valid:true,path:game}});
  }
  if(scanStub&&target.pathname==='/api/scanner/run'){scanStarts++;return jsonReply(200,{ok:true,job_id:'synthetic'});}
  if(scanStub&&target.pathname==='/api/scanner/jobs/synthetic/cancel'){
    if((opts.method||'GET')!=='POST')throw Error('Cancel must use POST');
    scanCancelCalls++;
    return jsonReply(200,{ok:true,job:await (scanCancelReply?scanCancelReply():{state:'cancelled',error:'Scan cancelled.',result:null,progress:{current:0,total:0,label:'Scan cancelled'}})});
  }
  if(scanStub&&target.pathname==='/api/scanner/jobs/synthetic'){
    if(scanHang)return new Promise((resolve,reject)=>{const signal=opts.signal,abort=()=>{const err=Error('The operation was aborted.');err.name='AbortError';reject(err);};if(!signal)return reject(Error('A hung scanner poll must carry a request timeout signal'));if(signal.aborted)return abort();signal.addEventListener('abort',abort);});
    scanPolls++;
    if(scanJobOverride)return jsonReply(200,{ok:true,job:await scanJobOverride()});
    if(scanPolls===1)return jsonReply(200,{ok:true,job:{state:'running',progress:{current:0,total:0,label:'Starting scanner…'}}});
    if(scanPolls===2)return jsonReply(200,{ok:true,job:{state:'running',progress:{current:1,total:3,label:'Scanned route'}}});
    await new Promise(resolve=>{allowScanFinish=resolve;});
    return jsonReply(200,{ok:true,job:{state:'done',progress:{current:3,total:3,label:'Scan complete'},result:{routes:1,scenarios:2,files:5,references:8}}});
  }
  if(target.pathname==='/api/hub/upload'){hubCalls.push({kind:'upload'});throw Error('Unexpected raw upload; no remote I/O allowed in this DOM smoke');}
  if(target.pathname==='/api/hub/upload/tracked/preview'){const body=JSON.parse(opts.body||'{}');hubCalls.push({kind:'tracked-preview',body});const response=await realFetch(target,opts);if(trackedPreviewOverride)return trackedPreviewOverride(response);return response;}
  if(target.pathname==='/api/hub/upload/tracked/files'){const body=JSON.parse(opts.body||'{}');hubCalls.push({kind:'tracked-files',body});if(!trackedFilesOverride)throw Error('Unexpected tracked file page; no remote I/O allowed in this DOM smoke');return trackedFilesOverride(body);}
  if(target.pathname==='/api/hub/upload/tracked'){const body=JSON.parse(opts.body||'{}');hubCalls.push({kind:'tracked-upload',body});if(!trackedUploadOverride)throw Error('Unexpected tracked publish; no remote I/O allowed in this DOM smoke');return trackedUploadOverride(body);}
  if(/^\/api\/keys\/\d+$/.test(target.pathname)&&opts.method==='GET'){assert.equal(opts.cache,'no-store');copiedKeyIds.push(Number(target.pathname.split('/').at(-1)));await keyReadHold?.();}
  if(target.pathname==='/api/install/preview'){const body=JSON.parse(opts.body||'{}');previewCalls.push(body);const reply=await previewOverride?.(body);if(reply)return reply;if(body.key_id!=null)return jsonReply(200,{ok:true,plan:{...installFixture(body.source,'Stored Key Route')}});if(typeof body.password==='string'&&body.password!=='')return jsonReply(200,{ok:true,plan:{...installFixture(body.source,'One-off Key Route')}});if(/Protected/i.test(String(body.source||'')))return jsonReply(400,{ok:false,error:'This package is password protected. Enter the vendor key or choose a stored key.'});}
  if(target.pathname==='/api/install/commit'){const body=JSON.parse(opts.body||'{}');allCommitCalls.push(body);const reply=await commitOverride?.(body);if(reply)return reply;if(String(body.token||'').startsWith('mock-plan-')){commitCalls.push(body);const meta=mockPlanNames.get(body.token)||{name:'Mock mod'};return jsonReply(200,{ok:true,result:{name:meta.name,status:'installed',copied:1,skipped:0,failed:[],warnings:[],log:'mock commit'}});}}
  if(target.pathname==='/api/install/preview'){const r=await realFetch(target,opts);try{const d=await r.clone().json();if(d.plan&&d.plan.token)previewTokens.push(d.plan.token);}catch(e){}return r;}
  if(target.pathname==='/api/install/discard'){const body=JSON.parse(opts.body||'{}');discardCalls.push(body.token);if(body.token.startsWith('mock-plan-'))return jsonReply(200,{ok:true});}
  if(target.pathname==='/api/browse'){const body=JSON.parse(opts.body||'{}');browseCalls.push(body);return jsonReply(200,{ok:true,paths:browseReply});}
  if(target.pathname==='/api/diagnostics'){diagnosticCalls.push({method:opts.method,body:opts.body&&JSON.parse(opts.body)});if(opts.method==='GET'){assert.equal(opts.cache,'no-store');if(diagnosticReply)return jsonReply(200,diagnosticReply);}}
  const r=await realFetch(target,opts);
  if(target.pathname==='/api/settings'&&opts.method==='POST')mockSettingsCleared=false;
  if(target.pathname==='/api/state'){const d=await r.json();seen.push([resource,r.status]);const base=mockSettingsCleared?{...d.config,settings:{...d.config.settings,railworks_root:''},root_status:{...d.config.root_status,configured:false,valid:false,path:'',message:'No RailWorks folder saved yet.'}}:d.config;const cfg=base;return {ok:r.ok,status:r.status,json:async()=>({...d,config:cfg,summary:{...d.summary,launched_with_fresh:launchedWithFresh,root:mockSettingsCleared?'':d.summary.root,root_status:cfg?.root_status||d.summary.root_status},fresh_start:freshState.fresh_start,checklist:freshState.checklist})};}
  seen.push([resource,r.status]);return r;},navigator:{clipboard:{writeText:async value=>{clipboardWrites.push(value);}}}});
const $=id=>document.getElementById(id); const click=(e)=>e.dispatchEvent(new window.Event('click',{bubbles:true})); const tab=id=>click(document.querySelector(`[data-tab=${id}]`));const set=(id,v)=>{$(id).value=v;};const wait=async(fn)=>{for(let j=0;j<500;j++){if(fn())return;await new Promise(r=>setTimeout(r,10));}throw Error(`Timed out; ${JSON.stringify(seen)}; ${$('toasts').textContent}`);};
document.body.addEventListener('click',e=>{if(e.target.tagName==='A'&&e.target.hasAttribute('download'))downloadClicks.push({href:e.target.href,name:e.target.getAttribute('download')});});
const assertIndeterminate=el=>{assert(el&&!el.classList.contains('hidden'),'progress is visible');assert.equal(el.tagName,'PROGRESS');assert(el.getAttribute('aria-label'));assert.equal(el.hasAttribute('value'),false);};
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
// Scanner starts indeterminate and uses only the measured counts returned by its job API.
scanStub=true;await goTab('scanner');await wait(()=>$('scanner-routes-body').textContent.includes('Synthetic route'));
document.querySelector('.scan-route-check').setAttribute('checked','');
click($('scan-start'));await wait(()=>$('scan-progress-label').textContent==='Starting scanner…');
assertIndeterminate($('scan-progress-bar'));assert.equal($('scan-start').disabled,true);
click($('scan-start'));assert.equal(scanStarts,1);
await wait(()=>$('scan-progress-bar').getAttribute('value')==='1');
assert.equal($('scan-progress-bar').getAttribute('max'),'3');assert.match($('scan-progress-label').textContent,/1 of 3/);
await wait(()=>allowScanFinish);allowScanFinish();
await wait(()=>$('scan-result').textContent.includes('Scan complete')&&!$('scan-start').disabled);
assert.equal($('scan-progress-bar').getAttribute('value'),'3');assert.equal($('scan-progress-bar').getAttribute('max'),'3');

// An HTTP-successful partial job is terminal, even with no error and no known denominator.
let releasePartialJob,releaseStaleScanner,releaseStaleRoutes;
const keptScan={route_id:'synthetic-route',name:'Synthetic route',scenarios:2,scanned:true,last_scan:'2026-12-24T10:00:00'};
const savedScan={route_id:'new-synthetic-route',name:'Newly saved synthetic route',scenarios:0,scanned:true,last_scan:'2026-12-27T14:00:00'};
scanJobOverride=()=>new Promise(resolve=>{releasePartialJob=resolve;});
const partialPollStart=scanPolls;
click($('scan-start'));await wait(()=>releasePartialJob);
assert.equal($('scan-start').disabled,true);
await goTab('dashboard');
scanRoutesOverride=()=>new Promise(resolve=>{releaseStaleScanner=resolve;});
await goTab('scanner');await wait(()=>releaseStaleScanner);
scanRoutesOverride=()=>[keptScan,savedScan];
savedRoutesOverride=()=>new Promise(resolve=>{releaseStaleRoutes=resolve;});
await goTab('routes');await wait(()=>releaseStaleRoutes);
savedRoutesOverride=()=>[keptScan,savedScan];
const partialStateRefreshes=seen.filter(([path])=>path==='/api/state').length;
releasePartialJob({state:'partial',error:null,progress:{current:2,total:0,label:'Scan incomplete'},result:{partial:true,saved_routes:1,skipped_routes:2,routes:1,scenarios:1,files:4,references:5,warning_count:2,warnings:['<b>Could not read scenario metadata</b>']}});
await wait(()=>$('scan-result').textContent.includes('Scan incomplete')&&!$('scan-start').disabled);
assert.match($('scan-result').textContent,/1 route saved/i);
assert.match($('scan-result').textContent,/2 routes skipped/i);
assert.match($('scan-result').textContent,/previously saved evidence was kept where available/i);
assert.match($('scan-result').textContent,/Warnings \(2, showing first 1\)/);
assert.match($('scan-result').textContent,/<b>Could not read scenario metadata<\/b>/);
assert.equal($('scan-result').querySelector('b'),null);
assert.equal($('scan-result').getAttribute('role'),'status');
assert.equal($('scan-progress-label').getAttribute('role'),'status');
assert.match($('scan-progress-label').textContent,/Scan incomplete/i);
assert(!$('scan-progress-bar').hasAttribute('value'));
assert($('scan-progress-bar').classList.contains('hidden'));
assert.doesNotMatch($('scan-result').textContent+$('scan-progress-label').textContent+$('scan-log').textContent,/Scan complete/i);
await wait(()=>$('scanner-routes-body').textContent.includes(savedScan.name)&&$('routes-body').textContent.includes(savedScan.name)&&seen.filter(([path])=>path==='/api/state').length>partialStateRefreshes);
releaseStaleScanner([{...keptScan,last_scan:'Stale before terminal'}]);
releaseStaleRoutes([{...keptScan,name:'Stale saved routes'}]);
await new Promise(resolve=>setTimeout(resolve,700));
assert.equal(scanPolls,partialPollStart+1,'partial must not schedule another job poll');
assert.match($('scanner-routes-body').textContent,/2026-12-24T10:00:00/);
assert($('scanner-routes-body').textContent.includes(savedScan.name));
assert(!$('scanner-routes-body').textContent.includes('Stale before terminal'));
assert($('routes-body').textContent.includes(savedScan.name));
assert(!$('routes-body').textContent.includes('Stale saved routes'));
assert.equal($('routes-refresh').disabled,false);
savedRoutesOverride=null;
assert($('tab-routes').classList.contains('active'),'completion must not take over navigation');

// A subsequent error retains its failure presentation, not the previous partial result.
await goTab('scanner');await wait(()=>$('page-load-status').textContent==='Scanner ready.');
scanJobOverride=()=>({state:'error',error:'Synthetic scanner failure',result:null,progress:{current:1,total:3,label:'Scanning'}});
click($('scan-start'));
await wait(()=>$('scan-result').textContent.includes('Synthetic scanner failure')&&!$('scan-start').disabled);
assert.equal($('scan-progress-label').textContent,'Scan failed.');
assert($('scan-progress-bar').classList.contains('hidden'));
assert.doesNotMatch($('scan-result').textContent,/Scan (incomplete|complete)/i);

// S8-04: a running scan can be cancelled; the UI only claims it stopped once the job is terminal.
assert($('scan-cancel').classList.contains('hidden'),'Cancel scan is hidden before a job is active');
scanJobOverride=()=>({state:'running',progress:{current:1,total:3,label:'Scanned route'},result:null,error:null});
click($('scan-start'));
await wait(()=>!$('scan-cancel').classList.contains('hidden')&&!$('scan-cancel').disabled);
assert.equal($('scan-cancel').textContent,'Cancel scan');
assert.equal($('scan-check').classList.contains('hidden'),true);
assert.equal($('scan-start').disabled,true);
let releaseCancelPoll=null;
scanJobOverride=()=>new Promise(resolve=>{releaseCancelPoll=resolve;});
await wait(()=>releaseCancelPoll);
const cancelCallsBefore=scanCancelCalls;
scanCancelReply=()=>({state:'running',progress:{current:1,total:3,label:'Scanned route'},result:null,error:null});
click($('scan-cancel'));
await wait(()=>scanCancelCalls===cancelCallsBefore+1&&/Cancellation requested/.test($('scan-progress-label').textContent));
assert.equal($('scan-cancel').disabled,true,'cancel is disabled while the request is pending');
assert.match($('scan-cancel').textContent,/Cancelling scan/);
assert.doesNotMatch($('scan-result').textContent,/cancelled|stopped/i,'the UI must not claim the scan stopped before the server confirms');
assert.doesNotMatch($('scan-result').textContent,/Scan (complete|incomplete|failed)/i);
releaseCancelPoll({state:'running',progress:{current:2,total:3,label:'Late stale route'},result:null,error:null});
await new Promise(resolve=>setTimeout(resolve,50));
assert.doesNotMatch($('scan-progress-label').textContent,/2 of 3|Late stale/,'a stale poll reply must not overwrite the cancelling status');
scanJobOverride=()=>({state:'cancelled',error:'Scan cancelled.',progress:{current:2,total:3,label:'Scan cancelled'},result:null});
await wait(()=>$('scan-result').textContent.includes('Scan cancelled.'));
assert.equal($('scan-progress-label').textContent,'Scan cancelled.');
assert.equal($('scan-progress-bar').classList.contains('hidden'),true);
assert.equal($('scan-cancel').classList.contains('hidden'),true);
assert.equal($('scan-check').classList.contains('hidden'),true);
await wait(()=>!$('scan-start').disabled);

// A server-side timeout is an explicit terminal outcome that re-enables the controls.
scanJobOverride=()=>({state:'running',progress:{current:1,total:4,label:'Scanned route'},result:null,error:null});
click($('scan-start'));
await wait(()=>!$('scan-cancel').classList.contains('hidden')&&!$('scan-cancel').disabled);
scanJobOverride=()=>({state:'timeout',error:'Scan timed out after 30 minutes.',progress:{current:1,total:4,label:'Scan timed out'},result:null});
await wait(()=>$('scan-result').textContent.includes('Scan timed out after 30 minutes.'));
assert.equal($('scan-progress-label').textContent,'Scan timed out.');
assert.equal($('scan-progress-bar').classList.contains('hidden'),true);
assert.equal($('scan-cancel').classList.contains('hidden'),true);
await wait(()=>!$('scan-start').disabled);

// Bounded overall wait: the client stops waiting, says so, and keeps the job recoverable.
scanJobOverride=()=>({state:'running',progress:{current:1,total:9,label:'Scanning routes'},result:null,error:null});
click($('scan-start'));
await wait(()=>!$('scan-cancel').classList.contains('hidden'));
const boundedPolls=scanPolls;
await wait(()=>scanPolls>boundedPolls+1);
clockOffset+=36*60*1000;
await wait(()=>$('scan-result').textContent.includes('still running after 35 minutes'));
assert.match($('scan-result').textContent,/job synthetic/);
assert.match($('scan-result').textContent,/Nothing was cancelled/i);
assert.match($('scan-result').textContent,/Cancel scan/);
assert.equal($('scan-progress-label').textContent,'Scan still running.');
assert.equal($('scan-cancel').classList.contains('hidden'),false);
assert.equal($('scan-cancel').disabled,false);
assert.equal($('scan-start').disabled,true,'a retained running job keeps Start scan disabled');
await wait(()=>!$('scan-check').classList.contains('hidden')&&!$('scan-check').disabled);
clockOffset=0;
scanJobOverride=()=>({state:'timeout',error:'Scan timed out.',progress:{current:1,total:9,label:'Scan timed out'},result:null});
click($('scan-check'));
await wait(()=>$('scan-result').textContent.includes('Scan timed out.'));
await wait(()=>!$('scan-start').disabled&&$('scan-cancel').classList.contains('hidden'));

// A hung job poll is aborted by its per-request timeout instead of blocking the scan forever.
scanJobOverride=null;scanHang=true;
click($('scan-start'));
await wait(()=>!$('scan-cancel').classList.contains('hidden'));
assert.equal($('scan-start').disabled,true);
clockOffset+=31*1000;
await wait(()=>/Scanner not responding/.test($('scan-progress-label').textContent));
assert.match($('scan-progress-label').textContent,/did not respond within 30s/);
assert.doesNotMatch($('scan-result').textContent,/Scan (complete|incomplete|cancelled)/i);
assert.equal($('scan-cancel').classList.contains('hidden'),false);
clockOffset=0;
scanHang=false;
scanJobOverride=()=>({state:'cancelled',error:'Scan cancelled.',progress:{},result:null});
click($('scan-cancel'));
await wait(()=>$('scan-result').textContent.includes('Scan cancelled.')&&!$('scan-start').disabled);
assert.equal($('scan-cancel').classList.contains('hidden'),true);
await goTab('dashboard');scanStub=false;
// Routes and missing evidence default to summaries. Exact paths are opt-in;
// owner, evidence state and scenario filters intersect without guessing owners.
evidenceStub=true;await goTab('routes');await wait(()=>$('routes-body').textContent.includes('Fixture A'));
const filter=(id,v)=>{assert(document.querySelector(`label[for="${id}"]`),`${id} has a visible label`);set(id,v);fire($(id),'change');};
let releaseRoute;
routeDetailHold=()=>new Promise(resolve=>{releaseRoute=resolve;});
filter('route-select','fixture-a');await wait(()=>releaseRoute);
assertIndeterminate($('route-detail-busy'));assert.equal($('route-detail-status').getAttribute('role'),'status');
filter('route-select','fixture-b');await wait(()=>$('route-detail').textContent.includes('Fixture B')&&$('route-detail-busy').classList.contains('hidden'));
assert.match($('route-detail').textContent,/grouped evidence is unavailable/i);
assert.doesNotMatch($('route-detail').textContent,/legacy-only\.bin/);
click($('route-detail').querySelector('[data-act=evidence-details]'));assert.match($('route-detail').textContent,/legacy-only\.bin/);
assert.match($('route-detail').textContent,/Saved Night label/);assert.match($('route-detail').textContent,/Legacy candidate/);
releaseRoute();routeDetailHold=null;await new Promise(resolve=>setTimeout(resolve,25));
assert.doesNotMatch($('route-detail').textContent,/Fixture A/,'late detail cannot replace a newer selection');
routeDetailHold=()=>jsonReply(503,{ok:false,error:'Fixture route detail unavailable'});
filter('route-select','fixture-a');await wait(()=>/could not be loaded/.test($('route-detail-status').textContent));
assert($('route-detail-busy').classList.contains('hidden'));routeDetailHold=null;
click($('route-detail').querySelector('[data-act=route-retry]'));await wait(()=>$('route-detail').textContent.includes('Owned / verified'));
let detailText=$('route-detail').textContent;
for(const text of ['Ambiguous ownership','Unmanaged files','Missing assets','Unknown evidence','Dependent','Night','All scenarios (scenario unknown)','Alpha & Co','Beta'])assert(detailText.includes(text),text);
assert.doesNotMatch(detailText,/Assets\/Fixture\//);assert.match(detailText,/1 unknown/);
assert.match(detailText,/1 asset · 1 route · 2 dependent scopes/);
const ownedDetails=$('route-detail').querySelector('[data-act=evidence-details]');
assert.equal(ownedDetails.getAttribute('aria-expanded'),'false');click(ownedDetails);
assert.equal(ownedDetails.getAttribute('aria-expanded'),'true');assert.match($('route-detail').textContent,/Assets\/Fixture\/Shared\/owned\.bin/);assert.match($('route-detail').textContent,/Pack\.ap/);
click(ownedDetails);assert.doesNotMatch($('route-detail').textContent,/owned\.bin/);
filter('route-owner-filter','2');filter('route-state-filter','ambiguous');
assert.equal($('route-detail').querySelectorAll('[data-act=evidence-details]').length,1);
click($('route-detail').querySelector('[data-act=evidence-details]'));
assert.match($('route-detail').textContent,/<shared>\.bin/);assert.equal($('route-detail').querySelector('shared'),null);
filter('route-scenario-filter',[...$('route-scenario-filter').options].find(o=>o.textContent==='Night').value);
assert.match($('route-detail').textContent,/No asset groups match/);
filter('route-state-filter','missing');
click($('route-detail').querySelector('[data-act=evidence-details]'));detailText=$('route-detail').textContent;
assert.match(detailText,/tracked-missing\.bin/);assert.doesNotMatch(detailText,/untracked-missing\.bin/);

let releaseMissing;
missingHold=()=>new Promise(resolve=>{releaseMissing=resolve;});
await goTab('missing');await wait(()=>releaseMissing);
assertIndeterminate($('missing-load-busy'));assert.equal($('missing-load-status').getAttribute('role'),'status');assert.equal($('missing-refresh').disabled,true);
releaseMissing(jsonReply(503,{ok:false,error:'Fixture load unavailable'}));await wait(()=>/could not be loaded/.test($('missing-load-status').textContent));
assert($('missing-load-busy').classList.contains('hidden'));assert.equal($('missing-refresh').disabled,false);
missingHold=null;click($('missing-refresh'));await wait(()=>$('missing-scenario-body').textContent.includes('Night'));
assert.match($('missing-scenario-body').textContent,/Scenario unknown/);assert.doesNotMatch($('tab-missing').textContent,/\.bin/);
filter('missing-route-filter','fixture-a');filter('missing-owner-filter','2');
click($('missing-details-toggle'));assert.match($('missing-body').textContent,/tracked-missing\.bin/);assert.doesNotMatch($('missing-body').textContent,/untracked-missing\.bin|other-missing\.bin/);
const otherNight=[...$('missing-scenario-filter').options].find(o=>o.textContent==='Fixture B / Night').value;
filter('missing-scenario-filter',otherNight);assert.match($('missing-empty').textContent,/No missing assets match/);
filter('missing-scenario-filter','');click($('missing-details-toggle'));
let releaseLibrary;
libraryHold=()=>new Promise(resolve=>{releaseLibrary=resolve;});
const findButton=$('missing-body').querySelector('[data-act=find]');
click(findButton);await wait(()=>releaseLibrary);assert.equal(findButton.disabled,true);assertIndeterminate($('missing-lookup-busy'));
filter('missing-route-filter','fixture-b');assert.match($('missing-empty').textContent,/No missing assets match/);
releaseLibrary();await new Promise(resolve=>setTimeout(resolve,20));assert($('modal').classList.contains('hidden'),'late library suggestions cannot reopen changed details');
await goTab('dashboard');evidenceStub=false;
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
const assertCopies=(ids,values)=>{assert.deepEqual(copiedKeyIds,ids);assert.deepEqual(clipboardWrites,values);};
const keyCopy=$('install-copy-key'),keySelector=$('install-key-select');
assert(keyCopy,'Install package exposes Copy selected vendor key');
assert.match(keyCopy.textContent,/Copy selected vendor key/);
assert.equal(keyCopy.disabled,true);click(keyCopy);assertCopies([],[]);
assert.match($(keyCopy.getAttribute('aria-describedby')).textContent,/select a stored/i);
chooseOption(keySelector,'k:'+dummyKeyId);fire(keySelector,'change');
assert.equal(keyCopy.disabled,false);assertCopies([],[]);
click(keyCopy);await wait(()=>clipboardWrites.length===1);
assertCopies([dummyKeyId],['NOT-A-REAL-KEY']);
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
assertCopies([dummyKeyId],['NOT-A-REAL-KEY']);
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
assert.match($('modal-body').textContent,/Copy selected vendor key/);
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
// The run-required preview has its own selected key. The mock never launches an executable.
const secondMarker='SYNTHETIC-RUN-KEY-MARKER';
const secondStored=await realFetch(new URL('api/keys',url),{method:'POST',headers:{'X-TSC-Local':'1','Content-Type':'application/json'},body:JSON.stringify({label:'Second synthetic fixture',value:secondMarker})});
assert.equal(secondStored.ok,true);
await goTab('keys');await wait(()=>$('keys-body').textContent.includes('Second synthetic fixture'));await goTab('install');
await wait(()=>[...keySelector.options].some(o=>o.textContent==='Second synthetic fixture'));
const secondOption=[...keySelector.options].find(o=>o.textContent==='Second synthetic fixture');
const secondKeyId=Number(secondOption.value.slice(2));
set('install-source',path.join(tmp,'Synthetic vendor fixture.exe'));fire($('install-source'),'input');
previewOverride=async body=>jsonReply(200,{ok:true,plan:{...installFixture(body.source,'Synthetic installer'),source_type:'exe',needs_run:true,file_count:0,files:[]}});
// A deliberate copy overtaken by a selection change must not put a stale key on the clipboard.
chooseOption(keySelector,'k:'+dummyKeyId);fire(keySelector,'change');
let releaseStaleKey;keyReadHold=()=>new Promise(resolve=>{releaseStaleKey=resolve;});
click(keyCopy);await wait(()=>releaseStaleKey);click(keyCopy);
chooseOption(keySelector,'');fire(keySelector,'change');
keyReadHold=null;releaseStaleKey();
await wait(()=>seen.filter(([request])=>request===`/api/keys/${dummyKeyId}`).length===2);
chooseOption(keySelector,'k:'+secondKeyId);fire(keySelector,'change');
await wait(()=>!keyCopy.disabled);
assertCopies([dummyKeyId,dummyKeyId],['NOT-A-REAL-KEY']);
chooseOption(keySelector,'');fire(keySelector,'change');
const vendorCommitsBefore=allCommitCalls.length;
click($('install-analyze'));await wait(()=>$('install-preview-copy-key'));
const vendorCopy=$('install-preview-copy-key');
assert.equal(vendorCopy.disabled,true);click(vendorCopy);assertCopies([dummyKeyId,dummyKeyId],['NOT-A-REAL-KEY']);
chooseOption($('p-key'),String(secondKeyId));fire($('p-key'),'change');
assert.equal(vendorCopy.disabled,false);assertCopies([dummyKeyId,dummyKeyId],['NOT-A-REAL-KEY']);
click(vendorCopy);await wait(()=>clipboardWrites.length===2);
assertCopies([dummyKeyId,dummyKeyId,secondKeyId],['NOT-A-REAL-KEY',secondMarker]);
assert.equal(allCommitCalls.length,vendorCommitsBefore);
let releaseVendor;
commitOverride=async body=>{assert.equal(body.run_confirmed,true);assert.equal(body.key_id,secondKeyId);await new Promise(resolve=>{releaseVendor=resolve;});return jsonReply(200,{ok:true,result:{name:'Synthetic installer',status:'manual',copied:0,skipped:0,failed:[],warnings:[],log:'synthetic result'}});};
click(document.querySelector('[data-act=commit]'));await wait(()=>releaseVendor);
assertCopies([dummyKeyId,dummyKeyId,secondKeyId],['NOT-A-REAL-KEY',secondMarker]);
assert.equal(keyCopy.disabled,true,'copy before launch: the local API is locked while waiting for the vendor installer');
click(keyCopy);assertCopies([dummyKeyId,dummyKeyId,secondKeyId],['NOT-A-REAL-KEY',secondMarker]);
releaseVendor();await wait(()=>$('install-progress').textContent.includes('Vendor installer completed'));
assert.equal(keyCopy.disabled,true);assert.equal(selVal(keySelector),'');
assert.equal(allCommitCalls.length,vendorCommitsBefore+1);
previewOverride=commitOverride=null;
// Hub connection, remote list, raw localisation detail, plan/install, and tracked publishing only.
assert.match(fs.readFileSync('web/style.css','utf8'),/input\[type="url"\]/);
await goTab('hub');
assert.equal($('page-title').textContent,'Hub');
assert.equal($('hub-mode-browse').getAttribute('aria-pressed'),'true');
assert($('hub-publish-view').classList.contains('hidden'));
assert(!$('hub-connection-settings').hasAttribute('open'));
assert.equal($('hub-status-pill').textContent,'Not configured');
assert.equal($('hub-test').disabled,true);
assert.match($('hub-mods-empty').textContent,/Save the hub URL and token/);
set('hub-url','http://hub.test:8088');set('hub-token','HUB-SECRET-TOKEN');
let releaseCatalogue;catalogueHold=()=>new Promise(resolve=>{releaseCatalogue=resolve;});
click($('hub-save'));
await wait(()=>releaseCatalogue);
assertIndeterminate($('hub-catalogue-busy'));assert.equal($('hub-mods-refresh').disabled,true);
const catalogueCalls=hubCalls.filter(call=>call.kind==='mods').length;
click($('hub-mods-refresh'));assert.equal(hubCalls.filter(call=>call.kind==='mods').length,catalogueCalls);
catalogueHold=null;releaseCatalogue();
await wait(()=>$('hub-status-pill').textContent==='Configured');
await wait(()=>$('hub-mods-body').children.length===3);
const savedCfg=await (await realFetch(new URL('/api/settings',url),{headers:{'X-TSC-Local':'1'}})).json();
assert.equal(savedCfg.config.settings.hub_url,'http://hub.test:8088');
assert.equal(savedCfg.config.settings.hub_token_set,true);
assert(!JSON.stringify(savedCfg).includes('HUB-SECRET-TOKEN'));
assert.equal($('hub-token').value,'');assert.match($('hub-token').placeholder,/Stored/);
assert.equal($('hub-destination').textContent,'Destination: http://hub.test:8088');
assert.equal($('hub-mods-body').querySelector('[data-id="4"]'),null,'incomplete reservations are not listed');
assert(!document.body.textContent.includes('HUB-SECRET-TOKEN'));
assert.equal($('hub-forget').disabled,false);
click($('hub-test'));
await wait(()=>/0\.7\.0/.test($('hub-test-result').textContent));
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
let releasePlan;planHold=()=>new Promise(resolve=>{releasePlan=resolve;});
click($('hub-mod-detail').querySelector('[data-act=hub-plan]'));
await wait(()=>releasePlan);assertIndeterminate($('hub-plan-busy'));
assert.equal($('hub-mod-detail').querySelector('[data-act=hub-plan]').disabled,true);
planHold=null;releasePlan();
await wait(()=>$('hub-plan').textContent.includes('Already installed'));
const planRows=[...$('hub-plan').querySelectorAll('tbody tr')];
assert.equal(planRows.length,2);
assert.match(planRows[0].textContent,/Dependency/);assert.match(planRows[0].textContent,/Asset Pack/);assert.match(planRows[0].textContent,/Already installed/);
assert.match(planRows[1].textContent,/Selected/);assert.match(planRows[1].textContent,/2\.0/);
let releaseHubInstall;hubInstallHold=()=>new Promise(resolve=>{releaseHubInstall=resolve;});
click($('hub-plan').querySelector('[data-act=hub-install]'));
await wait(()=>releaseHubInstall);assertIndeterminate($('hub-install-busy'));
assert.equal($('hub-plan').querySelector('[data-act=hub-install]').disabled,true);
hubInstallHold=null;releaseHubInstall();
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
let releaseDetail;hubDetailHold=()=>new Promise(resolve=>{releaseDetail=resolve;});
const assetSelect=$('hub-mods-body').querySelector('button[data-act=hub-mod][data-id="2"]');
click(assetSelect);await wait(()=>releaseDetail);assertIndeterminate($('hub-detail-busy'));
click(assetSelect);assert.equal(hubCalls.filter(call=>call.kind==='detail').length,1);
click($('hub-mods-body').querySelector('button[data-act=hub-mod][data-id="3"]'));
await wait(()=>$('hub-mod-detail').textContent.includes('Ghost'));
assert.match(hubDetailFocused.textContent,/Broken Route/);
hubDetailHold=null;releaseDetail();
await new Promise(resolve=>setTimeout(resolve,20));
assert($('hub-detail-busy').classList.contains('hidden'));
assert.doesNotMatch($('hub-mod-detail').textContent,/Synthetic late detail/);
click($('hub-mod-detail').querySelector('[data-act=hub-plan]'));
await wait(()=>$('hub-plan').textContent.includes('Missing dependencies'));
assert.match($('hub-plan').textContent,/Not installable/);
assert.equal($('hub-plan').querySelector('[data-act=hub-install]').disabled,true);

// A reserved prerequisite exists on the Hub, but cannot be installed yet.
hubPlanOverride={ok:true,installable:false,mods:[hubMods[3],hubMods[2]],missing:[],cycle:[]};
const planCount=hubCalls.filter(x=>x.kind==='plan').length;
const mutationsBeforePlan=hubCalls.filter(x=>x.kind==='install'||x.kind.includes('upload')).length;
click($('hub-mod-detail').querySelector('[data-act=hub-plan]'));
await wait(()=>hubCalls.filter(x=>x.kind==='plan').length===planCount+1&&$('hub-plan').textContent.includes('Incomplete reservation'));
const planText=$('hub-plan').textContent;
assert.match(planText,/Package not yet uploaded: Incomplete reservation.*Installed mods.*refresh the plan/i);
assert.doesNotMatch(planText,/Missing dependencies|cyclic dependencies|Dependency cycle/i);
assert.match($('hub-plan').querySelector('tbody tr').textContent,/Not yet uploaded/);
const blockedDetail=$('hub-mod-detail').querySelector('[data-act=hub-install]');
const blockedPlan=$('hub-plan').querySelector('[data-act=hub-install]');
assert.equal(blockedDetail.disabled,true);assert.equal(blockedPlan.disabled,true);
// Simulate a forced activation to exercise the handler, not just native disabling.
blockedDetail.disabled=false;click(blockedDetail);blockedPlan.disabled=false;click(blockedPlan);
assert.equal(hubCalls.filter(x=>x.kind==='install'||x.kind.includes('upload')).length,mutationsBeforePlan);
const reopenPlan=$('hub-mod-detail').querySelector('[data-act=hub-plan]');
let returnedToPlan=false;reopenPlan.focus=()=>{returnedToPlan=true;};
click($('hub-plan').querySelector('[data-act=hub-plan-close]'));
assert(returnedToPlan,'Close plan restores focus to its opener');
assert($('hub-plan').classList.contains('hidden'));
assert.equal(blockedDetail.disabled,true,'closing the plan does not make a known blocked package installable');
assert.match($('hub-plan-status').textContent,/Not installable/);
assert.equal($('mods-search').getAttribute('aria-label'),'Search installed mods');
hubPlanOverride={ok:true,installable:false,mods:[hubMods[2]],missing:[],cycle:['broken','assetpack','broken']};
click(reopenPlan);await wait(()=>$('hub-plan').textContent.includes('Dependency cycle:'));
assert.match($('hub-plan').textContent,/broken → assetpack → broken/);
assert.doesNotMatch($('hub-plan').textContent,/not yet uploaded|Missing dependencies/i);
assert.equal($('hub-mod-detail').querySelector('[data-act=hub-install]').disabled,true);
assert.equal(hubCalls.filter(x=>x.kind==='install'||x.kind.includes('upload')).length,mutationsBeforePlan);
hubPlanOverride=null;
// Publish without a tracked selection has no picker or usable upload action.
const requestsBeforeMode=hubCalls.length,browseBeforePublish=browseCalls.length;
click($('hub-mode-publish'));
assert.equal($('hub-mode-publish').getAttribute('aria-pressed'),'true');
assert($('hub-browse-view').classList.contains('hidden'));assert(!$('hub-publish-view').classList.contains('hidden'));
assert.equal($('hub-publish-view').querySelector('[data-browse], input[type=file], input[type=text], textarea'),null);
assert.equal($('hub-upload-path'),null);assert.equal($('hub-upload-btn'),null);
assert.equal($('hub-tracked-upload').disabled,true);click($('hub-tracked-upload'));
assert.equal(hubCalls.length,requestsBeforeMode,'Publish without a reviewed selection sends no Hub request');
assert.equal(browseCalls.length,browseBeforePublish);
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
browseReply=[regAlpha];click($('install-browse'));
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

// Queue selection is explicit and stable; the picker returns paths, never a delimited string.
const queueRels=['Skip','Retry','Confirm','Never'].map(x=>`Assets/Queue/${x}.bin`);
const queuePaths=queueRels.map((rel,i)=>mkPack(['Queue ; skip','Queue retry','Queue confirm','Queue never'][i],rel,`queue-${i}`));
let queueFocus='';const prevFocus=window.HTMLElement.prototype.focus;
window.HTMLElement.prototype.focus=function(){queueFocus=this.getAttribute('aria-current')==='step'?this.textContent.slice(0,queuePaths.find(p=>this.textContent.startsWith(p))?.length):this.id;return prevFocus?.call(this);};
headingProto.focus=function(){if(this.id==='install-preview-title')queueFocus=this.id;return originalHeadingFocus.call(this);};
await goTab('mods');await wait(()=>!document.querySelector('[data-tab=mods]').disabled);
click([...$('mods-body').querySelectorAll('[data-act=update]')].find(b=>b.closest('tr').textContent.includes('Update Base Pack')));
await wait(()=>$('tab-install').classList.contains('active')&&/Updating/.test($('install-plan').textContent));
const queuePreviews=previewCalls.length,queueCommits=allCommitCalls.length;
browseReply=[...queuePaths,queuePaths[1]];click($('install-browse'));
const queueRows=()=>[...$('install-queue-list').children];
const queueCurrent=()=>$('install-queue-list').querySelector('[aria-current=step]');
const assertNoQueueWrites=()=>{assert.equal(allCommitCalls.length,queueCommits);for(const rel of queueRels)assert.equal(fs.existsSync(path.join(game,rel)),false);};
await wait(()=>queueRows().length===4&&!$('install-analyze').disabled);
assert.deepEqual(browseCalls.at(-1),{kind:'files'});
assert.deepEqual(queueRows().map(li=>li.firstChild.textContent),queuePaths);
assert.equal(queueFocus,queuePaths[0]);assert.equal(queueCurrent().getAttribute('tabindex'),'-1');
assert.equal($('install-queue-status').getAttribute('role'),'status');
for(const [id,name] of [['retry','Retry preview'],['skip','Skip current package'],['cancel','Cancel queue']])assert.equal($(`install-queue-${id}`).textContent,name);
assert.equal(previewCalls.length,queuePreviews);assertNoQueueWrites();
set('install-source',queuePaths[3]);fire($('install-source'),'input');
assert.equal($('install-source').value,queuePaths[0],'active package is not replaceable via path input');

// Skip a running preview, then deliver its stale plan: no other preview or commit may run first.
let lateRelease,lateToken,failRetry=true;
previewOverride=async body=>{
  if(body.source===queuePaths[0]){
    const plan=installFixture(body.source,'Late stale plan');lateToken=plan.token;
    await new Promise(resolve=>{lateRelease=resolve;});return jsonReply(200,{ok:true,plan});
  }
  if(body.source===queuePaths[1]&&failRetry){failRetry=false;return jsonReply(400,{ok:false,error:'Synthetic archive cannot be read.'});}
};
chooseOption($('install-key-select'),'k:'+dummyKeyId);fire($('install-key-select'),'change');
set('install-target','Assets/Unused/Synthetic');set('install-wrapper','synthetic-wrapper');chooseOption($('install-encoding'),'cp1252');
const copyCountBeforeQueue=clipboardWrites.length,keyReadCountBeforeQueue=copiedKeyIds.length;
click($('install-analyze'));await wait(()=>lateRelease);
assertIndeterminate($('install-operation-busy'));assert.equal(keyCopy.disabled,true);
assert.equal(previewCalls.at(-1).key_id,dummyKeyId);assert.equal(previewCalls.at(-1).update_mod_id,undefined);
assert.equal(previewCalls.at(-1).overrides.strip_prefix,'synthetic-wrapper');
click($('install-queue-skip'));assert.match(queueRows()[0].textContent,/Skipped/);assert.equal(queueFocus,queuePaths[1]);
click($('install-analyze'));assert.equal(previewCalls.length,queuePreviews+1);
assert.equal(selVal($('install-key-select')),'');assert.equal($('install-password').value,'');
assert.equal(keyCopy.disabled,true);click(keyCopy);assert.equal(clipboardWrites.length,copyCountBeforeQueue);assert.equal(copiedKeyIds.length,keyReadCountBeforeQueue);
for(const id of ['install-target','install-wrapper'])assert.equal($(id).value,'');
assert.equal(selVal($('install-encoding')),'');
lateRelease();await wait(()=>discardCalls.includes(lateToken)&&!$('install-analyze').disabled);
assert.equal(document.querySelector('[data-act=commit]'),null);assertNoQueueWrites();

// Failed analysis requires a new preview and another explicit confirmation; a duplicate click is inert.
click($('install-analyze'));await wait(()=>!$('install-queue-retry').disabled);
assert.match(queueRows()[1].textContent,/Preview failed/);assert.match($('install-progress').textContent,/Synthetic archive/);
const cleanPreview=previewCalls.at(-1);
assert.equal(cleanPreview.source,queuePaths[1]);assert.equal(cleanPreview.expected_sha256,'');assert.equal(cleanPreview.update_mod_id,undefined);
assert.equal(cleanPreview.key_id,undefined);assert.equal(cleanPreview.password,'');
assert.deepEqual(cleanPreview.overrides,{asset_root:'',strip_prefix:'',zip_encoding:''});
click($('install-analyze'));assert.equal(previewCalls.length,queuePreviews+2);
click($('install-queue-retry'));
await wait(()=>document.querySelector('[data-act=commit]')&&!$('install-analyze').disabled);
assert.equal(previewCalls.length,queuePreviews+3);assertNoQueueWrites();
assert.equal(queueFocus,'install-preview-title');
const retryPlan=previewTokens.at(-1),retryButton=document.querySelector('[data-act=commit]');
click(retryButton);click(retryButton);
await wait(()=>queueCurrent()?.textContent.startsWith(queuePaths[2]));
assert.equal(allCommitCalls.length,queueCommits+1);assert.equal(allCommitCalls.at(-1).token,retryPlan);
assert.equal(allCommitCalls.at(-1).key_id,null);assert.match(queueRows()[1].textContent,/Installed/);
assert.equal(fs.readFileSync(path.join(game,queueRels[1]),'utf8'),'queue-1');

// An option edit invalidates a live plan even if the old button receives a synthetic click.
click($('install-analyze'));await wait(()=>document.querySelector('[data-act=commit]'));
const oldConfirmButton=document.querySelector('[data-act=commit]'),oldConfirmPlan=previewTokens.at(-1);
set('install-wrapper','different-wrapper');fire($('install-wrapper'),'input');click(oldConfirmButton);
await wait(()=>discardCalls.includes(oldConfirmPlan));assert.equal(allCommitCalls.length,queueCommits+1);
set('install-wrapper','');fire($('install-wrapper'),'input');click($('install-analyze'));
await wait(()=>document.querySelector('[data-act=commit]')&&!$('install-analyze').disabled);
assert.notEqual(previewTokens.at(-1),oldConfirmPlan);
let releaseQueueCommit;const heldToken=previewTokens.at(-1);
commitOverride=async body=>{if(body.token===heldToken)await new Promise(resolve=>{releaseQueueCommit=resolve;});};
click(document.querySelector('[data-act=commit]'));await wait(()=>releaseQueueCommit);
click($('install-queue-cancel'));
assert.match($('install-queue-status').textContent,/confirmed install is still in progress/);
assert.match(queueRows()[3].textContent,/Cancelled \/ not attempted/);
assert.equal(fs.existsSync(path.join(game,queueRels[2])),false);
releaseQueueCommit();await wait(()=>!queueCurrent()&&/Remaining packages cancelled/.test($('install-queue-status').textContent));
assert.equal(allCommitCalls.length,queueCommits+2);assert.match(queueRows()[2].textContent,/Installed/);
assert.equal(fs.readFileSync(path.join(game,queueRels[2]),'utf8'),'queue-2');
assert.equal(fs.existsSync(path.join(game,queueRels[0])),false);assert.equal(fs.existsSync(path.join(game,queueRels[3])),false);
assert.equal(previewCalls.slice(queuePreviews).filter(body=>body.source===queuePaths[3]).length,0);
assert.deepEqual(diagnosticCalls.filter(call=>call.method==='POST').map(call=>call.body),[{event:'queue_skip'},{event:'queue_cancel'}]);
previewOverride=commitOverride=null;

// Activity keeps its existing table; diagnostic view and explicit download use the same projection.
await goTab('activity');await wait(()=>!$('diagnostics-download').disabled&&/Queue retry|Queue confirm/.test($('activity-body').textContent));
const realDiagnostic=JSON.parse($('diagnostics-log').textContent);
assert.equal(realDiagnostic.version,'0.8.0');
assert.deepEqual(realDiagnostic.events.filter(row=>row.event.startsWith('queue_')).map(row=>row.event).sort(),['queue_cancel','queue_skip']);
assert(realDiagnostic.events.some(row=>row.event==='preview'&&row.outcome==='ok'));
const cleanEvent={time:'2026-12-26T14:11:00Z',event:'preview',outcome:'failed',reason:'archive_password_required'};
const privateMarker='<synthetic-private-path>';const privateURL='https://synthetic.invalid/private';
diagnosticReply={ok:true,version:'0.8.0',events:[{...cleanEvent,path:queuePaths[0],password:'SYNTHETIC-DIAG-PASSWORD',header:'X-SYNTHETIC-HEADER',exception:privateMarker,url:privateURL},{...cleanEvent,event:'not_allowlisted'},{...cleanEvent,outcome:privateMarker},{...cleanEvent,time:privateURL},{...cleanEvent,reason:'untrusted-raw-tool-error'}],extra:privateMarker};
click($('diagnostics-refresh'));await wait(()=>$('diagnostics-status').textContent==='1 diagnostic event.');
assert.equal(downloadClicks.length,0);assert.equal(downloadBlobs.length,0);
const logText=$('diagnostics-log').textContent;
assert.deepEqual(JSON.parse(logText),{ok:true,version:'0.8.0',events:[cleanEvent]});
assert.match($('activity-body').textContent,/Queue retry|Queue confirm/);
for(const marker of [queuePaths[0],'SYNTHETIC-DIAG-PASSWORD','X-SYNTHETIC-HEADER',privateMarker,privateURL,'untrusted-raw-tool-error'])assert(!logText.includes(marker));
click($('diagnostics-download'));assert.deepEqual(downloadClicks,[{href:'blob:synthetic/1',name:'tsc-diagnostics.json'}]);
assert.equal(downloadBlobs[0].type,'application/json');assert.equal(await downloadBlobs[0].text(),logText);
diagnosticReply={ok:true,version:'0.8.0',events:Array.from({length:204},(_,i)=>({...cleanEvent,time:new Date(Date.UTC(2026,11,26,14,0,i)).toISOString()}))};
click($('diagnostics-refresh'));await wait(()=>$('diagnostics-status').textContent==='200 diagnostic events.');
const cappedLog=$('diagnostics-log').textContent;
assert.deepEqual(JSON.parse(cappedLog).events,diagnosticReply.events.slice(-200));assert(Buffer.byteLength(cappedLog)<=64*1024);
diagnosticReply={ok:true,version:'0.8.0',events:[]};
click($('diagnostics-refresh'));await wait(()=>$('diagnostics-status').textContent==='No diagnostic events recorded.');
assert.deepEqual(JSON.parse($('diagnostics-log').textContent),diagnosticReply);assert.equal(downloadClicks.length,1);
// Cancellation before confirmation also discards a late plan and never writes a file.
await goTab('install');browseReply=[queuePaths[0],queuePaths[3]];click($('install-browse'));
await wait(()=>queueCurrent()?.textContent.startsWith(queuePaths[0])&&!$('install-analyze').disabled);
const countsBeforeCancel=[allCommitCalls.length,previewCalls.length];
let cancelRelease,cancelToken;
previewOverride=async body=>{
  const plan=installFixture(body.source,'Cancelled late plan');cancelToken=plan.token;
  await new Promise(resolve=>{cancelRelease=resolve;});return jsonReply(200,{ok:true,plan});
};
set('install-password','SYNTHETIC-CANCEL-PASSWORD');click($('install-analyze'));await wait(()=>cancelRelease);
assert.equal($('install-password').value,'');
click($('install-queue-cancel'));assert.match($('install-queue-status').textContent,/Queue cancelled/);
assert.equal(queueCurrent(),null);assert.equal($('install-source').value,'');
cancelRelease();await wait(()=>discardCalls.includes(cancelToken)&&!$('install-analyze').disabled);
assert.equal(document.querySelector('[data-act=commit]'),null);
assert.equal(allCommitCalls.length,countsBeforeCancel[0]);assert.equal(previewCalls.length,countsBeforeCancel[1]+1);
assert.equal(fs.existsSync(path.join(game,queueRels[0])),false);assert.equal(fs.existsSync(path.join(game,queueRels[3])),false);

// Simulate expiry by discarding real preview tokens, then confirm each stale
// preview once. Only the server's definitive no-write rejection is retryable.
const expiredRels=['Try again','Skip after expiry','Unattempted'].map(name=>`Assets/Expired/${name}.bin`);
const expiredPaths=expiredRels.map((rel,i)=>mkPack(`Expiry ${i}`,rel,`expiry-${i}`));
const localApi=(endpoint,body)=>realFetch(new URL(`/api/${endpoint}`,url),body===undefined?{headers:{'X-TSC-Local':'1'}}:{method:'POST',headers:{'X-TSC-Local':'1','Content-Type':'application/json'},body:JSON.stringify(body)});
const installedSnapshot=async()=>{const response=await localApi('mods?removed=1');assert.equal(response.status,200);return (await response.json()).mods;};
previewOverride=null;browseReply=expiredPaths;click($('install-browse'));
await wait(()=>queueCurrent()?.textContent.startsWith(expiredPaths[0])&&!$('install-analyze').disabled);
const expireAndConfirm=async index=>{
  const before=await installedSnapshot(),previewCount=previewCalls.length,commitCount=allCommitCalls.length;
  click($('install-analyze'));await wait(()=>document.querySelector('[data-act=commit]'));
  const token=previewTokens.at(-1),discarded=await localApi('install/discard',{token});assert.equal(discarded.status,200);
  let reply;
  commitOverride=async body=>{
    const response=await localApi('install/commit',body);reply={status:response.status,body:await response.clone().json()};return response;
  };
  click(document.querySelector('[data-act=commit]'));
  await wait(()=>reply&&!$('install-progress').textContent.startsWith('Installing'));
  commitOverride=null;
  assert.equal(reply.status,404);
  assert.deepEqual(await installedSnapshot(),before,'the expired commit must not change the installed-mod DB');
  assert.equal(fs.existsSync(path.join(game,expiredRels[index])),false);
  assert.equal(allCommitCalls.length,commitCount+1);assert.equal(allCommitCalls.at(-1).token,token);
  assert.equal(previewCalls.length,previewCount+1);assert.equal(document.querySelector('[data-act=commit]'),null);
  assert(queueCurrent()?.textContent.startsWith(expiredPaths[index]),'the failed item must remain active');
  assert.equal($('install-queue-retry').disabled,false);assert.equal($('install-queue-skip').disabled,false);
  assert.equal(reply.body.ok,false);assert.equal(reply.body.code,'install_plan_unavailable');
  assert.match($('install-queue-status').textContent,/expired|unavailable/i);
  return {token,previewCount,commitCount};
};
const expired=await expireAndConfirm(0);
click($('install-queue-retry'));await wait(()=>document.querySelector('[data-act=commit]'));
assert.notEqual(previewTokens.at(-1),expired.token);assert.equal(previewCalls.length,expired.previewCount+2);
assert.equal(allCommitCalls.length,expired.commitCount+1);assert.equal(fs.existsSync(path.join(game,expiredRels[0])),false);
click(document.querySelector('[data-act=commit]'));
await wait(()=>queueCurrent()?.textContent.startsWith(expiredPaths[1]));
assert.equal(allCommitCalls.length,expired.commitCount+2);assert.equal(fs.readFileSync(path.join(game,expiredRels[0]),'utf8'),'expiry-0');
const skipExpired=await expireAndConfirm(1);
click($('install-queue-skip'));await wait(()=>queueCurrent()?.textContent.startsWith(expiredPaths[2]));
assert.match(queueRows()[1].textContent,/Skipped/);assert.equal(allCommitCalls.length,skipExpired.commitCount+1);
assert.equal(previewCalls.length,skipExpired.previewCount+1);assert.equal(fs.existsSync(path.join(game,expiredRels[1])),false);
click($('install-queue-cancel'));

// The single-file form can analyse the same source again without an automatic install.
set('install-source',expiredPaths[1]);fire($('install-source'),'input');click($('install-analyze'));
await wait(()=>document.querySelector('[data-act=commit]'));
const singleExpiredToken=previewTokens.at(-1),singleCommitCount=allCommitCalls.length,singlePreviewCount=previewCalls.length;
assert.equal((await localApi('install/discard',{token:singleExpiredToken})).status,200);
click(document.querySelector('[data-act=commit]'));
await wait(()=>/No files were installed\. Analyse the package again/.test($('install-result').textContent)&&!$('install-analyze').disabled);
assert.equal(allCommitCalls.length,singleCommitCount+1);assert.equal(previewCalls.length,singlePreviewCount);
assert.equal($('install-source').value,expiredPaths[1]);assert.equal(fs.existsSync(path.join(game,expiredRels[1])),false);
click($('install-analyze'));await wait(()=>document.querySelector('[data-act=commit]'));
assert.notEqual(previewTokens.at(-1),singleExpiredToken);assert.equal(allCommitCalls.length,singleCommitCount+1);

// Identical prose and HTTP status without the fixed code remain uncertain.
const generic404Rel='Assets/Expired/Generic404.bin',generic404Path=mkPack('Generic 404',generic404Rel,'not committed');
browseReply=[generic404Path,expiredPaths[2]];click($('install-browse'));
await wait(()=>queueCurrent()?.textContent.startsWith(generic404Path)&&!$('install-analyze').disabled);
click($('install-analyze'));await wait(()=>document.querySelector('[data-act=commit]'));
const genericCommitCount=allCommitCalls.length,genericPreviewCount=previewCalls.length;
commitOverride=async()=>jsonReply(404,{ok:false,error:'Install plan expired or not found; analyse the package again.'});
click(document.querySelector('[data-act=commit]'));
await wait(()=>!queueCurrent()&&/No automatic retry/.test($('install-queue-status').textContent));
commitOverride=null;
assert.equal(allCommitCalls.length,genericCommitCount+1);assert.equal(previewCalls.length,genericPreviewCount);
assert.equal($('install-queue-retry').disabled,true);assert.equal($('install-queue-skip').disabled,true);
assert.equal(fs.existsSync(path.join(game,generic404Rel)),false);

// A replayed response cannot become a new confirmation, and a transport failure
// after a real commit stops the queue without retrying or offering a second commit.
const uncertainRel='Assets/Queue/Uncertain.bin',uncertainPath=mkPack('Queue uncertain',uncertainRel,'queue-uncertain');
browseReply=[uncertainPath,queuePaths[3]];click($('install-browse'));
await wait(()=>queueCurrent()?.textContent.startsWith(uncertainPath)&&!$('install-analyze').disabled);
previewOverride=async body=>jsonReply(200,{ok:true,plan:{...installFixture(body.source,'Duplicate old token'),token:cancelToken}});
click($('install-analyze'));await wait(()=>!$('install-queue-retry').disabled);
assert.equal(document.querySelector('[data-act=commit]'),null);
assert.match($('install-progress').textContent,/previously used preview/);
previewOverride=null;click($('install-queue-retry'));await wait(()=>document.querySelector('[data-act=commit]'));
const uncertainToken=previewTokens.at(-1),countsBeforeUncertain=[allCommitCalls.length,previewCalls.length];
commitOverride=async body=>{
  if(body.token!==uncertainToken)return;
  const r=await realFetch(new URL('/api/install/commit',url),{method:'POST',headers:{'X-TSC-Local':'1','Content-Type':'application/json'},body:JSON.stringify(body)});
  assert.equal(r.status,200);await r.json();throw Error('Deliberately dropped response after commit');
};
click(document.querySelector('[data-act=commit]'));
await wait(()=>!queueCurrent()&&/No automatic retry/.test($('install-queue-status').textContent));
assert.equal(allCommitCalls.length,countsBeforeUncertain[0]+1);assert.equal(previewCalls.length,countsBeforeUncertain[1]);
assert.match(queueRows()[0].textContent,/Check install result/);assert.match(queueRows()[1].textContent,/Cancelled \/ not attempted/);
assert.equal(fs.readFileSync(path.join(game,uncertainRel),'utf8'),'queue-uncertain');
set('install-source',uncertainPath);fire($('install-source'),'input');click($('install-analyze'));
await wait(()=>$('toasts').textContent.includes('previous install may have changed files'));
assert.equal(previewCalls.length,countsBeforeUncertain[1]);assert.equal(allCommitCalls.length,countsBeforeUncertain[0]+1);

// Tracked publish reviews go through the real local API, using an installed synthetic fixture.
// All publish requests are intercepted; no remote upload or reservation is possible here.
const trackedRequests=kind=>hubCalls.filter(x=>x.kind===kind);
const uploadCount=()=>trackedRequests('upload').length+trackedRequests('tracked-upload').length;
const initialUploads=uploadCount(),initialReviews=trackedRequests('tracked-preview').length;
let trackedTitleFocused=false;
let trackedFocus=null;
Object.defineProperty(document,'activeElement',{configurable:true,get:()=>trackedFocus});
$('hub-tracked-title').focus=()=>{trackedTitleFocused=true;};
$('hub-tracked-status').focus=function(){trackedFocus=this;};
const trackedHeadingProto=Object.getPrototypeOf(document.createElement('h3'));
const previousTrackedHeadingFocus=trackedHeadingProto.focus;
trackedHeadingProto.focus=function(){if(this.id==='hub-tracked-review-title')trackedFocus=this;return previousTrackedHeadingFocus.call(this);};
const openTrackedDetails=async()=>{
  await goTab('mods');
  await wait(()=>[...$('mods-body').querySelectorAll('tr')].some(row=>row.textContent.includes('Queue retry')));
  const row=[...$('mods-body').querySelectorAll('tr')].find(row=>row.textContent.includes('Queue retry'));
  click(row.querySelector('[data-act=detail]'));
  await wait(()=>$('modal-body').querySelector('[data-act=publish-tracked]'));
  return $('modal-body').querySelector('[data-act=publish-tracked]');
};
const startTrackedReview=async()=>{
  const button=await openTrackedDetails();
  assert.equal(button.textContent,'Upload to Hub');
  trackedTitleFocused=false;
  click(button);
  await wait(()=>$('tab-hub').classList.contains('active')&&$('hub-mode-publish').getAttribute('aria-pressed')==='true');
  assert($('modal').classList.contains('hidden'));
  assert(trackedTitleFocused,'opening a tracked review moves focus to its heading');
};
const readyTracked=()=>wait(()=>$('hub-tracked-rights')&&/Review ready/.test($('hub-tracked-status').textContent));
const checkRights=()=>{const rights=$('hub-tracked-rights');rights.checked=true;fire(rights,'change');};

// Missing configuration does not even request a review.
await startTrackedReview();
assert.match($('hub-tracked-status').textContent,/Configure and save/);
assert.equal(trackedRequests('tracked-preview').length,initialReviews);assert.equal(uploadCount(),initialUploads);
assert.equal($('hub-tracked-retry').disabled,true);
set('hub-url','http://hub.test:8088');set('hub-token','SYNTHETIC-HUB-FIXTURE');click($('hub-save'));
await wait(()=>$('hub-status-pill').textContent==='Configured'&&!$('hub-tracked-retry').disabled);
assert.equal(uploadCount(),initialUploads);
click($('hub-tracked-retry'));await readyTracked();
const trackedId=trackedRequests('tracked-preview').at(-1).body.mod_id;assert(Number.isSafeInteger(trackedId)&&trackedId>0);
assert.deepEqual(trackedRequests('tracked-preview').at(-1).body,{mod_id:trackedId});
assert.match($('hub-tracked-review').textContent,/Queue retry/);
assert.match($('hub-tracked-review').textContent,/hub\.test:8088/);
assert.match($('hub-tracked-review').textContent,/Tracked files1/);
assert.match($('hub-tracked-review').textContent,/Total file size7 B/);
assert.match($('hub-tracked-review').textContent,/may be able to download/);
assert.deepEqual([...$('hub-tracked-review').querySelectorAll('li')].map(li=>li.textContent),[queueRels[1]]);
assert.equal($('hub-tracked-status').getAttribute('role'),'status');
assert.equal($('hub-tracked-upload').disabled,true);click($('hub-tracked-upload'));assert.equal(uploadCount(),initialUploads);
checkRights();assert.equal($('hub-tracked-upload').disabled,false);
click($('hub-tracked-cancel'));assert.match($('hub-tracked-status').textContent,/Nothing was uploaded/);
assert.equal($('hub-tracked-rights'),null);assert.equal(uploadCount(),initialUploads);

// Switching away before a late review response resolves invalidates that response.
let releaseTrackedReview;
trackedPreviewOverride=async response=>{await new Promise(resolve=>{releaseTrackedReview=resolve;});return response;};
await startTrackedReview();await wait(()=>releaseTrackedReview);
assertIndeterminate($('hub-tracked-busy'));assert.equal($('hub-tracked-upload').disabled,true);
click($('hub-mode-browse'));assert($('hub-publish-view').classList.contains('hidden'));
releaseTrackedReview();trackedPreviewOverride=null;await new Promise(resolve=>setTimeout(resolve,20));
click($('hub-mode-publish'));assert.equal($('hub-tracked-rights'),null);
assert.equal(uploadCount(),initialUploads);

// Saving a new destination invalidates even a checked review and requires renewed rights.
await startTrackedReview();await readyTracked();checkRights();
set('hub-url','http://other-hub.test:8090');click($('hub-save'));
await wait(()=>$('hub-destination').textContent==='Destination: http://other-hub.test:8090');
assert.equal($('hub-tracked-rights'),null);click($('hub-tracked-upload'));assert.equal(uploadCount(),initialUploads);
let releaseRetryReview;
trackedPreviewOverride=async response=>{await new Promise(resolve=>{releaseRetryReview=resolve;});return response;};
click($('hub-tracked-retry'));await wait(()=>releaseRetryReview);
assert.equal(document.activeElement,$('hub-tracked-status'),'Review again focuses the loading status');
releaseRetryReview();await readyTracked();trackedPreviewOverride=null;
const readyReviewTitle=$('hub-tracked-review-title');
assert(readyReviewTitle,'ready review has a focusable heading');assert.equal(readyReviewTitle.getAttribute('tabindex'),'-1');
assert.equal(document.activeElement,readyReviewTitle,'ready review restores focus before the consent checkbox');
const descendants=[...$('hub-publish-view').querySelectorAll('*')];
assert(descendants.indexOf(readyReviewTitle)<descendants.indexOf($('hub-tracked-rights')));
assert(descendants.indexOf($('hub-tracked-rights'))<descendants.indexOf($('hub-tracked-upload')));
click($('hub-tracked-upload'));assert.equal(uploadCount(),initialUploads);
assert.match($('hub-tracked-review').textContent,/other-hub\.test:8090/);assert.equal(!!$('hub-tracked-rights').checked,false);
checkRights();clockOffset=301_000;click($('hub-tracked-upload'));clockOffset=0;
assert.match($('hub-tracked-status').textContent,/expired/);assert.equal(uploadCount(),initialUploads);

// Backend stale/transfer errors require a new review, not a replay, even if the user double-clicks.
let releaseTrackedUpload;
trackedUploadOverride=async()=>{await new Promise(resolve=>{releaseTrackedUpload=resolve;});return jsonReply(409,{ok:false,error:'Tracked files changed after the review.'});};
releaseRetryReview=null;
trackedPreviewOverride=async response=>{await new Promise(resolve=>{releaseRetryReview=resolve;});return response;};
click($('hub-tracked-retry'));await wait(()=>releaseRetryReview);
trackedFocus=$('hub-mode-publish');releaseRetryReview();await readyTracked();trackedPreviewOverride=null;
assert.equal(document.activeElement,$('hub-mode-publish'),'ready review does not steal focus when the user moved it');
click($('hub-tracked-upload'));assert.equal(uploadCount(),initialUploads);checkRights();
click($('hub-tracked-upload'));click($('hub-tracked-upload'));await wait(()=>releaseTrackedUpload);
assert.equal(uploadCount(),initialUploads+1);assert($('hub-tracked-cancel').classList.contains('hidden'));
assertIndeterminate($('hub-tracked-busy'));
assert.deepEqual(Object.keys(trackedRequests('tracked-upload').at(-1).body).sort(),['confirm_rights','review_id']);
const refusedReviewId=trackedRequests('tracked-upload').at(-1).body.review_id;assert.match(refusedReviewId,/^[a-f0-9]{32}$/);
assert.equal(trackedRequests('tracked-upload').at(-1).body.confirm_rights,true);
releaseTrackedUpload();await wait(()=>/Tracked files changed/.test($('hub-tracked-status').textContent));
assert.equal($('hub-tracked-rights'),null);click($('hub-tracked-upload'));assert.equal(uploadCount(),initialUploads+1);

trackedUploadOverride=async()=>jsonReply(201,{ok:true,mod:{id:19,name:'Queue retry',state:'ready'}});
click($('hub-tracked-retry'));await readyTracked();assert.equal(!!$('hub-tracked-rights').checked,false);
checkRights();click($('hub-tracked-upload'));click($('hub-tracked-upload'));
await wait(()=>/Uploaded Queue retry to the Hub/.test($('hub-tracked-status').textContent));
assert.equal(uploadCount(),initialUploads+2);assert.notEqual(trackedRequests('tracked-upload').at(-1).body.review_id,refusedReviewId);
assert.equal($('hub-tracked-rights'),null);assert($('hub-tracked-review').classList.contains('hidden'));
assert.equal(fs.readFileSync(path.join(game,queueRels[1]),'utf8'),'queue-1');

// Large tracked manifest: all 201 paths must be displayed before consent and upload.
set('hub-url','http://paged-hub.test:8091/tsc/');click($('hub-save'));
await wait(()=>$('hub-destination').textContent==='Destination: http://paged-hub.test:8091/tsc');
const pagedFiles=Array.from({length:201},(_,i)=>`Assets/Fixture/Paged/file-${String(i+1).padStart(3,'0')}.bin`);
const pagedReview=id=>({id,name:'Queue retry',version:'1.0',file_count:201,total_bytes:201*7,files:pagedFiles.slice(0,200),files_truncated:true,destination:'http://paged-hub.test:8091/tsc',review_id:'e'.repeat(32)});
const filesRequests=()=>trackedRequests('tracked-files');
const pagedUploads=()=>uploadCount();
trackedPreviewOverride=async()=>jsonReply(200,{ok:true,review:pagedReview(trackedId)});
await startTrackedReview();await readyTracked();
assert.match($('hub-tracked-review').textContent,/http:\/\/paged-hub\.test:8091\/tsc/);
assert.match($('hub-tracked-review').textContent,/Showing 200 of 201 tracked files/);
assert.equal($('hub-tracked-review').querySelectorAll('li').length,200);
assert.equal($('hub-tracked-next-files').classList.contains('hidden'),false);
assert.equal($('hub-tracked-rights').disabled,true);
assert.equal($('hub-tracked-upload').disabled,true);
$('hub-tracked-rights').disabled=false;$('hub-tracked-rights').checked=true;fire($('hub-tracked-rights'),'change');
assert.equal($('hub-tracked-upload').disabled,true,'upload stays blocked while files remain unseen');
click($('hub-tracked-upload'));assert.equal(uploadCount(),pagedUploads());
trackedFilesOverride=body=>jsonReply(200,{ok:true,review_id:'e'.repeat(32),files:pagedFiles.slice(200),offset:200,next_offset:null,file_count:201});
$('hub-tracked-file-status').focus=function(){trackedFocus=this;};
click($('hub-tracked-next-files'));
await wait(()=>$('hub-tracked-review').querySelectorAll('li').length===201);
assert.deepEqual(filesRequests().at(-1).body,{review_id:'e'.repeat(32),offset:200});
assert.match($('hub-tracked-review').textContent,/Showing 201 of 201 tracked files/);
assert.equal($('hub-tracked-file-status').getAttribute('tabindex'),'-1');
assert.equal(document.activeElement,$('hub-tracked-file-status'),'successful next page focuses the visible file count, not BODY');
assert.equal($('hub-tracked-next-files').classList.contains('hidden'),true);
assert.equal($('hub-tracked-rights').disabled,false);
assert.equal(!!$('hub-tracked-rights').checked,false,'consent starts unchecked after all files are shown');
assert.equal($('hub-tracked-upload').disabled,true);
checkRights();assert.equal($('hub-tracked-upload').disabled,false);

// A delayed page keeps focus off BODY while loading and does not steal it if the user moves on.
let releaseTrackedPage;
trackedFilesOverride=async()=>{await new Promise(resolve=>{releaseTrackedPage=resolve;});return jsonReply(200,{ok:true,review_id:'e'.repeat(32),files:pagedFiles.slice(200),offset:200,next_offset:null,file_count:201});};
await startTrackedReview();await readyTracked();
$('hub-tracked-file-status').focus=function(){trackedFocus=this;};
click($('hub-tracked-next-files'));await wait(()=>releaseTrackedPage);
assert.equal(document.activeElement,$('hub-tracked-status'),'loading the next page keeps focus off BODY');
trackedFocus=$('hub-mode-publish');releaseTrackedPage();await wait(()=>$('hub-tracked-review').querySelectorAll('li').length===201);
assert.equal(document.activeElement,$('hub-mode-publish'),'next page completion does not steal focus the user moved');

// A page bound to another review id invalidates the review and cannot upload.
trackedFilesOverride=body=>jsonReply(200,{ok:true,review_id:'f'.repeat(32),files:pagedFiles.slice(200),offset:200,next_offset:null,file_count:201});
await startTrackedReview();await readyTracked();
click($('hub-tracked-next-files'));
await wait(()=>/Review the mod again/.test($('hub-tracked-status').textContent));
assert.equal($('hub-tracked-rights'),null);assert.equal($('hub-tracked-upload').disabled,true);
click($('hub-tracked-upload'));assert.equal(uploadCount(),pagedUploads());
trackedFilesOverride=null;trackedPreviewOverride=null;

assertCopies([dummyKeyId,dummyKeyId,secondKeyId],['NOT-A-REAL-KEY',secondMarker]);
assert.equal(trackedRequests('upload').length,0);
for(const marker of ['NOT-A-REAL-KEY',secondMarker]){assert(!document.body.textContent.includes(marker));assert(!JSON.stringify([hubCalls,diagnosticCalls,previewCalls,allCommitCalls]).includes(marker));}
console.log('DOM/API smoke passed: all eleven tabs; grouped route/missing evidence, composed filters, opt-in exact rows, load status and stale reply handling; single-file, update, deliberate key copy, settings and Fresh Start; queue races, cancellation, preview expiry vs. uncertain commit, writes and credential isolation; diagnostics; Hub Browse / Install and tracked-only Publish with review, consent, expiry, destination changes and duplicate prevention; measured scanner progress and terminal partial results. Not a browser rendering test.');
}finally{server.kill();fs.rmSync(tmp,{recursive:true,force:true});}})().catch(e=>{console.error(e);process.exit(1);});
