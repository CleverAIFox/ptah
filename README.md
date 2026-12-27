# ptah

내 mp3 파일과 메타데이터 관리

## 설치

```sh
gh repo clone CleverAIFox/ptah
cd ptah
just setup
```

## 사용법

| 명령 | 하는 일 |
| --- | --- |
| `just check` | 커밋 전 검사 전체 실행 |
| `just ship "docs: 무엇을 했나"` | 브랜치 생성 → 커밋 → PR → CI 통과 시 자동 병합 |
| `just sync` | 병합 뒤 main 최신화, 지워진 브랜치 정리, 끝난 원격 작업 브랜치(`work/*`·`renovate/*`) 삭제 |

main에는 직접 푸시할 수 없다. 모든 변경은 PR과 CI를 거친다.

## 기여

규칙은 [AGENTS.md](AGENTS.md)(공통), [PROJECT.md](PROJECT.md)(이 저장소의 맥락), [docs/guides](docs/guides)에 있다.

## 라이선스

[MIT](LICENSE)
