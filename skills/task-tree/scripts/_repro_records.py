"""Successful receipts and reviewed records, including their validity against disk."""
from __future__ import annotations

import hashlib
import json
import sys

from _repro import is_glob, step_errors
from _repro_evidence import (
    Change, HashCache, dependency_state, node_state, spec_hash, state_nodes, unread, unread_phrase,
)
from _repro_layout import absolute
from _repro_store import (
    RECORD_LOCK, ReproStateError, atomic_json, read_json, read_run_record, spec_node_id,
)

LEDGER = 'repro-acceptance'  # at the project root; `paths.acceptance_dir` is where the records are
LEGACY_LEDGER = 'repro-acceptance.json'


def identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


_WARNED = set()


def _warn(message):
    if message not in _WARNED:
        _WARNED.add(message)
        print(f'warning: {message}', file=sys.stderr)


def _normalize(record):
    """The in-memory record from either committed shape; None when it cannot be trusted."""
    if (not isinstance(record, dict)
            or record.get('id') != identity({k: v for k, v in record.items() if k != 'id'})
            or record.get('basis') != 'reviewed'
            or not isinstance(record.get('reason'), str)
            or not isinstance(record.get('reviews'), dict)
            or not isinstance(record.get('boundary_inputs'), list)
            or not isinstance(record.get('state'), dict)
            or not all(isinstance(record['state'].get(key), dict) for key in ('deps', 'products'))):
        return None
    if 'baseline' in record:  # written before the reshape: bound the whole lock entry
        lock = record['baseline'].get('lock') if isinstance(record['baseline'], dict) else None
        lock = identity(lock) if lock else None
    else:
        lock = record.get('lock')
    if lock is not None and not isinstance(lock, str):
        return None
    state = record['state']
    return {'basis': 'reviewed', 'lock': lock, 'state': dict(state, outputs=state.get('outputs', state['products'])),
            'boundary_inputs': record['boundary_inputs'], 'reason': record['reason'],
            'reviews': record['reviews'], 'id': record['id']}


def portable_record(record):
    """The committed form: the reviewed hashes and the decision, sealed by its id."""
    state = {key: record['state'][key] for key in ('deps', 'products')}
    if record['state']['outputs'] != state['products']:
        state['outputs'] = record['state']['outputs']
    value = {'basis': 'reviewed', 'lock': record['lock'], 'state': state,
             'boundary_inputs': portable_rows(record['boundary_inputs']),
             'reason': record['reason'], 'reviews': record['reviews']}
    value['id'] = identity(value)
    return value


def portable_rows(rows):
    """Saved-input rows as committed: logical path, producer, and bytes; nothing per checkout."""
    return [{key: row[key] for key in ('logical', 'producer', 'digest') if key in row} for row in rows]


def _read_legacy(paths):
    if paths.records_dir is not None:
        return None
    path = paths.project_root / LEGACY_LEDGER
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(value, dict) or value.get('version') != 1 or not isinstance(value.get('steps'), dict):
            raise ValueError('unsupported or malformed ledger')
    except (OSError, ValueError) as exc:
        _warn(f'{LEGACY_LEDGER} is unreadable ({exc}); its acceptances are ignored')
        return None
    return value['steps']


def read_ledger(paths, *, only=None):
    """Read trusted acceptances, setting malformed or conflicted records aside individually."""
    records = {k: v for k, v in (_read_legacy(paths) or {}).items() if only is None or k in only}
    files = paths.acceptance_dir.glob('*.json')
    for path in sorted(p for p in files if only is None or p.stem in only):
        try:
            records[path.stem] = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            records[path.stem] = None
    steps, set_aside = {}, []
    for name, record in records.items():
        steps[name] = _normalize(record)
        if steps[name] is None:
            del steps[name]
            set_aside.append(name)
            _warn(f'the acceptance record for {name} is malformed or conflicted; {name} is not accepted '
                  f'until `superra repro accept` or `revoke` replaces it')
    return {'steps': steps, 'set_aside': set_aside}


def _convert_legacy(paths):
    """Before the first record write, move pre-reshape records into per-step files."""
    legacy = _read_legacy(paths)
    if legacy is None:
        return
    directory = paths.acceptance_dir
    directory.mkdir(parents=True, exist_ok=True)
    for name, record in legacy.items():
        normalized = _normalize(record)
        if normalized is not None and not (directory / f'{name}.json').exists():
            atomic_json(directory / f'{name}.json', portable_record(normalized))
    (paths.project_root / LEGACY_LEDGER).unlink()
    _warn(f'converted {LEGACY_LEDGER} into {LEDGER}/; commit the removal with the new files')


def write_record(paths, name, value):
    """Write one step's committed record, or remove it when *value* is None; equal content stays."""
    with RECORD_LOCK:
        _convert_legacy(paths)
        path = paths.acceptance_dir / f'{name}.json'
        if value is None:
            path.unlink(missing_ok=True)
            return
        try:
            if json.loads(path.read_text(encoding='utf-8')) == value:
                return
        except (OSError, ValueError):
            pass
        atomic_json(path, value)


# A verdict against a step, that a run did not write an out or failed, ends in one of three ways: a run writes the out, the
# result is accepted, or the declaration changes. The saved build outlives a verdict on other inputs, so undoing an edit
# brings its `fresh` back. It does not outlive a verdict on its own inputs, or a failed run that had to succeed: files that
# match it again do not clear those. The record of a run that ended normally keeps them apart: `unwritten` is every out it
# left as it was, and `owed` those of them held against the saved build whose digest is `lock`.
UNWRITTEN_KEYS = ('unwritten', 'owed', 'lock')
# What a run record keeps only until its run ends in success.
ATTEMPT_KEYS = ('previous', 'outputs_before', *UNWRITTEN_KEYS)


def unwritten_verdict(step, unwritten, previous, entry, same_inputs):
    """What the record of a run keeps for the outs it left *unwritten*, given the *previous* record and the saved build."""
    if previous.get('outcome') == 'failed' and previous.get('forced'):
        owed = [out.path.logical for out in step.outs]
    else:
        owed = owed_outs(step, previous, entry)
    return {'unwritten': unwritten, 'owed': [name for name in unwritten if same_inputs or name in owed],
            'lock': lock_digest(entry)}


def owed_outs(step, record, entry):
    """The outs a run did not write that are held against this saved build."""
    if not record.get('owed') or record.get('lock') != lock_digest(entry):
        return []
    return [out.path.logical for out in step.outs if not out.may_skip and out.path.logical in record['owed']]


def settled_run(record):
    """A run record as it reads once no build is executing it.

    A run that never finished is `stopped`: it proves nothing about its step. A failure before it still stands.
    """
    if record.get('outcome') not in ('running', 'pending'):
        return record
    previous = record.get('previous') or {}
    return previous if previous.get('outcome') == 'failed' else dict(record, outcome='stopped')


def run_failure(record):
    """Why a run failed although its command ended normally, which its log cannot say; None for any other run."""
    if record.get('outcome') != 'failed' or record.get('exit_code') != 0:
        return None
    return {'text': record.get('error') or 'The result could not be saved.', 'files': record.get('error_files', [])[:3]}


def output_digests(step, paths, cache):
    """The bytes of each declared out, or None: never the sidecar in its place."""
    states = {out.path.logical: cache.path_state(absolute(paths.project_root, out.path.resolved), glob=False)
              for out in step.outs}
    return {name: 'unread' if unread(state) else state for name, state in states.items()}


def outputs_changed_by_run(step, paths, cache, record):
    """The outs an unfinished or failed run left different from how it found them, all when that is unknown."""
    before = record.get('outputs_before') or {}
    return [name for name, digest in output_digests(step, paths, cache).items()
            if digest == 'unread' or name not in before or digest != before[name]]


def lock_state(entry):
    return {'deps': entry.depends_on, 'products': entry.produces} if entry else None


def lock_digest(entry):
    """What a record binds of the preceding successful lock entry: its freshness fields."""
    return identity(lock_state(entry)) if entry else None


def state_paths(step, paths, deps, products):
    """The files `current_state` hashes, bar the out behind a saved input's missing sidecar."""
    hashed = [node[1] for node in deps + products] + [out.path.resolved for out in step.outs]
    return [absolute(paths.project_root, path) for path in hashed]


def current_state(graph, step, paths, cache, *, entry):
    deps, products = state_nodes(graph, step)
    cache.warm_paths(state_paths(step, paths, deps, products))
    prior = entry.depends_on if entry else {}
    state = {
        'deps': {node[0]: dependency_state(cache, paths.project_root, node, prior.get(node[0])) for node in deps},
        'products': {node[0]: node_state(cache, paths.project_root, node) for node in products},
        'outputs': {out.path.logical: cache.path_state(absolute(paths.project_root, out.path.resolved), glob=False)
                    for out in step.outs},
    }
    state['deps'][spec_node_id(step.name)] = spec_hash(step)
    if step.kind == 'check':
        state['outputs'] = dict(state['products'])
    return state


def receipt_path(paths, name):
    return paths.state_dir / 'baselines' / f'{name}.json'


def keep_receipt(paths, name, receipt):
    atomic_json(receipt_path(paths, name), receipt)


def read_receipt(paths, name):
    """Intact historical evidence, whether or not the current lock still names that build."""
    receipt = read_json(receipt_path(paths, name), {})
    if receipt and receipt.get('id') == identity({k: v for k, v in receipt.items() if k != 'id'}):
        return receipt
    return {}


def matching_receipt(paths, name, entry):
    """Only a receipt for the locked build can attest to its outputs and saved inputs."""
    receipt = read_receipt(paths, name)
    state = receipt.get('state', {})
    if receipt and {key: state.get(key) for key in ('deps', 'products')} == lock_state(entry):
        return receipt
    return {}


def baseline(step, paths, entry, *, required=True):
    if entry is None:
        if required:
            raise ReproStateError(f'{step.name}: never built')
        return {'lock': None, 'outputs': {}, 'receipt': None, 'snapshots': {}, 'spec': None, 'run': {}}
    recorded = lock_state(entry)
    receipt = matching_receipt(paths, step.name, entry)
    if receipt:
        return {'lock': recorded, 'outputs': receipt['state']['outputs'], 'receipt': receipt['id'],
                'snapshots': receipt.get('snapshots', {}), 'spec': receipt.get('spec'), 'run': receipt.get('run', {}),
                'boundary_inputs': receipt.get('boundary_inputs', [])}
    sidecar = any(out.sidecar for out in step.outs)
    if sidecar and required:
        raise ReproStateError(f'{step.name}: no verified output digest for sidecar baseline; rerun this step')
    return {'lock': recorded, 'outputs': {} if sidecar else dict(entry.produces), 'receipt': None, 'snapshots': {}, 'spec': None, 'run': read_run_record(paths, step.name)}


def differences(before, after):
    return [{'node': key, 'kind': 'spec' if key.endswith('::spec') else 'dependency',
             'before': before.get(key), 'after': after.get(key)}
            for key in sorted(before.keys() | after.keys()) if before.get(key) != after.get(key)]


def unread_nodes(state):
    """(node, why) for each value in a `current_state` that cannot be hashed here."""
    return [(node, unread_phrase(value)) for group in state.values()
            for node, value in group.items() if unread(value)]


def validate_record(step, paths, record, lock_entry, cache, state, unknown):
    """Return the reason reuse is invalid; callers already validate upstream state.

    A file that cannot be hashed here invalidates nothing: it lands in
    *unknown* as (node, why), and the record reads unverified.
    """
    if record['lock'] != lock_digest(lock_entry):
        return 'successful baseline changed'
    if settled_run(read_run_record(paths, step.name)).get('outcome') == 'failed':
        return 'last run failed'
    current_paths = {dep.logical: dep.resolved for dep in step.deps}
    for item in record.get('boundary_inputs', []):
        resolved = current_paths.get(item['logical'])
        current = (cache.path_state(absolute(paths.project_root, resolved), glob=is_glob(item['logical']))
                   if resolved else None)
        if unread(current):
            unknown.append((item['logical'], unread_phrase(current)))
        elif resolved is None or current != item['digest']:
            return 'saved input bytes changed'
    if any(value is None for group in state.values() for value in group.values()):
        return 'required input or output missing'
    known = {group: {node: value for node, value in values.items() if not unread(value)}
             for group, values in state.items()}
    reviewed = {group: {node: value for node, value in record['state'].get(group, {}).items()
                        if node in known[group]} for group in state}
    if known != reviewed or any(set(state[g]) != set(record['state'].get(g, {})) for g in state):
        return 'reviewed state changed'
    unknown.extend(node for node in unread_nodes(state) if node not in unknown)
    return None


def supersede(paths, name):
    write_record(paths, name, None)


def apply_acceptance(entry, graph, paths, cache, lock_entry, record, state):
    """Apply a review only to the exact state it covered."""
    step = entry.step
    if state is None:
        state = current_state(graph, step, paths, cache, entry=lock_entry)
    unknown = []
    invalid = validate_record(step, paths, record, lock_entry, cache, state, unknown)
    if not invalid:
        if step_errors(graph, [step.name])[0]:
            return
        entry.status, entry.acceptance, entry.incomplete, entry.unwritten = 'fresh', record, False, []
        entry.reason = entry.reason if entry.running else 'reviewed baseline'
        if unknown:
            entry.status = 'unverified'
            entry.reason = f'reviewed baseline; {unknown[0][0]} is {unknown[0][1]}' + (
                f' (and {len(unknown) - 1} more)' if len(unknown) > 1 else '')
        entry.changes = []
        return

    entry.acceptance_invalid = invalid
    # Bytes matching the successful build stand on their own. A sidecar lock alone cannot verify them.
    if entry.status == 'fresh' and baseline(step, paths, lock_entry, required=False)['outputs'] == state['outputs']:
        ref = f"{step.task_path or '.'}#{step.name}"
        entry.reason = f"nothing changed since the last run; acceptance no longer valid ({invalid}), clear it with `superra repro revoke '{ref}'`"
        return
    entry.changes = [Change(c['node'], c['kind'], 'missing' if c['after'] is None else 'changed')
                     for c in state_differences(record['state'], state) if not unread(c['after'])] + [
                         c for c in entry.changes if c.kind == 'boundary']
    if entry.status == 'fresh' or (entry.status == 'missing' and all(
            v is not None for group in state.values() for v in group.values())):
        entry.status, entry.reason = 'stale', invalid
    if settled_run(read_run_record(paths, step.name)).get('outcome') == 'failed':
        entry.status, entry.reason = 'failed', 'last run failed'


def state_differences(before, after):
    """Input/output hashes, plus distinct engine metadata such as sidecars."""
    changes = []
    for group, kind in (('deps', 'dependency'), ('outputs', 'output'), ('products', 'output')):
        for row in differences(before.get(group, {}), after[group]):
            if group == 'products':
                if any(c['node'] == row['node'] and c['before'] == row['before']
                       and c['after'] == row['after'] for c in changes):
                    continue
                row['node'] += '::product'
            row['kind'] = 'spec' if row['node'].endswith('::spec') else kind
            changes.append(row)
    return changes


def source_signature(root, cache=None):
    """Graph declarations only: human prose and active status rollups are independent."""
    from _task_io import VALID_STATUSES, iter_task_markdown_files, parse_task
    from _config import config_paths
    from _repro import load_project_config, reproduction_sources
    cache = {} if cache is None else cache
    hashes = cache.setdefault('_hashes', HashCache())
    result = {}

    def fingerprint(path):
        digest = hashes.file_hash(path)
        return f'unread:{digest.why}' if unread(digest) else digest

    for path in iter_task_markdown_files(root) + [root / 'config.yaml']:
        key = str(path.relative_to(root))
        digest = tuple(map(fingerprint, config_paths(root))) if key == 'config.yaml' else fingerprint(path)
        cached = cache.get(key)
        if cached and cached[0] == digest:
            result[key] = cached[1]
            continue
        try:
            if key == 'config.yaml':
                settings, errors = load_project_config(root)
                # identity sorts mapping keys, but cleaner order decides the first match.
                rules = settings.get('normalize')
                declaration = (settings, errors, list(rules) if isinstance(rules, dict) else [])
            else:
                task = parse_task(path, root)
                declaration = {
                    'title_valid': bool(task.title),
                    'status': ('archived' if task.status == 'archived' else
                               'active' if task.status in VALID_STATUSES else task.status),
                    'depends_on': sorted(map(str, task.depends_on)),
                    'reproduction': [source.document() for source in reproduction_sources(task.body)],
                }
        except (OSError, ValueError) as exc:
            declaration = {'error': str(exc), 'digest': digest}
        value = identity(declaration)
        cache[key] = (digest, value)
        result[key] = value
    return result
