import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const app = fs.readFileSync(new URL('../ci_studio/static/app.js',import.meta.url),'utf8');
function harness(status) {
 const calls=[], messages=[];
 const ctx=vm.createContext({
   esc:String,ctx:()=>({year:2026}),toast:value=>messages.push(value),render:async()=>{},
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
