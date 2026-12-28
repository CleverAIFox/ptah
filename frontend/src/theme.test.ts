import { describe, expect, it } from "vitest";
import css from "./index.css?raw";

/** index.css의 :root와 .dark에서 색 변수를 읽는다. */
function tokens(block: ":root" | ".dark"): Map<string, string> {
	const start = css.indexOf(`\n${block} {`);
	const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
	const found = new Map<string, string>();
	for (const m of body.matchAll(/--([\w-]+):\s*([^;]+);/g))
		found.set(m[1], m[2].trim());
	return found;
}

type Rgba = [number, number, number, number];

/** oklch(L C H / A)를 sRGB(0~1)로. 범위를 넘는 값은 자른다. */
function oklch(text: string): Rgba {
	const m =
		/^oklch\(\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*(?:\/\s*([\d.]+)(%?))?\s*\)$/.exec(
			text,
		);
	if (!m) throw new Error(`oklch가 아니다: ${text}`);
	const [l, c, h] = [
		Number(m[1]),
		Number(m[2]),
		(Number(m[3]) * Math.PI) / 180,
	];
	const alpha = m[4] === undefined ? 1 : Number(m[4]) / (m[5] ? 100 : 1);
	const a = c * Math.cos(h);
	const b = c * Math.sin(h);
	const l_ = (l + 0.3963377774 * a + 0.2158037573 * b) ** 3;
	const m_ = (l - 0.1055613458 * a - 0.0638541728 * b) ** 3;
	const s_ = (l - 0.0894841775 * a - 1.291485548 * b) ** 3;
	const lin = [
		4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
		-1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
		-0.0041960863 * l_ - 0.7034186147 * m_ + 1.707614701 * s_,
	];
	const gamma = (x: number) => {
		const v = Math.min(1, Math.max(0, x));
		return v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055;
	};
	return [gamma(lin[0]), gamma(lin[1]), gamma(lin[2]), alpha];
}

/** 위 색을 아래 색에 얹는다(sRGB에서 섞는다). */
function over(top: Rgba, under: Rgba, alpha = top[3]): Rgba {
	const mix = (i: number) => top[i] * alpha + under[i] * (1 - alpha);
	return [mix(0), mix(1), mix(2), 1];
}

function luminance([r, g, b]: Rgba): number {
	const lin = (v: number) =>
		v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
	return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

/** WCAG 2의 대비. */
function contrast(a: Rgba, b: Rgba): number {
	const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
	return (hi + 0.05) / (lo + 0.05);
}

/** 색 하나. 이름 뒤 `/숫자`는 그 비율로 얹는다는 뜻이다(예: `primary/10`). */
type Paint = string;

/**
 * 글자에 쓰는 짝: [글자, 바탕, 바탕 위에 얹은 색]. 화면 코드와 부품이 쓰는 조합이다.
 * 예: 고른 줄은 바탕에 primary를 10% 얹는다(`bg-primary/10`). 흐린 탭 글자는 foreground 60%다.
 */
const PAIRS: [Paint, Paint, Paint?][] = [
	["foreground", "background"],
	["foreground", "card"],
	["foreground", "muted"],
	["foreground", "sidebar"],
	["foreground", "sidebar-accent"],
	["foreground", "background", "primary/10"],
	["muted-foreground", "muted"],
	["foreground/70", "sidebar"],
	["muted-foreground", "background"],
	["muted-foreground", "card"],
	["muted-foreground", "muted"],
	["muted-foreground", "sidebar"],
	["muted-foreground", "sidebar-accent"],
	["muted-foreground", "background", "primary/10"],
	["muted-foreground", "background", "muted/60"],
	["muted-foreground", "background", "input/50"],
	["foreground", "background", "input/50"],
	["primary-foreground", "primary"],
	["primary-foreground", "background", "primary/90"],
	["primary", "background"],
	["primary", "card"],
	["background", "foreground"],
	["warn", "background"],
	["warn", "card"],
	["warn", "sidebar"],
	["warn", "sidebar-accent"],
	["warn", "background", "warn/5"],
	["destructive", "background"],
	["destructive", "card"],
	["destructive", "background", "destructive/10"],
];

describe.each([":root", ".dark"] as const)("글자 대비 %s", (block) => {
	const t = tokens(block);
	const color = (paint: Paint): [Rgba, number] => {
		const [name, part] = paint.split("/");
		const v = name === "white" ? "oklch(1 0 0)" : t.get(name);
		if (!v) throw new Error(`${block}에 --${name}이 없다`);
		const rgba = oklch(v);
		return [rgba, (part ? Number(part) / 100 : 1) * rgba[3]];
	};
	it.each(PAIRS)("%s / %s / %s", (text, base, tint) => {
		let under = color(base)[0];
		if (tint) {
			const [c, alpha] = color(tint);
			under = over(c, under, alpha);
		}
		const [fg, alpha] = color(text);
		expect(contrast(over(fg, under, alpha), under)).toBeGreaterThanOrEqual(4.5);
	});
});

describe("oklch", () => {
	it("흰색과 검은색을 바르게 옮긴다", () => {
		expect(contrast(oklch("oklch(1 0 0)"), oklch("oklch(0 0 0)"))).toBeCloseTo(
			21,
			1,
		);
	});
});
