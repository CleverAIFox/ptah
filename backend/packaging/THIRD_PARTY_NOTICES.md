# 함께 넣은 남의 소프트웨어

Ptah.app은 48kHz가 아닌 mp3를 48kHz로 맞추려고(ADR-0014) 아래 라이브러리를 앱 안에 넣는다.
앱은 사용자 맥에 설치된 도구(Homebrew 등)를 쓰지 않는다.

LGPL 라이브러리는 앱 안에 따로 떨어진 파일로 들어 있어 같은 판이나 고친 판으로 바꿔 넣을 수 있다.
바꿔 넣으면 앱의 임시 서명(ad-hoc)을 다시 해야 열린다(`codesign --force --deep --sign - Ptah.app`).
판은 `ptah.resample.CONVERTER`가 기록하는 값과 같다.

| 이름 | 판 | 라이선스 | 앱 안의 자리 | 원본 소스 |
| --- | --- | --- | --- | --- |
| libsndfile | 1.2.2 | LGPL-2.1-or-later | `_soundfile_data/libsndfile_arm64.dylib` | https://github.com/libsndfile/libsndfile |
| LAME(위 dylib 안) | 3.100 | LGPL-2.0-or-later | 같음 | https://lame.sourceforge.io |
| mpg123(위 dylib 안) | 1.32.3(확인 필요: 파일 안 글자로 본 판) | LGPL-2.1 | 같음 | https://www.mpg123.de |
| libFLAC, libogg, libvorbis, libopus(위 dylib 안) | FLAC 1.4.3, opus 1.4(확인 필요) | BSD-3-Clause | 같음 | https://xiph.org |
| dylib을 만든 빌드 | soundfile 0.14.0에 든 것 | 위와 같음 | 같음 | https://github.com/bastibe/libsndfile-binaries |
| python-soundfile | 0.14.0 | BSD-3-Clause | `soundfile.py` | https://github.com/bastibe/python-soundfile |
| python-soxr(libsoxr 포함) | 1.2.0 | LGPL-2.1-or-later | `soxr/soxr_ext.abi3.so` | https://github.com/dofuuz/python-soxr |
| NumPy | 2.5.5 | BSD-3-Clause 외(라이선스 파일 참고) | `numpy/` | https://github.com/numpy/numpy |

전문은 이 폴더의 파일에 있다.

- `LGPL-2.1.txt`: GNU Lesser General Public License 2.1(libsndfile에 딸린 COPYING)
- `soxr-*.txt`: python-soxr, libsoxr, PFFFT의 라이선스
- `soundfile-LICENSE.txt`, `numpy-LICENSE.txt`
