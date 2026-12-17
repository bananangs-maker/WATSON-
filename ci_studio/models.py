import math
import re
from datetime import datetime, timezone
from typing import Literal
from zoneinfo import ZoneInfo
from pydantic import BaseModel, Field, field_validator, model_validator, ConfigDict
from .finance import METRICS

SourceType=Literal['공공기관 공식 데이터','기업 공시','기업 공식 발표','신용평가사 자료','언론 보도','사용자 입력']
State=Literal['확인','산출','추정','미확인']
Scope=Literal['CFS','OFS']


def timestamp(value):
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):
        value += 'T23:59:59+09:00'
    dt=datetime.fromisoformat(value.replace('Z','+00:00'))
    if dt.tzinfo is None:
        dt=dt.replace(tzinfo=ZoneInfo('Asia/Seoul'))
    return dt.astimezone(timezone.utc).isoformat(timespec='seconds')


class StrictModel(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)


class CompanyIn(StrictModel):
    name: str=Field(min_length=1,max_length=100)
    industry: str=Field(default='소재 제조업',max_length=100)


class DocumentIn(StrictModel):
    company_id: str
    provider: str=Field(min_length=1,max_length=100)
    title: str=Field(min_length=1,max_length=300)
    url: str=Field(default='',max_length=2000)
    external_id: str=Field(default='',max_length=150)
    source_type: SourceType='사용자 입력'
    reference_date: str
    published_at: str
    scope: Scope='CFS'
    unit: str=Field(default='KRW 원',max_length=60)
    revision_of: int|None=None
    content: str=Field(default='',max_length=30_000_000)
    @field_validator('url')
    @classmethod
    def validate_url(cls,v):
        if v and (not v.startswith(('https://','http://')) or any(ord(c)<32 for c in v)):
            raise ValueError('HTTP(S) 원문 링크만 허용됩니다.')
        return v
    @field_validator('published_at')
    @classmethod
    def normalize_time(cls,v): return timestamp(v)
    @field_validator('reference_date')
    @classmethod
    def normalize_date(cls,v):
        from datetime import date
        return date.fromisoformat(v).isoformat()


class FactIn(StrictModel):
    metric: str
    fiscal_year: int=Field(ge=1990,le=2100)
    quarter: int=Field(ge=1,le=4)
    basis: Literal['instant','ytd','quarter']
    scope: Scope='CFS'
    currency: Literal['KRW']='KRW'
    value: float|None=None
    state: State='확인'
    unit: str='KRW 원'
    locator: str=Field(min_length=1,max_length=500)
    method: str=Field(default='',max_length=1000)
    @model_validator(mode='after')
    def check(self):
        if self.metric not in METRICS: raise ValueError('등록되지 않은 지표')
        instant=METRICS[self.metric][1]=='instant'
        if (self.basis=='instant')!=instant: raise ValueError('잔액/기간 지표의 basis 불일치')
        if self.value is None and self.state!='미확인': raise ValueError('값이 없으면 미확인 상태 필요')
        if self.value is not None and self.state=='미확인': raise ValueError('미확인 값은 null이어야 함')
        if self.state in ('산출','추정') and not self.method: raise ValueError('산출·추정은 근거 필요')
        if self.unit!='KRW 원': raise ValueError('금액을 KRW 원으로 변환 후 등록')
        if self.metric in ('capex','capex_ppe','capex_intangible','capex_advance','restricted_cash','debt','cash','interest') and self.value is not None and self.value<0:
            raise ValueError('잔액/지출 항목은 양수로 등록')
        return self


class RecordIn(StrictModel):
    category: Literal['workforce','technology','patent','quality','event','relation','profile','audit','maturity','research']
    record_key: str=Field(min_length=1,max_length=200)
    payload: dict
    state: State='확인'
    @model_validator(mode='after')
    def check_payload(self):
        p=self.payload
        if self.category=='quality' and p.get('value') is not None:
            if not all(p.get(x) for x in ('analyte','method','unit','matrix','metric_type')):
                raise ValueError('품질 수치는 분석대상·방법·단위·매질·지표유형 필요')
        if self.category=='workforce' and p.get('count') is not None:
            if not all(p.get(x) for x in ('role','population','as_of')):
                raise ValueError('인원은 직군·집계범위·기준일 필요')
            if not isinstance(p['count'],int) or isinstance(p['count'],bool) or p['count']<0:
                raise ValueError('인원은 0 이상의 정수')
        if self.category=='maturity':
            if p.get('months') not in (3,6,12,24,36) or not isinstance(p.get('principal'),(float,int)) or p['principal']<0:
                raise ValueError('만기 구간/원금 확인 필요')
            if 'as_of' not in p or p.get('cumulative') is not True:
                raise ValueError('누적 만기 정보 및 기준일 필요')
        if self.category=='relation' and p.get('confirmed') and not p.get('evidence'):
            raise ValueError('확인된 관계는 구체적 근거 필요')
        if self.state=='추정' and not p.get('assumptions'):
            raise ValueError('추정은 가정과 불확실성 필요')
        return self


class BundleIn(StrictModel):
    document: DocumentIn
    facts: list[FactIn]=Field(default_factory=list,max_length=2000)
    records: list[RecordIn]=Field(default_factory=list,max_length=500)
    parse_notes: bool=False


class SyncIn(StrictModel):
    company_id: str
    year: int=Field(ge=2015,le=2100)
    quarter: int=Field(default=4,ge=1,le=4)
    scope: Scope='CFS'


class StressIn(StrictModel):
    sales_decline: float=Field(default=0,ge=0,le=1)
    contribution_margin: float=Field(default=.3,ge=0,le=1)
    margin_decline: float=Field(default=0,ge=0,le=1)
    raw_material_share: float=Field(default=.5,ge=0,le=1)
    raw_material_rise: float=Field(default=0,ge=0,le=3)
    extra_dso: float=Field(default=0,ge=0,le=365)
    inventory_rise: float=Field(default=0,ge=0,le=3)
    floating_debt: float=Field(default=0,ge=0)
    rate_rise: float=Field(default=0,ge=0,le=1)
    capex_multiplier: float=Field(default=1,ge=0,le=5)
    refinance_ratio: float=Field(default=0,ge=0,le=1)
    cb_put: float=Field(default=0,ge=0)
    cb_put_month: int=Field(default=12,ge=1,le=12)
    confirmed_credit: float=Field(default=0,ge=0)
    additional_funding: float=Field(default=0,ge=0)
