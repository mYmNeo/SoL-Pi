# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""oh-my-pi runtime adapter, through its public CLI, settings files and extension API only.

oh-my-pi itself is never patched. The coordinator runs with two small extensions shipped here
(omp_extensions/): coordinator-audit.ts records which model, effort and policy each request used,
and coordinator-shell.mjs bounds its shell. Workers run omp with SoL-Pi v1 and Model Switch when enabled.
"""
import json
import os
import subprocess
from pathlib import Path

from ..util import write_json
from .base import TOKEN_ENV, Runtime, records

EXTENSIONS = Path(__file__).with_name('omp_extensions')
COORDINATOR_TOOLS = ['read', 'bash', 'edit', 'write']
# PI_CODING_AGENT_DIR is omp's supported agent-directory override. Keep all host state in the run,
# never in a work line's .omp directory or in the user's own configuration.
AGENT_DIR = 'omp-agent'
SOL_PI_AGENT_DIR = 'omp-agent-sol-pi'


def provider_name(model):
    """omp provider entry for a model: one per (provider, API), e.g. openai-responses, anthropic-messages."""
    return model['provider'] + ('-messages' if model['api'] == 'anthropic-messages' else '-responses')


def omp_model(model):
    entry = {'id': model['id'], 'name': model.get('name', model['key']), 'reasoning': bool(model.get('reasoning', True)),
             'input': model.get('input', ['text']), 'contextWindow': model['context_window'], 'maxTokens': model['max_output_tokens']}
    price = model.get('price')
    if price:
        cost = {'input': price['input'], 'output': price['output'], 'cacheRead': price.get('cache_read', 0), 'cacheWrite': price.get('cache_write', 0)}
        tiers = [{'inputTokensAbove': t['input_tokens_above'], 'input': t.get('input', price['input']), 'output': t.get('output', price['output']),
                  'cacheRead': t.get('cache_read', cost['cacheRead']), 'cacheWrite': t.get('cache_write', cost['cacheWrite'])}
                 for t in model.get('price_tiers', [])]
        if tiers:
            cost['tiers'] = tiers
        entry['cost'] = cost
    if model.get('thinking_levels'):
        entry['thinkingLevelMap'] = {k: (None if v is False else v) for k, v in model['thinking_levels'].items()}
    if model.get('compat'):
        entry['compat'] = model['compat']
    return entry


class Omp(Runtime):
    name = 'omp'

    @property
    def executable(self):
        return self.config['runtimes']['omp']['executable']

    @property
    def sol_pi(self):
        settings = self.config['runtimes']['omp']
        return settings['sol_pi'] and bool(settings.get('sol_pi_path'))

    @property
    def sol_pi_path(self):
        return self.config['runtimes']['omp'].get('sol_pi_path')

    @property
    def model_switch_entry(self):
        if not self.sol_pi:
            return None
        entry = Path(self.sol_pi_path) / 'src' / 'model-switch' / 'omp' / 'omp-entry.ts'
        if not entry.is_file():
            raise RuntimeError(f'SoL-Pi Model Switch entrypoint is missing: {entry}')
        return entry

    def version(self):
        try:
            return subprocess.run([self.executable, '--version'], capture_output=True, text=True, timeout=30).stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            return None

    def sol_pi_commit(self):
        if not self.sol_pi:
            return None
        result = subprocess.run(['git', '-C', self.sol_pi_path, 'rev-parse', 'HEAD'], capture_output=True, text=True, timeout=30)
        return result.stdout.strip() or None

    # Setup ------------------------------------------------------------------------------------

    def models_file(self, base_urls=None):
        """omp-agent/models.json for every model an actor of this run may call."""
        config = self.config
        keys = {config['worker']['model'], config['reducer']['model'], *config['team']['task_models']}
        if config['worker'].get('model_handoff'):
            keys.add(config['worker']['model_handoff']['to'])
            if config['worker']['model_handoff'].get('upgrade_to'):
                keys.add(config['worker']['model_handoff']['upgrade_to'])
        if config['coordinator']['runtime'] == 'omp':
            keys.add(config['coordinator']['model'])
        providers = {}
        for key in sorted(keys):
            model = config['models'][key]
            name = provider_name(model)
            if name not in providers:
                messages = model['api'] == 'anthropic-messages'
                base = (base_urls or {}).get('gateway') or config['providers'][model['provider']]['base_url']
                providers[name] = {'baseUrl': base.removesuffix('/v1') if messages else base, 'api': model['api'],
                                   'apiKey': '$' + TOKEN_ENV, 'authHeader': True, 'models': []}
            providers[name]['models'].append(omp_model(model))
        return {'providers': providers}

    def sol_pi_settings(self):
        reducer = self.config['models'][self.config['reducer']['model']]
        return {'version': 1, 'actionFusion': True, 'observationPack': True, 'evidencePreservingReducer': True,
                'evidencePreservingReducerProvider': provider_name(reducer), 'evidencePreservingReducerModel': reducer['id'],
                'onlineContextCompact': True, 'cacheWriteReadRatio': 12.5}

    def prepare_agent_dir(self, root, name=AGENT_DIR):
        """An omp configuration directory of this run: legacy settings and model definitions."""
        agent_dir = Path(root) / name
        write_json(agent_dir / 'settings.json', {'quietStartup': True, 'transport': 'sse',
                                                 'defaultTools': ['read', 'bash', 'edit', 'write']})
        write_json(agent_dir / 'models.json', self.models_file())
        write_json(agent_dir / 'models-store.json', {})
        return agent_dir

    @staticmethod
    def linked_plugin(listed, path):
        """The plugin-list record for this exact checkout, or None. Never trust console formatting."""
        try:
            plugins = json.loads(listed).get('npm', [])
        except (AttributeError, ValueError):
            return None
        expected = Path(path).resolve()
        for plugin in plugins:
            try:
                if Path(plugin.get('path', '')).resolve().samefile(expected):
                    return plugin
            except FileNotFoundError:
                # A plugin-list symlink may point at this checkout; resolve it explicitly.
                if Path(plugin.get('path', '')).resolve() == expected:
                    return plugin
            except (OSError, RuntimeError):
                continue
        return None

    def prepare(self, root):
        root = Path(root)
        self.prepare_agent_dir(root)
        receipt = {'sol_pi': False}
        if self.sol_pi:
            agent_dir = self.prepare_agent_dir(root, SOL_PI_AGENT_DIR)
            env = self.sol_pi_environment(root, self.environment(root, dict(os.environ)))
            path = self.sol_pi_path
            self.model_switch_entry
            project = root / 'omp-project'
            project.mkdir(exist_ok=True)
            result = subprocess.run([self.executable, 'plugin', 'link', path], cwd=project, env=env,
                                    capture_output=True, text=True, timeout=180)
            if result.returncode:
                raise RuntimeError('omp plugin link of SoL-Pi failed: ' + (result.stderr or result.stdout)[-600:])
            listed = subprocess.run([self.executable, 'plugin', 'list', '--json'], cwd=project, env=env,
                                    capture_output=True, text=True, timeout=60)
            if listed.returncode or self.linked_plugin(listed.stdout, path) is None:
                raise RuntimeError('omp plugin list --json does not show this SoL-Pi checkout after linking')
            write_json(agent_dir / 'sol-pi.json', self.sol_pi_settings())
            receipt = {'sol_pi': True, 'path': path, 'commit': self.sol_pi_commit(), 'plugin_list': json.loads(listed.stdout)}
            checker = Path(path) / 'scripts' / 'check-sol-pi-config.mjs'
            if checker.is_file():
                check = subprocess.run(['node', str(checker), '--config', str(agent_dir / 'sol-pi.json'), '--require-all-enabled'],
                                       capture_output=True, text=True, timeout=60)
                if check.returncode:
                    raise RuntimeError('SoL-Pi rejected its configuration: ' + (check.stderr or check.stdout)[-600:])
                receipt['configuration_check'] = 'passed'
        write_json(root / 'control' / 'omp-project.json', receipt)
        return receipt

    def bind_gateway(self, root, url):
        for name in (AGENT_DIR, SOL_PI_AGENT_DIR):
            if (Path(root) / name).is_dir():
                write_json(Path(root) / name / 'models.json', self.models_file({'gateway': url}))

    def environment(self, root, env):
        env = dict(env)
        env.update(PI_CODING_AGENT_DIR=str(Path(root) / AGENT_DIR), PI_TELEMETRY='0')
        return env

    def sol_pi_environment(self, root, env):
        """The environment of an actor that loads SoL-Pi (workers, and the agent of single mode)."""
        if self.sol_pi:
            env = dict(env, PI_CODING_AGENT_DIR=str(Path(root) / SOL_PI_AGENT_DIR))
        return env

    # Turns ------------------------------------------------------------------------------------

    def _model(self, key):
        model = self.config['models'][key]
        return provider_name(model), model['id']

    def skill_args(self, root):
        skills = self.config['task'].get('skills', [])
        names = ','.join(Path(skill).name for skill in skills)
        return ['--skills', names] if names else ['--no-skills']

    def model_switch_args(self):
        entry = self.model_switch_entry
        return ['--extension', str(entry)] if entry else []

    def coordinator_command(self, root, session, prompt, resume_id=None):
        root = Path(root)
        provider, model = self._model(self.config['coordinator']['model'])
        args = [self.executable, '--offline', '--auto-approve', '--provider', provider, '--model', model,
                '--thinking', self.config['coordinator']['thinking'],
                '--no-extensions', '--extension', str(root / 'harness' / 'sol_pi_swarm' / 'runtime' / 'omp_extensions' / 'coordinator-audit.ts'),
                *self.skill_args(root), '--no-context-files',
                '--tools', ','.join(COORDINATOR_TOOLS), '--append-system-prompt', str(root / 'control' / 'coordinator-policy.md'),
                '--session', str(session), '--mode', 'json', '--print']
        return args, prompt

    def single_command(self, root, session, prompt):
        """Single mode: one agent that works like a worker (SoL-Pi included) and holds the controller."""
        root = Path(root)
        provider, model = self._model(self.config['coordinator']['model'])
        args = [self.executable, '--offline', '--auto-approve', '--provider', provider, '--model', model,
                '--thinking', self.config['coordinator']['thinking'], *self.model_switch_args(), *self.skill_args(root), '--no-context-files',
                '--append-system-prompt', str(root / 'control' / 'coordinator-policy.md'),
                '--session', str(session), '--mode', 'json', '--print']
        return args, prompt

    def worker_command(self, root, session, prompt, model, thinking, tools=None):
        provider, model_id = self._model(model)
        extensions = Path(root) / 'harness' / 'sol_pi_swarm' / 'runtime' / 'omp_extensions'
        handoff = ['--extension', str(extensions / 'worker-handoff.mjs')] if self.config['worker'].get('model_handoff') else []
        inbox = ['--extension', str(extensions / 'worker-inbox.mjs')] if self.config['team'].get('push_updates', True) else []
        return [self.executable, '--offline', '--auto-approve', '--provider', provider, '--model', model_id, '--thinking', thinking,
                *self.model_switch_args(), *handoff, *inbox, *self.skill_args(root), '--no-context-files', '--session', str(session),
                *(['--tools', ','.join(tools)] if tools else []), '--mode', 'json', '--print', prompt]

    def probe_command(self, root, session, model, thinking, prompt):
        provider, model_id = self._model(model)
        return [self.executable, '--offline', '--auto-approve', '--provider', provider, '--model', model_id, '--thinking', thinking,
                '--no-skills', '--no-context-files', '--no-tools', '--no-extensions',
                '--session', str(session), '--mode', 'json', '--print', prompt]

    # Event stream -----------------------------------------------------------------------------

    @staticmethod
    def _assistant(row):
        message = row.get('message', {})
        return message if row.get('type') == 'message_end' and message.get('role') == 'assistant' else None

    def classify(self, row):
        message = self._assistant(row)
        if message is None:
            return None
        if message.get('stopReason') == 'error':
            return 'failure'
        if message.get('stopReason') in ('toolUse', 'stop', 'length'):
            return 'success'
        return None

    def error_text(self, row):
        message = self._assistant(row) or {}
        return str(message.get('errorMessage') or '')

    def marker(self, line):
        kind = line[:48]
        if kind.startswith(b'{"type":"tool_execution_start"'):
            return 'tool_start'
        if kind.startswith(b'{"type":"tool_execution_end"'):
            return 'tool_end'
        if kind.startswith(b'{"type":"compaction_start"'):
            return 'compaction_start'
        if kind.startswith(b'{"type":"compaction_end"'):
            return 'compaction_end'
        return None

    def terminal_error(self, log):
        last = None
        for row in records(log):
            message = self._assistant(row)
            if message is not None:
                last = message.get('errorMessage', 'Model returned an error') if message.get('stopReason') == 'error' else None
        return last

    def had_success(self, log):
        return any(self.classify(row) == 'success' for row in records(log))

    @staticmethod
    def final_answer(log):
        messages = [r['message'] for r in records(log) if r.get('type') == 'message_end' and r.get('message', {}).get('role') == 'assistant']
        last = messages[-1] if messages else {}
        text = ''.join(c.get('text', '') for c in last.get('content', []) if c.get('type') == 'text')
        return last, text

    @staticmethod
    def session_audit(path):
        """Models, thinking levels and coordinator receipts recorded in an omp session file."""
        rows = records(path)
        return {'session_ids': [r['id'] for r in rows if r.get('type') == 'session'],
                'models': sorted({r['message'].get('model') for r in rows if r.get('type') == 'message' and r.get('message', {}).get('role') == 'assistant'} - {None}),
                'efforts': sorted({r.get('thinkingLevel') for r in rows if r.get('type') == 'thinking_level_change'} - {None}),
                'requests': [r.get('data', {}) for r in rows if r.get('customType') == 'swarm-coordinator-request-v1'],
                'shell_receipts': [r.get('data', {}) for r in rows if r.get('customType') == 'swarm-coordinator-shell-v1'],
                'compactions': sum(r.get('type') == 'compaction' for r in rows)}


def models_json(config, url=None):
    return json.dumps(Omp(config).models_file({'gateway': url} if url else None), indent=2)
