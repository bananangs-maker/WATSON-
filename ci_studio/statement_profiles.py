"""Conservative statement-shape profiles (no company-name rules)."""
import re

# Exact labels in an income statement; never equate these to manufacturing sales.
BANK_LABELS = {
    '순이자이익':'net_interest_income', '순이자손익':'net_interest_income', '순이자이익(손실)':'net_interest_income',
    '순수수료이익':'net_fee_income', '순수수료손익':'net_fee_income', '순수수료이익(손실)':'net_fee_income',
    '보험서비스결과':'insurance_service_result',
    '신용손실충당금반영전영업이익':'pre_provision_profit',
    '신용손실충당금반영전영업이익(손실)':'pre_provision_profit',
    '신용손실충당금(전)환입액':'credit_loss_charge',
    '신용손실충당금전입액':'credit_loss_charge',
}
BANK_METRICS = {
    'net_interest_income':('순이자이익','flow'),
    'net_fee_income':('순수수료이익','flow'),
    'insurance_service_result':('보험서비스결과','flow'),
    'pre_provision_profit':('충당금 반영 전 영업이익','flow'),
    'credit_loss_charge':('신용손실충당금 전입·환입(공시 부호)','flow'),
}
def clean_label(label):
    return re.sub(r'\s+','',str(label or ''))
def bank_shape(labels):
    metrics={BANK_LABELS.get(clean_label(label)) for label in labels}
    return {'net_interest_income','net_fee_income'}<=metrics

def has_bank_observations(values):
    return values.get('net_interest_income') is not None and values.get('net_fee_income') is not None
