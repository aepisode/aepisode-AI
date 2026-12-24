# 협업 자동화 아키텍처

현재 구현된 워크플로우는 CI입니다. 아래 내용은 봇 개발 시 적용할 설계입니다.

## 실행 경계

개발 레포는 각자 AI 지침과 필수 CI를 관리합니다. 개발자의 개인 MCP 인증과 봇 인증은 분리합니다.
봇은 GitHub Actions에서 실행하고 필요한 인증 정보만 해당 작업에 전달합니다.

| 기능 | 입력과 처리 | 출력 |
| --- | --- | --- |
| PR 리뷰 | 개발 레포가 공통 워크플로우를 호출합니다. 변경분, 관련 이슈, 신뢰할 수 있는 파트 지침을 공통 리뷰 기준과 함께 분석합니다. | 해당 PR에 등급별 의견 |
| 변경 알림 | 개발 레포의 GitHub 이벤트와 AI 레포의 Notion 정기 조회 결과를 필터링합니다. 디자인 전달은 Notion 상태와 Figma 링크로 확인합니다. | Discord 주요변경사항 |
| 일일 요약 | 대상 레포의 활동과 기획·디자인 자료, 전체 및 파트별 회의록을 집계합니다. 결정과 논의를 구분하고 원본 링크를 첨부합니다. | Discord 일일업무보고 |

## 모듈 관계

- 워크플로우는 실행 조건과 권한을 관리하고 Python 기능 모듈을 호출합니다.
- `review`와 `daily_summary`는 각각 `prompts/review`, `prompts/summary`의 기준을 사용합니다. `notification`은 모델 호출 없이 이벤트를 처리합니다.
- 기능 모듈은 `integrations`의 GitHub, Notion, Discord, OpenAI 클라이언트를 사용합니다. 여러 기능이 공유하는 처리만 `common`에 둡니다.
- 재실행 시 PR 커밋, 이벤트 ID, 보고 날짜 등으로 이미 게시한 결과를 구분합니다. 자동화 실패는 필수 CI와 분리합니다.

## 설정과 전송 조건

- `TARGET_REPOSITORIES`와 `NOTION_MEETING_DATA_SOURCE_IDS`는 JSON 배열입니다. 집계 날짜는 `APP_TIMEZONE` 기준으로 계산합니다.
- `DRY_RUN`은 기본적으로 true입니다. 이때 유료 호출과 외부 게시를 건너뛰고 합성 입력으로 결과를 확인하도록 구현합니다.
- 실제 전송은 명시적으로 허용한 경우에만 수행합니다. 설정 누락이나 잘못된 값으로 운영 채널에 전송하지 않습니다.

| APP_ENV | DRY_RUN=false일 때 허용할 대상 |
| --- | --- |
| local | 외부 게시 없음 |
| test | 업무혁신tf 전용 `DISCORD_TEST_WEBHOOK_URL`만 허용 |
| production | 주요변경사항은 `DISCORD_NOTIFICATION_WEBHOOK_URL`, 일일업무보고는 `DISCORD_SUMMARY_WEBHOOK_URL`, 리뷰는 대상 PR |

자동 테스트에서는 환경 설정에 관계없이 모든 외부 호출을 대체합니다.
공개 로그와 PR에는 비공개 원문을 남기지 않고, Discord에도 대상 채널에 공유 가능한 내용만 게시합니다.
