"""완성본 mp3의 판과 태그 값의 지문.

곡 추가(batch), 수정(edits), 다시 만들기(renew)가 같은 지문으로 다시 쓸지 정한다.
"""

import hashlib
import json

from . import mp3

# 태그를 쓰는 방법을 바꾸면 1 올린다. 오르면 모든 완성본을 다시 쓴다
# 2: 인코더 이름표 통일과 그 11바이트를 0으로 보는 소리 지문(ADR-0014)
# 3: 48kHz가 아닌 곡은 48kHz로 맞춘 소리로 만든다(resample, ADR-0014)
MP3_VERSION = 3


def fingerprint(tags: mp3.Tags, art_key: str) -> str:
    """완성본에 쓸 태그 값의 지문. DB의 mp3_tags와 같으면 다시 쓰지 않는다."""
    values = [
        MP3_VERSION,
        tags.title,
        tags.artist,
        tags.album,
        tags.lyrics,
        art_key,
        tags.mime,
    ]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()
