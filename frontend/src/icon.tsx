// shadcn 부품이 부르는 아이콘 자리. lucide 아이콘만 쓴다.
import {
	CheckIcon,
	ChevronDownIcon,
	ChevronRightIcon,
	Loader2Icon,
	type LucideProps,
	PanelLeftIcon,
	XIcon,
} from "lucide-react";
import type { ComponentType } from "react";

const M: Record<string, ComponentType<LucideProps>> = {
	CheckIcon,
	ChevronDownIcon,
	ChevronRightIcon,
	Loader2Icon,
	PanelLeftIcon,
	XIcon,
};

type Props = LucideProps & {
	lucide: string;
	tabler?: string;
	hugeicons?: string;
	phosphor?: string;
	remixicon?: string;
};

export function IconPlaceholder({
	lucide,
	tabler: _t,
	hugeicons: _h,
	phosphor: _p,
	remixicon: _r,
	...p
}: Props) {
	const I = M[lucide];
	return <I {...p} />;
}
