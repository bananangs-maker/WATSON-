"""No invented financials under real legal-entity names."""
import json,os
from .db import connection
from .models import BundleIn
from .store import save_bundle
from .reports import setup

REAL=[('jaewon','재원산업'),('dongjin','동진쎄미켐'),('soulbrain','솔브레인'),('enf','이엔에프테크놀로지'),('enchem','엔켐')]


def seed():
    with connection() as db:
        for cid,name in REAL:
            db.execute('INSERT OR IGNORE INTO companies(id,name,watched) VALUES(?,?,0)',(cid,name))
    setup()
    # A small, attributed public filing excerpt; this is not a live API connection.
    from pathlib import Path
    official=Path(__file__).parent.parent/'examples'/'official_dongjin_excerpt.json'
    if official.exists():
        save_bundle(BundleIn.model_validate_json(official.read_text(encoding='utf-8')))
        with connection() as db:
            db.execute("UPDATE companies SET identity_status='공시 기업명 확인 / 고유번호 대기' WHERE id='dongjin' AND corp_code IS NULL")
    if os.getenv('CI_ENABLE_DEMO','true').lower()!='true':return
    with connection() as db:
        exists=db.execute("SELECT 1 FROM documents WHERE demo=1 LIMIT 1").fetchone()
        if exists:return
        for cid,name in [('demo-alpha','가상 소재 A'),('demo-beta','가상 소재 B'),('demo-gamma','가상 소재 C')]:
            db.execute("INSERT OR IGNORE INTO companies(id,name,identity_status,demo) VALUES(?,?,'가상 기업',1)",(cid,name))
    for idx,cid in enumerate(['demo-alpha','demo-beta','demo-gamma']):
        for year in range(2020,2027):
            for q in range(1,5):
                if year==2026 and q==4:continue
                scale=(1+(year-2020)*.08)*(1-idx*.18)
                # C deteriorates despite revenue growth: deliberate synthetic EWS case.
                annual_revenue=(1000+idx*100)*1e8*scale
                margin=.16 if idx==0 else .12 if idx==1 else .06
                cfo=annual_revenue*(.14 if idx==0 else .09 if idx==1 else -.1)
                values={'revenue':annual_revenue,'operating_profit':annual_revenue*margin,'net_income':annual_revenue*margin*.75,
                 'cfo':cfo,'cfi':-annual_revenue*.12,'cff':annual_revenue*.13 if idx==2 else -annual_revenue*.025,
                 'capex':annual_revenue*.11,'da':annual_revenue*.03,'interest':annual_revenue*(.015 if idx<2 else .08),
                 'cogs':annual_revenue*.7,'sga':annual_revenue*(.3-margin),'rd_expense':annual_revenue*.045,
                 'cash':annual_revenue*(.22 if idx<2 else .025),'restricted_cash':annual_revenue*.005,
                 'debt':annual_revenue*(.5 if idx<2 else .85),'debt_due_12m':annual_revenue*(.15 if idx<2 else .6),
                 'credit_line':annual_revenue*.05,'assets':annual_revenue*1.5,'liabilities':annual_revenue*.65,'equity':annual_revenue*.85,
                 'current_assets':annual_revenue*.55,'current_liabilities':annual_revenue*(.3 if idx<2 else .7),
                 'inventory':annual_revenue*(.14 if idx<2 else .25),'receivables':annual_revenue*(.12 if idx<2 else .3),'payables':annual_revenue*.1}
                from .finance import FLOW
                facts=[]
                for metric,value in values.items():
                    basis='ytd' if metric in FLOW else 'instant'
                    facts.append({'metric':metric,'fiscal_year':year,'quarter':q,'basis':basis,'scope':'CFS','value':round(value*q/4 if metric in FLOW else value),
                      'state':'확인','locator':'합성 데이터 산식 / 실제 기업과 무관'})
                date=f'{year}-{["03-31","06-30","09-30","12-31"][q-1]}'
                pub=f'{year+1}-03-20' if q==4 else f'{year}-{["05-15","08-15","11-15"][q-1]}'
                recs=[]
                if q==4:
                    recs=[{'category':'workforce','record_key':'rd','payload':{'role':'연구개발','count':35+idx*5+(year-2020)*2,'population':'가상 본사 / 전체 직원 240명','as_of':date}},
                     {'category':'profile','record_key':'products','payload':{'description':'전자재료용 용제 및 공정소재 (가상 사업)'}},
                     {'category':'audit','record_key':'annual-audit','payload':{'opinion':'적정','going_concern':False}},
                     {'category':'relation','record_key':'example-relation','payload':{'relation_type':'산업 내 벤치마킹 대상','product':'가상 전자용제','fact':'실제 기업과 무관한 관계 예시','confirmed':False,'action':'실제 제품·공정의 연관성 근거를 등록한 뒤 비교'}},
                     {'category':'quality','record_key':'icp-ms','payload':{'description':'가상 분석센터 ICP-MS 운영','equipment':'ICP-MS','analyte':'금속 불순물','method':'가상 방법','matrix':'용제','metric_type':'검출한계','unit':'ppt','value':10}},
                     {'category':'technology','record_key':'solvent','payload':{'title':'가상 고순도 용제 정제 공정'}},
                     {'category':'patent','record_key':'demo-patent','payload':{'title':'가상 정제 공정','family_id':'DEMO-FAMILY','country':'KR','legal_status':'등록·유효','ipc':'C07','application_id':'DEMO-001'}},
                     {'category':'event','record_key':f'expansion-{year}','payload':{'title':'가상 증설 계획','stage':'계획','occurred_at':date,'event_type':'expansion'}},
                     *[{'category':'maturity','record_key':f'maturity-{months}','payload':{'months':months,'principal':values['debt_due_12m']*months/12,'cumulative':True,'as_of':date,'includes_cb_put':False}} for months in [3,6,12]]]
                save_bundle(BundleIn(document={'company_id':cid,'provider':'가상 검증 자료','title':f'합성 데이터 {year} Q{q} / 실제 공시 아님','source_type':'기업 공시',
                 'reference_date':date,'published_at':pub,'scope':'CFS','external_id':f'{cid}-{year}-{q}','content':'실제 기업과 무관한 합성 데이터. 계산/경보/보고서 기능 검증 전용.'},facts=facts,records=recs),demo=True)
    text='''<html><body><h2>지역별 매출</h2><p>단위: 백만원. 고객 소재지 기준. 가상 자료입니다.</p><table><tr><th>지역</th><th>2023</th><th>2024</th><th>2025</th></tr><tr><td>국내</td><td>60000</td><td>65000</td><td>80000</td></tr><tr><td>해외</td><td>40000</td><td>45000</td><td>40000</td></tr><tr><td>합계</td><td>100000</td><td>110000</td><td>120000</td></tr></table><h2>금융부채 만기</h2><p>단위: 백만원. 가상 자료입니다.</p><table><tr><th>구분</th><th>2025</th></tr><tr><td>3개월 이내 누적</td><td>5000</td></tr><tr><td>6개월 이내 누적</td><td>10000</td></tr><tr><td>12개월 이내 누적</td><td>20000</td></tr></table></body></html>'''
    result=save_bundle(BundleIn(document={'company_id':'demo-alpha','provider':'가상 주석','title':'가상 기업 A 주석 예시','source_type':'기업 공시','reference_date':'2025-12-31','published_at':'2026-03-20','scope':'CFS','content':text},parse_notes=True),demo=True)
    with connection() as db:
        note=db.execute('SELECT * FROM notes WHERE document_id=? ORDER BY id LIMIT 1',(result['document_id'],)).fetchone()
        dataset={'title':'가상 기업 A 지역별 매출','topic':'geography','unit':'백만원','scope':'CFS','definition':'고객 소재지 / 가상 전체 매출','periods':['2023','2024','2025'],
            'rows':[{'label':'국내','values':[60000,65000,80000]},{'label':'해외','values':[40000,45000,40000]},{'label':'합계','values':[100000,110000,120000],'is_total':True}],
            'document_id':result['document_id'],'note_id':note['id'],'table_locator':'/html/body/table[1]','classification_changed':False}
        db.execute('INSERT INTO note_datasets(company_id,document_id,note_id,data,created_at,review_status) VALUES(?,?,?,?,?,?)',
            ('demo-alpha',result['document_id'],note['id'],json.dumps(dataset,ensure_ascii=False),'2026-03-20','가상 자료 검증용'))
