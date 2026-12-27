-- 곡을 번호로 고쳐도 원본 mp3와 완성된 mp3를 놓치지 않게 파일 이름을 따로 둔다.
-- 비어 있으면 지금의 가수와 곡명으로 찾는다(0001 때 넣은 곡).
ALTER TABLE track ADD COLUMN raw_key text;    -- 노래raw/노래의 mp3를 찾는 열쇠(inbox.key). 처음 넣을 때의 <가수>-<곡명>
ALTER TABLE track ADD COLUMN done_name text;  -- 노래 폴더에 마지막으로 쓴 파일 이름
