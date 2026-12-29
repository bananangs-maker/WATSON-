# 재무성과 요인분해 v1 — 검증 및 한계

## 데이터 경계
- 원래 AS-OF, CFS/OFS, 연간/분기·누적·TTM 선택과 기존 사실 엔진을 재사용한다.
- 연간 주석·가격·생산 자료를 임의로 분기에 배분하지 않는다. 정정 원문 수집 대기 표시가 있으면 해당 연도를 비교에서 제외한다.
- 비용의 성격별 분류는 동일한 보고서의 두 비교기간에 대해 세부항목 합계와 손익계산서 기준 전체 비용을 검산한다. 감가·무형상각비는 손익 반영 범위가 검증된 합계만 사용한다.
- 가격 단가는 물리 단위와 통화 표시를 보존한다. PVM은 같은 판매 제품 집합 및 단위의 공시 판매량·판매단가·매출액이 실제 손익 합계와 일치할 때만 계산한다. 생산량을 판매량으로 대체하지 않는다.
- 현금흐름은 원문 부호와 동일 기간 활동별 합계를 확인한다. 명시된 0과 누락은 분리한다. 미확인 항목에 배분하지 않은 잔차가 별도 표시된다.
- Shapley 분해는 모든 교차효과를 대칭 배분하며 음수 또는 100% 초과 기여율을 허용한다.
- ROIC·NOPAT은 공시 유효세율 및 평균(자본+확정 이자부부채−전체 현금성자산) 대용 방식으로 표시한다. 초과현금 분리/비영업자산 조정은 미지원이다. 시장자료 부족 시 임의 WACC를 적용하지 않는다.
- 금융업은 제조업 비용·생산·설비·EBITDA 분석에서 제외한다. 공개 정보 미확보와 기능 오류를 분리한다.

## 검증
- 솔브레인 2025 사업보고서 (2026-03-16; https://kind.krx.co.kr/external/2026/03/16/002524/20260316007098/11011.htm): 2024 비교 열 매출 863,356,156,458원, 영업이익 167,948,756,594원, 2025 매출 923,381,966,875원, 영업이익 133,642,405,522원. 성격별 비용표 상각비 각각 58,967,240천원 및 64,885,534천원. EBITDA는 각각 226,915,996,594원 및 198,527,939,522원. 비용과 EBITDA 변동을 회계적으로 분리하고 단일 원인 확정을 하지 않는다.
- 동진쎄미켐(물류비·R&D 별도 표시), 한솔케미칼(단가 비교표/내수·수출), 이엔에프테크놀로지(총판관비와 하위 R&D), 한국알콜(비용·마진), NAVER(매출원가 미구분 비제조업)의 실제 FY2025/2024 수치를 테스트한다.
- 기존 7개 기업 검증군에 솔브레인 및 4개 비교기업, 별도 검증 사례 NAVER를 추가하여 13개 기업 고정 manifest를 관리한다. 실제 원문 수치를 기반으로 비교하되 로컬 원문 재현 테스트와 실제 운영 DB 수집값 감사를 구별한다. 전체 운영 DB 코호트 재수집 및 대조 완료를 주장하지 않는다.
- 기존 read-only audit: `python scripts/cohort_audit.py --db PATH --as-of YYYY-MM-DD`. 서비스 데이터가 없는 기업은 uncollected, 수정공시는 revision_review, 원문 미확인 기준은 source_pending으로 집계한다.
- 전체 회귀 테스트: `npm test`.

## 남은 영역
- 전 기간 원문 재수집(솔브레인 2021–2025 및 최신 분·반기와 고정군 전체) 및 정량화 누락률 측정.
- 구매·판매물량의 미공시 보완 및 산업별 단위 표준화, 더 복잡한 가격표의 가로/세로 구조, 기업별 사업부문·제품 믹스/연결범위·환율 요인 세분.
- 시계열 시차와 내수/수출, 원재료 투입량의 검증을 통과할 때 가격 전가율 분석.
- 자본변동표 상세, 설비별 투자재원·회수 타임라인, 고정/변동비 및 공헌이익, 산업·비교기업 교차 검증 및 계약 의무를 모두 반영한 정량 시나리오.
- NOPAT·ROIC 정규화와 공개 시장자료 기반 WACC, EVA 연도별 변동 및 입력 가정 저장. 현재 기본 조건부 WACC/EVA 및 판가·물량·비용·OCF·CAPEX 민감도 기능만 추가한다.

## Advanced extension (2026-12-30)

- Separate evidence-gated extensions: SCE total-equity bridge, signed and reconciled opening/closing; HTML row-block SCE plus structured DART members; comprehensive-income parent/child deduplication. Solbrain's 2025 original SCE row pattern is a validation fixture, not an issuer parsing rule.
- Price spread and exact branch price-change ratio are descriptive only; Pearson lag correlation requires eight consecutive non-approximate observations per lag. No causal product-input attribution without matched quantity/cost evidence.
- Investment timeline covers cash capital expenditure, assets under construction, asset transfers, tangible assets, P&L depreciation, turnover, cash flow, and specifically declared investment rows. Company-level association does not establish project-level payback. Explicit fixed overhead is distinguished from operating-cost nature.
- Related industry KOSIS annual comparisons require 12 distinct valid months and calendar-aligned annual figures; revised data are not historical-vintage evidence. Exact verified product/segment shares can be attached without combining overlapping classifications.
- Selected-peer advanced ratios exclude banks from manufacturing comparisons and require calendar alignment and source evidence. Peer medians are not industry averages.
- WACC components: verified book debt, effective tax proxy, historical interest/average debt, cached market cap; optional explicit market job collects prior-month ECOS bond yield and 37 aligned monthly KRX/FSC observations for a price-only beta. Changing shares or missing observations prevents beta. Forward equity risk premium must be entered; no fabricated expected return. Provider authorization and revised-data access require live verification.
- Cohort read-only endpoint and startup aggregate diagnostics (no external fetch or writes), 13 fixed public issuers, 88 expected observations. Period coverage includes annual 2021–25 and 2026 interim Q1–Q3, separate CFS/OFS. Coverage is not extraction accuracy; official comparison statuses are distinct from missing and revision review.
- Additional Solbrain references: 2025 original annual report https://kind.krx.co.kr/external/2026/03/16/002524/20260316007098/11011.htm (2023–25 comparative statements); 2022 https://kind.krx.co.kr/external/2023/03/21/001860/20230321008255/00591.htm (2021 comparative); 2023 https://kind.krx.co.kr/external/2024/03/11/001094/20240311002766/00591.htm (2022 comparative). Different published figures must not be silently merged; comparison as-of is gated by release date.
