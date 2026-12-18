/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

// Per-user and per-project model choices for the Model Switch roles, read from the shared sol-pi.json.
import fs from "node:fs";
import { join } from "node:path";

export const CONFIG_FILENAME = "sol-pi.json";
export const MODEL_KEYS = Object.freeze(["handoffModel", "judgeModel", "summaryModel"]);
export const DEFAULT_CONFIG = Object.freeze({
  handoffModel: null,
  judgeModel: null,
  summaryModel: null,
});

// Every key the shared sol-pi.json schema owns today. Model Switch only reads MODEL_KEYS; the rest stays with SoL-Pi v1.
const CONFIG_KEYS = new Set([
  "version", "actionFusion", "observationPack", "evidencePreservingReducer",
  "evidencePreservingReducerModel", "evidencePreservingReducerProvider", "onlineContextCompact", "cacheWriteReadRatio",
  ...MODEL_KEYS,
]);

export function findConfigPath(cwd, agentDir, configDirName = ".omp", allowProjectConfig = true) {
  if (allowProjectConfig && cwd) {
    const projectPath = join(cwd, configDirName, CONFIG_FILENAME);
    if (fs.existsSync(projectPath)) return projectPath;
  }
  if (agentDir) {
    const globalPath = join(agentDir, CONFIG_FILENAME);
    if (fs.existsSync(globalPath)) return globalPath;
  }
  return undefined;
}

/** Only the model fields are returned: other SoL-Pi keys are validated by the v1 loader, not re-read here. */
export function loadModelSwitchConfig(cwd, agentDir, configDirName = ".omp", allowProjectConfig = true) {
  const path = findConfigPath(cwd, agentDir, configDirName, allowProjectConfig);
  if (!path) return DEFAULT_CONFIG;

  let parsed;
  try {
    parsed = JSON.parse(fs.readFileSync(path, "utf8"));
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    throw new Error(`Unable to read SoL-Pi config ${path}: ${reason}`);
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error(`SoL-Pi config must be a JSON object: ${path}`);
  }
  for (const key of Object.keys(parsed)) {
    if (!CONFIG_KEYS.has(key)) throw new Error(`Unknown SoL-Pi config key: ${key}`);
  }
  if (parsed.version !== 1) throw new Error(`SoL-Pi config version must be 1: ${path}`);

  const result = { ...DEFAULT_CONFIG };
  for (const key of MODEL_KEYS) {
    if (!Object.hasOwn(parsed, key) || parsed[key] === null) continue;
    const value = parsed[key];
    if (typeof value !== "string" || value.trim().length === 0) {
      throw new Error(`SoL-Pi config ${key} must be a non-empty string or null: ${path}`);
    }
    result[key] = value.trim();
  }
  return Object.freeze(result);
}

/** Environment variables come first; the config file fills roles they leave unset. */
export function overrideFor(env, envName, config, configKey) {
  const fromEnv = env?.[envName];
  if (fromEnv) return fromEnv;
  const fromConfig = config?.[configKey];
  return fromConfig || undefined;
}

/** The selected override and its source, for logging an unresolved target. */
export function selectedOverride(env, envName, config, configKey) {
  const fromEnv = env?.[envName];
  if (fromEnv) return { model: fromEnv, variable: envName };
  const fromConfig = config?.[configKey];
  if (fromConfig) return { model: fromConfig, variable: configKey };
  return { model: undefined, variable: undefined };
}
