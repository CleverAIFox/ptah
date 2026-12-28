/**
 * D1이 막은 까닭을 정해 둔 말로만 돌려준다. 오류 원문은 Worker 기록(wrangler tail)에만 남긴다.
 *
 * 원문을 그대로 돌려주면 내부 사정이 바깥으로 샌다(CodeQL js/stack-trace-exposure).
 * 이름 목록은 migrations의 CONSTRAINT와 트리거 이름이다. 빠진 이름은 시험이 잡는다.
 */

/** 표의 CHECK 이름과 트리거가 RAISE에 붙이는 이름 */
export const REASONS = [
	"album_identity",
	"album_number",
	"album_title_clean",
	"done_has_tags",
	"file_key_is_sha256",
	"file_mime",
	"file_size",
	"file_unused_since",
	"instrumental_has_no_lyrics",
	"length_matches_mp3",
	"lyrics_edit_applied",
	"lyrics_edit_line",
	"lyrics_edit_verdict",
	"lyrics_is_clean",
	"lyrics_keep_clean",
	"track_artist_clean",
	"track_artist_key",
	"track_duration",
	"track_mp3_done",
	"track_mp3_tags",
	"track_number",
	"track_sound",
	"track_source",
	"track_title_clean",
	"track_title_key",
	"track_verified_at",
] as const;

const KINDS = ["UNIQUE", "CHECK", "FOREIGN KEY", "NOT NULL"] as const;

/** 오류에서 종류(UNIQUE, CHECK 등)와 이름을 골라 "CHECK: track_source"처럼 만든다 */
export function reason(e: unknown): string {
	const text = e instanceof Error ? e.message : String(e);
	console.error("D1이 거부함:", text);
	const kind = KINDS.find((k) => text.includes(`${k} constraint failed`));
	const name = REASONS.find((n) => new RegExp(`\\b${n}\\b`).test(text));
	return [kind, name].filter(Boolean).join(": ") || "알 수 없는 까닭";
}
