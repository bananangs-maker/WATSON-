'use strict';
// ARGUS shareholding diagram. Each line represents an explicitly disclosed
// holding; membership in the consolidation perimeter makes no equity edge.
const ownershipUI={data:null,key:'',date:'',nodes:[]};
const ownershipNorm=s=>String(s||'').replace(/\s/g,'').toLowerCase();
const ownershipRatio=p=>p.ratio==null?'—':Number(p.ratio).toLocaleString('ko-KR',{maximumFractionDigits:6})+'%';
function ownershipShort(value,max){
 let out='',width=0;
 for(const ch of String(value||'')){const w=/[\u1100-\uffff]/.test(ch)?2:1;if(width+w>max)return out+'…';out+=ch;width+=w}
 return out;
}
function ownershipLayout(data,point,dark=false){
 const theme=dark?{bg:'#191f29',card:'#232c39',line:'#667a99',border:'#455267',ink:'#e3eaf7',muted:'#b6c6dc',blue:'#91b0ff',primary:'#1247de',link:'#7698ec'}:
 {bg:'#ffffff',card:'#f5f7fb',line:'#98a7bc',border:'#dce3ed',ink:'#222b35',muted:'#627085',blue:'#1247de',primary:'#1247de',link:'#6c8ad6'};
 const x=[24,356,688,1020],w=270,h=62,step=77,top=77,rootY=top;
 const positions=[],edges=[],labels=[];
 const add=(p,kind,col,y)=>{const item={...p,kind,x:x[col],y,index:positions.length};positions.push(item);return item};
 const root=add({name:data.company,relationship:'분석 대상 기업',ratio:null},'root',1,rootY);
 const left=point.shareholders.map((p,i)=>add(p,'shareholder',0,top+i*step));
 const separateRows=[...(point.supplementary_shareholders||[]).filter(p=>!p.also_major&&p.record_date!==point.date),...(point.minority_shareholders||[])];
 const separateTop=top+Math.max(1,left.length)*step+35;
 const separate=separateRows.map((p,i)=>add(p,p.relationship==='소액주주 집계'?'minority':'reference',0,separateTop+i*step));
 const right=point.investments.map((p,i)=>add(p,'direct',2,top+i*step));
 const owners=new Map(right.map(p=>[ownershipNorm(p.name),p]));
 const indirect=point.indirect.filter(p=>owners.has(ownershipNorm(p.owner))).map((p,i)=>add(p,'indirect',3,top+i*step));
 const unlinkedRows=[...point.unlinked,...point.indirect.filter(p=>!owners.has(ownershipNorm(p.owner)))];
 const unlinkedTop=top+Math.max(1,right.length)*step+35;
 const unlinked=unlinkedRows.map((p,i)=>add(p,'unlinked',2,unlinkedTop+i*step));
 const width=indirect.length?1320:988;
 const height=Math.max(220,...positions.map(p=>p.y+h+29));
 function line(from,to,kind){
  const sx=from.x+w,sy=from.y+h/2,tx=to.x,ty=to.y+h/2,mid=(sx+tx)/2;
  const color=kind==='indirect'?theme.link:theme.line;
  edges.push('<path d="M'+sx+' '+sy+'H'+mid+'V'+ty+'H'+(tx-6)+'" stroke="'+color+'" stroke-width="1.25" fill="none"/><path d="M'+(tx-7)+' '+(ty-3)+'L'+tx+' '+ty+'L'+(tx-7)+' '+(ty+3)+'Z" fill="'+color+'"/>');
 }
 left.forEach(p=>line(p,root,'shareholder'));right.forEach(p=>line(root,p,'direct'));indirect.forEach(p=>line(owners.get(ownershipNorm(p.owner)),p,'indirect'));
 const text=(x,y,str,opts='')=>'<text x="'+x+'" y="'+y+'" '+opts+'>'+esc(str)+'</text>';
 labels.push(text(x[0],30,'공시 주주','font-size="13" font-weight="650" fill="'+theme.muted+'"'));
 labels.push(text(x[1],30,'분석 기업','font-size="13" font-weight="650" fill="'+theme.muted+'"'));
 labels.push(text(x[2],30,'직접 출자','font-size="13" font-weight="650" fill="'+theme.muted+'"'));
 if(separate.length)labels.push(text(x[0],separateTop-14,'별도 기준일 · 소액주주 집계','font-size="11" font-weight="650" fill="'+theme.muted+'"'));
 if(indirect.length)labels.push(text(x[3],30,'보유주체 경유','font-size="13" font-weight="650" fill="'+theme.muted+'"'));
 if(unlinked.length)labels.push(text(x[2],unlinkedTop-14,'연결대상 · 보유주체 미확인','font-size="12" font-weight="650" fill="'+theme.muted+'"'));
 labels.push(text(x[1],53,point.date+' 기준','font-size="11" fill="'+theme.muted+'"'));
 if(!left.length)labels.push(text(x[0],top+22,'해당 기간 공시 미확인','font-size="12" fill="'+theme.muted+'"'));
 if(!right.length)labels.push(text(x[2],top+22,'직접 출자 자료 미확인','font-size="12" fill="'+theme.muted+'"'));
 function node(p){
  const isRoot=p.kind==='root',unknown=p.kind==='unlinked',reference=['reference','minority'].includes(p.kind);
  const role=reference?(p.record_date||'기준일 원문 확인')+' · '+p.relationship:p.stock?[p.relationship,p.stock].filter(Boolean).join(' · '):p.kind==='indirect'?p.owner:p.relationship;
  const title=p.name+' · '+(isRoot?'분석 대상':unknown?'직접 보유주체 미확인':ownershipRatio(p));
  const extra=isRoot?'':' role="button" tabindex="0" data-ownership-node="'+p.index+'" aria-label="'+esc(title)+'"';
  return '<g class="ownership-node'+(isRoot?' ownership-root':'')+'"'+extra+'><title>'+esc(title)+'</title><rect x="'+p.x+'" y="'+p.y+'" width="'+w+'" height="'+h+'" rx="6" fill="'+(isRoot?theme.primary:theme.card)+'" stroke="'+(isRoot?theme.primary:theme.border)+'" '+((unknown||reference)?'stroke-dasharray="4 3"':'')+'/>'+
   text(p.x+12,p.y+23,ownershipShort(p.name,isRoot?34:34),'font-size="13" font-weight="650" fill="'+(isRoot?'#ffffff':theme.ink)+'"')+
   text(p.x+12,p.y+45,ownershipShort(role,isRoot?34:24),'font-size="11" fill="'+(isRoot?'#dce6ff':theme.muted)+'"')+
   (isRoot?'':text(p.x+w-12,p.y+45,unknown?(p.ratio==null?'—':ownershipRatio(p)+'*'):ownershipRatio(p),'text-anchor="end" font-size="12" font-weight="650" fill="'+theme.blue+'"'))+'</g>';
 }
 const pngNote=unlinked.some(p=>p.ratio!=null)?text(x[2],height-10,'* 연결 공시 비율 · 직접 보유주체 미확인','font-size="10" fill="'+theme.muted+'"'):'';
 const svg='<svg xmlns="http://www.w3.org/2000/svg" class="ownership-svg" width="'+width+'" height="'+height+'" viewBox="0 0 '+width+' '+height+'" role="group" aria-label="'+esc(data.company+' '+point.date+' 지분구조도')+'" style="font-family:Pretendard,Arial,Malgun Gothic,sans-serif;min-width:'+width+'px"><rect width="'+width+'" height="'+height+'" fill="'+theme.bg+'"/>'+labels.join('')+edges.join('')+positions.map(node).join('')+pngNote+'</svg>';
 return {svg,nodes:positions};
}
function ownershipHistory(data){
 const dates=data.periods.map(p=>p.date),groups=new Map();
 for(const p of data.periods){
  for(const [kind,rows] of [['주주',p.shareholders],['직접 출자',p.investments],['보유주체 경유',p.indirect],['연결대상·보유주체 미확인',p.unlinked]]){
   for(const r of rows){
    const k=JSON.stringify([kind,ownershipNorm(r.name),ownershipNorm(r.stock),ownershipNorm(r.owner)]);
    if(!groups.has(k))groups.set(k,{name:r.name,kind,stock:r.stock,owner:r.owner,values:{}});
    groups.get(k).values[p.date]=r;
   }
  }
 }
 const rows=[...groups.values()].map(r=>[esc(r.name)+(r.stock?'<small> · '+esc(r.stock)+'</small>':''),
  esc(r.kind+(r.owner?' · '+r.owner:'')),...dates.map(d=>{const p=r.values[d];return p?'<span title="'+esc(p.receipt||p.date)+'">'+esc(ownershipRatio(p))+'</span>':'—'})]);
 return panel('기간별 지분율 변동',table(['법인·주주','구분',...dates],rows,true));
}
function ownershipPoint(){
 return ownershipUI.data?.periods.find(p=>p.date===ownershipUI.date);
}
function ownershipLink(node){
 const receipt=String(node.receipt||'');
 if(!/^\d{14}$/.test(receipt))return node.source_id?sourceBtn(node.source_id):'';
 return '<a href="https://dart.fss.or.kr/dsaf001/main.do?rcpNo='+receipt+'" rel="noopener noreferrer" target="_blank">DART 공시 원문</a>';
}
function ownershipDetail(node){
 if(!node)return '';
 const data=ownershipUI.data,point=ownershipPoint(),isUnknown=node.kind==='unlinked';
 const fields=[['관계',node.relationship],['주식 종류',node.stock],['보유 주체',node.owner||(node.kind==='direct'?data.company:node.kind==='shareholder'?node.name:null)],
  ['지분율',ownershipRatio(node)+(isUnknown&&node.ratio!=null?' (연결 공시 비율)':'')],['기말 보유 수량',node.quantity==null?'—':num(node.quantity,0)],
  ['출자 목적',node.purpose],['소재지',node.location],['지배관계 근거',node.control_basis],['기준일',node.record_date||(['reference','minority'].includes(node.kind)?'원문 확인':point.date)],['소액주주수',node.shareholders_count==null?null:num(node.shareholders_count,0)],['전체 주주수',node.total_shareholders==null?null:num(node.total_shareholders,0)],['공시일',node.published_at?node.published_at.slice(0,10):'—'],['원문 접수번호',node.receipt],['비고',node.note]];
 return '<div class="ownership-detail-head"><h3>'+esc(node.name)+'</h3>'+ownershipLink(node)+'</div><div class="ownership-facts">'+fields.filter(([,v])=>v!=null&&v!=='').map(([label,v])=>'<div><small>'+esc(label)+'</small><b>'+esc(v)+'</b></div>').join('')+'</div>'+
  (node.related_source_id?'<div class="ownership-source">'+ownershipLink({source_id:node.related_source_id,receipt:node.related_receipt})+' · 연결대상 공시</div>':'');
}
function ownershipSupplementPanel(point){
 const owners=point.supplementary_shareholders||[],minor=point.minority_shareholders||[];
 const named=owners.length?table(['주주명','구분','보유 수량(주)','지분율','명부 기준일','공시 원문'],owners.map(p=>[esc(p.name),esc(p.relationship)+(p.also_major?' · 최대주주 목록 포함':''),p.quantity==null?'—':num(p.quantity,0),ownershipRatio(p),esc(p.record_date||'원문 확인'),ownershipLink(p)]),true):'';
 const summary=minor.length?table(['구분','주주수(명)','전체 주주수(명)','보유 수량(주)','총발행 주식수(주)','보유 비율','공시 기준일','공시 원문'],minor.map(p=>[esc(p.name),p.shareholders_count==null?'—':num(p.shareholders_count,0),p.total_shareholders==null?'—':num(p.total_shareholders,0),p.quantity==null?'—':num(p.quantity,0),p.total_shares==null?'—':num(p.total_shares,0),ownershipRatio(p),esc(p.record_date||'원문 확인'),ownershipLink(p)]),true):'';
 return (named?panel('5% 이상 주주 · 우리사주조합',named):'')+(summary?panel('소액주주 현황 · 공시 집계',summary):'');
}
function ownershipDiagramContent(){
 const p=ownershipPoint();if(!p)return empty('지분구조 공시 미확인','');
 const {svg,nodes}=ownershipLayout(ownershipUI.data,p,document.documentElement.dataset.theme==='dark');
 ownershipUI.nodes=nodes;
 return '<div class="ownership-graph-wrap">'+svg+'</div><div class="ownership-detail" role="region" aria-label="지분관계 상세"></div>';
}
function ownershipPanel(data,key){
 if(ownershipUI.key!==key){ownershipUI.key=key;ownershipUI.date=''}
 ownershipUI.data=data;
 if(!data.periods.length)return empty('지분구조 공시 미확인','','<button data-v2="retry">다시 확인</button>');
 if(!data.periods.some(p=>p.date===ownershipUI.date))ownershipUI.date=data.periods.at(-1).date;
 return '<section class="panel ownership-panel"><div class="panel-header"><h2>지분구조도</h2><div class="ownership-tools"><label>공시 기준일<select id="ownership-date">'+data.periods.slice().reverse().map(p=>'<option value="'+esc(p.date)+'" '+(p.date===ownershipUI.date?'selected':'')+'>'+esc(p.date)+'</option>').join('')+'</select></label><button data-ownership-command="zoom" title="크게 보기" aria-label="지분구조도 확대">확대</button><button data-ownership-command="png">PNG</button><button data-ownership-command="svg">SVG</button></div></div><div id="ownership-diagram">'+ownershipDiagramContent()+'</div></section><div id="ownership-supplements">'+ownershipSupplementPanel(ownershipPoint())+'</div>'+ownershipHistory(data);
}
function ownershipFilename(company,date,ext){
 return 'ARGUS_'+company.replace(/[\\/:*?"<>|]/g,'_')+'_'+date+'.'+ext;
}
function ownershipDownload(blob,filename){
 const url=URL.createObjectURL(blob),a=document.createElement('a');
 a.href=url;a.download=filename;document.body.append(a);a.click();a.remove();
 // Give the browser time to start saving a large diagram.
 setTimeout(()=>URL.revokeObjectURL(url),30000);
}
function ownershipRasterSource(svg){
 // Production CSP permits data: images, but explicitly does NOT permit
 // blob: image loads. The SVG is self-contained; encode its Korean text and
 // special characters without weakening the application's security policy.
 return 'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg.toWellFormed());
}
function ownershipLoadImage(svg){
 return new Promise((resolve,reject)=>{
  const img=new Image();
  img.onload=()=>resolve(img);img.onerror=()=>reject(Error('지분구조도 이미지 읽기 실패'));
  img.src=ownershipRasterSource(svg);
 });
}
async function ownershipExport(format){
 const p=ownershipPoint();if(!p)return;
 const data=ownershipUI.data,filename=ownershipFilename(data.company,p.date,format);
 const {svg}=ownershipLayout(data,p,document.documentElement.dataset.theme==='dark');
 if(format==='svg'){ownershipDownload(new Blob([svg],{type:'image/svg+xml;charset=utf-8'}),filename);return}
 const img=await ownershipLoadImage(svg),w=img.naturalWidth,h=img.naturalHeight;
 if(!w||!h)throw Error('지분구조도 이미지 크기 확인 실패');
 const canvas=document.createElement('canvas'),scale=Math.min(2,8192/w,8192/h,Math.sqrt(16e6/(w*h)));
 canvas.width=Math.max(1,Math.round(w*scale));canvas.height=Math.max(1,Math.round(h*scale));
 const ctx=canvas.getContext('2d');
 if(!ctx)throw Error('이미지 변환 환경을 확인하지 못했습니다.');
 ctx.drawImage(img,0,0,canvas.width,canvas.height);
 const png=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
 if(!png||!png.size)throw Error('PNG 이미지 변환 실패');
 ownershipDownload(png,filename);
}
if(typeof document!=='undefined'){
 if(typeof MutationObserver!=='undefined')new MutationObserver(()=>{
  const main=document.getElementById('ownership-diagram'),dialog=document.getElementById('ownership-zoom');
  if(main&&ownershipPoint())main.innerHTML=ownershipDiagramContent();
  if(dialog?.open&&ownershipPoint())document.getElementById('ownership-zoom-body').innerHTML=ownershipDiagramContent();
 }).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
 document.addEventListener('change',event=>{
  if(event.target.id!=='ownership-date')return;
  ownershipUI.date=event.target.value;document.getElementById('ownership-diagram').innerHTML=ownershipDiagramContent();document.getElementById('ownership-supplements').innerHTML=ownershipSupplementPanel(ownershipPoint());
 });
 function selectOwnershipNode(el){
  const node=ownershipUI.nodes[Number(el.dataset.ownershipNode)];if(!node)return;
  const container=el.closest('#ownership-diagram,#ownership-zoom-body');
  const detail=container?.querySelector('.ownership-detail');if(detail){detail.innerHTML=ownershipDetail(node);detail.scrollIntoView({block:'nearest',behavior:'auto'})}
 }
 document.addEventListener('click',async event=>{
  const node=event.target.closest?.('[data-ownership-node]');if(node){selectOwnershipNode(node);return}
  const el=event.target.closest?.('[data-ownership-command]');if(!el)return;
  try{
   const dialog=document.getElementById('ownership-zoom');
   if(el.dataset.ownershipCommand==='zoom'){document.getElementById('ownership-zoom-body').innerHTML=ownershipDiagramContent();if(!dialog.open)dialog.showModal()}
   else if(el.dataset.ownershipCommand==='close')dialog.close();
   else await ownershipExport(el.dataset.ownershipCommand)
  }catch(e){toast(e.message)}
 });
 document.addEventListener('keydown',event=>{
  const node=event.target.closest?.('[data-ownership-node]');
  if(node&&['Enter',' '].includes(event.key)){event.preventDefault();selectOwnershipNode(node)}
 });
}
