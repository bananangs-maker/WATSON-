import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
class El{
 constructor(tagName='DIV',text=''){this.tagName=tagName;this.textContent=text;this.dataset={};this.attrs={};this.events={};this.children=[];this.hidden=false;this.scrollTop=0;this.isConnected=true;this.top=140}
 querySelector(s){return this.queries?.[s]||null}
 querySelectorAll(){return this.headings||[]}
 closest(s){return s.includes('hidden')?this.excluded?this:null:null}
 getClientRects(){return this.excluded?[]:[{}]}
 getBoundingClientRect(){return {top:this.top}}
 getAttribute(k){return this.attrs[k]}
 setAttribute(k,v){this.attrs[k]=v}
 removeAttribute(k){delete this.attrs[k]}
 addEventListener(k,fn){this.events[k]=fn}
 replaceChildren(...nodes){this.children=nodes}
 scrollIntoView(opts){this.scrolled=opts}
 focus(){this.focused=true}
}
function harness(){
 const main=new El(),rail=new El(),layout=new El(),list=new El(),toggle=new El('BUTTON');
 rail.queries={'.page-toc-list':list,'.page-toc-toggle':toggle};
 const ids={'main':main,'page-toc':rail,'analysis-layout':layout};
 let observer;const callbacks=[];
 const ctx={document:{getElementById:id=>ids[id],createElement:t=>new El(t.toUpperCase())},window:{matchMedia:()=>({matches:true}),addEventListener(){}},requestAnimationFrame:fn=>callbacks.push(fn),MutationObserver:class{constructor(fn){observer=fn}observe(){}}};
 vm.runInNewContext(fs.readFileSync(new URL('../ci_studio/static/toc.js',import.meta.url),'utf8'),ctx);
 const flush=()=>{while(callbacks.length)callbacks.shift()()};
 return {main,rail,layout,list,toggle,flush,change(){observer();flush()}};
}
test('dynamic section index omits empty or loading screens and jumps to actual headings',()=>{
 const {main,rail,layout,list,toggle,change,flush}=harness();flush();
 assert.equal(rail.hidden,true);
 const a=new El('H2','재무성과'),b=new El('H3','영업이익'),c=new El('SUMMARY','원문 근거'),fake=new El('H2','숨겨진 영역');
 c.parentElement=new El('DETAILS');fake.excluded=true;
 main.headings=[a,b,c,fake];change();
 assert.equal(rail.hidden,false);assert.equal(layout.dataset.tocActive,'true');
 assert.deepEqual(Array.from(list.children,x=>x.textContent),['재무성과','영업이익','원문 근거']);
 assert.equal(list.children[0].attrs['aria-current'],'location');
 toggle.events.click();assert.equal(toggle.attrs['aria-expanded'],'true');
 let prevented=false;list.children[2].events.click({preventDefault(){prevented=true}});
 assert.equal(prevented,true);assert.equal(c.parentElement.open,true);assert.equal(c.scrolled.behavior,'auto');
 assert.equal(list.children[2].attrs['aria-current'],'location');assert.equal(toggle.attrs['aria-expanded'],'false');
 const d=new El('H2','비교 분석');main.headings=[a,b,d];change();
 assert.deepEqual(Array.from(list.children,x=>x.textContent),['재무성과','영업이익','비교 분석']);
 main.attrs['aria-busy']='true';change();assert.equal(rail.hidden,true);
});
