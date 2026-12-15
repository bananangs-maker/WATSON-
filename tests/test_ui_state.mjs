import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

class Element {
  constructor(){this.hidden=false;this.open=false;this.dataset={};this.attrs={};this.events={};this.children=[];this.textContent='';this.span={textContent:''}}
  setAttribute(k,v){this.attrs[k]=v}
  removeAttribute(k){delete this.attrs[k];if(k==='value')delete this.value}
  addEventListener(k,v){this.events[k]=v}
  querySelector(){return this.span}
  replaceChildren(){this.children=[]}
  append(...nodes){this.children.push(...nodes)}
  showModal(){this.open=true}
  close(){this.open=false}
  click(){this.events.click?.({})}
}
function progressHarness(){
  const ids=new Map(['analysis-progress','progress-resume','progress-title','progress-detail','progress-state','progress-bar','progress-count','progress-results','progress-dismiss','progress-hint','progress-elapsed'].map(id=>[id,new Element()]));
  const timeouts=new Map();let count=0;
  const context={window:{},document:{querySelector:q=>ids.get(q.slice(1)),getElementById:id=>ids.get(id),createElement:()=>new Element()},Date,Map,Number,
    setTimeout:fn=>{const id=++count;timeouts.set(id,fn);return id},clearTimeout:id=>timeouts.delete(id),setInterval:()=>1,clearInterval:()=>{}};
  vm.runInNewContext(readFileSync(new URL('../ci_studio/static/progress.js',import.meta.url),'utf8'),context);
  return {p:context.window.CIProgress,el:id=>ids.get(id),flush(){const callbacks=[...timeouts.values()];timeouts.clear();callbacks.forEach(fn=>fn())}};
}

test('job popup uses measured progress and can minimize, resume, and finish',()=>{
 const {p,el}=progressHarness();const id=p.begin('주석 수집',{kind:'job',total:5,completed:0});
 assert.equal(el('analysis-progress').open,true);assert.equal(p.hasJob(),true);
 p.update(id,{completed:2,rows:[{label:'2021년',value:'수집 완료'}]});assert.equal(el('progress-bar').value,2);assert.equal(el('progress-bar').max,5);
 el('progress-dismiss').click();assert.equal(el('analysis-progress').open,false);assert.equal(el('progress-resume').hidden,false);assert.equal(p.hasJob(),true);
 el('progress-resume').click();assert.equal(el('analysis-progress').open,true);
 p.complete(id,{title:'수집 완료'});assert.equal(el('analysis-progress').dataset.status,'complete');assert.equal(p.hasJob(),false);
 el('progress-dismiss').click();assert.equal(el('analysis-progress').open,false);assert.equal(el('progress-resume').hidden,true);
});

test('finishing one concurrent request leaves the other request visible',async()=>{
 const {p,el,flush}=progressHarness();let first,second;
 const a=p.run('비교 분석',()=>new Promise(resolve=>first=resolve));
 const b=p.run('위험 분석',()=>new Promise(resolve=>second=resolve));flush();assert.equal(el('progress-title').textContent,'위험 분석');
 first();await a;assert.equal(el('analysis-progress').open,true);assert.equal(el('progress-title').textContent,'위험 분석');
 second();await b;assert.equal(el('analysis-progress').open,false);
});

test('failure ends the spinner and expired-auth suspension prevents reopening',async()=>{
 const {p,el}=progressHarness();await assert.rejects(p.run('원문 분석',async()=>{throw Error('원문 미확보')}));
 assert.equal(el('analysis-progress').dataset.status,'error');assert.equal(el('progress-detail').textContent,'원문 미확보');assert.equal(el('progress-dismiss').textContent,'확인');
 p.suspend();assert.equal(el('analysis-progress').open,false);
 let reject;const late=p.run('분석',()=>new Promise((resolve,no)=>reject=no));p.suspend();reject(Error('로그인 필요'));await assert.rejects(late);assert.equal(el('analysis-progress').open,false);
});

function themeHarness(saved=new Map(),systemDark=false){
 const root=new Element(),button=new Element(),meta=new Element(),events={};let onChange;
 const media={matches:systemDark,addEventListener:(event,fn)=>onChange=fn};
 const context={window:{matchMedia:()=>media},localStorage:{getItem:key=>saved.get(key)||null,setItem:(key,value)=>saved.set(key,value)},document:{documentElement:root,querySelector:q=>q.startsWith('meta')?meta:button,addEventListener:(event,fn)=>events[event]=fn}};
 vm.runInNewContext(readFileSync(new URL('../ci_studio/static/theme.js',import.meta.url),'utf8'),context);events.DOMContentLoaded();
 return {theme:context.window.CITheme,root,button,changeSystem(value){media.matches=value;onChange()}};
}
test('theme preference survives reload and overrides later OS changes',()=>{
 const saved=new Map();const a=themeHarness(saved);assert.equal(a.root.dataset.theme,'light');a.theme.toggle();assert.equal(a.root.dataset.theme,'dark');
 const b=themeHarness(saved);assert.equal(b.root.dataset.theme,'dark');b.changeSystem(false);assert.equal(b.root.dataset.theme,'dark');assert.equal(b.button.attrs['aria-pressed'],'true');
});
test('theme follows OS preference until the user chooses a theme',()=>{
 const a=themeHarness(new Map(),true);assert.equal(a.root.dataset.theme,'dark');a.changeSystem(false);assert.equal(a.root.dataset.theme,'light');
});
