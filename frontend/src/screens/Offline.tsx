import { RotateCwIcon, WifiOffIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
	Empty,
	EmptyContent,
	EmptyDescription,
	EmptyHeader,
	EmptyMedia,
	EmptyTitle,
} from "@/components/ui/empty";

/** 인터넷이 끊겼을 때. 빈 보관함처럼 보이지 않게 이 화면만 보인다. */
export function Offline({ onRetry }: { onRetry: () => void }) {
	return (
		<Empty className="h-full border-0">
			<EmptyHeader>
				<EmptyMedia variant="icon">
					<WifiOffIcon />
				</EmptyMedia>
				<EmptyTitle>인터넷에 연결되지 않았어요</EmptyTitle>
				<EmptyDescription>
					노래는 인터넷 너머에 있어요. 연결한 뒤 다시 해 보세요.
				</EmptyDescription>
			</EmptyHeader>
			<EmptyContent>
				<Button onClick={onRetry}>
					<RotateCwIcon data-icon="inline-start" />
					다시 해 보기
				</Button>
			</EmptyContent>
		</Empty>
	);
}
