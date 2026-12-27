import { useEffect, useState } from "react";
import { api, type NewVersion as Found } from "../api";

/** 앱이 켜질 때 한 번 새 판을 묻는다. 있으면 알리고, 누를 때만 바꾼다. 인터넷이 없으면 조용하다. */
export function NewVersion() {
	const [found, setFound] = useState<Found | null>(null);
	const [said, setSaid] = useState("");
	const [busy, setBusy] = useState(false);
	useEffect(() => {
		api
			.inApp()
			.then(({ app }) => (app ? api.newVersion() : null))
			.then((v) => v?.new && setFound(v))
			.catch(() => {});
	}, []);
	if (!found?.new) return null;
	const install = async () => {
		setBusy(true);
		try {
			const done = await api.install();
			setSaid(
				done.ok
					? "바꿨어요. 창을 닫았다 다시 켜면 새 버전이에요"
					: `바꾸지 못했어요. 지금 앱은 그대로예요. ${done.why ?? ""}`,
			);
		} catch (e) {
			setSaid(
				`바꾸지 못했어요. 지금 앱은 그대로예요. ${e instanceof Error ? e.message : ""}`,
			);
		} finally {
			setBusy(false);
		}
	};
	return (
		<div className="notice new-version" role="status">
			<span>{said || `새 버전이 있어요 (${found.now} → ${found.new})`}</span>
			{!said && (
				<button
					type="button"
					className="button primary"
					disabled={busy}
					onClick={install}
				>
					{busy ? "바꾸는 중" : "바꾸기"}
				</button>
			)}
		</div>
	);
}
