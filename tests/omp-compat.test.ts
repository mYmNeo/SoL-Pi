/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

import { spawnSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "bun:test";

const SCRIPT = join(process.cwd(), "scripts/check-omp-compat.mjs");
const LEGACY_HOST = ["@earendil", "works/pi-coding-agent"].join("-");

let directory: string;

beforeEach(() => {
	directory = mkdtempSync(join(tmpdir(), "sol-pi-host-preflight-"));
	for (const path of ["package.json", "src", "scripts/check-omp-compat.mjs"]) {
		cpSync(join(process.cwd(), path), join(directory, path), { recursive: true });
	}
	for (const name of ["pi-agent-core", "pi-ai", "pi-coding-agent", "pi-tui", "pi-utils", "omptype"]) {
		const packageDirectory = join(directory, "node_modules/@oh-my-pi", name);
		mkdirSync(packageDirectory, { recursive: true });
		writeFileSync(join(packageDirectory, "package.json"), JSON.stringify({ version: "19.8.0" }));
	}
});

afterEach(() => {
	rmSync(directory, { recursive: true, force: true });
});

function run() {
	return spawnSync(process.execPath, [join(directory, "scripts/check-omp-compat.mjs")], { cwd: directory, encoding: "utf8" });
}

describe("oh-my-pi host preflight", () => {
	it("accepts the v1 and v2 extension packages together", () => {
		const result = run();
		expect(result.status).toBe(0);
		expect(result.stdout).toContain("host packages at 19.8.0");
	});

	it("rejects a legacy dependency in the nested Model Switch manifest", () => {
		const path = join(directory, "src/model-switch/omp/package.json");
		const manifest = JSON.parse(readFileSync(path, "utf8"));
		manifest.peerDependencies = { [LEGACY_HOST]: "*" };
		writeFileSync(path, JSON.stringify(manifest));
		const result = run();
		expect(result.status).toBe(1);
		expect(result.stderr).toContain("src/model-switch/omp/package.json peerDependencies still lists");
	});

	it("scans JavaScript imports and Python configuration paths under src", () => {
		writeFileSync(join(directory, "src/model-switch/omp/extension.js"), `import "${LEGACY_HOST}";\n`);
		writeFileSync(join(directory, "src/swarm/check.py"), "HOST_CONFIG = '.pi/settings.json'\n");
		const result = run();
		expect(result.status).toBe(1);
		expect(result.stderr).toContain("src/model-switch/omp/extension.js:1 still references the legacy host scope");
		expect(result.stderr).toContain("src/swarm/check.py:1 still references a legacy .pi configuration path");
	});
});
