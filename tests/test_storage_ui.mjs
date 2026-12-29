import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const app = fs.readFileSync(new URL('../ci_studio/static/app.js',import.meta.url),'utf8');
function harness(status) {
 const calls=[], messages=[];
 const ctx=vm.createContext({
   window:{},esc:String,ctx:()=>({year:2026}),toast:value=>messages.push(value),render:async()=>{},
   api:async (...args)=>{calls.push(args);if (!status) throw Error('offline');return status}
 });
 const fn=name=>app.split('\n').find(line=>line.startsWith('function '+name+'('));
 vm.runInContext([fn('panel'),fn('badge'),
   app.slice(app.indexOf('async function storagePanel()'),app.indexOf('async function downloadWorkspaceBackup(')),
   'const actions={'+app.slice(app.indexOf("'storage-check':"),app.indexOf("'workspace-restore':"))+'}'].join('\n'),ctx);
 return {calls,messages,run:src=>vm.runInContext(src,ctx)};
}

test('storage status and manual checkpoint use protected workspace routes',async()=>{
 const h=harness({mode:'active',last_saved:'2026-12-29T00:02:00Z',interval:15,restored:true});
 const html=await h.run('storagePanel()');
 assert.match(html,/자동 저장 사용 중/);
 assert.match(html,/서버 시작 시 복구 완료/);
 assert.match(html,/data-action="storage-sync"/);
 await h.run("actions['storage-sync']()");
 assert.deepEqual(h.calls.map(a=>a[0]),['/api/workspace/storage','/api/workspace/storage/sync']);
 assert.equal(h.calls[1].length,2);
 assert.match(h.messages[0],/저장되었습니다/);
});

test('storage failures keep portable backup and do not claim successful persistence',async()=>{
 for(const status of [null,{mode:'paused',error:'conflict'},{mode:'local'}]){
   const h=harness(status);
   const html=await h.run('storagePanel().then(panel=>panel+workspaceBackupPanel())');
   assert.doesNotMatch(html,/자동 저장 사용 중|data-action="storage-sync"/);
   assert.match(html,/data-action="workspace-all"/);
   if(status?.error) assert.match(html,/덮어쓰기를 중단/);
 }
});

const liveScript=fs.readFileSync(new URL('../ci_studio/static/storage-live.js',import.meta.url),'utf8');
const html=fs.readFileSync(new URL('../ci_studio/static/index.html',import.meta.url),'utf8');

function liveHarness(){
 const calls=[], events={}, timers=new Map();
 let id=0;
 const label={textContent:''};
 const el={hidden:true,dataset:{},title:'',querySelector:()=>label,setAttribute(k,v){this[k]=v}};
 const doc={hidden:false,getElementById:()=>el,addEventListener:(event,fn)=>events[event]=fn};
 const context={window:{},document:doc,AbortController,
   fetch:(url,options)=>new Promise((resolve,reject)=>calls.push({url,options,resolve,reject})),
   setTimeout:(fn,ms)=>{const key=++id;timers.set(key,{fn,ms});return key},clearTimeout:key=>timers.delete(key)};
 vm.runInNewContext(liveScript,context);
 return {live:context.window.CIStorageLive,el,label,calls,timers,
  fire(ms){const pair=[...timers].find(([,t])=>t.ms===ms);assert.ok(pair);timers.delete(pair[0]);pair[1].fn()},
  visibility(hidden){doc.hidden=hidden;events.visibilitychange()},
  async respond(payload,call=calls.at(-1),status=200){call.resolve({ok:status===200,status,json:async()=>payload});await new Promise(setImmediate)},
  async settle(){await new Promise(setImmediate)}};
}

test('header uses real checkpoint state and exposes detail only once logged in',async()=>{
 const h=liveHarness();
 assert.ok(h.el.hidden);
 h.live.start();
 assert.equal(h.el.hidden,false);
 assert.equal(h.calls.length,1);
 assert.equal(h.calls[0].url,'/api/workspace/storage');
 assert.equal(h.calls[0].options.cache,'no-store');
 await h.respond({mode:'active',last_saved:'2026-12-29T00:31:00Z'});
 assert.equal(h.el.dataset.status,'live');
 assert.equal(h.label.textContent,'LIVE');
 assert.match(h.el.title,/마지막 저장/);
 h.fire(10000);
 await h.respond({mode:'active',syncing:true});
 assert.equal(h.el.dataset.status,'saving');
 assert.equal(h.label.textContent,'저장 중');
 h.fire(10000);
 await h.respond({mode:'paused',error:'conflict'});
 assert.equal(h.el.dataset.status,'warning');
 assert.equal(h.label.textContent,'저장 중단');
 h.fire(10000);
 await h.respond({mode:'active',last_saved:'2026-12-29T00:31:00Z',error:'quota'});
 assert.equal(h.el.dataset.status,'warning');
 assert.equal(h.label.textContent,'저장 지연');
 h.fire(10000);
 await h.respond({mode:'local'});
 assert.equal(h.label.textContent,'임시 저장');
 h.live.stop();
 assert.equal(h.el.hidden,true);
 assert.equal(h.timers.size,0);
});

test('header status has bounded reads and never overlaps or displays old success after failure',async()=>{
 const h=liveHarness();
 h.live.start();h.live.refresh();h.live.refresh();
 assert.equal(h.calls.length,1);
 await h.respond({mode:'active',last_saved:'2026-12-29T00:31:00Z'});
 h.fire(10000);
 h.fire(6000);
 await h.settle();
 assert.equal(h.calls[1].options.signal.aborted,true);
 assert.equal(h.el.dataset.status,'unknown');
 await h.respond({mode:'active',last_saved:'2026-12-29T00:31:00Z'},h.calls[1]);
 assert.equal(h.el.dataset.status,'unknown');
 h.fire(10000);
 await h.respond({},undefined,401);
 assert.equal(h.el.hidden,true);
 assert.equal(h.timers.size,0);
});

test('polling stops while hidden and on logout, and resumes cleanly',async()=>{
 const h=liveHarness();
 h.live.start();
 h.visibility(true);
 assert.equal(h.calls[0].options.signal.aborted,true);
 h.live.refresh();
 assert.equal(h.calls.length,1);
 h.visibility(false);
 assert.equal(h.calls.length,2);
 await h.respond({mode:'local'},h.calls[0]);
 assert.notEqual(h.label.textContent,'임시 저장');
 await h.respond({mode:'active',last_saved:'2026-12-29T00:31:00Z'},h.calls[1]);
 assert.equal(h.label.textContent,'LIVE');
 h.live.stop();
 assert.ok(h.el.hidden);
 h.live.start();
 await h.respond({mode:'active'});
 assert.equal(h.label.textContent,'첫 저장 대기');
});

test('supplemental news checkbox is gone while report analysis retains its original default',()=>{
 assert.doesNotMatch(html,/id="news"|보충 기사 포함/);
 assert.doesNotMatch(app,/#news/);
 assert.match(app,/function ctx\(\)\{[^\n]+exclude_news:true/);
 assert.match(html,/<div class="top-actions"><button id="storage-live"/);
 assert.match(html,/storage-live\.js\?v=/);
});
