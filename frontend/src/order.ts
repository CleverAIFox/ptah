// 정렬, 글자 묶음, 셔플. 시안(src/data.ts)의 head, byName, shuffle과 뜻이 같다.

/** 초를 분:초로. */
export const clock = (s: number) =>
	`${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

/** 검색에 쓰는 모양: 소문자, 빈칸 없음. */
export const bare = (t: string) => t.toLowerCase().replace(/\s/g, "");

const CHO = [..."ㄱㄱㄴㄷㄷㄹㅁㅂㅂㅅㅅㅇㅈㅈㅊㅋㅌㅍㅎ"];
/** 오른쪽 색인의 차례: ㄱ~ㅎ, A~Z, #. */
export const INDEX = [
	..."ㄱㄴㄷㄹㅁㅂㅅㅇㅈㅊㅋㅌㅍㅎABCDEFGHIJKLMNOPQRSTUVWXYZ#",
];

/** 묶을 글자. 된소리는 예사소리에(ㄲ→ㄱ), 숫자와 기호는 #에. The도 T다(관사를 건너뛰지 않는다). */
export const head = (t: string) => {
	const c = t.replace(/^[^\p{L}\p{N}]+/u, "").normalize("NFC")[0] ?? "#";
	const n = c.charCodeAt(0) - 0xac00;
	if (n >= 0 && n < 11172) return CHO[Math.floor(n / 588)];
	const l = c.normalize("NFD")[0].toUpperCase();
	return /[A-Z]/.test(l) ? l : "#";
};

/** 묶음 차례대로, 같은 묶음 안에서는 한국어 사전 차례로. */
export const byName = (a: string, b: string) =>
	INDEX.indexOf(head(a)) - INDEX.indexOf(head(b)) || a.localeCompare(b, "ko");

const deal = <T>(l: T[]) => {
	const r = [...l];
	for (let i = r.length - 1; i > 0; i--) {
		const j = Math.floor(Math.random() * (i + 1));
		[r[i], r[j]] = [r[j], r[i]];
	}
	return r;
};

/**
 * 셔플: 고르게 섞고, 같은 가수가 가까운 자리만 다른 곡과 바꾼 뒤, 시작점을 무작위로 고른다
 * (원형이라 첫 곡이 치우치지 않는다). 방금 들은 곡이 있으면 그 곡들이 뒤로 가는 시작점을 고른다.
 * 모든 곡이 한 번씩 나온다.
 */
export function shuffle<T extends { artist: string }>(
	list: T[],
	heard: T[] = [],
	first?: T,
): T[] {
	const r = deal(list);
	const n = r.length;
	const pick = () => Math.floor(Math.random() * n);
	if (n < 3) return r;
	const cost = (i: number) => {
		let c = 0;
		for (const [d, w] of [
			[1, 8],
			[2, 3],
			[3, 1],
		])
			if (d < n)
				for (const j of [(i + d) % n, (i - d + n) % n])
					if (j !== i && r[j].artist === r[i].artist) c += w;
		return c;
	};
	for (let round = 0, moved = true; moved && round < 8; round++) {
		moved = false;
		for (let i = 0; i < n; i++)
			for (let k = 0; k < 24 && cost(i); k++) {
				const j = pick();
				const was = cost(i) + cost(j);
				[r[i], r[j]] = [r[j], r[i]];
				if (cost(i) + cost(j) < was) moved = true;
				else [r[i], r[j]] = [r[j], r[i]];
			}
	}
	const ago = new Map(heard.map((s, i) => [s, (i + 1) / heard.length]));
	const turn = (o: number) => [...r.slice(o), ...r.slice(0, o)];
	const score = (l: T[]) =>
		l.reduce((c, s, i) => c + (1 - i / n) ** 2 * (ago.get(s) ?? 0), 0) +
		(first && l[0].artist === first.artist ? 9 : 0);
	if (!heard.length && !first) return turn(pick());
	let best = turn(pick());
	let low = score(best);
	for (let k = 0; k < 12; k++) {
		const l = turn(pick());
		const c = score(l);
		if (c < low) {
			low = c;
			best = l;
		}
	}
	return best;
}

/** 방금 들은 곡. 앱이 켜져 있는 동안 마지막 50곡만 기억한다. */
export const HEARD = 50;
export const remember = <T>(heard: T[], s: T) =>
	[...heard.filter((x) => x !== s), s].slice(-HEARD);
