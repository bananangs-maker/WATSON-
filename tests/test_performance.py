"""Actual source-derived reconciliation plus deliberately synthetic edge cases.

Source: 솔브레인 2025 사업보고서 (2026-03-16),
https://kind.krx.co.kr/external/2026/03/16/002524/20260316007098/11011.htm
Fixture contains only the cited financial and note values; not an issuer rule.
"""
import math
import unittest
from ci_studio import performance as p
from ci_studio.finance import Financials
from ci_studio.filing_analysis import profit_bridge
from ci_studio.parsing import parse_notes

SOL = {
 2024: {'revenue':863356156458,'cogs':616966940114,'sga':78440459750,'operating_profit':167948756594,'net_income':119611878137,'capex':95501812163},
 2025: {'revenue':923381966875,'cogs':690713857013,'sga':99025704340,'operating_profit':133642405522,'net_income':83989215352,'capex':120043803512},
}
COST = [
 ('재고자산의 변동',-13121373,-17748441),
 ('원재료 및 소모품 사용, 상품의 매입',435155275,490890813),
 ('종업원급여비용',130494196,170256118),
 ('감가상각비 및 무형자산상각비',58967240,64885534),
 ('수수료비용',15876261,22271744),
 ('기타비용',68035801,59183793),
 ('성격별 비용 합계',695407400,789739561),
]
def note(rows=COST):
 content='<h2>비용의 성격별 분류</h2><p>(단위 : 천원)</p><table><thead><tr><th>구분</th><th>당기</th><th>전기</th></tr></thead>'+''.join(f'<tr><td>{n}</td><td>{b:,}</td><td>{a:,}</td></tr>' for n,a,b in rows)+'</table>'
 return [n|dict(document_id=1,receipt='20260316007098',url='https://kind.krx.co.kr/external/2026/03/16/002524/20260316007098/11011.htm') for n in parse_notes(content)]
def source_price():
 return [dict(title='주요 제품 및 원재료 가격',body='반도체 소재의 판매가격은 전년(제5기) 대비 약 6% 상승하였습니다. 디스플레이 소재의 판매가격은 전년(제5기) 대비 약 3% 하락하였습니다. 또한 2차전지 소재의 판매가격은 전년(제5기) 대비 약 3% 하락하였습니다.\n반도체 소재의 원재료 가격은 전년(제5기) 대비 약 7% 상승하였습니다. 디스플레이 소재의 원재료 가격은 전년(제5기) 대비 약 41% 상승하였습니다. 2차전지 소재의 원재료 가격은 전년(제5기) 대비 약 35% 하락하였습니다.',document_id=1,receipt='20260316007098',url='https://kind.krx.co.kr/external/2026/03/16/002524/20260316007098/11011.htm',locator='사업의 내용/주요제품 및 원재료')]
def run(values=SOL,notes=None,bank=False,q=4,period='annual',pending=False,statements=None):
 facts=[]
 for y,row in values.items():
  for key,value in row.items():
   facts.append(dict(id=len(facts)+1,metric=key,fiscal_year=y,quarter=q,basis='instant' if key in ('assets','equity','debt','cash','restricted_cash') else 'ytd',value=value,document_id=1,published_at='2026-03-16'))
 fin=Financials(facts);evidence={}
 def proof(k,y):
  if fin.value(k,y,q,period) is None:return []
  ref=f'F{k}-{y}';evidence[ref]=dict(document_id=1,year=y,value=fin.value(k,y,q,period));return [ref]
 current=fin.report(2025,q,period)
 if bank:current['statement_profile']='financial_institution'
 result=dict(year=2025,quarter=q,period=period,financials=current,evidence=evidence,as_of='2026-03-16',scope='CFS',start_year=2024,benchmark_series=[{'year':2025,'revision_pending':True}] if pending else [],profit_bridge=profit_bridge(current['values'],fin.report(2024,q,period)['values'],proof,2025))
 return p.build(result,fin,{2025:note() if notes is None else notes},statements or {},{2025:source_price() if values is SOL else []},[{'id':1,'url':'https://kind.krx.co.kr/'}],proof)

# Separate official comparative sources, fixed numeric fixtures.
# No company name or stock code is consulted by the engine.
COMPARABLES = {
 '동진쎄미켐': ('https://kind.krx.co.kr/external/2026/03/12/001667/20260312003930/00591.htm', (1112812913021,813270152388,82314142730,175412739519),(1194144534567,883948554666,96352368450,172448889381)),
 '이엔에프테크놀로지': ('https://kind.krx.co.kr/external/2026/03/09/000783/20260309002194/00591.htm',(582433714374,450232167540,72869118179,59332428655),(670896289801,512815739839,80103496228,77977053734)),
 '한솔케미칼': ('https://kind.krx.co.kr/external/2026/03/18/002036/20260318009446/11011.htm',(776356975793,571593175691,75938423982,128825376120),(883968714104,633599177331,94136390252,156233146521)),
 '한국알콜': ('https://kind.krx.co.kr/external/2026/02/24/000944/20260224002611/00591.htm',(421013788394,361515938751,32063149109,27434700534),(423883457380,357686649230,34379883378,31816924772)),
 '네이버 (별도 검증군·비제조업)': ('https://kind.krx.co.kr/external/2026/02/24/000700/20260224002158/00591.htm',(10737719264647,None,None,1979263438827),(12035007218975,None,None,2208138388720)),
}
def finance_row(label,value,year,statement='IS',prior=None):
 return dict(sj_div=statement,account_nm=label,account_id='',currency='KRW',thstrm_amount=str(value),frmtrm_amount='' if prior is None else str(prior),document_id=1,receipt='20260312003930',locator=f'/{year}/{label}')
class PerformanceTest(unittest.TestCase):
 def test_different_actual_company_structures(self):
  for name,(url,old,new) in COMPARABLES.items():
   values={y:dict(zip(('revenue','cogs','sga','operating_profit'),v)) for y,v in ((2024,old),(2025,new))}
   statements={}
   if name=='동진쎄미켐':
    for y,rd,log in ((2024,23423784625,18392093759),(2025,24481802841,16912919229)):
     statements[y]=[finance_row('연구개발비',-rd,y),finance_row('물류비',-log,y)]
   d=run(values=values,notes=[],statements=statements)
   b=next(b for b in d['bridges'] if b['label']=='영업이익')
   self.assertAlmostEqual(b['change'],new[3]-old[3],msg=name)
   self.assertTrue(b['reconciles'],name)
   if name=='동진쎄미켐':
    self.assertEqual(next(e['amount'] for e in b['effects'] if e['label']=='별도 표시 연구개발비'),-1058018216)
    self.assertEqual(next(e['amount'] for e in b['effects'] if e['label']=='별도 표시 물류비'),1479174530)
   if name.startswith('네이버'):
    self.assertFalse(any('매출총이익'==b['label'] for b in d['bridges']))
 def test_source_derived_variance_extensions_and_tree(self):
  d=run()
  b={x['label']:x for x in d['bridges']}
  for label in ('매출원가','매출원가율','판관비','판관비율','EBITDA Margin','영업비용률 · 성격별','종업원 급여 · 성격별'):
   self.assertIn(label,b)
   self.assertTrue(b[label]['reconciles'])
   self.assertTrue(all(e['evidence_ids'] for e in b[label]['effects']))
  cost=b['매출원가']
  self.assertAlmostEqual(sum(e['amount'] for e in cost['effects']),SOL[2025]['cogs']-SOL[2024]['cogs'],places=3)
  e=next(e for e in b['영업이익률']['effects'] if e['label']=='매출원가율')
  self.assertEqual(len(e['children']),2)
  self.assertAlmostEqual(sum(x['amount'] for x in e['children']),e['amount'])
  self.assertEqual(e['input']['unit'],'%')
  nature=next(e for e in b['영업이익 · 성격별 비용']['effects'] if e['label']=='종업원 급여')
  self.assertAlmostEqual(sum(x['amount'] for x in nature['children']),nature['amount'],places=3)
  self.assertTrue(any(x['label']=='영업이익률' for x in d['variance_history']))
 def test_variance_negative_offset_and_tiny_net_movement(self):
  b=p.bridge('cost',1e10,1e10+1,[('in',2e9,[]),('out',-2e9+1,[])])
  self.assertTrue(b['reconciles']);self.assertTrue(all(e['contribution'] is None for e in b['effects']))
  b=p.bridge('cost',100,110,[('in',30,[]),('out',-20,[])])
  self.assertEqual([e['contribution'] for e in b['effects']],[300,-200])
 def test_working_capital_missing_is_not_zero(self):
  values={2024:{'current_assets':100,'current_liabilities':60,'receivables':20,'inventory':10,'payables':5},2025:{'current_assets':130,'current_liabilities':80,'receivables':25,'inventory':12,'payables':8}}
  get=lambda y,k:values[y].get(k)
  proof=lambda y,*ks:[f'{y}-{k}' for k in ks if get(y,k) is not None]
  b={x['label']:x for x in p.variance_extensions(get,proof,2025)}
  self.assertEqual(b['순운전자본']['change'],10)
  self.assertEqual(b['순영업운전자본']['change'],4)
  del values[2025]['payables']
  self.assertNotIn('순영업운전자본',{x['label'] for x in p.variance_extensions(get,proof,2025)})
 def test_production_variance_conserves_units_and_scope(self):
  base={'scope':'CFS','unit':'톤','label':'A','identity':['A','P','site','품목'],'evidence_ids':['a','b']}
  c=base|{'metric':'생산능력','previous':100,'current':150}
  o=base|{'metric':'생산실적','previous':80,'current':90}
  r=p.production_variance([c,o],'CFS')
  self.assertEqual(len(r),2)
  self.assertEqual(r[0]['change'],10)
  self.assertAlmostEqual(r[1]['change'],-20)
  self.assertEqual(p.production_variance([c,o|{'unit':'kg'}],'CFS'),[])
  self.assertEqual(p.production_variance([c,o|{'scope':'OFS'}],'CFS'),[])
 def test_financing_explicit_comparatives_and_no_implicit_zero(self):
  rows=[finance_row('재무활동현금흐름',90,2025,'CF',-10),
        finance_row('전환사채의발행',100,2025,'CF',0),
        finance_row('배당금의지급',-10,2025,'CF',-10)]
  docs={1:{'url':'https://kind.krx.co.kr/'}};e={}
  self.assertEqual(p.statement_items(rows,2025,docs,e,expected={'cff':90})['cff:전환사채 발행']['value'],100)
  self.assertEqual(p.statement_items(rows,2024,docs,e,True,{'cff':-10})['cff:전환사채 발행']['value'],0)
  self.assertNotIn('cff:전환사채 발행',p.statement_items(rows,2024,docs,e,True,{'cff':-12}))
 def test_separately_reported_expense_not_double_counted(self):
  rows={y:[finance_row('연구개발비',-123456,y)] for y in SOL}
  b=next(b for b in run(statements=rows)['bridges'] if b['label']=='영업이익')
  self.assertFalse(any('연구개발' in e['label'] for e in b['effects']))

 def test_actual_cost_total_and_ebitda(self):
  evidence={};cost=p.cost_nature(note(),2025,SOL,evidence)
  self.assertIsNotNone(cost)
  data=run()
  b={b['label']:b for b in data['bridges']}
  self.assertAlmostEqual(b['영업이익']['change'],-34306351072)
  self.assertTrue(b['영업이익 · 성격별 비용']['reconciles'])
  self.assertLess(abs(b['영업이익 · 성격별 비용']['residual']),2000)
  self.assertEqual(b['EBITDA']['current'],198527939522)
  self.assertEqual(b['EBITDA']['previous'],226915996594)
  self.assertAlmostEqual(b['영업이익률']['change'],(133642405522/923381966875-167948756594/863356156458)*100)
  self.assertTrue(all(x['reconciles'] for x in data['bridges']))
  h=next(h for h in data['hypotheses'] if h['title']=='감가·무형상각 부담 증가')
  self.assertEqual(h['status'],'부분 확인');self.assertIn('EBITDA도 감소',h['reason'])
 def test_unmatched_totals_and_missing_are_withheld(self):
  data=run(notes=note(COST[:-1]+[('성격별 비용 합계',695407400,789700000)]))
  self.assertFalse(any(b['label']=='영업이익 · 성격별 비용' for b in data['bridges']))
  self.assertFalse(any(b['label']=='EBITDA' for b in data['bridges']))
 def test_revision_pending(self):
  self.assertEqual(run(pending=True)['bridges'],[])
 def test_bank_manufacturing_suppression(self):
  r=run(bank=True)
  self.assertFalse(r['prices']);self.assertFalse(any('비용' in b['label'] or 'EBITDA' in b['label'] for b in r['bridges']))
 def test_interim_no_annual_cost_or_prices(self):
  r=run(q=3,period='ytd')
  self.assertFalse(r['prices']);self.assertIsNone(r['cost_nature'])
 def test_actual_hansol_price_table_market_and_unit(self):
  # Official 2025 annual report item price table, 2026-03-18.
  html='<p>나. 주요 제품의 가격변동추이</p><p>(단위 : 원 / Kg)</p><table><tr><th colspan="2">품목</th><th>제46기</th><th>제45기</th><th>제44기</th></tr><tr><td rowspan="2">BPO</td><td>내수</td><td>6399</td><td>6687</td><td>6936</td></tr><tr><td>수출</td><td>6572</td><td>4818</td><td>6138</td></tr></table>'
  def parse(s):return [n|dict(document_id=1,receipt='20260318009446',url='https://kind.krx.co.kr/external/2026/03/18/002036/20260318009446/11011.htm') for n in parse_notes(s)]
  terms={'제46기':2025,'제45기':2024,'제44기':2023}
  e={};rows=p.price_levels(parse(html),2025,e,terms)
  self.assertEqual(len(rows),2)
  self.assertEqual(rows[0]['points'][-1]['value'],6399)
  self.assertEqual(rows[0]['unit'],'원/kg')
  self.assertAlmostEqual(rows[1]['yoy'],(6572/4818-1)*100)
  self.assertFalse(p.price_levels(parse(html.replace('원 / Kg','백만원')),2025,{},terms))
 def test_source_price_spreads(self):
  rows={r['branch']:r for r in p.price_changes(source_price(),2025,{})}
  self.assertEqual(rows['반도체 소재']['spread'],-1)
  self.assertEqual(rows['디스플레이 소재']['spread'],-44)
  self.assertEqual(rows['2차전지 소재']['spread'],32)
 def test_shapley_product_reconciles_even_offsetting(self):
  for a,b in [([.2,1,2],[.1,2,1.8]),([.9,.8,.12,1.2,2],[.8,.9,.16,1.3,2.7]),([.2,1],[-.1,2])]:
   self.assertAlmostEqual(sum(p.shapley_product(a,b)),math.prod(b)-math.prod(a))
  b=p.bridge('margin',10,9,[('a',-3,[]),('b',2,[])],'%p')
  self.assertEqual([e['contribution'] for e in b['effects']],[300,-200])
 def test_pvm_explicit_comparable_columns_only(self):
  html='<p>제품별 매출실적</p><table><thead><tr><th rowspan="2">품목</th><th colspan="3">당기</th><th colspan="3">전기</th></tr><tr><th>판매량(kg)</th><th>판매단가(원/kg)</th><th>매출액(원)</th><th>판매량(kg)</th><th>판매단가(원/kg)</th><th>매출액(원)</th></tr></thead><tr><td>A</td><td>12</td><td>3</td><td>36</td><td>10</td><td>2</td><td>20</td></tr><tr><td>B</td><td>5</td><td>4</td><td>20</td><td>10</td><td>4</td><td>40</td></tr></table>'
  def parsed(s):return [n|dict(document_id=1,receipt='20260316007098',url='https://kind.krx.co.kr/') for n in parse_notes(s)]
  b=p.sales_pvm(parsed(html),2025,{2024:60,2025:56},{},{})
  self.assertIsNotNone(b);self.assertTrue(b['reconciles'])
  self.assertIsNone(p.sales_pvm(parsed(html),2025,{2024:60,2025:66},{},{}))
  self.assertIsNone(p.sales_pvm(parsed(html.replace('판매량','생산량')),2025,{2024:60,2025:56},{},{}))
 def test_pvm_no_missing_or_incompatible_units(self):
  a={'A':dict(quantity=10,price=2,unit='kg',currency='KRW'),'B':dict(quantity=10,price=4,unit='kg',currency='KRW')}
  b={'A':dict(quantity=12,price=3,unit='kg',currency='KRW'),'B':dict(quantity=5,price=4,unit='kg',currency='KRW')}
  out=p.pvm(a,b,60,56)
  self.assertTrue(out['reconciles'])
  b['B']['unit']='톤'
  self.assertIsNone(p.pvm(a,b,60,56))
 def test_no_assumed_wacc(self):
  self.assertIsNone(p.wacc_eva(100,500,None,1,.05,.04,.25,300,200))
  x=p.wacc_eva(100,500,.03,1,.05,.04,.25,300,200)
  self.assertAlmostEqual(x['wacc'],.06)
  self.assertAlmostEqual(x['eva'],70)

if __name__=='__main__':unittest.main()
