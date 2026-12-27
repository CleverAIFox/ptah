import { useState } from "react";
import { AddSong } from "./screens/AddSong";
import { Review } from "./screens/Review";
import { Songs } from "./screens/Songs";

const LOGO =
	"https://raw.githubusercontent.com/CleverAIFox/aind/v0.9.0/brand/logo/ptah";

type Screen = "songs" | "add" | "review";

/** 화면 셋: 곡 목록, 한 곡 넣기, 가사 확인(ADR-0004). */
export function App() {
	const [screen, setScreen] = useState<Screen>("songs");
	const tab = (name: Screen, label: string) => (
		<button
			type="button"
			className="button secondary"
			aria-current={screen === name ? "page" : undefined}
			onClick={() => setScreen(name)}
		>
			{label}
		</button>
	);
	return (
		<div className="page">
			<header className="top">
				<div className="brand">
					<picture>
						<source
							srcSet={`${LOGO}-dark.svg`}
							media="(prefers-color-scheme: dark)"
						/>
						<img src={`${LOGO}-light.svg`} alt="" width={44} height={44} />
					</picture>
					<span>Ptah</span>
				</div>
				<nav className="tabs">
					{tab("songs", "곡 목록")}
					{tab("add", "한 곡 넣기")}
					{tab("review", "가사 확인")}
				</nav>
			</header>
			{screen === "songs" && <Songs />}
			{screen === "add" && <AddSong onSaved={() => setScreen("songs")} />}
			{screen === "review" && <Review />}
		</div>
	);
}
