# Render 배포 안내

확인일 2026-12-15. 배포 저장소는 bananangs-maker/WATSON-입니다. 기존 FPA 서비스와 저장소는 사용하지 않습니다.

## 준비된 구성

| 용도 | 파일 | 저장 | 비용 |
|---|---|---|---|
| 기본 배포 | render.yaml | 임시 파일시스템 /tmp/ci-studio | 무료 제한 적용. 업무 데이터 보관용 아님 |
| 기능 시연 | render.demo.yaml | 임시 파일시스템 | 무료 제한 적용. 업무 데이터 보관용 아님 |

사용자 요청에 따라 기본 구성도 `plan: free`로 변경했습니다. 유료 웹 컴퓨트·영구 디스크·데이터베이스는 생성하지 않습니다. 무료 웹 서비스는 15분 유휴 시 절전하며 로컬 데이터가 소실될 수 있습니다. 보고서 결과물은 내려받아 보관하십시오.

## 배포 순서

1. CI Studio 전용 GitHub/GitLab/Bitbucket 저장소에 이 프로젝트 파일을 루트로 올립니다. 실제 .env, data, DB, 원문 수집본은 포함하지 않습니다.
2. Render 연결 도구로 Docker 웹 서비스를 직접 생성하거나 Dashboard의 New > Blueprint에서 기본 파일 render.yaml을 선택합니다. 두 경로 모두 Free를 선택합니다.
3. `CI_APP_PASSWORD`에 접속 비밀번호를 입력합니다. `CI_APP_SECRET`은 Blueprint가 생성합니다. 키를 소스에 적지 않습니다.
4. 서비스명·Free 플랜·디스크 미사용을 확인합니다. 배포는 Dockerfile의 단일 uvicorn 프로세스로 실행됩니다.
5. 배포 완료 후 Render가 반환한 실제 onrender.com URL에서 로그인하고 `/healthz`가 200인지 확인합니다. 생성되지 않은 URL은 임의로 안내하지 않습니다.
6. Environment에 `DART_API_KEY`를 추가하고 적용 재배포합니다. 기업 식별번호 동기화, 선택 기업 재무 및 원문 수집을 실행합니다.
7. 수집한 기업의 재무값·출처·별도/연결·주석을 원문과 대조합니다. 이후 선택적으로 `CI_POLL_ENABLED=true`를 설정합니다.

외부 배포 및 비용 발생은 사용자가 대상 저장소와 자원 구성을 결정한 뒤 진행합니다. 공개 전에 인증 보호가 켜져 있어야 합니다.

## 현재 검증

운영/무료 YAML 모두 Render 공식 JSON Schema에 통과했습니다. 이 환경에는 Render CLI가 없어 `render blueprints validate render.yaml`의 플랫폼 검증과 Docker 실제 빌드는 수행하지 않았습니다. 배포 전 Render CLI가 있는 환경에서 해당 명령으로 추가 확인하십시오.

## 저장 및 복구

DB·원문·보고서 버전·양식은 모두 `CI_DATA_DIR` 아래 SQLite에 저장합니다. 현재 무료 구성의 저장소는 임시 공간입니다. 영구 디스크는 연결하지 않습니다. 절전·재시작·재배포 후 데이터가 초기화될 수 있습니다.

앱의 **데이터 소스·설정 → 작업공간 백업·복원**에서 압축 백업을 내려받을 수 있습니다. 수집한 공시와 주석, 기업과 보고서 버전, 양식이 포함됩니다. 복원은 자료를 기존 작업공간에 병합하고 보고서를 별도 사본으로 추가합니다. 같은 백업 파일은 중복 복원되지 않습니다. 압축 8MB, 압축 해제 48MB 한도입니다. 해당 파일을 보관해야 재시작 후 자료를 복구할 수 있습니다.


유료 운영 구성으로 전환해 Shell과 영구 디스크를 사용하는 경우 다음 도구로 일관 백업을 만들 수 있습니다. 이 절차는 현재 무료 서비스에는 적용하지 않습니다.

```bash
python scripts/backup.py /var/data/backups/ci-20261214.sqlite3
```

백업은 디스크 외부에도 복사해야 합니다. 복구는 서비스 중지 후 원본 DB와 WAL/SHM을 별도로 보존하고 검증된 백업으로 교체하는 운영 절차로 수행합니다. 앱은 실행 중 자동 덮어쓰기 복구를 제공하지 않습니다.

## 근거 문서

- https://render.com/docs/blueprint-spec.md
- https://render.com/schema/render.yaml.json
- https://render.com/docs/disks.md
- https://render.com/docs/configure-environment-variables.md
- https://render.com/docs/free
