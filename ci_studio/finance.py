"""Deterministic financial calculations. Missing evidence remains None."""
from datetime import date
from .statement_profiles import BANK_METRICS, has_bank_observations

METRICS = {
 'revenue': ('매출액','flow'), 'operating_profit': ('영업이익','flow'),
 'net_income': ('당기순이익(전체)','flow'), 'continuing_income': ('계속영업순이익','flow'), 'discontinued_income': ('중단영업순이익','flow'), 'cfo': ('영업현금흐름','flow'),
 'cfi': ('투자현금흐름','flow'), 'cff': ('재무현금흐름','flow'),
 'capex': ('CAPEX 현금지출','flow'), 'da': ('감가·상각비','flow'), 'pnl_da': ('손익 반영 감가·무형상각비','flow'),
 'capex_ppe': ('유형자산 취득','flow'), 'capex_intangible': ('무형자산 취득','flow'),
 'capex_advance': ('유무형자산 취득대금 선급','flow'),
 'interest': ('이자비용','flow'), 'cogs': ('매출원가','flow'),
 'sga': ('판매관리비','flow'), 'rd_expense': ('연구개발비','flow'),
 'tax': ('법인세비용','flow'), 'cash': ('현금및현금성자산','instant'),
 'restricted_cash': ('현금성자산 중 사용제한액','instant'),
 'short_debt': ('단기차입금','instant'), 'current_long_debt': ('유동성장기차입금','instant'),
 'long_debt': ('장기차입금','instant'), 'bonds': ('사채 잔액(유동 포함)','instant'),
 'leases': ('리스부채 잔액(유동 포함)','instant'), 'debt': ('총이자부부채(주석 확정)','instant'),
 'current_assets': ('유동자산','instant'), 'current_liabilities': ('유동부채','instant'),
 'liabilities': ('부채총계','instant'), 'equity': ('자본총계','instant'),
 'assets': ('자산총계','instant'), 'inventory': ('재고자산','instant'),
 'receivables': ('매출채권','instant'), 'payables': ('매입채무','instant'),
 'debt_due_12m': ('12개월 이내 만기 원금','instant'),
 'credit_line': ('확정 미사용 약정한도','instant'),
}
METRICS.update(BANK_METRICS)
FLOW = {k for k,v in METRICS.items() if v[1]=='flow'}

FORMULAS = {
 'ebitda':'영업이익 + 손익 반영 감가·무형상각비 (미확인 시 기존 동일 범위 상각비 기준)',
 'operating_margin':'영업이익 ÷ 매출액 × 100',
 'net_margin':'계속영업순이익(확인 시 우선, 없으면 전체 순이익) ÷ 매출액 × 100. 중단영업·수익범위 원문 확인 필요',
 'ebitda_margin':'EBITDA ÷ 매출액 × 100',
 'debt_ratio':'부채총계 ÷ 자본총계 × 100 (자본≤0: 산출불가)',
 'current_ratio':'유동자산 ÷ 유동부채 × 100',
 'quick_ratio':'(유동자산 - 재고자산) ÷ 유동부채 × 100',
 'available_cash':'현금및현금성자산 - 해당 현금성자산 내 사용제한액',
 'net_debt':'주석 확정 총이자부부채 - 사용가능현금',
 'fcf':'영업현금흐름 - 유형·무형자산 취득 현금지출(CAPEX)',
 'capex':'현금흐름표의 유형자산 취득 지출 + 무형자산 취득 지출',
 'capex_ratio':'CAPEX 현금지출 ÷ 매출액 × 100',
 'interest_coverage':'영업이익 ÷ 이자비용 (이자비용≤0: 산출불가)',
 'net_debt_ebitda':'순차입금 ÷ 연간/TTM EBITDA (EBITDA≤0: 산출불가)',
 'cash_coverage':'사용가능현금 ÷ 12개월 만기 원금',
 'roe':'연간/TTM 당기순이익 ÷ 평균 자본총계 × 100',
 'roa':'연간/TTM 당기순이익 ÷ 평균 자산총계 × 100',
 'asset_turnover':'연간/TTM 매출액 ÷ 평균 자산총계',
 'dso':'평균 매출채권 ÷ 연간/TTM 매출액 × 365',
 'dio':'평균 재고자산 ÷ 연간/TTM 매출원가 × 365',
 'dpo':'평균 매입채무 ÷ 연간/TTM 매출원가 × 365 (매입액 대용)',
 'ccc':'DSO + DIO - DPO', 'cfo_margin':'영업현금흐름 ÷ 매출액 × 100',
 'cogs_ratio':'매출원가 ÷ 매출액 × 100', 'rd_ratio':'연구개발비 ÷ 매출액 × 100',
}
LABELS = {k:v[0] for k,v in METRICS.items()} | {
 'ebitda':'EBITDA','operating_margin':'영업이익률','net_margin':'순이익률(계속영업 우선)',
 'ebitda_margin':'EBITDA Margin','debt_ratio':'부채비율','current_ratio':'유동비율',
 'quick_ratio':'당좌비율','available_cash':'사용가능현금','net_debt':'순차입금',
 'fcf':'FCF','capex_ratio':'매출 대비 CAPEX','interest_coverage':'이자보상배율','net_debt_ebitda':'순차입금/EBITDA',
 'cash_coverage':'현금/12개월 만기','roe':'ROE','roa':'ROA', 'asset_turnover':'자산회전율',
 'dso':'매출채권 회전일수','dio':'재고 회전일수','dpo':'매입채무 회전일수','ccc':'CCC',
 'cfo_margin':'영업현금흐름률','cogs_ratio':'매출원가율','rd_ratio':'연구개발비율',
}
PERCENT = {'operating_margin','net_margin','ebitda_margin','debt_ratio','current_ratio',
           'quick_ratio','roe','roa','cfo_margin','cogs_ratio','rd_ratio','capex_ratio'}
RATIOS = {'interest_coverage','net_debt_ebitda','cash_coverage','asset_turnover'}
DAYS = {'dso','dio','dpo','ccc'}


def shift(year, quarter, delta):
    n = year*4 + quarter-1+delta
    return n//4, n%4+1


def plus(*xs):
    return sum(xs) if all(x is not None for x in xs) else None


def minus(a,b):
    return a-b if a is not None and b is not None else None


def div(a,b, scale=1):
    return a/b*scale if a is not None and b is not None and b>0 else None


class Financials:
    def __init__(self, facts):
        self.facts = facts
        self.index = {}
        acquisition_rows = {}
        for f in sorted(facts,key=lambda x:(x['published_at'],x['document_id'],x['id'])):
            key = (f['metric'],f['fiscal_year'],f['quarter'],f['basis'])
            self.index[key] = f
            if f['metric'] in ('capex_ppe','capex_intangible'):
                acquisition_rows[f['document_id'],key] = f
        # A total and its breakdown must reconcile after later filings restate
        # a period or disclose only one of the two component accounts.
        for (metric,year,quarter,basis),total in list(self.index.items()):
            if metric != 'capex':continue
            for component in ('capex_ppe','capex_intangible'):
                key = (component,year,quarter,basis)
                row = acquisition_rows.get((total['document_id'],key))
                if row is None:self.index.pop(key,None)
                else:self.index[key]=row
        self.used = set()
        self.used_facts = {}

    def get(self,metric,year,quarter,basis):
        f = self.index.get((metric,year,quarter,basis))
        if f:
            self.used.add(f['document_id'])
            self.used_facts[f['id']] = f
            return f['value']
        return None

    def value(self,metric,year,quarter,period):
        if metric not in FLOW:
            return self.get(metric,year,quarter,'instant')
        if period=='annual':
            if quarter!=4:
                return None
            ytd = self.get(metric,year,4,'ytd')
            if ytd is not None:
                return ytd
            return plus(*(self.value(metric,year,q,'quarter') for q in range(1,5)))
        if period=='ytd':
            return self.get(metric,year,quarter,'ytd')
        if period=='ttm':
            # At fiscal year end the reported annual YTD is exactly the trailing
            # twelve months. Annual-only collections must remain usable for EWS.
            if quarter==4:
                annual=self.get(metric,year,4,'ytd')
                if annual is not None:return annual
            periods=((year,quarter),(year-1,quarter),(year-1,4))
            annual_inputs=[self.index.get((metric,y,q,'ytd')) for y,q in periods]
            if quarter<4 and all(fact is not None and fact['value'] is not None for fact in annual_inputs):
                current_ytd,previous_ytd,previous_annual=(self.get(metric,y,q,'ytd') for y,q in periods)
                return current_ytd+previous_annual-previous_ytd
            return plus(*(self.value(metric,*shift(year,quarter,-i),'quarter') for i in range(4)))
        direct = self.get(metric,year,quarter,'quarter')
        if direct is not None:
            return direct
        cur = self.get(metric,year,quarter,'ytd')
        return cur if quarter==1 else minus(cur,self.get(metric,year,quarter-1,'ytd'))

    def report(self,year,quarter,period):
        self.used = set()
        vals = {m:self.value(m,year,quarter,period) for m in METRICS}
        v = vals
        v['ebitda'] = plus(v['operating_profit'],v['pnl_da'] if v['pnl_da'] is not None else v['da'])
        v['operating_margin'] = div(v['operating_profit'],v['revenue'],100)
        v['net_margin'] = div(v['continuing_income'] if v['continuing_income'] is not None else v['net_income'],v['revenue'],100)
        v['ebitda_margin'] = div(v['ebitda'],v['revenue'],100)
        v['debt_ratio'] = div(v['liabilities'],v['equity'],100)
        v['current_ratio'] = div(v['current_assets'],v['current_liabilities'],100)
        v['quick_ratio'] = div(minus(v['current_assets'],v['inventory']),v['current_liabilities'],100)
        available = minus(v['cash'],v['restricted_cash'])
        v['available_cash'] = available if available is None or available>=0 else None
        v['net_debt'] = minus(v['debt'],v['available_cash'])
        v['fcf'] = minus(v['cfo'],v['capex'])
        v['capex_ratio'] = div(v['capex'],v['revenue'],100)
        v['interest_coverage'] = div(v['operating_profit'],v['interest'])
        v['cash_coverage'] = div(v['available_cash'],v['debt_due_12m'])
        v['net_debt_ebitda'] = div(v['net_debt'],v['ebitda']) if period in ('annual','ttm') else None
        for name,num in [('cfo_margin','cfo'),('cogs_ratio','cogs'),('rd_ratio','rd_expense')]:
            v[name] = div(v[num],v['revenue'],100)
        for x in ['roe','roa','asset_turnover','dso','dio','dpo','ccc']:
            v[x] = None
        if period in ('annual','ttm'):
            def average(metric):
                old = self.value(metric,year-1,quarter,period)
                return div(plus(v[metric],old),2)
            v['roe'] = div(v['net_income'],average('equity'),100)
            v['roa'] = div(v['net_income'],average('assets'),100)
            v['asset_turnover'] = div(v['revenue'],average('assets'))
            v['dso'] = div(average('receivables'),v['revenue'],365)
            v['dio'] = div(average('inventory'),v['cogs'],365)
            v['dpo'] = div(average('payables'),v['cogs'],365)
            v['ccc'] = minus(plus(v['dso'],v['dio']),v['dpo'])
        banking=has_bank_observations(v)
        if banking:
            # Financial institutions do not share the manufacturing operating cycle.
            for k in ('dso','dio','dpo','ccc','quick_ratio','current_ratio','interest_coverage','net_debt_ebitda','cogs_ratio','ebitda','ebitda_margin','fcf','capex_ratio'):
                v[k]=None
        errors = []
        diff = minus(v['assets'],plus(v['liabilities'],v['equity']))
        if diff is not None and abs(diff)>max(1,abs(v['assets'])*0.001):
            errors.append('자산 = 부채 + 자본 불일치: 원문 및 범위 확인 필요')
        if available is not None and available<0:
            errors.append('사용제한액이 현금성자산 초과: 사용제한 범위 확인 필요')
        provenance = sorted(self.used)
        return {'values':v, 'source_ids':provenance, 'checks':errors,
                'coverage':round(sum(x is not None for k,x in v.items() if banking or k not in BANK_METRICS)/sum(banking or k not in BANK_METRICS for k in v)*100,1),
                'statement_profile':'financial_institution' if banking else 'general',
                'ebitda_basis': ('손익 반영 상각' if v['pnl_da'] is not None else '기존 공시 상각 기준 · 손익 반영 미검증') if v['ebitda'] is not None else None,
                'year':year,'quarter':quarter,'period':period,
                'formulas':FORMULAS, 'labels':LABELS}

    def series(self,year,quarter,period,count=8):
        out=[]
        for i in reversed(range(count)):
            y,q=(year-i,4) if period=='annual' else shift(year,quarter,-i)
            r=self.report(y,q,period)
            out.append({'label':str(y) if period=='annual' else f'{y} Q{q}',**r})
        return out

    def growth(self,metric,year,quarter,period,lag=4):
        y,q=shift(year,quarter,-lag)
        a=self.value(metric,year,quarter,period)
        b=self.value(metric,y,q,period)
        return div(minus(a,b),abs(b) if b is not None else None,100)
