# Aepisode AI

애피소드 팀의 PR 리뷰와 Discord 협업 자동화를 위한 Python 프로젝트입니다.
현재는 개발 환경과 CI, Notion API 조회 및 Discord Webhook 전송을 위한 공통 클라이언트가 구현되어 있습니다. 봇은 구현 예정입니다.
공통 명세 조회 도구의 원본과 [로컬 동기화 가이드](context/README.md)는 context/에서 관리합니다.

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
| `ci.yml` | main 대상 PR, main Push, 수동 실행 시 Ruff, pytest 및 Context 모의 테스트 | 작성 완료 |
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

Notion 및 Discord에 주입하는 `httpx.AsyncClient`는 요청·응답 이벤트 훅 없이 생성하고 사용 중 훅을 변경하지 않습니다.
응답 검증과 재시도는 각 클라이언트에서 담당합니다.

## 환경변수

초기 검증에는 키가 필요 없습니다. 연동 개발 시에만 `.env.example`을 `.env`로 복사해
필요한 항목만 채웁니다. `RuntimeSettings`, `NotionSettings`, `DiscordSettings`, `RepositorySettings`는
생성 시 `.env`와 환경변수를 읽으며, 환경변수를 우선합니다. 클라이언트에는 필요한 설정만 전달합니다.
실제 토큰과 Webhook URL은 로컬 .env 또는 GitHub Actions Secrets에서 관리합니다.
공개 레포와 CI 로그에 비공개 회의록이나 실제 사용자 데이터를 남기지 않습니다.

의존성은 `uv add` 또는 `uv add --dev`로 변경하고 pyproject.toml과 uv.lock을 함께 관리합니다.

회의록 데이터 소스는 `NOTION_MEETING_DATA_SOURCE_IDS`에 데이터 소스 UUID의 JSON 배열로 지정합니다.
`TARGET_REPOSITORIES`도 JSON 배열(`"owner/repository"` 형식)을 사용하며, 두 설정 모두 기본값은 빈 배열입니다.
로컬 임시 데이터는 Git에서 제외된 `.local-data/`에 보관하세요.

## Git 협업 규칙

GitHub Flow를 사용합니다. `main`은 검증된 코드와 자동화 실행의 기준입니다.
`develop`, `release`, `hotfix` 브랜치는 따로 운영하지 않습니다.

### 작업 순서

1. 이슈를 등록하고 최신 `main`에서 이슈별 작업 브랜치를 만듭니다.
2. 변경 사항을 작업 단위로 커밋하고 작업 브랜치에 Push합니다.
3. 이슈당 하나의 PR을 `main`으로 엽니다. 본문에 `Closes #12`처럼 이슈를 연결하고 변경 영향과 검증 결과를 기록합니다.
4. 필수 CI가 통과하고 팀원 1명 이상이 승인하면 사람이 병합합니다. AI 리뷰는 참고용이며 승인에 포함하지 않습니다.
5. Squash and merge를 권장합니다. 병합 후 작업 브랜치를 삭제합니다.

최초 저장소 초기화를 제외하고 `main`에 직접 커밋하거나 Push하지 않습니다.

### 이름과 메시지

| 구분 | 형식 | 예시 |
| --- | --- | --- |
| 브랜치 | `{type}/{issue-number}-{description}` | `feat/12-daily-summary` |
| 커밋 | `{type}: {작업 내용}` | `feat: 일일 리포트 생성 기능 구현` |
| 이슈·PR 제목 | `[Type] 작업 내용` | `[Feat] 일일 리포트 생성 기능 구현` |

브랜치 설명은 영문 소문자와 하이픈으로 작성합니다. 커밋 메시지에는 이슈 번호를 생략합니다.

| 타입 | 용도 |
| --- | --- |
| `feat` | 새 기능 |
| `fix` | 버그 수정 |
| `chore` | 프로젝트 설정 및 유지보수 |
| `refactor` | 동작 변경 없는 구조 개선 |
| `docs` | 문서 작성 및 수정 |
