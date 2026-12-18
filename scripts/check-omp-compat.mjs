/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

/**
 * oh-my-pi host preflight.
 *
 * Asserts the invariants this extension depends on before it is loaded:
 *
 *  1. Every omp package it builds against is installed at the pinned version.
 *  2. Both extension packages declare their entries under `omp.extensions`.
 *  3. No legacy Pi dependency, source specifier, or `.pi` configuration path remains under `src/`.
 *  4. The v1 mechanisms and the v2 Model Switch entrypoint exist on disk.
 *
 * Runs under plain Node. The omp runtime packages are Bun-only, so this script
 * only ever reads JSON and text from disk — it never imports them.
 */

import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const REPO_ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
const OMP_SCOPE = "@oh-my-pi";
const REQUIRED_VERSION = "19.8.0";
const HOST_PACKAGES = ["pi-agent-core", "pi-ai", "pi-coding-agent", "pi-tui", "pi-utils", "omptype"];
const PACKAGE_ENTRY = "./src/sol-pi/index.ts";
const EXTENSION_PACKAGES = [
 { path: "package.json", entry: PACKAGE_ENTRY },
 { path: "src/model-switch/omp/package.json", entry: "./omp-entry.ts" },
];
const MECHANISM_ENTRIES = [
 "src/sol-pi/extensions/action-fusion/index.ts",
 "src/sol-pi/extensions/observation-pack/index.ts",
 "src/sol-pi/extensions/evidence-preserving-reducer/index.ts",
 "src/sol-pi/extensions/online-context-compact/index.ts",
 "src/sol-pi/index.ts",
 "src/sol-pi/host-compat.ts",
 "src/model-switch/omp/omp-entry.ts",
 "src/swarm/sol_pi_swarm/runtime/omp_extensions/coordinator-audit.ts",
];
const LEGACY_SCOPE = `${"@earendil"}-works/`;

function fail(message) {
 throw new Error(message);
}

function readJson(path) {
 try {
  return JSON.parse(readFileSync(path, "utf8"));
 } catch (error) {
  fail(`unable to read JSON at ${relative(REPO_ROOT, path)}: ${error instanceof Error ? error.message : error}`);
 }
}

/** Every extension source and host configuration script under `dir`, recursively. */
function collectSourceFiles(dir) {
 if (!existsSync(dir)) fail(`missing source directory: ${relative(REPO_ROOT, dir)}`);
 const files = [];
 for (const entry of readdirSync(dir, { withFileTypes: true })) {
  const path = join(dir, entry.name);
  if (entry.isDirectory()) files.push(...collectSourceFiles(path));
  else if (/\.(?:ts|js|mjs|py|sh)$/u.test(entry.name)) files.push(path);
 }
 return files;
}

function checkHostPackageVersions() {
 const problems = [];
 for (const name of HOST_PACKAGES) {
  const manifestPath = join(REPO_ROOT, "node_modules", OMP_SCOPE, name, "package.json");
  if (!existsSync(manifestPath)) {
   problems.push(`${OMP_SCOPE}/${name} is not installed — run the package install first`);
   continue;
  }
  const { version } = readJson(manifestPath);
  if (version !== REQUIRED_VERSION) {
   problems.push(`${OMP_SCOPE}/${name} is ${version}, expected ${REQUIRED_VERSION}`);
  }
 }
 return problems;
}

function checkPackageManifests() {
 const problems = [];
 for (const { path, entry } of EXTENSION_PACKAGES) {
  const manifest = readJson(join(REPO_ROOT, path));
  const declared = manifest.omp?.extensions;
  if (!Array.isArray(declared)) {
   problems.push(`${path} is missing the omp.extensions array`);
  } else if (!declared.includes(entry)) {
   problems.push(`${path} omp.extensions must include ${entry}`);
  }
  if ("pi" in manifest) problems.push(`${path} still declares a legacy pi manifest key`);
  for (const section of ["dependencies", "devDependencies", "peerDependencies"]) {
   for (const [name, version] of Object.entries(manifest[section] ?? {})) {
    if (name.startsWith(LEGACY_SCOPE) || name === "typebox") {
     problems.push(`${path} ${section} still lists ${name}`);
    }
    if (path !== "package.json" && name === `${OMP_SCOPE}/pi-coding-agent` && version !== REQUIRED_VERSION) {
     problems.push(`${path} ${section} must pin ${name} to ${REQUIRED_VERSION}`);
    }
   }
  }
 }
 return problems;
}

function checkNoLegacyHostUsage() {
 const problems = [];
 const checks = [
  [LEGACY_SCOPE, "still references the legacy host scope"],
  [/from\s+["']pi["']|import\s*\(\s*["']pi["']|require\s*\(\s*["']pi["']\s*\)/u, "still imports the legacy host"],
  [/(?:^|[/\\"'])\.pi(?:[/\\"']|$)/u, "still references a legacy .pi configuration path"],
 ];
 for (const path of collectSourceFiles(join(REPO_ROOT, "src"))) {
  const source = readFileSync(path, "utf8");
  source.split("\n").forEach((line, index) => {
   for (const [pattern, message] of checks) {
    if (typeof pattern === "string" ? line.includes(pattern) : pattern.test(line)) {
     problems.push(`${relative(REPO_ROOT, path)}:${index + 1} ${message}`);
    }
   }
  });
 }
 return problems;
}

function checkEntrypoints() {
 return MECHANISM_ENTRIES
  .filter((entry) => !existsSync(join(REPO_ROOT, entry)))
  .map((entry) => `missing entrypoint: ${entry}`);
}

try {
 const problems = [
  ...checkHostPackageVersions(),
  ...checkPackageManifests(),
  ...checkNoLegacyHostUsage(),
  ...checkEntrypoints(),
 ];
 if (problems.length > 0) {
  fail(`oh-my-pi host preflight failed:\n  - ${problems.join("\n  - ")}`);
 }
 process.stdout.write(`oh-my-pi host preflight passed (host packages at ${REQUIRED_VERSION}).\n`);
} catch (error) {
 process.stderr.write(`${error instanceof Error ? error.message : String(error)}\n`);
 process.exitCode = 1;
}
