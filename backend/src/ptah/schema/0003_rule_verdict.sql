-- 분명히 틀린 표기를 고친 것(sound._KNOWN)은 판정자에게 묻지 않고 '규칙'으로 둔다
ALTER TABLE lyrics_edit DROP CONSTRAINT lyrics_edit_verdict_check;
ALTER TABLE lyrics_edit ADD CONSTRAINT lyrics_edit_verdict_check
  CHECK (verdict IN ('맞음', '틀림', '모름', '규칙'));
