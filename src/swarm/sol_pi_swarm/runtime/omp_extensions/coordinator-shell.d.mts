import type { ToolDefinition } from "@oh-my-pi/pi-coding-agent";

export declare function coordinatorShell(
	base: ToolDefinition,
	limit?: number,
	audit?: (data: { reason: string; blocked?: boolean; timeout_seconds?: number; requested_timeout_seconds?: number | null }) => void,
	observeLimit?: number,
): ToolDefinition;
