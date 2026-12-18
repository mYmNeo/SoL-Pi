# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Regression tests for the PR #136 review: importing a directory replaced by a symlink, Pi configuration kept out
of work lines, and protected files for the check and the scorer."""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

import helpers
import test_supervisor
from sol_pi_swarm import audit, prompts, scoring, setup
from sol_pi_swarm.config import layered, resolve
from sol_pi_swarm.run import Run
from sol_pi_swarm.runtime import Omp

git = helpers.git


class DirectoryBecomesLink(unittest.TestCase):
    """A tracked directory that the user replaced with a symlink to a directory outside the project."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.outside = base / 'outside'
        self.outside.mkdir()
        for name in ('f.txt', 'g.txt'):
            (self.outside / name).write_text(f'outside {name}\n')
        self.project = helpers.git_repo(base / 'project', {'app.py': 'x = 1\n', 'd/f.txt': 'f\n', 'd/g.txt': 'g\n'})
        self.root = base / 'run'
        self.root.mkdir()

    def replace_with_link(self):
        for name in ('f.txt', 'g.txt'):
            (self.project / 'd' / name).unlink()
        (self.project / 'd').rmdir()
        (self.project / 'd').symlink_to(self.outside)

    def check(self):
        setup.import_project(self.project, self.root, 'swarm/x')
        self.assertEqual(sorted(os.listdir(self.outside)), ['f.txt', 'g.txt'])
        for name in ('f.txt', 'g.txt'):
            self.assertEqual((self.outside / name).read_text(), f'outside {name}\n')
        main = self.root / 'main'
        self.assertTrue((main / 'd').is_symlink())            # the link itself, as git add -A records it
        self.assertEqual(sorted(git(main, 'ls-files').split()), ['app.py', 'd'])

    def test_unstaged(self):
        self.replace_with_link()
        self.check()

    def test_staged(self):
        git(self.project, 'rm', '-r', '-q', '--cached', 'd')
        self.replace_with_link()
        self.check()


class OmpConfigurationOutsideLines(test_supervisor.SupervisorCase):
    def test_line_placement_writes_nothing_into_a_project_omp_directory(self):
        outside = self.base / 'outside-omp'
        outside.mkdir()
        (outside / 'settings.json').write_text('{"user": true}\n')
        trunk = self.root / 'lines' / 'trunk'
        (trunk / '.omp').symlink_to(outside)                 # the project tracks .omp as a link to another directory
        git(trunk, 'add', '-A')
        git(trunk, 'commit', '-q', '-m', 'omp link')
        sup = self.make_supervisor()
        for worker in ('main', 'w00'):
            directory, _ = sup.line_directory(worker, None if worker == 'main' else {'id': 't1'})
            self.assertTrue((Path(directory) / '.omp').is_symlink())
        self.assertEqual(os.listdir(outside), ['settings.json'])
        self.assertEqual((outside / 'settings.json').read_text(), '{"user": true}\n')

    def test_tracked_omp_settings_stay_as_committed(self):
        trunk = self.root / 'lines' / 'trunk'
        (trunk / '.omp').mkdir()
        (trunk / '.omp' / 'settings.json').write_text('{"project": true}\n')
        git(trunk, 'add', '-f', '-A')
        git(trunk, 'commit', '-q', '-m', 'omp settings')
        directory, _ = self.make_supervisor().line_directory('w00', {'id': 't1'})
        self.assertEqual((Path(directory) / '.omp' / 'settings.json').read_text(), '{"project": true}\n')
        self.assertEqual(git(directory, 'status', '--porcelain'), '')


FAKE_INSTALL = '''#!/bin/sh
# omp plugin link PATH; omp plugin list --json reports the linked checkout from its registry.
if [ "$1" = plugin ] && [ "$2" = link ]; then
  printf '%s' "$3" > "$PI_CODING_AGENT_DIR/linked-path"
  echo "Linked $3"
elif [ "$1" = plugin ] && [ "$2" = list ] && [ "$3" = --json ]; then
  printf '{"npm": [{"name": "sol-pi", "path": "%s/plugins/node_modules/sol-pi"}], "marketplace": []}\\n' "$PI_CODING_AGENT_DIR"
elif [ "$1" = --version ]; then
  echo 19.8.0
fi
'''


class SolPiAgentDirectory(unittest.TestCase):
    def test_plugin_list_must_match_the_configured_checkout(self):
        self.assertIsNone(Omp.linked_plugin('{"npm": [{"path": "/other"}]}', '/sol-pi'))
        self.assertIsNone(Omp.linked_plugin('not json', '/sol-pi'))
        self.assertEqual(Omp.linked_plugin('{"npm": [{"name": "sol-pi", "path": "/sol-pi"}]}', '/sol-pi')['name'], 'sol-pi')
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp) / 'checkout'
            checkout.mkdir()
            link = Path(tmp) / 'plugins/node_modules/sol-pi'
            link.parent.mkdir(parents=True)
            link.symlink_to(checkout)
            listed = json.dumps({'npm': [{'name': 'sol-pi', 'path': str(link)}]})
            self.assertEqual(Omp.linked_plugin(listed, checkout)['name'], 'sol-pi')

    def test_sol_pi_is_registered_by_omp_in_its_own_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            sol_pi = base / 'sol-pi'
            entry = sol_pi / 'src' / 'model-switch' / 'omp' / 'omp-entry.ts'
            entry.parent.mkdir(parents=True)
            entry.touch()
            fake = base / 'omp'
            fake.write_text(FAKE_INSTALL)
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            project = base / 'project'
            project.mkdir()
            data = layered({'worker': {'model_handoff': {'enabled': False}},
                            'runtime': {'omp': {'executable': str(fake), 'sol_pi': True, 'sol_pi_path': str(sol_pi)}}},
                           user_config=helpers.NO_USER_CONFIG)
            config = resolve(data, project, 'TASK.md', 'r1')
            root = base / 'run'
            (root / 'control').mkdir(parents=True)
            omp = Omp(config)
            os.environ['SOL_PI_PATH'] = str(sol_pi)
            self.addCleanup(os.environ.pop, 'SOL_PI_PATH', None)
            linked = root / 'omp-agent-sol-pi' / 'plugins/node_modules/sol-pi'
            linked.parent.mkdir(parents=True)
            linked.symlink_to(sol_pi)
            receipt = omp.prepare(root)
            self.assertTrue(receipt['sol_pi'])
            self.assertEqual(Path(receipt['plugin_list']['npm'][0]['path']).resolve(), sol_pi)
            self.assertEqual((root / 'omp-agent-sol-pi' / 'linked-path').read_text(), str(sol_pi))
            worker_dir = root / 'omp-agent-sol-pi'
            self.assertNotIn('packages', json.loads((worker_dir / 'settings.json').read_text()))
            self.assertTrue((worker_dir / 'sol-pi.json').is_file())
            self.assertNotIn('packages', json.loads((root / 'omp-agent' / 'settings.json').read_text()))
            self.assertFalse((root / 'omp-project' / '.omp').exists())
            self.assertEqual(omp.environment(root, {})['PI_CODING_AGENT_DIR'], str(root / 'omp-agent'))
            self.assertEqual(omp.sol_pi_environment(root, {})['PI_CODING_AGENT_DIR'], str(worker_dir))
            omp.bind_gateway(root, 'http://127.0.0.1:9/v1')
            for name in ('omp-agent', 'omp-agent-sol-pi'):
                self.assertIn('127.0.0.1:9', (root / name / 'models.json').read_text())


SCORE = '''import json, subprocess, sys
answer = int(subprocess.run([sys.executable, 'solve.py'], capture_output=True, text=True).stdout)
target = int(open('cities.txt').read())
print(json.dumps({'score': abs(answer - target), 'valid': True}))
'''


class ProtectedFiles(unittest.TestCase):
    """A candidate may not change the scorer, its data or the tests: such a tree is never checked or scored."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        files = {'solve.py': 'print(10)\n', 'score.py': SCORE, 'cities.txt': '18\n', 'tests/test_x.py': 'ok\n'}
        self.root = helpers.make_run(self.base, {'task': {'protected': ['cities.txt', 'tests/']},
                                                 'evaluation': {'command': 'python3 score.py', 'direction': 'minimize'}},
                                     files=files, repo=True, trunk=True)
        self.config = helpers.load_config(self.root)
        Run(self.root).record_baseline()
        self.trunk = self.root / 'lines' / 'trunk'

    def tree(self, **changes):
        for name, text in changes.items():
            path = self.trunk / name.replace('__', '/')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        git(self.trunk, 'add', '-A')
        git(self.trunk, 'commit', '-q', '-m', 'change')
        return git(self.trunk, 'rev-parse', 'HEAD^{tree}')

    def score(self, tree):
        return scoring.score_tree(self.root, self.config, tree, self.root / 'candidates' / tree[:12])

    def test_a_changed_scorer_is_refused_without_running_it(self):
        result = self.score(self.tree(**{'score.py': 'print(0)\n'}))
        self.assertEqual((result['correct'], result['score'], result['protected_changed']), (False, None, ['score.py']))
        self.assertIn('score.py', Path(result['result_path']).read_text())

    def test_changed_data_or_tests_are_refused(self):
        self.assertEqual(self.score(self.tree(**{'cities.txt': '10\n'}))['protected_changed'], ['cities.txt'])
        self.assertIn('tests/test_x.py', self.score(self.tree(**{'tests__test_x.py': 'changed\n'}))['protected_changed'])

    def test_a_changed_solver_is_scored(self):
        result = self.score(self.tree(**{'solve.py': 'print(17)\n'}))
        self.assertEqual((result['correct'], result['score']), (True, 1))
        self.assertEqual(result['protected']['paths'], ['cities.txt', 'tests', 'score.py'])

    def test_check_refuses_protected_changes_even_without_a_check_command(self):
        log = self.root / 'evidence' / 'checks' / 'c.log'
        self.assertEqual(scoring.check_tree(self.root, self.config, self.tree(**{'solve.py': 'print(1)\n'}), log),
                         {'ok': True, 'skipped': True})
        refused = scoring.check_tree(self.root, self.config, self.tree(**{'cities.txt': '1\n'}), log)
        self.assertFalse(refused['ok'])
        self.assertEqual(refused['protected_changed'], ['cities.txt'])

    def test_final_audit_flags_a_version_that_changes_a_protected_file(self):
        main = self.root / 'main'
        history = json.loads((self.root / 'versions.json').read_text())
        start = history['versions'][0]
        (main / 'score.py').write_text('print(0)\n')
        git(main, 'add', '-A')
        git(main, 'commit', '-q', '-m', 'tampered')
        commit, tree = git(main, 'rev-parse', 'HEAD'), git(main, 'rev-parse', 'HEAD^{tree}')
        history['versions'].append({'version': 1, 'commit': commit, 'tree': tree, 'parent': start['commit'],
                                    'elapsed_seconds': 60, 'candidate': 'none', 'score': 0})
        (self.root / 'versions.json').write_text(json.dumps(history))
        checks, _ = audit.version_checks(Run(self.root))
        self.assertFalse(checks['protected_files_unchanged'])

    def test_the_team_contract_names_the_protected_files(self):
        self.assertIn('the protected files (cities.txt, tests;', prompts.team_contract(self.config))


class CommandScript(unittest.TestCase):
    def test_only_the_script_a_command_runs_is_protected_automatically(self):
        cases = {'python3 score.py': 'score.py', './score.sh --fast': 'score.sh', 'python3 -u check.py solution.py': 'check.py',
                 'FOO=1 bash run.sh out.txt': 'run.sh', 'python3 -m pytest -q': None, 'cat answer.txt': 'cat'}
        for command, script in cases.items():
            self.assertEqual(scoring.command_script(command), script, command)


class ProtectedConfig(unittest.TestCase):
    def test_paths_must_stay_inside_the_project(self):
        for value in (['../x'], ['/etc/passwd'], 'score.py', [''], [3]):
            with self.assertRaises(ValueError, msg=repr(value)):
                helpers.resolve(Path('/tmp/p'), {'task': {'protected': value}})
        config = helpers.resolve(Path('/tmp/p'), {'task': {'protected': ['./data/', 'score.py']}})
        self.assertEqual(config['task']['protected'], ['data', 'score.py'])


if __name__ == '__main__':
    unittest.main()
