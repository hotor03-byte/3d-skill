"""Run declared local build stages; reuse unchanged successful outputs."""
import argparse
from contextlib import contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time


OPERATIONAL_KEYS = {"timeout_seconds"}


class StageLockedError(RuntimeError):
    pass


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def file_hashes(paths):
    return {str(p): digest(p) for p in paths}


def save(path, value):
    temporary = path.with_name(path.name + f'.{os.getpid()}.tmp')
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def argv(value):
    if not isinstance(value, list) or not value or not all(isinstance(s, str) for s in value):
        raise ValueError('Commands must be nonempty arrays of strings')
    return value


def safe_error_message(error: BaseException) -> str:
    if isinstance(error, subprocess.CalledProcessError):
        return f'Command failed with exit code {error.returncode}'
    if isinstance(error, subprocess.TimeoutExpired):
        return f'Command timed out after {error.timeout} seconds'
    return str(error)


def _remove_output(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _atomic_copy(source: Path, destination: Path) -> None:
    descriptor, raw = tempfile.mkstemp(
        prefix='.' + destination.name + '.', suffix='.tmp', dir=destination.parent)
    os.close(descriptor)
    temporary = Path(raw)
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def _transaction_root(config: Path) -> Path:
    return config.with_suffix('.outputs')


def _load_transaction(config: Path) -> tuple[Path, dict]:
    root = _transaction_root(config)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('Invalid output transaction directory: ' + str(root))
    manifest_path = root / 'manifest.json'
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError('Unreadable output transaction manifest: ' + str(manifest_path)) from error
    if manifest.get('schema') != 1 or manifest.get('phase') not in {'preparing', 'running', 'completed'}:
        raise ValueError('Invalid output transaction manifest: ' + str(manifest_path))
    if not isinstance(manifest.get('outputs'), list):
        raise ValueError('Invalid output transaction outputs: ' + str(manifest_path))
    for item in manifest['outputs']:
        if not isinstance(item, dict) or not isinstance(item.get('path'), str):
            raise ValueError('Invalid output transaction entry: ' + str(manifest_path))
        backup = item.get('backup')
        if backup is not None and (not isinstance(backup, str) or Path(backup).name != backup):
            raise ValueError('Invalid output transaction backup: ' + str(manifest_path))
    return root, manifest


def _restore_transaction(config: Path, manifest: dict) -> None:
    root = _transaction_root(config)
    for item in manifest['outputs']:
        output = Path(item['path'])
        backup_name = item.get('backup')
        if backup_name is None:
            if manifest['phase'] == 'running':
                _remove_output(output)
            continue
        backup = root / backup_name
        if not backup.is_file():
            if manifest['phase'] == 'preparing' and output.exists():
                continue
            raise ValueError('Output transaction backup is missing: ' + str(backup))
        output.parent.mkdir(parents=True, exist_ok=True)
        _atomic_copy(backup, output)


def _recover_output_transaction(config: Path) -> None:
    root = _transaction_root(config)
    if not root.exists() and not root.is_symlink():
        return
    root, manifest = _load_transaction(config)
    if manifest['phase'] != 'completed':
        _restore_transaction(config, manifest)
    try:
        shutil.rmtree(root)
    except FileNotFoundError:
        pass


def _cleanup_transaction(root: Path) -> None:
    try:
        shutil.rmtree(root)
    except FileNotFoundError:
        pass
    except OSError:
        pass


@contextmanager
def _output_transaction(outputs: list[Path], config: Path):
    _recover_output_transaction(config)
    for output in outputs:
        if (output.exists() or output.is_symlink()) and not output.is_file():
            raise ValueError('Existing output is not a file: ' + str(output))
    root = _transaction_root(config)
    root.mkdir()
    manifest_path = root / 'manifest.json'
    manifest = {
        'schema': 1,
        'phase': 'preparing',
        'outputs': [
            {
                'path': str(output),
                'backup': f'{index}.previous' if output.exists() or output.is_symlink() else None,
            }
            for index, output in enumerate(outputs)
        ],
    }
    try:
        save(manifest_path, manifest)
        for item in manifest['outputs']:
            if item['backup'] is not None:
                _atomic_copy(Path(item['path']), root / item['backup'])
        manifest['phase'] = 'running'
        save(manifest_path, manifest)
        for item in manifest['outputs']:
            if item['backup'] is not None:
                _remove_output(Path(item['path']))
    except BaseException:
        if manifest['phase'] == 'running':
            _restore_transaction(config, manifest)
        _cleanup_transaction(root)
        raise
    try:
        yield
        for output in outputs:
            _atomic_copy(output, output)
        manifest['phase'] = 'completed'
        save(manifest_path, manifest)
    except BaseException:
        try:
            _restore_transaction(config, manifest)
        except BaseException as error:
            raise RuntimeError('Output rollback failed; transaction preserved at ' + str(root)) from error
        _cleanup_transaction(root)
        raise
    _cleanup_transaction(root)


@contextmanager
def _stage_lock(config: Path):
    lock_path = config.with_suffix('.lock')
    with lock_path.open('a+b') as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b'\0')
            handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise StageLockedError('Stage is already running: ' + str(config)) from None
            raise
        try:
            yield
        finally:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _unique_paths(cwd: Path, values, field: str) -> list[Path]:
    if not isinstance(values, list) or not all(isinstance(value, str) and value for value in values):
        raise ValueError(field + ' must be an array of nonempty paths')
    return list(dict.fromkeys((cwd / value).resolve() for value in values))


def _dependency_paths(spec: dict, cwd: Path) -> list[Path]:
    dependencies = spec.get('dependencies', {})
    if not isinstance(dependencies, dict):
        raise ValueError('dependencies must be an object')
    paths = []
    for field in ('scripts', 'configs'):
        paths.extend(_unique_paths(cwd, dependencies.get(field, []), 'dependencies.' + field))
    profile = dependencies.get('printer_profile')
    if profile is not None:
        if isinstance(profile, str) and profile:
            paths.append((cwd / profile).resolve())
        else:
            raise ValueError('dependencies.printer_profile must be a nonempty path')
    return list(dict.fromkeys(paths))


def runtime_manifest(spec: dict, command: list[str], env: dict) -> dict:
    dependencies = spec.get('dependencies', {})
    requested_python = dependencies.get('python')
    packages = dependencies.get('packages', {})
    if not isinstance(packages, dict) or not all(
            isinstance(name, str) and name and isinstance(version, str) and version
            for name, version in packages.items()):
        raise ValueError('dependencies.packages must map package names to versions')
    if requested_python is not None and (not isinstance(requested_python, str) or not requested_python):
        raise ValueError('dependencies.python must be a nonempty version prefix')
    if requested_python is None and not packages:
        return {'python': platform.python_version(), 'packages': {}}
    executable = dependencies.get('python_executable')
    if executable is not None and (not isinstance(executable, str) or not executable):
        raise ValueError('dependencies.python_executable must be a nonempty path or command')
    if not executable:
        candidate = shutil.which(command[0], path=env.get('PATH'))
        if candidate and 'python' in Path(candidate).name.lower():
            executable = candidate
        else:
            executable = sys.executable
    code = (
        'import importlib.metadata as metadata,json,platform;'
        'print(json.dumps({"python":platform.python_version(),"packages":{'
        + ','.join(json.dumps(name) + ':metadata.version(' + json.dumps(name) + ')' for name in sorted(packages))
        + '}}))'
    )
    completed = subprocess.run([executable, '-c', code], capture_output=True, text=True,
                               encoding='utf-8', errors='replace', check=True, timeout=30, env=env)
    manifest = json.loads(completed.stdout)
    actual_python = manifest['python']
    actual_packages = manifest['packages']
    if requested_python and not actual_python.startswith(requested_python):
        raise ValueError('Python version does not match dependencies.python')
    for name, expected in packages.items():
        if expected != '*' and actual_packages.get(name) != expected:
            raise ValueError('Package version does not match dependencies.packages: ' + name)
    return {'python': actual_python, 'packages': actual_packages}


def _stage_paths(spec: dict, cwd: Path) -> tuple[list[Path], list[Path]]:
    declared_inputs = _unique_paths(cwd, spec['inputs'], 'inputs')
    inputs = list(dict.fromkeys(declared_inputs + _dependency_paths(spec, cwd)))
    outputs = _unique_paths(cwd, spec['outputs'], 'outputs')
    if not inputs or not outputs or len(outputs) != len(spec['outputs']):
        raise ValueError('Declare inputs and distinct outputs')
    return inputs, outputs


def run(config, force=False, dependency_hashes=None):
    config = Path(config).resolve()
    with _stage_lock(config):
        return _run_locked(config, force, dependency_hashes)


def _run_locked(config: Path, force=False, dependency_hashes=None):
    spec = json.loads(config.read_text(encoding='utf-8-sig'))
    cwd = (config.parent / spec.get('cwd', '.')).resolve()
    state_path = config.with_suffix('.state.json')
    log_path = config.with_suffix('.log')
    inputs, outputs = _stage_paths(spec, cwd)
    transaction_root = config.with_suffix('.outputs')
    reserved = {config, state_path, log_path, config.with_suffix('.lock'),
                transaction_root, Path(__file__).resolve()}
    if set(outputs) & (set(inputs) | reserved) or any(transaction_root in output.parents for output in outputs):
        raise ValueError('Outputs must not overwrite inputs or stage control files')
    command = argv(spec['command'])
    validate = argv(spec['validate']) if spec.get('validate') is not None else None
    env = os.environ.copy()
    env.update(spec.get('env', {}))
    timeout = float(spec.get('timeout_seconds', 1800))
    if timeout <= 0:
        raise ValueError('timeout_seconds must be positive')
    before = file_hashes(inputs)
    runtime = runtime_manifest(spec, command, env)
    semantic_spec = {key: value for key, value in spec.items() if key not in OPERATIONAL_KEYS}
    key = hashlib.sha256(json.dumps(
        [semantic_spec, str(cwd), before, runtime, digest(Path(__file__)), dependency_hashes or {}],
        sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()
    previous = {}
    if state_path.exists():
        try:
            previous = json.loads(state_path.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            pass
    if not force and previous.get('status') == 'ok' and previous.get('key') == key:
        if all(p.is_file() and p.stat().st_size for p in outputs):
            if previous.get('outputs') == file_hashes(outputs):
                return {'status': 'cached', 'validated': bool(validate), 'state': str(state_path)}
    save(state_path, {'status': 'running', 'key': key, 'validated': False})
    started = time.monotonic()
    try:
        with _output_transaction(outputs, config):
            with log_path.open('w', encoding='utf-8') as log:
                subprocess.run(command, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
                               check=True, timeout=timeout, shell=False)
                for p in outputs:
                    if not p.is_file() or not p.stat().st_size:
                        raise ValueError('Missing or empty output: ' + str(p))
                hashes = file_hashes(outputs)
                if validate:
                    subprocess.run(validate, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
                                   check=True, timeout=timeout, shell=False)
                    if hashes != file_hashes(outputs):
                        raise ValueError('Validator changed outputs; use a separate build stage')
                if before != file_hashes(inputs):
                    raise ValueError('Inputs changed during execution; rebuild with stable inputs')
        result = {'status': 'ok', 'key': key, 'validated': bool(validate),
                  'outputs': hashes, 'seconds': round(time.monotonic() - started, 2),
                  'log': str(log_path)}
        save(state_path, result)
        return {k: v for k, v in result.items() if k not in ('key', 'outputs')} | {'state': str(state_path)}
    except Exception as error:
        # Do not print command arguments or inherited environment to the conversation.
        save(state_path, {'status': 'failed', 'validated': False,
                          'error_type': type(error).__name__, 'log': str(log_path)})
        with log_path.open('a', encoding='utf-8') as log:
            log.write('\n' + safe_error_message(error) + '\n')
        raise


def _load_graph(configs: list[Path]) -> tuple[list[Path], dict[Path, dict]]:
    ordered = []
    specs = {}
    visiting = []
    visited = set()

    def visit(config: Path):
        config = config.resolve()
        if config in visiting:
            start = visiting.index(config)
            cycle = visiting[start:] + [config]
            raise ValueError('Dependency cycle: ' + ' -> '.join(str(path) for path in cycle))
        if config in visited:
            return
        spec = json.loads(config.read_text(encoding='utf-8-sig'))
        dependencies = spec.get('depends_on', [])
        if not isinstance(dependencies, list) or not all(
                isinstance(value, str) and value for value in dependencies):
            raise ValueError('depends_on must be an array of stage config paths')
        specs[config] = spec
        visiting.append(config)
        for value in dependencies:
            visit(config.parent / value)
        visiting.pop()
        visited.add(config)
        ordered.append(config)

    for config in configs:
        visit(Path(config))
    records = {}
    control_owners = {}
    output_owners = {}
    reserved = {Path(__file__).resolve()}
    for config in ordered:
        spec = specs[config]
        cwd = (config.parent / spec.get('cwd', '.')).resolve()
        inputs, outputs = _stage_paths(spec, cwd)
        if set(inputs) & set(outputs):
            raise ValueError('Stage output must not overwrite its input: ' + str(config))
        controls = {config, config.with_suffix('.state.json'), config.with_suffix('.log'),
                    config.with_suffix('.lock'), config.with_suffix('.outputs')}
        for control in controls:
            if control in control_owners and control_owners[control] != config:
                raise ValueError('Stage control path is shared: ' + str(control))
            control_owners[control] = config
        records[config] = (inputs, outputs)
        for output in outputs:
            if output in output_owners and output_owners[output] != config:
                raise ValueError('Output is declared by multiple stages: ' + str(output))
            output_owners[output] = config
    transaction_roots = {config.with_suffix('.outputs') for config in ordered}
    for output in output_owners:
        if (output in control_owners or output in reserved
                or any(root in output.parents for root in transaction_roots)):
            raise ValueError('Output must not overwrite a stage control file: ' + str(output))
    ancestors = {}
    for config in ordered:
        dependencies = {(config.parent / value).resolve()
                        for value in specs[config].get('depends_on', [])}
        ancestors[config] = set(dependencies)
        for dependency in dependencies:
            ancestors[config].update(ancestors[dependency])
    for consumer, (inputs, _) in records.items():
        for input_path in inputs:
            producer = output_owners.get(input_path)
            if producer is not None and producer != consumer and producer not in ancestors[consumer]:
                raise ValueError(f'Consumer {consumer} must depend on producer {producer} '
                                 f'for input {input_path}')
    return ordered, specs


def _state_output_hashes(config: Path) -> dict:
    state_path = config.with_suffix('.state.json')
    state = json.loads(state_path.read_text(encoding='utf-8'))
    if state.get('status') != 'ok' or not isinstance(state.get('outputs'), dict):
        raise ValueError('Dependency did not produce a successful state: ' + str(config))
    return state['outputs']


def run_graph(configs, force=False):
    roots = [Path(config).resolve() for config in configs]
    ordered, specs = _load_graph(roots)
    if len(ordered) == 1:
        return run(ordered[0], force=force)
    started = time.monotonic()
    results = []
    for config in ordered:
        dependencies = [(config.parent / value).resolve() for value in specs[config].get('depends_on', [])]
        dependency_hashes = {str(path): _state_output_hashes(path) for path in dependencies}
        try:
            result = run(config, force=force, dependency_hashes=dependency_hashes)
        except Exception as error:
            error.stage_config = str(config)
            raise
        results.append({'config': str(config), **result})
    artifacts = sorted({artifact for result in results for artifact in stage_artifacts(Path(result['config']))})
    rebuilt = sum(result['status'] == 'ok' for result in results)
    cached = sum(result['status'] == 'cached' for result in results)
    return {'status': 'ok', 'stages': results, 'artifacts': artifacts,
            'summary': {'stages': len(results), 'rebuilt': rebuilt, 'cached': cached,
                        'validated': all(result['validated'] for result in results)},
            'metrics': {'seconds': round(time.monotonic() - started, 2)},
            'state': str(roots[0].with_suffix('.state.json'))}


def stage_artifacts(config: Path) -> list[str]:
    state_path = config.with_suffix('.state.json')
    try:
        state = json.loads(state_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    outputs = state.get('outputs', {})
    return list(outputs) if isinstance(outputs, dict) else []


def compact_payload(status: str, summary: dict, artifacts: list[str], metrics: dict,
                    log: str | None, configs=()) -> dict:
    config_hashes = [digest(Path(path)) for path in configs if Path(path).is_file()]
    input_hash = hashlib.sha256("".join(config_hashes).encode("ascii")).hexdigest() if config_hashes else None
    return {'evidence_level': 'PROVEN' if status in {'ok', 'ran', 'cached'} else 'HEURISTIC',
            'input_sha256': input_hash, 'tool_version': 'sha256:' + digest(Path(__file__)),
            'environment': {'python': sys.version.split()[0]}, 'assumptions': [],
            'physical_verification': 'pending',
            'schema': '3d-tool-result/v1' , 'tool': 'run_stage', 'status': status,
            'summary': summary, 'artifacts': artifacts, 'metrics': metrics, 'log': log}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('configs', nargs='+')
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--compact', action='store_true', help='emit 3d-tool-result/v1')
    args = parser.parse_args()
    config = Path(args.configs[0]).resolve()
    try:
        result = run_graph(args.configs, args.force)
        if args.compact:
            if 'stages' in result:
                payload = compact_payload(
                    result['status'], result['summary'], result['artifacts'], result['metrics'],
                    str(config.with_suffix('.log')), args.configs)
            else:
                payload = compact_payload(
                    result['status'], {'validated': result['validated']}, stage_artifacts(config),
                    {'seconds': result.get('seconds'), 'state': result['state']},
                    result.get('log') or str(config.with_suffix('.log')), args.configs)
            print(json.dumps(payload, ensure_ascii=False, separators=(',', ':')))
        else:
            print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        failed_config = Path(getattr(error, 'stage_config', config))
        error_log = failed_config.with_suffix('.log')
        try:
            with error_log.open('a', encoding='utf-8') as log:
                log.write('\n' + type(error).__name__ + ': ' + safe_error_message(error) + '\n')
        except OSError:
            error_log = None
        if args.compact:
            payload = compact_payload('failed', {'error_type': type(error).__name__}, [], {},
                                      str(error_log) if error_log else None)
            print(json.dumps(payload, ensure_ascii=False, separators=(',', ':')), file=sys.stderr)
        else:
            print(json.dumps({'status': 'failed', 'error_type': type(error).__name__,
                              'log': str(error_log) if error_log else None}))
        sys.exit(1)
