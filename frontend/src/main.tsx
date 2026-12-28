import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// 글꼴은 앱에 넣는다(인터넷 없이도 뜬다). 가변 woff2 한 벌이다
import "pretendard/dist/web/variable/pretendardvariable.css";
import "./index.css";
import { App } from "./App.tsx";

// 어두운 화면은 운영체제를 따른다
const dark = window.matchMedia("(prefers-color-scheme: dark)");
const paint = () =>
	document.documentElement.classList.toggle("dark", dark.matches);
paint();
dark.addEventListener("change", paint);

const root = document.getElementById("root");
if (root) {
	createRoot(root).render(
		<StrictMode>
			<App />
		</StrictMode>,
	);
}
