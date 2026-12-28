import { useEffect, useState } from "react";
import { api } from "@/api";
import {
	AlertDialog,
	AlertDialogContent,
	AlertDialogDescription,
	AlertDialogFooter,
	AlertDialogHeader,
	AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";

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
		<AlertDialog
			open={doing !== null}
			// 고른 뒤에 닫으면 창만 닫는다. 고르기 전에 닫으면 취소다
			onOpenChange={(open) => {
				if (open) return;
				if (chosen) setDoing(null);
				else pick("cancel");
			}}
		>
			<AlertDialogContent>
				<AlertDialogHeader>
					<AlertDialogTitle>{doing} 있어요. 끝나면 끌까요?</AlertDialogTitle>
					<AlertDialogDescription role={chosen ? "status" : undefined}>
						{chosen || "지금 멈춰도 끝난 곡은 남고, 다음에 켜면 이어서 해요."}
					</AlertDialogDescription>
				</AlertDialogHeader>
				{chosen ? (
					<AlertDialogFooter>
						<Button variant="outline" onClick={() => setDoing(null)}>
							닫기
						</Button>
					</AlertDialogFooter>
				) : (
					<AlertDialogFooter>
						<Button variant="ghost" onClick={() => pick("cancel")}>
							취소
						</Button>
						<Button variant="outline" onClick={() => pick("now")}>
							지금 멈추기
						</Button>
						<Button onClick={() => pick("after")}>끝나면 끄기</Button>
					</AlertDialogFooter>
				)}
			</AlertDialogContent>
		</AlertDialog>
	);
}
