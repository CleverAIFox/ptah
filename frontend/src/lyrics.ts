/** 가사 한 줄에서 고친 말이 있는 곳을 나눈다. 화면이 색과 ✓를 붙인다. */

export type Piece = { text: string; was?: string };

export function pieces(
	line: string,
	fixes: { before: string; after: string }[],
): Piece[] {
	const out: Piece[] = [];
	let rest = line;
	while (rest) {
		let best: { at: number; before: string; after: string } | null = null;
		for (const f of fixes) {
			const at = f.after ? rest.indexOf(f.after) : -1;
			if (at >= 0 && (best === null || at < best.at)) best = { at, ...f };
		}
		if (best === null) {
			out.push({ text: rest });
			break;
		}
		if (best.at > 0) out.push({ text: rest.slice(0, best.at) });
		out.push({ text: best.after, was: best.before });
		rest = rest.slice(best.at + best.after.length);
	}
	return out;
}

/** 초를 분:초로. */
export function clock(seconds: number): string {
	const s = Math.round(seconds);
	return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
