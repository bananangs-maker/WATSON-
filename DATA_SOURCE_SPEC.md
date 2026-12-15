# 데이터 소스 및 접근 제약
확인일: 2026-12-14. API 키는 서버 환경변수에만 설정.

| 출처 | 범위 | 인증/한도/조건 | 현재 구현 |
|---|---|---|---|
| OpenDART | 고유번호 ZIP, 공시 목록, 전체 계정, 직원 현황, 공시 원문 ZIP | 40자리 인증키. 020 한도 초과, 일반적으로 20,000 이상이나 계정별 상이. 앱 자체 일 500회 기본 상한 | HTTP 어댑터·캐싱·재시도·원문 저장·매핑·페이지네이션 구현. 실제 키 호출 대기 |
| KIPRIS Plus | 상품별 특허 서지·법적 상태 등 | 회원가입·상품 신청·승인·키. 공식 요금표 월 1,000회 무료, 유료 조건은 상품/자격별 확인 | 근거 수동 등록·패밀리 집계 구현. API 미연동 |
| KIND/KRX | 거래소 사건·공시 | 대량 자동수집/재배포 권한 별도 확인 | 공식 링크 등록. 전용 수집 API 미연동 |
| KOSIS/ECOS/관세청/NTIS | 산업/거시/무역/연구과제 | 기관별 키·승인·이용조건 확인 필요 | 소스 목록과 연동 대기 표시 |
| 공식 홈페이지/IR/인증 | 비재무 근거 | 원문 저작권과 재배포 조건 확인. 전체 원문 외부 재배포 기본 미포함 | 사용자가 확보한 문서/근거 등록 |
| 언론 | 보완 정보 | 뉴스 표시·매체/제목/날짜/URL·교차검증·제외 필터 | 수동 등록, 점수 단독 확정 불가 |

## 공식 확인 링크
- OpenDART 전체 계정: https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS003&apiId=2019020
- 공시검색: https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS001&apiId=2019001
- 고유번호: https://opendart.fss.or.kr/guide/detail.do?apiGrpCd=DS001&apiId=2019018
- 이용약관: https://opendart.fss.or.kr/intro/terms.do
- KIPRIS 요금: https://plus.kipris.or.kr/portal/use/paymentMmg.do?menuNo=200026
- KIPRIS 약관: https://plus.kipris.or.kr/portal/main/contents.do?menuNo=200031

무료 조회 가능과 원문 무제한 재배포 가능은 동일하지 않다. 수집된 원문은 개인 업무용 비공개 저장소에 보존하며, 외부 공유 시 기관별 이용허락과 저작권 검토가 필요하다. 앱은 임의의 URL을 서버에서 가져오지 않는다.

## 엔켐 검증 상태
요청 문서의 12/1·12/9·12/10 사건은 검증 대상이며 자동으로 확인된 사실로 저장하지 않는다. DART 원문 접근은 이 환경에서 실패했다. 수집 키 설정 후 공시 목록/원문 확보 및 연결·별도 3~5개년 실증 검증이 필요하다.
공식 기업 페이지의 14CB 조건 변경 안내는 사건일 2026-08-27, 페이지 등록일 2026-09-28로 서로 다르다. 이 페이지를 사용할 경우 9/28 이전 분석에 포함하지 않는다: https://www.enchem.net/home/sub.php?menukey=478&mod=view&no=537&scode=99999999
