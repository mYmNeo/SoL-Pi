/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

import type { ExtensionAPI } from '@oh-my-pi/pi-coding-agent';
import { getAgentDir } from '@oh-my-pi/pi-coding-agent';
import { createBashToolDefinition, SettingsManager, CONFIG_DIR_NAME } from '@oh-my-pi/pi-coding-agent/extensibility/legacy-pi-coding-agent-shim';
import install from './extension.js';

export default function(pi: ExtensionAPI) {
  return install(pi, async () => ({ createBashToolDefinition, SettingsManager, getAgentDir, CONFIG_DIR_NAME }));
}
