/*
 * SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
 * SPDX-License-Identifier: MIT
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { CONFIG_FILENAME, DEFAULT_CONFIG, findConfigPath, loadModelSwitchConfig, selectedOverride, overrideFor } from '../lib/config.js';
import { resolveCheapModel, resolveHandoffModel, resolveJudgeModel } from '../lib/summarizer.js';
import { SOL, LUNA, OPUS, HAIKU, harness, records } from './fixture.js';
import install from '../extension.js';

const tempDir = t => { const dir = mkdtempSync(join(tmpdir(), 'solpi-config-')); t.after(() => rmSync(dir, { recursive: true, force: true })); return dir; };
const writeJson = (path, value) => { mkdirSync(join(path, '..'), { recursive: true }); writeFileSync(path, typeof value === 'string' ? value : JSON.stringify(value)); };

test('model keys come from the shared sol-pi.json, with project precedence', t => {
  const root = tempDir(t), agentDir = join(root, 'agent'), cwd = join(root, 'project'), projectDir = join(cwd, '.omp');
  assert.equal(CONFIG_FILENAME, 'sol-pi.json');
  assert.deepEqual(loadModelSwitchConfig(cwd, agentDir), DEFAULT_CONFIG);
  writeJson(join(agentDir, CONFIG_FILENAME), { version: 1, actionFusion: true, cacheWriteReadRatio: 0, handoffModel: 'openai/gpt-6-luna' });
  assert.equal(findConfigPath(cwd, agentDir), join(agentDir, CONFIG_FILENAME));
  assert.equal(loadModelSwitchConfig(cwd, agentDir).handoffModel, 'openai/gpt-6-luna');
  writeJson(join(projectDir, CONFIG_FILENAME), { version: 1, judgeModel: 'anthropic/claude-haiku-5-5' });
  assert.equal(findConfigPath(cwd, agentDir), join(projectDir, CONFIG_FILENAME));
  const selected = loadModelSwitchConfig(cwd, agentDir);
  assert.deepEqual(selected, { handoffModel: null, judgeModel: 'anthropic/claude-haiku-5-5', summaryModel: null });
  writeJson(join(projectDir, CONFIG_FILENAME), { version: 1, handoffModel: null, judgeModel: '  anthropic/claude-haiku-5-5  ', summaryModel: null });
  assert.deepEqual(loadModelSwitchConfig(cwd, agentDir), { handoffModel: null, judgeModel: 'anthropic/claude-haiku-5-5', summaryModel: null });
  assert.equal(findConfigPath(cwd, agentDir, '.omp', false), join(agentDir, CONFIG_FILENAME));
});

test('invalid shared configs are fatal with direct errors', t => {
  const root = tempDir(t), agentDir = join(root, 'agent'), cwd = join(root, 'project'), path = join(cwd, '.omp', CONFIG_FILENAME);
  for (const [value, pattern] of [
    ['{', /Unable to read SoL-Pi config/],
    ['[]', /must be a JSON object/],
    [{ version: 1, bogus: true }, /Unknown SoL-Pi config key: bogus/],
    [{ version: 2 }, /version must be 1/],
    [{ version: 1, handoffModel: '' }, /handoffModel must be a non-empty string or null/],
    [{ version: 1, judgeModel: 3 }, /judgeModel must be a non-empty string or null/],
    [{ version: 1, summaryModel: '   ' }, /summaryModel must be a non-empty string or null/],
    [{ version: 1, handoffModel: false }, /handoffModel must be a non-empty string or null/],
  ]) {
    writeJson(path, value);
    assert.throws(() => loadModelSwitchConfig(cwd, agentDir), pattern);
  }
});

test('environment overrides win over config, and resolvers use configured models when given a config', () => {
  const models = [SOL, LUNA, OPUS, HAIKU];
  const ctx = { model: SOL, modelRegistry: { getAvailable: () => models, hasConfiguredAuth: () => true, find: (p, id) => models.find(m => m.provider === p && m.id === id) } };
  const cfg = { handoffModel: `openai/${LUNA.id}`, judgeModel: `anthropic/${HAIKU.id}`, summaryModel: `openai/${LUNA.id}` };
  assert.equal(resolveHandoffModel(ctx, {}, cfg).id, LUNA.id);
  assert.equal(resolveJudgeModel(ctx, {}, cfg).id, HAIKU.id);
  assert.equal(resolveCheapModel(ctx, {}, cfg).id, LUNA.id);
  assert.equal(resolveHandoffModel(ctx, { SOLPI_HANDOFF_MODEL: `anthropic/${HAIKU.id}` }, cfg), null, 'env wins and fails cross-API validation');
  assert.equal(resolveJudgeModel(ctx, { SOLPI_JUDGE_MODEL: `openai/${LUNA.id}` }, cfg).id, LUNA.id);
  assert.equal(selectedOverride({ SOLPI_JUDGE_MODEL: 'env/model' }, 'SOLPI_JUDGE_MODEL', cfg, 'judgeModel').variable, 'SOLPI_JUDGE_MODEL');
  assert.equal(selectedOverride({}, 'SOLPI_JUDGE_MODEL', cfg, 'judgeModel').variable, 'judgeModel');
  assert.equal(overrideFor({ SOLPI_JUDGE_MODEL: 'env/model' }, 'SOLPI_JUDGE_MODEL', cfg, 'judgeModel'), 'env/model');
});

test('configured overrides log once and are noticed only in TUI', async t => {
  const root = tempDir(t), agentDir = join(root, 'agent'), cwd = join(root, 'project');
  writeJson(join(agentDir, CONFIG_FILENAME), { version: 1, handoffModel: 'openai/does-not-exist', judgeModel: `anthropic/${HAIKU.id}` });
  for (const mode of ['tui', 'print']) {
    const h = harness(OPUS, { callCheap: async () => ({ ok: true, text: '{"handoff":false}' }), loadConfig: () => loadModelSwitchConfig(cwd, agentDir) });
    h.ctx.mode = mode; h.ctx.cwd = cwd;
    const find = h.ctx.modelRegistry.find;
    h.ctx.modelRegistry.find = (p, id) => (id === 'does-not-exist' ? null : find(p, id));
    h.c.configure(h.ctx);
    const logs = records(h, 'model-override');
    assert.equal(logs.length, 1);
    assert.equal(logs[0].data.variable, 'handoffModel');
    assert.equal(logs[0].data.model, 'openai/does-not-exist');
    assert.equal(h.notices.length, mode === 'tui' ? 1 : 0);
    h.c.configure(h.ctx);
    assert.equal(records(h, 'model-override').length, 1);
  }
});

test('install loads sol-pi.json and uses its model keys for the hand-off model', async t => {
  const root = tempDir(t), agentDir = join(root, 'agent'), cwd = join(root, 'project');
  writeJson(join(agentDir, CONFIG_FILENAME), { version: 1, actionFusion: true, handoffModel: `openai/${LUNA.id}`, judgeModel: `anthropic/${HAIKU.id}` });
  const h = harness(SOL);
  h.ctx.cwd = cwd;
  h.c = await install(h.pi, async () => ({ getAgentDir: () => agentDir, CONFIG_DIR_NAME: '.omp' }));
  h.c.configure(h.ctx);
  assert.equal(records(h, 'model-override').length, 0);
  h.c.state.want = 'handoff';
  await h.c.switchAtTurnEnd(h.ctx, {});
  assert.equal(h.ctx.model.id, LUNA.id);
});
