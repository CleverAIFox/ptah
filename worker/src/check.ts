/**
 * 표에 쓰기 전에 Worker가 보는 것. D1에 없는 함수(NFC, 소문자 열쇠)를 여기서 대신한다.
 * 나머지(빈 값, 공백, 숨은 문자, 길이, 출처, 번호)는 표의 CHECK와 트리거가 막는다.
 */

import { CATALOGUE, type Kind } from "./catalogue";

export class Refused extends Error {}

// 이름 칸에 들어오면 안 되는 문자: 제어 문자, U+00A0, U+200B~U+200F, U+2028, U+2029, U+FEFF
// biome-ignore lint/suspicious/noControlCharactersInRegex: 제어 문자를 찾는 것이 이 식의 일이다
const HIDDEN = /[\u0001-\u001f\u007f\u00a0\u200b-\u200f\u2028\u2029\ufeff]/u;
const HEX64 = /^[0-9a-f]{64}$/;
const VERDICTS = new Set(["맞음", "틀림", "모름", "규칙"]);

/** 파이썬 str.lower와 같은 소문자. 대소문자를 무시한 가수+곡명 중복을 막는 데 쓴다 */
export function lowerKey(name: string): string {
	return name.toLowerCase();
}

function isNfc(text: string): boolean {
	return text.normalize("NFC") === text;
}

function one(name: string, kind: Kind, value: unknown): string | number {
	const bad = (why: string) => new Refused(`${name}: ${why}`);
	switch (kind) {
		case "name":
			if (typeof value !== "string") throw bad("글이 아닙니다");
			if (value === "" || value !== value.trim())
				throw bad("비었거나 앞뒤에 공백이 있습니다");
			if (HIDDEN.test(value)) throw bad("보이지 않는 문자가 있습니다");
			if (!isNfc(value)) throw bad("자모가 나뉜 글자(NFD)입니다");
			return value;
		case "lyrics":
			if (typeof value !== "string") throw bad("글이 아닙니다");
			if (!isNfc(value)) throw bad("자모가 나뉜 글자(NFD)입니다");
			return value;
		case "raw":
		case "text":
			if (typeof value !== "string") throw bad("글이 아닙니다");
			if (value.includes("\u0000")) throw bad("NUL 문자가 있습니다");
			return value;
		case "int":
			if (typeof value !== "number" || !Number.isSafeInteger(value))
				throw bad("정수가 아닙니다");
			return value;
		case "bit":
			if (value !== 0 && value !== 1 && value !== true && value !== false)
				throw bad("0이나 1이 아닙니다");
			return value === true ? 1 : value === false ? 0 : value;
		case "file":
			if (typeof value !== "string" || !HEX64.test(value))
				throw bad("sha256 이름이 아닙니다");
			return value;
		case "verdict":
			if (typeof value !== "string" || !VERDICTS.has(value))
				throw bad("판정 값이 아닙니다");
			return value;
		case "ids":
			if (
				!Array.isArray(value) ||
				!value.every((n) => Number.isSafeInteger(n))
			) {
				throw bad("곡 번호 목록이 아닙니다");
			}
			return JSON.stringify(value);
	}
}

export type Step = { name: string; params?: Record<string, unknown> };

/** 이름과 값을 검사해 D1에 묶을 SQL과 값으로 바꾼다. `:이름`을 `?N`으로 바꾼다(D1은 이름 붙은 값을 받지 않는다). */
export function prepare(step: Step): {
	sql: string;
	args: unknown[];
	write: boolean;
} {
	const statement = CATALOGUE[step.name];
	if (!statement || !Object.hasOwn(CATALOGUE, step.name)) {
		throw new Refused(`없는 문장: ${step.name}`);
	}
	const given = step.params ?? {};
	for (const name of Object.keys(given)) {
		if (!Object.hasOwn(statement.params, name))
			throw new Refused(`${step.name}: 모르는 값 ${name}`);
	}
	const values: Record<string, unknown> = {};
	for (const [name, kind] of Object.entries(statement.params)) {
		const value = given[name];
		if (value === null || value === undefined) {
			if (!statement.nullable?.includes(name))
				throw new Refused(`${step.name}: ${name}가 없습니다`);
			values[name] = null;
		} else {
			values[name] = one(name, kind, value);
		}
	}
	if ("title" in statement.params && "artist" in statement.params) {
		values.title_key = lowerKey(values.title as string);
		values.artist_key = lowerKey(values.artist as string);
	}
	const order: string[] = [];
	const sql = statement.sql.replace(
		/:([a-z_][a-z0-9_]*)/g,
		(_, name: string) => {
			if (!Object.hasOwn(values, name))
				throw new Refused(`${step.name}: SQL의 ${name}에 값이 없습니다`);
			let at = order.indexOf(name);
			if (at < 0) at = order.push(name) - 1;
			return `?${at + 1}`;
		},
	);
	return {
		sql,
		args: order.map((n) => values[n]),
		write: statement.write === true,
	};
}
