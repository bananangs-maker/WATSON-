# 예제 자료

- official_dongjin_excerpt.json: KIND 2025 사업보고서의 2023~2025 연결 금액 발췌 39개. 실제 공개일·URL·표/행 위치 포함. 전체 원문과 실시간 API가 아닙니다.
- backtest_samples.json: 실제 기업과 무관한 합성 검증 입력. 이 파일로 나온 탐지율을 실제 모델 성능으로 보고하면 안 됩니다.

실제 조사 자료는 같은 BundleIn 구조를 사용합니다. document는 필수, facts/records/parse_notes는 선택입니다. 모든 재무 금액을 KRW 원으로 변환하고 locator에 원문 위치를 명시하십시오. 기존 문서 내용 변경은 revision_of와 새로운 공개일·메타데이터로 새 버전을 추가합니다.
