/**
 * Worker가 돌리는 SQL의 전부. 앱은 이름과 값만 보낸다(ADR-0011).
 *
 * 값마다 종류를 적고, Worker가 돌리기 전에 종류대로 검사한다(check.ts).
 * `title`과 `artist`가 있는 문장은 Worker가 `title_key`, `artist_key`를 만들어 넣는다.
 * 앱이 열쇠를 보내지 않는다.
 */

export type Kind =
	| "name" // 곡명, 가수, 앨범, 지킬 말: 빈 값, 앞뒤 공백, 숨은 공백, NFC
	| "lyrics" // 다듬은 가사: NFC(나머지는 표의 CHECK)
	| "raw" // 붙여 넣은 원본 가사: 글이면 된다(NUL 없음)
	| "text" // 고친 말, 다듬은 판
	| "int"
	| "bit" // 0 또는 1
	| "file" // R2 파일 이름: sha256 소문자 16진수 64자
	| "verdict" // 맞음, 틀림, 모름, 규칙 또는 없음
	| "ids"; // 곡 번호들(JSON 배열)

export type Statement = {
	sql: string;
	params: Record<string, Kind>;
	/** 비어도 되는 값. 나머지는 꼭 있어야 한다 */
	nullable?: string[];
	/** 쓰기면 참. 읽기 문장은 바꾸지 못한다 */
	write?: boolean;
};

const READY = `
SELECT t.track_id, t.title, t.artist, a.title AS album, t.lyrics,
       a.art_key, af.mime AS art_mime, t.mp3_key, t.mp3_done, t.mp3_tags, t.sound_sha256
FROM track t JOIN album a USING (album_id) JOIN file af ON af.file_key = a.art_key
WHERE t.verified_at IS NOT NULL AND t.lyrics_made IS NOT NULL
  AND NOT EXISTS (
    SELECT 1 FROM lyrics_edit e
    WHERE e.track_id = t.track_id AND e.applied AND e.verdict IS NULL)`;

const NOT_MADE = `
SELECT track_id, artist, title, lyrics_raw FROM track
WHERE verified_at IS NOT NULL AND lyrics_made IS NOT :made`;

// 다듬은 가사를 저장한 뒤에만 그 곡의 고친 말을 바꾼다. 그사이 원본이 바뀌면 아무것도 하지 않는다
const SAVED = `EXISTS (SELECT 1 FROM track
  WHERE track_id = :track_id AND lyrics_made = :made AND lyrics_raw = :raw)`;

export const CATALOGUE: Record<string, Statement> = {
	// ── 읽기
	status: {
		sql: `SELECT count(*) AS songs, count(DISTINCT album_id) AS albums,
		  count(DISTINCT artist_key) AS artists,
		  coalesce(sum(duration_ms) / 1000, 0) AS seconds,
		  count(*) FILTER (WHERE verified_at IS NULL) AS unverified,
		  count(*) FILTER (WHERE lyrics_made IS NULL) AS unpolished
		FROM track`,
		params: {},
	},
	songs: {
		sql: `SELECT t.track_id, t.title, t.artist, a.title AS album,
		  t.duration_ms / 1000 AS seconds, t.album_id, a.art_key
		FROM track t JOIN album a USING (album_id)
		ORDER BY t.title, t.track_id`,
		params: {},
	},
	song: {
		sql: `SELECT t.track_id, t.title, t.artist, a.title AS album,
		  t.duration_ms / 1000 AS seconds, t.album_id, a.art_key,
		  t.lyrics, t.lyrics_raw, t.verified_at IS NOT NULL AS verified,
		  t.duration_ms, t.source, t.mp3_key, t.mp3_ms, t.mp3_done, t.mp3_tags, t.sound_sha256
		FROM track t JOIN album a USING (album_id) WHERE t.track_id = :track_id`,
		params: { track_id: "int" },
	},
	album_art: {
		sql: `SELECT a.art_key, f.mime FROM album a JOIN file f ON f.file_key = a.art_key
		WHERE a.album_id = :album_id`,
		params: { album_id: "int" },
	},
	unverified: {
		sql: `SELECT t.track_id, t.title, t.artist, a.title AS album,
		  t.duration_ms / 1000 AS seconds, t.source, t.album_id, a.art_key
		FROM track t JOIN album a USING (album_id)
		WHERE t.verified_at IS NULL ORDER BY t.track_id`,
		params: {},
	},
	tracks_in: {
		sql: "SELECT track_id FROM track WHERE track_id IN (SELECT value FROM json_each(:ids))",
		params: { ids: "ids" },
	},
	find_track: {
		sql: `SELECT track_id FROM track
		WHERE artist_key = :artist_key AND title_key = :title_key`,
		params: { title: "name", artist: "name" },
	},
	unsure: {
		sql: `SELECT e.before, e.after, t.lyrics, e.line_no, t.artist || ' · ' || t.title AS place
		FROM lyrics_edit e JOIN track t USING (track_id)
		WHERE e.applied AND e.verdict = '모름'
		ORDER BY t.track_id, e.line_no`,
		params: {},
	},
	edits_of: {
		sql: `SELECT line_no, before, after, applied, verdict FROM lyrics_edit
		WHERE track_id = :track_id ORDER BY line_no, before`,
		params: { track_id: "int" },
	},
	keep_words: { sql: "SELECT word FROM lyrics_keep ORDER BY word", params: {} },
	not_made: {
		sql: `${NOT_MADE} ORDER BY track_id`,
		params: { made: "text" },
	},
	not_made_count: {
		sql: `SELECT count(*) AS n FROM (${NOT_MADE})`,
		params: { made: "text" },
	},
	relayout_rows: {
		sql: `SELECT track_id, lyrics_raw, lyrics_made FROM track
		WHERE verified_at IS NOT NULL AND lyrics_made IS NOT :made ORDER BY track_id`,
		params: { made: "text" },
	},
	edits_to_rebuild: {
		sql: `SELECT edit_id, line_no, before, after FROM lyrics_edit
		WHERE track_id = :track_id AND verdict IS NOT '틀림' ORDER BY line_no, edit_id`,
		params: { track_id: "int" },
	},
	unjudged: {
		sql: "SELECT count(*) AS n FROM lyrics_edit WHERE applied AND verdict IS NULL",
		params: {},
	},
	waiting_judge: {
		sql: `SELECT t.track_id, t.artist || ' - ' || t.title AS name, e.line_no, e.before, e.after
		FROM lyrics_edit e JOIN track t USING (track_id)
		WHERE e.applied AND e.verdict IS NULL
		ORDER BY t.track_id, e.line_no, e.before`,
		params: {},
	},
	lyrics_of: {
		sql: "SELECT lyrics FROM track WHERE track_id = :track_id",
		params: { track_id: "int" },
	},
	ready_ids: {
		sql: `SELECT track_id FROM (${READY}) ORDER BY track_id`,
		params: {},
	},
	ready_one: {
		sql: `SELECT * FROM (${READY}) WHERE track_id = :track_id`,
		params: { track_id: "int" },
	},
	all_lyrics: {
		sql: "SELECT track_id, lyrics_raw, lyrics FROM track ORDER BY track_id",
		params: {},
	},
	unsure_pairs: {
		sql: "SELECT before, after FROM lyrics_edit WHERE applied AND verdict = '모름'",
		params: {},
	},
	finished: {
		sql: `SELECT t.track_id, t.artist, t.title, t.mp3_key, f.size
		FROM track t JOIN file f ON f.file_key = t.mp3_key
		WHERE t.mp3_done = 1 ORDER BY t.track_id`,
		params: {},
	},
	file: {
		sql: "SELECT file_key, size, mime FROM file WHERE file_key = :file_key",
		params: { file_key: "file" },
	},

	// ── 넣기와 고치기. 한 곡은 한 묶음(batch)으로 보내 전부 되거나 전부 안 된다
	add_album: {
		sql: `INSERT INTO album (album_id, title, art_key)
		SELECT (SELECT n FROM free_album_id), :album, :art_key
		WHERE NOT EXISTS (SELECT 1 FROM album WHERE title = :album AND art_key = :art_key)`,
		params: { album: "name", art_key: "file" },
		write: true,
	},
	add_track: {
		sql: `INSERT INTO track (track_id, album_id, title, artist, title_key, artist_key,
		  duration_ms, source, lyrics_raw, lyrics, mp3_key, mp3_ms, sound_sha256)
		VALUES ((SELECT n FROM free_track_id),
		  (SELECT album_id FROM album WHERE title = :album AND art_key = :art_key),
		  :title, :artist, :title_key, :artist_key, :duration_ms, :source, :raw, :lyrics,
		  :mp3_key, :mp3_ms, :sound)`,
		params: {
			title: "name",
			artist: "name",
			album: "name",
			art_key: "file",
			duration_ms: "int",
			source: "text",
			raw: "raw",
			lyrics: "lyrics",
			mp3_key: "file",
			mp3_ms: "int",
			sound: "file",
		},
		write: true,
	},
	// 값이 하나도 바뀌지 않으면 건너뛴다. 원본 가사가 바뀌면 다시 다듬게 한다.
	// mp3를 바꾸면 완성본이 아니게 된다. 길이와 mp3를 한 문장에서 바꿔 1초 규칙을 늘 지킨다
	change_track: {
		sql: `UPDATE track SET
		  album_id = (SELECT album_id FROM album WHERE title = :album AND art_key = :art_key),
		  title = :title, artist = :artist, title_key = :title_key, artist_key = :artist_key,
		  duration_ms = :duration_ms, source = :source, lyrics_raw = :raw,
		  lyrics = CASE WHEN lyrics_raw = :raw THEN lyrics ELSE :lyrics END,
		  lyrics_made = CASE WHEN lyrics_raw = :raw THEN lyrics_made END,
		  mp3_done = CASE WHEN mp3_key = :mp3_key THEN mp3_done ELSE 0 END,
		  mp3_tags = CASE WHEN mp3_key = :mp3_key THEN mp3_tags END,
		  mp3_key = :mp3_key, mp3_ms = :mp3_ms, sound_sha256 = :sound
		WHERE track_id = :track_id
		  AND (album_id, title, artist, duration_ms, source, lyrics_raw, mp3_key) IS NOT
		      ((SELECT album_id FROM album WHERE title = :album AND art_key = :art_key),
		       :title, :artist, :duration_ms, :source, :raw, :mp3_key)`,
		params: {
			track_id: "int",
			title: "name",
			artist: "name",
			album: "name",
			art_key: "file",
			duration_ms: "int",
			source: "text",
			raw: "raw",
			lyrics: "lyrics",
			mp3_key: "file",
			mp3_ms: "int",
			sound: "file",
		},
		write: true,
	},
	// 검사를 통과한 완성본. 소리 지문이 넣은 mp3와 같아야 한다
	finish_mp3: {
		sql: `UPDATE track SET mp3_key = :mp3_key, mp3_done = 1, mp3_tags = :tags
		WHERE track_id = :track_id AND sound_sha256 = :sound
		  AND (mp3_key, mp3_done, mp3_tags) IS NOT (:mp3_key, 1, :tags)`,
		params: { track_id: "int", mp3_key: "file", sound: "file", tags: "file" },
		write: true,
	},
	drop_track: {
		sql: "DELETE FROM track WHERE track_id = :track_id",
		params: { track_id: "int" },
		write: true,
	},
	drop_orphan_albums: {
		sql: `DELETE FROM album
		WHERE NOT EXISTS (SELECT 1 FROM track t WHERE t.album_id = album.album_id)`,
		params: {},
		write: true,
	},
	verify: {
		sql: `UPDATE track SET verified_at = strftime('%Y-%m-%d %H:%M:%f', 'now')
		WHERE track_id IN (SELECT value FROM json_each(:ids)) AND verified_at IS NULL`,
		params: { ids: "ids" },
		write: true,
	},

	// ── 가사 다듬기와 판정
	save_lyrics: {
		sql: `UPDATE track SET lyrics = :lyrics, lyrics_made = :made
		WHERE track_id = :track_id AND lyrics_raw = :raw`,
		params: { track_id: "int", lyrics: "lyrics", made: "text", raw: "raw" },
		write: true,
	},
	clear_edits_if_saved: {
		sql: `DELETE FROM lyrics_edit WHERE track_id = :track_id AND ${SAVED}`,
		params: { track_id: "int", made: "text", raw: "raw" },
		write: true,
	},
	add_edit_if_saved: {
		sql: `INSERT INTO lyrics_edit (track_id, line_no, before, after, applied, verdict)
		SELECT :track_id, :line_no, :before, :after, :applied, :verdict WHERE ${SAVED}`,
		params: {
			track_id: "int",
			made: "text",
			raw: "raw",
			line_no: "int",
			before: "text",
			after: "text",
			applied: "bit",
			verdict: "verdict",
		},
		nullable: ["verdict"],
		write: true,
	},
	edit_placed_if_saved: {
		sql: `UPDATE lyrics_edit SET line_no = :line_no, applied = 1,
		  verdict = coalesce(verdict, :verdict)
		WHERE edit_id = :edit_id AND track_id = :track_id AND ${SAVED}`,
		params: {
			edit_id: "int",
			track_id: "int",
			made: "text",
			raw: "raw",
			line_no: "int",
			verdict: "verdict",
		},
		nullable: ["verdict"],
		write: true,
	},
	edit_dropped_if_saved: {
		sql: `UPDATE lyrics_edit SET applied = 0
		WHERE edit_id = :edit_id AND track_id = :track_id AND ${SAVED}`,
		params: { edit_id: "int", track_id: "int", made: "text", raw: "raw" },
		write: true,
	},
	set_lyrics: {
		sql: "UPDATE track SET lyrics = :lyrics WHERE track_id = :track_id",
		params: { track_id: "int", lyrics: "lyrics" },
		write: true,
	},
	set_verdict: {
		sql: `UPDATE lyrics_edit SET verdict = :verdict, applied = :applied
		WHERE track_id = :track_id AND line_no = :line_no
		  AND before = :before AND after = :after AND applied`,
		params: {
			track_id: "int",
			line_no: "int",
			before: "text",
			after: "text",
			verdict: "verdict",
			applied: "bit",
		},
		write: true,
	},
	drop_keep_like: {
		sql: "DELETE FROM lyrics_keep WHERE replace(word, ' ', '') = replace(:word, ' ', '')",
		params: { word: "name" },
		write: true,
	},
	add_keep: {
		sql: "INSERT INTO lyrics_keep VALUES (:word)",
		params: { word: "name" },
		write: true,
	},
	// 이 말이 들어간 곳을 고쳤던 곡을 다시 다듬게 한다
	redo_for_word: {
		sql: `UPDATE track SET lyrics_made = NULL WHERE track_id IN (
		  SELECT track_id FROM lyrics_edit WHERE applied AND instr(before, :word) > 0
		) OR (
		  instr(replace(lyrics, ' ', ''), replace(:word, ' ', '')) > 0
		  AND instr(lyrics, :word) = 0
		)`,
		params: { word: "name" },
		write: true,
	},
};
