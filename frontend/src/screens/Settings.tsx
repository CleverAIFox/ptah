import { useCallback, useEffect, useState } from "react";
import { api, type Change, type Folders } from "../api";

/** 설정: 폴더 두 개와, 더 모으고 싶을 때 고친 말에 답하기. */
export function Settings() {
	const [where, setWhere] = useState<Folders | null>(null);
	const [error, setError] = useState("");
	useEffect(() => {
		api.folders().then(setWhere, (e: Error) => setError(e.message));
	}, []);

	const choose = async (which: keyof Folders) => {
		if (!where) return;
		const prompt =
			which === "raw"
				? "새 노래를 가져올 폴더를 고르세요"
				: "완성된 노래를 둘 폴더를 고르세요";
		try {
			const { path } = await api.chooseFolder(prompt);
			if (path) setWhere(await api.setFolders({ ...where, [which]: path }));
		} catch (e) {
			setError(e instanceof Error ? e.message : String(e));
		}
	};

	return (
		<main className="settings">
			<h1>설정</h1>
			{error && (
				<p className="error" role="alert">
					{error}
				</p>
			)}
			<section className="card setting">
				<h2>폴더</h2>
				{where && (
					<>
						<Place
							label="가져올 곳"
							hint="새 노래, 가사, 앨범아트가 있는 폴더"
							path={where.raw}
							onPick={() => choose("raw")}
						/>
						<Place
							label="완성할 곳"
							hint="다 된 mp3를 두는 폴더. iTunes가 읽어요"
							path={where.done}
							onPick={() => choose("done")}
						/>
					</>
				)}
			</section>
			<Teach />
		</main>
	);
}

function Place({
	label,
	hint,
	path,
	onPick,
}: {
	label: string;
	hint: string;
	path: string;
	onPick: () => void;
}) {
	return (
		<div className="place">
			<div>
				<p className="strong">{label}</p>
				<p className="muted">{hint}</p>
				<code>{path}</code>
			</div>
			<button type="button" className="button secondary" onClick={onPick}>
				바꾸기
			</button>
		</div>
	);
}

/** 고친 말에 하나씩 답해 다듬기를 잴 답을 모은다(`ptah label`과 같다). 가사는 바꾸지 않는다. */
function Teach() {
	const [todo, setTodo] = useState<Change[] | null>(null);
	const [count, setCount] = useState(0);
	const [error, setError] = useState("");
	useEffect(() => {
		api.toLabel().then(setTodo, (e: Error) => setError(e.message));
	}, []);
	const now = todo?.[0];
	const answer = useCallback(
		async (right: boolean | null) => {
			if (!now) return;
			try {
				if (right !== null) {
					await api.label({ before: now.before, after: now.after, right });
					setCount((n) => n + 1);
				}
				setTodo((t) => t?.slice(1) ?? null);
			} catch (e) {
				setError(e instanceof Error ? e.message : String(e));
			}
		},
		[now],
	);
	useEffect(() => {
		const key = (e: KeyboardEvent) => {
			if (
				e.target instanceof HTMLInputElement ||
				e.target instanceof HTMLTextAreaElement
			)
				return;
			if (e.key === "o") answer(true);
			else if (e.key === "x") answer(false);
			else if (e.key === "Enter") answer(null);
		};
		window.addEventListener("keydown", key);
		return () => window.removeEventListener("keydown", key);
	}, [answer]);

	return (
		<section className="card setting">
			<h2>고친 말 가르치기</h2>
			<p className="muted">
				답할수록 다듬기를 잘 재요. 급하지 않아요. 키보드 o는 맞아요, x는 틀려요,
				Enter는 건너뛰기. 여기 답은 가사를 바꾸지 않아요.
			</p>
			{error && <p className="error">{error}</p>}
			{todo === null ? null : now ? (
				<>
					<div className="change small">
						<span className="was">{now.before}</span>
						<svg
							role="img"
							aria-label="다음으로 고침"
							width="24"
							height="24"
							viewBox="0 0 24 24"
						>
							<path d="M4 12h15M13 6l6 6-6 6" />
						</svg>
						<strong className="now">{now.after}</strong>
					</div>
					<p className="in-line">“{now.where}”</p>
					<div className="pair-buttons">
						<button
							type="button"
							className="button secondary"
							onClick={() => answer(false)}
						>
							틀려요
						</button>
						<button
							type="button"
							className="button secondary"
							onClick={() => answer(null)}
						>
							건너뛰기
						</button>
						<button
							type="button"
							className="button primary"
							onClick={() => answer(true)}
						>
							맞아요
						</button>
					</div>
				</>
			) : (
				<p>답할 말이 없어요.</p>
			)}
			{count > 0 && <p className="muted">이번에 {count}개 답했어요</p>}
		</section>
	);
}
