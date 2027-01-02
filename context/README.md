# 공통 Context 유지보수

AI TF 담당자용 로컬 도구입니다. 일반 개발자는 파트 레포에서 기존대로 pull합니다.
기획 변경은 Private Workspace에서 관리합니다. 이 도구는 비공개 명세를 내려받지 않습니다.

## 최초 설정

Node.js 22 이상과 Git을 준비하고 이 레포 루트에서 실행합니다.
context/paths.example.json을 context/paths.local.json으로 복사하고 세 레포의 절대 경로를 입력합니다.
Windows 예시 `C:/Users/name/StudioProjects/aepisode-ANDROID`, macOS 예시 `/Users/name/Projects/aepisode-iOS`.
로컬 설정은 커밋하지 않습니다. --target 사용 시 해당 경로만 필요합니다.

## 수정과 확인

1. 신뢰하는 AI 작업 브랜치에서 context/skills/aepisode-context/SKILL.md, context/scripts/ai-context.mjs 및 테스트만 수정합니다.
2. 아래 명령으로 임시 레포의 모의 조회와 동기화를 검증합니다. 실제 인증이나 외부 호출은 필요 없습니다. 테스트용 버전 목록은 임시 폴더에서 독립적으로 만듭니다.
   CI도 Node.js 22에서 같은 테스트를 실행합니다. 실제 개발 레포 동기화는 수행하지 않습니다.

```sh
node --test context/sync-context.test.mjs
node context/sync-context.mjs --dry-run
node context/sync-context.mjs --check
node context/sync-context.mjs --fingerprint
```

3. 새 원본의 fingerprint를 검토하고 context/manifest.json의 versions에 추가합니다. 순서대로 Skill, 스크립트, 테스트의 LF 정규화 본문 배열을 SHA-256으로 계산합니다.
   초기 두 값은 BE·Android 기존본과 iOS 호환 통합본입니다. 각 레포가 다른 버전에서 출발해도 등록된 묶음만 교체합니다.
   알 수 없는 파트 변경은 직접 비교하고 반영 여부를 합의합니다. 충돌 해소용으로 검증 없는 해시를 추가하지 않습니다.
4. 각 파트 작업 브랜치에서 아래 명령을 사용합니다. 기본 실행은 미리보기이며 --target을 빼면 전체 대상입니다.

```sh
node context/sync-context.mjs --dry-run --target be
node context/sync-context.mjs --apply --target be
node context/sync-context.mjs --check --target be
```

5. 파트별 diff와 `node --test scripts/ai-context.test.mjs`를 확인합니다. BE는 `node scripts/sync-skills.mjs --check`도 실행합니다.
   변경을 검토한 뒤 각 파트 절차로 PR을 엽니다. 도구는 브랜치 변경, 스테이징, 커밋, 푸시를 하지 않습니다.

## 동작 범위

- --target be / ios / android. 종료 코드 0은 성공, 1은 --check에서 차이 발견, 2는 충돌·오류입니다.
- 기존 설치 업데이트 전용입니다. 누락된 파일을 생성하거나 불필요한 파일을 삭제하지 않습니다.
- .agents의 공통 Skill과 조회·테스트 두 파일만 관리합니다. BE와 Android는 .claude 사본도 갱신합니다.
  iOS는 Git 링크와 대상만 검사합니다. Windows의 일반 텍스트 링크는 macOS에서의 실제 Skill 인식을 보장하지 않습니다.
- 대상 폴더·origin·링크·기존 버전을 검사합니다. 변경하려는 레포의 기본 브랜치, detached HEAD, 대상 파일의 미커밋 작업은 차단합니다.
  이미 원본과 일치하면 줄바꿈 차이와 관계없이 쓰지 않습니다.
- 전체 사전 검사와 원본 테스트 후 브랜치, HEAD, Git 상태와 파일 내용을 재확인합니다. 각 파일을 쓰기 직전에도 해당 파일과 브랜치를 검사합니다.
- 오류 발생 시 도구가 쓴 내용이 그대로 남아 있는 파일만 복구합니다. 브랜치나 HEAD가 바뀌거나 별도 편집이 감지되면 해당 파일을 보존합니다.
  수동 복구 안내가 나오면 표시된 경로의 작업 내용과 현재 브랜치를 확인하세요. 일괄 초기화하지 마세요.
  강제 종료, 동시 편집, 디스크 장애까지 보호하지 않으므로 실행 중 다른 동기화나 편집은 피하고 오류 시 git diff를 확인합니다.
- 신뢰한 원본과 로컬 레포에서만 실행합니다. 검증 프로세스는 실행 경로, 임시 디렉터리, 시스템 및 언어 설정만 상속합니다. OS 수준 격리가 아니므로 로컬 파일과 네트워크 접근이 가능합니다.
- targets.json은 지정된 세 레포의 이름·기본 브랜치·Claude 방식과 일치해야 합니다. 경로는 실제 디렉터리 기준으로 중복될 수 없습니다.
- manifest.json에는 중복 없는 소문자 64자리 해시만 허용합니다. manifest는 실수 방지용이며 코드에 대한 서명이나 승인 절차를 대체하지 않습니다.
