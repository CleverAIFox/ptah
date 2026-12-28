import { SparklesIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type NewVersion as Found } from "@/api";
import {
	Alert,
	AlertAction,
	AlertDescription,
	AlertTitle,
} from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

/**
 * 새 판을 한 번 묻는다. 맥 앱 창에서만 묻고, 인터넷이 없으면 조용하다.
 * 바꾸기는 누를 때만 한다.
 */
export function useNewVersion() {
	const [found, setFound] = useState<Found | null>(null);
	const [inApp, setInApp] = useState<boolean | null>(null);
	const [said, setSaid] = useState("");
	const [busy, setBusy] = useState(false);
	useEffect(() => {
		api
			.inApp()
			.then(({ app }) => {
				setInApp(app);
				return app ? api.newVersion() : null;
			})
			.then((v) => v && setFound(v))
			.catch(() => {});
	}, []);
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
	return { found, inApp, said, busy, install };
}

/** 새 판 알림. 있을 때만 화면 위에 띄운다. */
export function NewVersion() {
	const { found, said, busy, install } = useNewVersion();
	if (!found?.new) return null;
	return (
		<div className="px-6 pt-3">
			<Alert role="status">
				<SparklesIcon />
				<AlertTitle>
					{said || `새 버전이 있어요 (${found.now} → ${found.new})`}
				</AlertTitle>
				{found.notes && !said && (
					<AlertDescription>{found.notes}</AlertDescription>
				)}
				{!said && (
					<AlertAction>
						<Button size="sm" disabled={busy} onClick={install}>
							{busy ? "바꾸는 중" : "바꾸기"}
						</Button>
					</AlertAction>
				)}
			</Alert>
		</div>
	);
}
