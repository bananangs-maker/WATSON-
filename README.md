# CI Studio

제조업 경영기획 부서의 기업조사 보고서 작성 웹 애플리케이션. FPA Studio와 별도 프로젝트입니다.

**버전 0.1.0, 2026-12-14. 실제 실행 가능한 초기 구현입니다. 모든 외부 소스가 연동되거나 모든 기업의 주석이 자동 검증된 완성 서비스는 아닙니다.**

## 핵심 범위

주 메뉴는 **주석 심층분석 · 기업 간 재무 비교 · 재무위험 탐지**입니다. 보고서·내보내기와 데이터 설정은 작업 도구로 유지합니다. 기존 보고서와 근거는 보존하며, 신규 보고서는 재무·주석/기업 비교/위험 분석의 세 항목을 기본 선택합니다. 인력·특허·품질·별도 AI 리서치는 현재 화면에서 제외합니다.

우측 상단에서 라이트/다크 모드를 전환할 수 있습니다. 선택은 이 브라우저에 저장됩니다. 분석 진행 팝업에는 실제 요청·수집 결과를 표시하며, 수집 팝업을 내려도 작업은 계속됩니다. 애니메이션 감소 설정을 사용하는 기기에서는 회전 효과를 줄입니다.

## 구현한 업무

- 10개 항목 기업조사 초안과 Executive Summary 생성
- 기존 Word 양식 등록 및 위치표시자 재사용
- 문단·표·차트 데이터 직접 편집, 항목별 재작성, 버전 비교
- 갱신 시 사용자 편집 보존과 별도 갱신 후보 검토
- Word, PPT, Excel, PDF 출력. Word/PPT 차트에 원자료 XLSX 포함
- 연간·개별 분기·YTD·TTM 재무 계산, 연결·별도 및 공개 시점 분리
- 원문·수치·기준일·공개일·출처 유형·정정 이력 보존
- OpenDART 고유번호, 전체 재무계정, 공시검색·원문 수집 어댑터
- HTML/XML 주석 목차·본문·표 추출, 연결·별도 주석 분리
- 전체 주석 중요 단서 탐색, 명확한 기간·단위 표의 자동 정량분석 후보 생성
- 검토한 주석의 구성비·변화율·%p·CAGR·HHI·합계 검증·교차 검토
- 주석 차트 6종 표시, 선택한 표·차트·8단계 분석 문단의 보고서 삽입
- 규칙 기반 EWS, 공개 시점 재현, 만기별 스트레스, 경보 중복 방지
- 검토된 공식 주석의 연체·재고평가·보증/담보 증가 신호를 EWS에 연결
- 인력·기술·특허·품질·동향·관계의 근거 등록 및 비교
- 로그인 보호, 호출 상한·캐시·재시도, 원문 ZIP/외부 엔티티 제한
- 선택적 정기 수집, 수집 CLI, SQLite 일관 백업, Render 배포 구성

## 실행

Python 3.12 권장. 프로젝트 루트에서 실행합니다.

```bash
python -m venv .venv
# Linux/macOS:
. .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn ci_studio.app:app --host 0.0.0.0 --port 8000 --workers 1
```

브라우저에서 http://localhost:8000 을 엽니다. 로컬 기본 실행에는 로그인 보호가 없습니다. 외부 공개 운영에는 아래 인증 설정이 필수입니다. SQLite 구조이므로 workers=1을 유지하십시오.

## 처음 확인할 흐름

1. Render의 `DART_API_KEY`를 저장 후 재배포합니다. 상단의 **API 연결 확인**에서 실제 인증 응답을 검사합니다. 키 등록만으로 과거 자료가 수집되지는 않습니다.
2. **기업명·종목코드 검색**에 조사할 기업을 입력하고 검색 결과에서 **조사 대상 지정**을 누릅니다. 고정된 기업 목록에 한정하지 않습니다. 최초 검색은 OpenDART 전체 기업 목록을 별도 작업으로 내려받으며, 진행·실패 사유를 표시합니다.
3. 보고서 메뉴에서 기간·연결/별도·조사 항목을 선택하고 **공식 자료 수집 후 초안 생성**을 누릅니다. 연도별 재무와 원문을 수집한 뒤 확보된 근거로 초안을 만듭니다. 미공시·주석 실패는 따로 표시합니다.
4. 데이터 상태에서 **공식 API 수집 / 기본 공시 발췌·수동 등록 / 미수집 / 가상 자료**를 구분합니다. 동진쎄미켐 기본 발췌 39개는 실시간 수집 이력이 아니며, 수집 결과와 별도로 표시합니다.
5. 문단/표를 직접 수정하고 저장합니다. 기존 보고서에 수집 결과를 반영하려면 **최신 근거 반영**을 누르고, 사용자 편집에 대한 갱신 후보를 검토합니다.
6. 주석 화면에서 표·단위·집계 기준을 검토하고 데이터셋을 보고서에 삽입한 뒤 Word/PPT/Excel/PDF로 출력합니다.

외부 AI 모델과 KIPRIS 등은 아직 미연결입니다. 현재 초안은 저장된 근거와 규칙 기반 분석을 사용합니다. API 키가 없으면 **가상 검증 자료 보기**에서 실제 기업과 무관한 A/B/C 합성 자료로 기능을 확인할 수 있습니다.

## Render

[RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md)를 따르십시오.

- `render.yaml`: 기본 무료 시연 구성. `/tmp/ci-studio`의 DB·원문·버전은 절전·재시작·재배포 후 소실될 수 있음
- `render.demo.yaml`: 동일한 무료 시연 구성의 별도 서비스명 예시
- Dockerfile 및 `/healthz` 포함
- 배포 대상은 `bananangs-maker/WATSON-`이며 무료 웹 서비스만 사용합니다. 실제 배포 결과는 Render Dashboard에서 확인합니다.

## 서버 환경변수

| 변수 | 기본/용도 |
|---|---|
| CI_DATA_DIR | `./data`, Render 운영은 `/var/data` |
| CI_REQUIRE_AUTH | 로컬 false, Render true |
| CI_APP_PASSWORD | 인증 사용 시 필수. Render 환경변수로 설정 |
| CI_APP_SECRET | 인증 사용 시 필수. Blueprint에서 생성 |
| CI_COOKIE_SECURE | 로컬 HTTP false, Render HTTPS true |
| DART_API_KEY | OpenDART 40자리 인증키. 발급/환경 설정 필요 |
| DART_DAILY_LIMIT | 앱 자체 일일 상한 500회 |
| CI_ENABLE_DEMO | 가상 검증 자료 생성 true |
| CI_POLL_ENABLED | 정기 수집 기본 false. true일 때 서비스가 실행 중인 동안만 동작 |
| CI_POLL_SECONDS | 기본 21600초, 최소 3600초 |

키는 채팅·프런트엔드·Git·수집 로그에 넣지 마십시오. KIPRIS/AI는 현재 미연동이므로 키만 추가해도 작동하지 않습니다.

## Word 양식

`.docx`의 별도 문단에 `{{financial}}`처럼 위치표시자를 넣습니다. 주변 서식은 유지하며 해당 위치에 분석 내용을 삽입합니다. 항목 위치표시자는 `overview, business, financial, rd, technology, quality, trends, risks, comparison, implications`입니다. `{{company}}`, `{{report_date}}`, `{{executive_summary}}`도 지원합니다. 표시자가 없는 양식은 기존 내용 뒤에 보고서를 추가합니다. 표 셀 내 블록 위치표시자, 임의 Word 문서의 항목 의미 자동 추론 및 복잡한 문서 레이아웃 복제는 후속 작업입니다.

## 실제 연동·검증이 남은 항목

| 항목 | 현재 상태 |
|---|---|
| OpenDART 실사용 인증키 호출 | 환경에 키 없음. HTTP 응답/캐시/오류 처리는 모의 전송 검사 완료 |
| KIPRIS Plus / KIND 전용 API / KOSIS / ECOS / NTIS | 전용 API 미연동. 출처와 대기 상태를 명시 |
| AI 자동 웹 조사·비정형 의미 추출 | 미연동. 현재 저장된 근거 검색 및 규칙 초안 |
| 임의 XBRL 택사노미·PDF/OCR 전체 자동화 | 미구현. 표준계정 JSON 및 DART XML/HTML부터 지원 |
| 임의 병합표·당기/전기/분기 문맥 자동 확정 | 검토 필요로 보존. 모호한 표 수치를 확정값으로 만들지 않음 |
| 엔켐 사전 탐지 검증 / 다기업 오경보·탐지율 | 공식 원문·사건 전 자료 확보 후 수행 필요. 검증 결과 미표시 |
| 산업별 점수 실증 보정 / Z/O/F/M 통계모델 | 미구현. 현재 설명 가능한 초기 규칙 모델 |
| 실제 Microsoft Word/PPT에서 Edit Data 조작 | 네이티브 OOXML·내장 XLSX 구조 검사. Microsoft 앱 조작 미검증 |
| 수평 확장 / 다중 사용자 권한 분리 | 미구현. 현재 공통 비밀번호 기반 단일 업무공간 |

정기 수집은 현재 분기 이전의 마지막 달력 분기를 대상으로 하며 12월 결산 법인을 기본 가정합니다. 별도 서버 Cron을 추가하면 영구 디스크를 공유할 수 없으므로 이 버전에서는 같은 실행 서비스의 선택적 폴링이나 Shell CLI를 사용합니다.

## 검사

```bash
python -m unittest discover -s tests -v
node --check ci_studio/static/app.js
python scripts/verify_exports.py /tmp/ci-exports
```

검증 범위와 제한은 [TEST_REPORT.md](TEST_REPORT.md), 계산 규칙은 [ANALYSIS_METHODOLOGY.md](ANALYSIS_METHODOLOGY.md)에 기록합니다.
