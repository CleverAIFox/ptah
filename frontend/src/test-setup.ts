// 화면 시험(jsdom)에 없는 브라우저 기능을 채운다. node에서 도는 시험에는 아무것도 하지 않는다.
import { afterEach } from "vitest";

if (typeof window !== "undefined") {
	const { cleanup } = await import("@testing-library/react");
	afterEach(cleanup);
	window.matchMedia ??= (query: string) =>
		({
			matches: false,
			media: query,
			onchange: null,
			addEventListener: () => {},
			removeEventListener: () => {},
			addListener: () => {},
			removeListener: () => {},
			dispatchEvent: () => false,
		}) as MediaQueryList;
	window.scrollTo ??= () => {};
}
