"""Cache behavior tests using isolated local files, without a CAD dependency."""
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import run_stage
from run_stage import StageLockedError, run, run_graph, runtime_manifest


SCRIPT = Path(__file__).with_name("run_stage.py")


class StageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='3d-stage-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / 'stage.json'
        self.source = self.root / 'make.py'
        self.source.write_text(
            "from pathlib import Path\n"
            "p=Path('count.txt')\n"
            "p.write_text(str(int(p.read_text())+1) if p.exists() else '1')\n"
            "Path('part.stl').write_text(Path('params.txt').read_text())\n", encoding='utf-8')
        (self.root / 'params.txt').write_text('20', encoding='utf-8')
        self.checker = self.root / 'check.py'
        self.checker.write_text("from pathlib import Path\nassert Path('part.stl').read_text().isdigit()\n", encoding='utf-8')
        self.spec = {'inputs': ['make.py', 'params.txt', 'check.py'],
                     'outputs': ['part.stl'], 'command': [sys.executable, 'make.py'],
                     'validate': [sys.executable, 'check.py']}
        self.write_spec()

    def write_spec(self):
        self.config.write_text(json.dumps(self.spec), encoding='utf-8')

    def test_reuse_invalidate_and_force(self):
        self.assertEqual(run(self.config)['status'], 'ok')
        self.assertEqual(run(self.config)['status'], 'cached')
        self.assertEqual((self.root / 'count.txt').read_text(), '1')
        (self.root / 'params.txt').write_text('25', encoding='utf-8')
        self.assertEqual(run(self.config)['status'], 'ok')
        self.assertEqual((self.root / 'part.stl').read_text(), '25')
        (self.root / 'part.stl').write_text('tampered', encoding='utf-8')
        self.assertEqual(run(self.config)['status'], 'ok')
        self.source.write_text(self.source.read_text() + '\n# changed\n', encoding='utf-8')
        self.assertEqual(run(self.config)['status'], 'ok')
        self.assertEqual(run(self.config, force=True)['status'], 'ok')
        self.assertEqual((self.root / 'count.txt').read_text(), '5')

    def test_timeout_is_operational_and_validated_before_cache(self):
        run(self.config)
        state_path = self.config.with_suffix('.state.json')
        original_key = json.loads(state_path.read_text())['key']
        self.spec['timeout_seconds'] = 60
        self.write_spec()
        self.assertEqual(run(self.config)['status'], 'cached')
        self.assertEqual(json.loads(state_path.read_text())['key'], original_key)
        self.assertEqual((self.root / 'count.txt').read_text(), '1')
        self.spec['timeout_seconds'] = 0
        self.write_spec()
        with self.assertRaisesRegex(ValueError, 'timeout_seconds'):
            run(self.config)

    def test_runtime_manifest_changes_invalidate_cache(self):
        first = {'python': '3.13.0', 'packages': {'example': '1.0'}}
        second = {'python': '3.13.1', 'packages': {'example': '1.0'}}
        with patch.object(run_stage, 'runtime_manifest', return_value=first):
            self.assertEqual(run(self.config)['status'], 'ok')
        with patch.object(run_stage, 'runtime_manifest', return_value=second):
            self.assertEqual(run(self.config)['status'], 'ok')
        self.assertEqual((self.root / 'count.txt').read_text(), '2')

    def test_dependency_manifest_paths_are_hashed(self):
        profile = self.root / 'printer.json'
        profile.write_text('{"printer":"A1"}', encoding='utf-8')
        self.spec['inputs'] = ['check.py']
        self.spec['dependencies'] = {
            'scripts': ['make.py'],
            'configs': ['params.txt'],
            'printer_profile': 'printer.json',
            'python': platform.python_version(),
        }
        self.write_spec()
        manifest = runtime_manifest(self.spec, self.spec['command'], {})
        self.assertEqual(manifest['python'], platform.python_version())
        self.assertEqual(run(self.config)['status'], 'ok')
        profile.write_text('{"printer":"A1","nozzle":0.4}', encoding='utf-8')
        self.assertEqual(run(self.config)['status'], 'ok')
        self.assertEqual((self.root / 'count.txt').read_text(), '2')

    def test_dependency_graph_runs_only_needed_stages(self):
        (self.root / 'first.py').write_text(
            "from pathlib import Path\n"
            "with Path('order.txt').open('a') as log: log.write('first\\n')\n"
            "Path('first.txt').write_text(Path('params.txt').read_text())\n", encoding='utf-8')
        (self.root / 'second.py').write_text(
            "from pathlib import Path\n"
            "with Path('order.txt').open('a') as log: log.write('second\\n')\n"
            "Path('second.txt').write_text(Path('first.txt').read_text() + '-2')\n", encoding='utf-8')
        first = self.root / 'first.json'
        second = self.root / 'second.json'
        first.write_text(json.dumps({
            'inputs': ['first.py', 'params.txt'], 'outputs': ['first.txt'],
            'command': [sys.executable, 'first.py'],
        }), encoding='utf-8')
        second.write_text(json.dumps({
            'inputs': ['second.py'], 'outputs': ['second.txt'],
            'command': [sys.executable, 'second.py'], 'depends_on': ['first.json'],
        }), encoding='utf-8')
        result = run_graph([second])
        self.assertEqual(result['summary'], {'stages': 2, 'rebuilt': 2, 'cached': 0, 'validated': False})
        self.assertEqual((self.root / 'second.txt').read_text(), '20-2')
        self.assertEqual(run_graph([second])['summary']['cached'], 2)
        (self.root / 'params.txt').write_text('25', encoding='utf-8')
        result = run_graph([second])
        self.assertEqual(result['summary']['rebuilt'], 2)
        self.assertEqual((self.root / 'second.txt').read_text(), '25-2')
        self.assertEqual((self.root / 'order.txt').read_text(), 'first\nsecond\nfirst\nsecond\n')
        compact = subprocess.run(
            [sys.executable, '-X', 'utf8', str(SCRIPT), str(second), '--compact'],
            capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(compact.returncode, 0, compact.stderr)
        payload = json.loads(compact.stdout)
        self.assertEqual(payload['summary']['stages'], 2)
        self.assertEqual(payload['summary']['cached'], 2)
        self.assertEqual(set(payload['artifacts']), {str(self.root / 'first.txt'), str(self.root / 'second.txt')})

    def test_dependency_cycle_is_rejected_before_execution(self):
        first = self.root / 'first.json'
        second = self.root / 'second.json'
        first.write_text(json.dumps({
            'inputs': ['make.py'], 'outputs': ['first.stl'],
            'command': [sys.executable, 'make.py'], 'depends_on': ['second.json'],
        }), encoding='utf-8')
        second.write_text(json.dumps({
            'inputs': ['make.py'], 'outputs': ['second.stl'],
            'command': [sys.executable, 'make.py'], 'depends_on': ['first.json'],
        }), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Dependency cycle'):
            run_graph([first])
        self.assertFalse((self.root / 'first.stl').exists())
        self.assertFalse((self.root / 'second.stl').exists())

    def test_consumer_requires_dependency_path_to_producer(self):
        producer = self.root / 'producer.json'
        consumer = self.root / 'consumer.json'
        producer.write_text(json.dumps({
            'inputs': ['make.py'], 'outputs': ['part.stl'],
            'command': [sys.executable, 'make.py'],
        }), encoding='utf-8')
        consumer.write_text(json.dumps({
            'inputs': ['part.stl'], 'outputs': ['copy.stl'],
            'command': [sys.executable, '-c', "from pathlib import Path; Path('copy.stl').write_bytes(Path('part.stl').read_bytes())"],
        }), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'must depend on producer'):
            run_graph([producer, consumer])
        self.assertFalse((self.root / 'part.stl').exists())
        self.assertFalse((self.root / 'copy.stl').exists())

    def test_transitive_producer_dependency_is_accepted(self):
        (self.root / 'first.py').write_text(
            "from pathlib import Path\nPath('first.txt').write_text('first')\n", encoding='utf-8')
        (self.root / 'second.py').write_text(
            "from pathlib import Path\nPath('second.txt').write_text(Path('first.txt').read_text() + '-second')\n", encoding='utf-8')
        (self.root / 'third.py').write_text(
            "from pathlib import Path\nPath('third.txt').write_text(Path('first.txt').read_text() + Path('second.txt').read_text())\n", encoding='utf-8')
        first = self.root / 'first.json'
        second = self.root / 'second.json'
        third = self.root / 'third.json'
        first.write_text(json.dumps({
            'inputs': ['first.py'], 'outputs': ['first.txt'],
            'command': [sys.executable, 'first.py'],
        }), encoding='utf-8')
        second.write_text(json.dumps({
            'inputs': ['second.py', 'first.txt'], 'outputs': ['second.txt'],
            'command': [sys.executable, 'second.py'], 'depends_on': ['first.json'],
        }), encoding='utf-8')
        third.write_text(json.dumps({
            'inputs': ['third.py', 'first.txt', 'second.txt'], 'outputs': ['third.txt'],
            'command': [sys.executable, 'third.py'], 'depends_on': ['second.json'],
        }), encoding='utf-8')
        result = run_graph([third])
        self.assertEqual(result['summary']['rebuilt'], 3)
        self.assertEqual((self.root / 'third.txt').read_text(), 'firstfirst-second')

    def test_output_cannot_overwrite_stage_control_files(self):
        for output in ('stage.state.json', 'stage.log', 'stage.lock', 'stage.outputs',
                       'stage.outputs/part.stl'):
            with self.subTest(output=output):
                self.spec['outputs'] = [output]
                self.write_spec()
                with self.assertRaisesRegex(ValueError, 'control files'):
                    run(self.config)

    def test_duplicate_output_paths_are_rejected(self):
        self.spec['outputs'] = ['part.stl', './part.stl']
        self.write_spec()
        with self.assertRaisesRegex(ValueError, 'distinct outputs'):
            run(self.config)

    def test_failure_is_never_cached(self):
        run(self.config)
        self.checker.write_text('raise RuntimeError("intentional failure")', encoding='utf-8')
        for _ in range(2):
            with self.assertRaises(subprocess.CalledProcessError):
                run(self.config)
            state = json.loads(self.config.with_suffix('.state.json').read_text())
            self.assertEqual(state['status'], 'failed')
        self.assertEqual((self.root / 'count.txt').read_text(), '3')

    def test_failed_build_restores_previous_and_removes_partial_outputs(self):
        run(self.config)
        self.source.write_text(
            "from pathlib import Path\n"
            "Path('part.stl').write_text('partial')\n"
            "Path('extra.stl').write_text('extra')\n"
            "raise SystemExit(2)\n", encoding='utf-8')
        self.spec['outputs'] = ['part.stl', 'extra.stl']
        self.write_spec()
        with self.assertRaises(subprocess.CalledProcessError):
            run(self.config)
        self.assertEqual((self.root / 'part.stl').read_text(), '20')
        self.assertFalse((self.root / 'extra.stl').exists())
        self.assertFalse(self.config.with_suffix('.outputs').exists())

    def test_concurrent_stage_is_locked_and_interrupted_output_is_recovered(self):
        run(self.config)
        original = self.source.read_text()
        self.source.write_text(
            "from pathlib import Path\nimport time\n"
            "Path('started.txt').write_text('ready')\n"
            "time.sleep(30)\n", encoding='utf-8')
        process_options = {} if os.name == 'nt' else {'start_new_session': True}
        process = subprocess.Popen(
            [sys.executable, '-X', 'utf8', str(SCRIPT), str(self.config)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8',
            **process_options)
        try:
            deadline = time.monotonic() + 5
            while not (self.root / 'started.txt').exists() and process.poll() is None:
                if time.monotonic() >= deadline:
                    self.fail('Stage process did not start')
                time.sleep(0.05)
            self.assertTrue((self.root / 'started.txt').exists())
            self.assertFalse((self.root / 'part.stl').exists())
            with self.assertRaises(StageLockedError):
                run(self.config)
        finally:
            if process.poll() is None:
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                                   capture_output=True, check=False)
                else:
                    os.killpg(process.pid, signal.SIGKILL)
            process.communicate(timeout=5)
            self.source.write_text(original, encoding='utf-8')
        self.assertEqual(run(self.config)['status'], 'ok')
        self.assertEqual((self.root / 'part.stl').read_text(), '20')
        self.assertEqual((self.root / 'count.txt').read_text(), '2')
        self.assertFalse(self.config.with_suffix('.outputs').exists())

    def test_stale_output_and_validator_mutation_are_rejected(self):
        run(self.config)
        original = self.source.read_text()
        self.source.write_text('pass', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Missing or empty output'):
            run(self.config)
        self.assertEqual((self.root / 'part.stl').read_text(), '20')
        self.source.write_text(original, encoding='utf-8')
        self.checker.write_text("from pathlib import Path\nPath('part.stl').write_text('changed')", encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Validator changed'):
            run(self.config)
        self.assertEqual((self.root / 'part.stl').read_text(), '20')

    def test_unchecked_status_and_input_protection(self):
        self.spec.pop('validate')
        self.write_spec()
        self.assertFalse(run(self.config)['validated'])
        self.assertFalse(run(self.config)['validated'])
        self.spec['outputs'] = ['params.txt']
        self.write_spec()
        with self.assertRaisesRegex(ValueError, 'overwrite inputs'):
            run(self.config)
        self.assertEqual((self.root / 'params.txt').read_text(), '20')

    def test_shared_runner_matches_codex_copy_and_reuses_state(self):
        shared = Path.home() / '.local/bin/run_stage.py'
        self.assertTrue(shared.is_file())
        self.assertEqual(hashlib.sha256(SCRIPT.read_bytes()).hexdigest(),
                         hashlib.sha256(shared.read_bytes()).hexdigest())
        local_command = [sys.executable, '-X', 'utf8', str(SCRIPT), str(self.config), '--compact']
        shared_command = [sys.executable, '-X', 'utf8', str(shared), str(self.config), '--compact']
        first = subprocess.run(local_command, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(json.loads(first.stdout)['status'], 'ok')
        second = subprocess.run(shared_command, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(json.loads(second.stdout)['status'], 'cached')
        self.assertEqual((self.root / 'count.txt').read_text(), '1')

    def test_compact_cli_success_cache_and_legacy_json(self):
        command = [sys.executable, '-X', 'utf8', str(SCRIPT), str(self.config), '--compact']
        first = subprocess.run(command, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(first.returncode, 0, first.stderr)
        payload = json.loads(first.stdout)
        self.assertEqual(payload['schema'], '3d-tool-result/v1')
        self.assertEqual(payload['status'], 'ok')
        self.assertEqual(payload['summary']['validated'], True)
        self.assertEqual(payload['artifacts'], [str(self.root / 'part.stl')])
        self.assertTrue(Path(payload['log']).is_file())
        second = subprocess.run(command, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(json.loads(second.stdout)['status'], 'cached')
        legacy = subprocess.run(
            [sys.executable, '-X', 'utf8', str(SCRIPT), str(self.config), '--force'],
            capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(legacy.returncode, 0, legacy.stderr)
        self.assertEqual(set(json.loads(legacy.stdout)), {'status', 'validated', 'seconds', 'log', 'state'})

    def test_compact_failure_does_not_expose_command_arguments(self):
        marker = 'sensitive-command-marker'
        self.spec['command'] = [sys.executable, str(self.source), marker]
        self.write_spec()
        run(self.config)
        self.checker.write_text('raise RuntimeError("intentional failure")', encoding='utf-8')
        self.spec['validate'] = [sys.executable, str(self.checker), marker]
        self.write_spec()
        result = subprocess.run(
            [sys.executable, '-X', 'utf8', str(SCRIPT), str(self.config), '--compact'],
            capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stderr)
        self.assertEqual(payload['schema'], '3d-tool-result/v1')
        self.assertEqual(payload['status'], 'failed')
        self.assertEqual(payload['summary'], {'error_type': 'CalledProcessError'})
        self.assertNotIn(marker, result.stdout + result.stderr)
        self.assertTrue(Path(payload['log']).is_file())
        self.assertNotIn(marker, Path(payload['log']).read_text(encoding='utf-8'))

    def test_timeout_failure_does_not_expose_command_arguments(self):
        marker = 'sensitive-timeout-marker'
        self.spec['command'] = [sys.executable, '-c', 'import time; time.sleep(2)', marker]
        self.spec['timeout_seconds'] = 0.05
        self.spec.pop('validate')
        self.write_spec()
        with self.assertRaises(subprocess.TimeoutExpired):
            run(self.config)
        log = self.config.with_suffix('.log').read_text(encoding='utf-8')
        self.assertIn('Command timed out after 0.05 seconds', log)
        self.assertNotIn(marker, log)
        self.assertFalse((self.root / 'part.stl').exists())


if __name__ == '__main__':
    unittest.main()
