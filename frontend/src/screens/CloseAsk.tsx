import { useEffect, useState } from "react";
import { api } from "../api";

declare global {
	interface Window {
		/** 앱이 창을 닫으려 할 때 부른다(app.py). doing은 "가사를 다듬고" 같은 말. */
		ptahAskClose?: (doing: string) => void;
	}
}

/** 일하는 중에 창을 닫으면 묻는다. 끝나면 끄기, 지금 멈추기, 취소. */
export function CloseAsk() {
	const [doing, setDoing] = useState<string | null>(null);
	const [chosen, setChosen] = useState("");
	useEffect(() => {
		window.ptahAskClose = (what: string) => {
			setChosen("");
			setDoing(what);
		};
		return () => {
			window.ptahAskClose = undefined;
		};
	}, []);
	if (doing === null) return null;
	const pick = async (when: "after" | "now" | "cancel") => {
		try {
			await api.quit(when);
			if (when === "cancel") setDoing(null);
			else
				setChosen(
					when === "after"
						? "끝나면 꺼요. 그동안 창을 써도 돼요"
						: "멈추는 중이에요. 끝난 곡은 남아요",
				);
		} catch (e) {
			setChosen(e instanceof Error ? e.message : String(e));
		}
	};
	return (
		<div className="scrim">
			<div
				className="card ask"
				role="alertdialog"
				aria-modal="true"
				aria-labelledby="ask-title"
			>
				<h2 id="ask-title">{doing} 있어요. 끝나면 끌까요?</h2>
				{chosen ? (
					<p role="status">{chosen}</p>
				) : (
					<>
						<p>지금 멈춰도 끝난 곡은 남고, 다음에 켜면 이어서 해요.</p>
						<div className="ask-actions">
							<button
								type="button"
								className="button primary"
								onClick={() => pick("after")}
							>
								끝나면 끄기
							</button>
							<button
								type="button"
								className="button"
								onClick={() => pick("now")}
							>
								지금 멈추기
							</button>
							<button
								type="button"
								className="button"
								onClick={() => pick("cancel")}
							>
								취소
							</button>
						</div>
					</>
				)}
			</div>
		</div>
	);
}
