import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent";
import type { getAgentDir } from "@oh-my-pi/pi-coding-agent";
import type { createBashToolDefinition, SettingsManager } from "@oh-my-pi/pi-coding-agent/extensibility/legacy-pi-coding-agent-shim";

export interface OmpHostModule {
	createBashToolDefinition?: typeof createBashToolDefinition;
	SettingsManager?: typeof SettingsManager;
	getAgentDir?: typeof getAgentDir;
	CONFIG_DIR_NAME?: string;
}

export default function install(pi: ExtensionAPI, lookup: () => Promise<OmpHostModule>): unknown;
