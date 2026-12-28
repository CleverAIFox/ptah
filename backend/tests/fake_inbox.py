"""지어낸 곡의 파일을 한 폴더에 만든다.

쓰는 법: python tests/fake_inbox.py <폴더> <곡 수>.

사용자가 한꺼번에 고르는 것처럼 노래 목록, 가사, mp3, 앨범아트를 한 폴더에 둔다.
폴더 이름은 아무것이나 된다.
"""

import random
import sys
from pathlib import Path

from fakes import JPEG, mp3

root, count = Path(sys.argv[1]), int(sys.argv[2])
root.mkdir(parents=True, exist_ok=True)
lines = []
for i in range(count):
    sec = 180 + i
    (root / f"가수{i}-곡{i}.mp3").write_bytes(mp3(sec))
    (root / f"곡{i}.txt").write_text(f"지어낸 {i}\n둘째 줄", encoding="utf-8")
    (root / f"앨범{i}.jfif").write_bytes(JPEG + random.randbytes(100_000))
    lines.append(f"곡{i}/가수{i}//앨범{i}///{sec // 60}:{sec % 60:02}")
(root / "목록.txt").write_text("\n".join(lines), encoding="utf-8")
