# 데이터 사전

원본과 가공값은 문서 외래키로 연결합니다. SQLite 스키마: ci_studio/db.py. 초기 schema_version=1.

| 테이블 | 역할 | 주요 필드 |
|---|---|---|
| companies | 법인·관심기업·모드 | id, name, corp_code, stock_code, identity_status, industry, watched, demo, profile |
| documents | 불변 원문·발췌·수집본 | provider, title, url, external_id, source_type, reference_date, published_at, collected_at, scope, unit, revision_of, checksum, content, demo |
| facts | 재무 관측값 | document_id, metric, fiscal_year, quarter, basis, scope, currency, value, state, unit, locator, method |
| records | 비재무 근거 | category, record_key, payload, state, document_id |
| notes | 원문 구역·주석 표 | title, standard_key, body, tables_json, review_status, locator, scope |
| note_datasets | 사용자가 검토한 표 해석 | note_id, document_id, data, review_status, created_at |
| templates | 재사용 양식 | name, sections, docx_base64, review_status |
| reports | 보고서 식별 | company_id, template_id, title |
| report_versions | 불변 편집 버전 | version, reason, context, sections, source_ids |
| risk_runs | 재현 가능한 평가 | as_of, context, fingerprint, result, evaluated_at |
| alerts | 변경·사건 알림 | context, fingerprint, previous_grade, grade, reason |
| settings / cache / usage / jobs | 운영 | 가중치·임계값 / 키 없는 캐시 / 일별 호출 / 수집 상태 |

## 공통 정의

- scope: CFS 연결, OFS 별도. 다른 범위를 자동 대체하지 않음
- basis: instant 시점 잔액, ytd 연초 누적, quarter 개별 분기
- 금액: KRW 원. 화면/보고서는 억원으로 표시하며 원본과 다르게 가공한 상태를 표시
- value: 유한 수치 또는 null. 미확인은 null이며 0과 구분
- state: 확인 / 산출 / 추정 / 미확인
- source_type: 공공기관 공식 데이터 / 기업 공시 / 기업 공식 발표 / 신용평가사 자료 / 언론 보도 / 사용자 입력
- published_at: UTC ISO 8601. 날짜만 알면 한국시간 당일 23:59:59로 보수적 처리
- reference_date: 수치/문서의 기준일. 공표일과 별개
- revision_of: 정정 대상 문서. 삭제·덮어쓰기 없음
- locator: 계정 JSON 경로 또는 XML/HTML 요소 경로 및 표 위치
- checksum: 원문·메타데이터·구조화 해석을 포함한 중복 방지 해시

## 지표

모든 지표 ID·명칭·기간 특성·산식은 ci_studio/finance.py의 METRICS/FORMULAS/LABELS에 기계 판독 가능한 형태로 정의합니다. 순이익은 전체/계속영업/중단영업을 별도 지표로 관리합니다. 제한 없는 현금이나 부채 전체가 확인되지 않으면 가용현금·순차입금은 미산출입니다.

## 보고서 블록

paragraph(text), table(headers,rows), chart(title,categories,series)를 저장합니다. classification은 fact/calculated/estimate/interpretation/implication/user_edit입니다. 모든 블록에 source_ids를 연결할 수 있습니다. 편집된 section은 edited=true로 보존되며 refresh_proposal에 갱신 후보를 붙입니다.

## 주석 데이터셋

필수: title, topic, unit, scope, definition, periods, rows, document_id, note_id, table_locator. 총계 행은 is_total=true. classification_changed이면 change_note를 명시합니다. 미확인 값을 0으로 채우지 않습니다. 단위·기간 열이 명확한 표만 자동 정량분석 후보로 만들며, EWS 입력에는 원문 대조를 마친 공식 자료만 사용합니다.
