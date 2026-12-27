"""가짜 받은함을 만든다. 쓰는 법: python tests/fake_inbox.py <폴더> <곡 수>."""

import random
import sys
from pathlib import Path

from fakes import JPEG, mp3

root, count = Path(sys.argv[1]), int(sys.argv[2])
for name in ("노래", "가사", "앨범아트"):
    (root / name).mkdir(parents=True, exist_ok=True)
lines = []
for i in range(count):
    sec = 180 + i
    (root / "노래" / f"가수{i}-곡{i}.mp3").write_bytes(mp3(sec))
    (root / "가사" / f"곡{i}.txt").write_text(f"지어낸 {i}\n둘째 줄", encoding="utf-8")
    (root / "앨범아트" / f"앨범{i}.jfif").write_bytes(JPEG + random.randbytes(100_000))
    lines.append(f"곡{i}/가수{i}//앨범{i}///{sec // 60}:{sec % 60:02}")
(root / "노래.txt").write_text("\n".join(lines), encoding="utf-8")
