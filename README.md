# Aepisode AI

애피소드 팀의 PR 리뷰와 Discord 협업 자동화를 위한 Python 프로젝트입니다.
현재는 개발 환경과 CI만 구성되어 있습니다. 봇과 외부 API 호출은 아직 구현되지 않았습니다.

## 주요 기능 및 기술 스택

| 개발 예정 기능 | 결과 |
| --- | --- |
| AI Review Bot | PR 변경사항을 검토해 GitHub에 의견 등록 |
| Notification Bot | 주요 기획·디자인·API 변경을 Discord에 공유 |
| Daily Summary | 작업 현황과 회의 결정 사항을 요약해 Discord에 공유 |

Python 3.12 · uv · httpx · Pydantic · OpenAI SDK · Ruff · pytest · GitHub Actions

## 자동화 구성 계획

```mermaid
flowchart LR
    GH[GitHub] --> R[AI Review Bot]
    GH --> N[Notification Bot]
    GH --> S[Daily Summary]
    NT[Notion] --> N
    NT --> S
    R <--> GPT[OpenAI API]
    S <--> GPT
    R --> PR[GitHub PR 리뷰]
    N --> D[Discord]
    S --> D
```

| GitHub Actions 파일 | 실행 시점 및 역할 | 상태 |
| --- | --- | --- |
| `ci.yml` | main 대상 PR, main Push, 수동 실행 시 Ruff와 pytest 검증 | 작성 완료 |
| `review.yml` | 개발 레포의 PR 워크플로우에서 호출 | 예정 |
| `notification.yml` | 주요 GitHub 이벤트 발생 시 개발 레포에서 호출 | 예정 |
| `notion-sync.yml` | 주기적으로 기획·디자인 변경 조회 | 예정 |
| `daily-summary.yml` | 매일 지정 시각에 팀 리포트 생성 | 예정 |

[아키텍처 및 운영 설계](docs/architecture.md)에서 모듈 관계와 채널별 전송 조건을 확인하세요.

## 개발 시작

[uv 설치](https://docs.astral.sh/uv/getting-started/installation/) 후 레포 루트에서 실행합니다.
Windows에서 pip로 uv를 설치한 경우 아래 명령의 `uv`를 `python -m uv`로 바꿀 수 있습니다.

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest
```

VS Code에서 권장 확장을 설치하고 Python: Select Interpreter로
Windows는 `.venv/Scripts/python.exe`, macOS는 `.venv/bin/python`을 선택합니다.
포맷을 적용하려면 `uv run ruff format .`을 사용합니다.

## 작업 위치

| 경로 | 용도 |
| --- | --- |
| src/aepisode_ai/review | PR 분석 및 리뷰 |
| src/aepisode_ai/notification | 변경 알림 |
| src/aepisode_ai/daily_summary | 일일 리포트 및 회의 결정 사항 추출 |
| src/aepisode_ai/integrations | GitHub, OpenAI, Notion, Discord 클라이언트 |
| src/aepisode_ai/common | 여러 기능에서 사용하는 공통 코드 |
| prompts | 리뷰 및 요약 프롬프트 |
| tests | 외부 서비스에 연결하지 않는 테스트 |

## 환경변수

초기 검증에는 키가 필요 없습니다. 연동 개발 시에만 .env.example을 .env로 복사해
필요한 항목만 채웁니다. 현재 .env 자동 로딩은 구현 전입니다.
실제 토큰과 Webhook URL은 로컬 .env 또는 GitHub Actions Secrets에서 관리합니다.
공개 레포와 CI 로그에 비공개 회의록이나 실제 사용자 데이터를 남기지 않습니다.

의존성은 `uv add` 또는 `uv add --dev`로 변경하고 pyproject.toml과 uv.lock을 함께 관리합니다.

회의록 데이터 소스는 `NOTION_MEETING_DATA_SOURCE_IDS`에 JSON 배열로 지정할 예정입니다.
예시 값은 `["team-id","server-id"]`이며 기본값은 빈 배열입니다.
로컬 임시 데이터는 Git에서 제외된 `.local-data/`에 보관하세요.

## Git 협업 규칙

- main에서 `feat/12-review`, `fix/23-retry`처럼 작업별 브랜치를 만듭니다.
- 커밋은 `feat: PR 리뷰 결과 정리`처럼 유형과 작업 내용으로 작성합니다.
- PR에 관련 이슈, 변경 영향, 검증 결과를 기록하고 팀원 리뷰 후 병합합니다.
