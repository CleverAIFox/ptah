# ptah

내 mp3 파일과 메타데이터 관리

## 앱 설치

[릴리스](https://github.com/CleverAIFox/ptah/releases)에서 `Ptah-<판>-mac.zip`을 받아 풀고, `Ptah.app`을 `응용 프로그램` 폴더로 옮긴다. 애플 실리콘 맥, macOS 13 이상에서 돈다.

앱은 유료 Apple 개발자 계정으로 서명하지 않았다(임시 서명만 했다). 그래서 처음 켤 때 macOS가 막는다. 한 번만 아래처럼 연다.

1. `Ptah.app`을 더블클릭한다. "열 수 없음" 창이 뜨면 `완료`를 누른다.
2. `시스템 설정 → 개인정보 보호 및 보안`의 아래쪽 `보안`에서 Ptah 옆의 `그래도 열기`를 누르고 암호를 넣는다.
3. 다시 뜬 창에서 `열기`를 누른다. 그다음부터는 그냥 열린다.

넣을 파일을 SSD나 다른 폴더에서 처음 고를 때 macOS가 그 폴더에 접근해도 되는지 묻는다. `허용`을 누른다. `허용 안 함`을 누르면 앱은 꺼지지 않고, 그 파일을 읽을 수 없는 까닭을 보인다. 임시 서명은 판마다 달라서 새 판으로 바꾸면 macOS가 다시 묻는다.

터미널이 편하면 1–3 대신 `xattr -dr com.apple.quarantine /Applications/Ptah.app` 한 줄로 같은 일을 한다. 받은 앱이 이 저장소의 깃액션이 만든 것인지는 `gh attestation verify Ptah-<판>-mac.zip --repo CleverAIFox/ptah`로 확인할 수 있다.

- 창을 닫으면 앱이 끝난다. 로그인할 때 저절로 켜지지 않는다.
- 보관함(곡 정보, 가사, 앨범아트, mp3)은 오라클(DB와 Object Storage)에 있어 앱을 지우거나 맥을 바꿔도 남는다. 사본은 허깅페이스 비공개 버킷에 있다. 새 맥에서는 [secrets.txt](secrets.txt)에 적힌 키체인 항목(DB 비밀번호, 지갑, OCI API 키와 계정 식별자, 허깅페이스 토큰)을 넣으면 된다. 인터넷이 없으면 보관함을 열지 않고 다시 해 보기를 보인다.
- 켤 때 새 판이 있으면 "새 버전이 있어요"를 보인다. 누를 때만 바꾸고, 깃액션이 만든 것인지 확인하지 못하면 바꾸지 않는다. 인터넷이 없으면 묻지 않는다.

## 개발 설치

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
| `just ptah app` | 저장소의 코드로 앱 창을 연다(화면은 `frontend`에서 `pnpm run build`로 먼저 만든다) |
| `uv run --directory backend --with pyinstaller python packaging/build.py --version 1.0.0` | `backend/.build/dist/Ptah.app`을 만든다 |
| `just sync` | 병합 뒤 main 최신화, 지워진 브랜치 정리, 끝난 원격 작업 브랜치(`work/*`·`renovate/*`) 삭제 |

main에는 직접 푸시할 수 없다. 모든 변경은 PR과 CI를 거친다.

## 기여

규칙은 [AGENTS.md](AGENTS.md)(공통), [PROJECT.md](PROJECT.md)(이 저장소의 맥락), [docs/guides](docs/guides)에 있다.

## 라이선스

[MIT](LICENSE)
