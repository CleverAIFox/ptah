/** 화면에 쓰는 작은 계산. */

/** 초를 분:초로. */
export function clock(seconds: number): string {
	const s = Math.round(seconds);
	return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** 분:초를 초로. 모양이 다르면 null. */
export function seconds(length: string): number | null {
	const m = /^(\d{1,2}):([0-5]\d)$/.exec(length.trim());
	return m ? Number(m[1]) * 60 + Number(m[2]) : null;
}

/** 전체 시간. 예: 6시간 12분. */
export function hours(total: number): string {
	const h = Math.floor(total / 3600);
	const m = Math.floor((total % 3600) / 60);
	return `${h ? `${h}시간 ` : ""}${m}분`;
}

/** 찾기에 쓰는 모양. 공백과 대소문자를 무시한다. */
export function bare(text: string): string {
	return text.normalize("NFC").toLowerCase().replace(/\s/g, "");
}

/** 많이 담은 가수. 같은 수면 가나다순. */
export function topArtists(
	artists: string[],
	count: number,
): [string, number][] {
	const n = new Map<string, number>();
	for (const a of artists) n.set(a, (n.get(a) ?? 0) + 1);
	return [...n.entries()]
		.sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "ko"))
		.slice(0, count);
}

/** 서버가 도는 동안 보일 한 줄. */
export function working(
	stage: string,
	done: number,
	total: number | null,
): string {
	const of = total
		? ` (${Math.min(done, total)}/${total})`
		: done
			? ` (${done})`
			: "";
	switch (stage) {
		case "add":
			return "노래를 넣고 있어요";
		case "lyrics":
			return `가사를 다듬고 있어요${of}`;
		case "judge":
			return `고친 말을 한 번 더 살펴보고 있어요${of}`;
		case "mp3":
			return "mp3를 만들고 있어요";
		case "keep":
			return "원래대로 되돌리고 있어요";
		default:
			return "준비하고 있어요";
	}
}

/** 바이트를 GB로. 소수 한 자리. 예: 9.8GB. */
export function gb(bytes: number): string {
	return `${(bytes / 1e9).toFixed(1)}GB`;
}
