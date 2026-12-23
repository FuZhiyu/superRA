"""Capture successful builds and review or revoke exact-state reuse."""
from __future__ import annotations

import difflib
import hashlib
import os
import sys
import time
from pathlib import Path

from _online_only import is_online_only
from _repro import build_graph, step_errors
from _repro_evidence import BLOCKING, HashCache, select_steps, state_nodes, unread, unread_phrase
from _repro_layout import absolute
from _repro_records import (
    ATTEMPT_KEYS, baseline, current_state, differences, identity, lock_digest, matching_receipt,
    outputs_changed_by_run, portable_record, read_ledger, read_receipt, receipt_path, settled_run,
    source_signature, state_differences, state_paths, supersede, unread_nodes, write_record,
)
from _repro_render import repro_command, unread_file_lines
from _repro_scope import boundary_inputs
from _repro_state import compute_status, local_status
from _repro_store import ReproStateError, atomic_json, lock_holder, mutation_lock, read_lock, read_run_record
from _task_dependencies import dependency_order

SNAPSHOT_LIMIT = 128 * 1024
HEARTBEAT_SECONDS = 10.0


def source_snapshots(step, paths, state):
    """Small UTF-8 dependency texts for `explain --diff`. They stay in the local receipt, never in a committed record."""
    snapshots = {}
    remaining = 1024 * 1024
    for dep in step.deps:
        path = absolute(paths.project_root, dep.resolved)
        try:
            info = path.stat()
            if info.st_size > min(SNAPSHOT_LIMIT, remaining) or is_online_only(path, info):
                continue
            with path.open('rb') as handle:
                raw = handle.read(min(SNAPSHOT_LIMIT, remaining) + 1)
            if len(raw) > min(SNAPSHOT_LIMIT, remaining):
                continue
            if hashlib.sha256(raw).hexdigest() != state['deps'].get(dep.logical):
                continue
            snapshots[dep.logical] = raw.decode('utf-8')
            remaining -= len(raw)
        except (OSError, UnicodeError):
            continue
    return snapshots


class ChangedWhileRunning(ReproStateError):
    """An input was edited during the run, so what the run read is not known."""

    def __init__(self, files):
        self.files = sorted(files)
        more = len(self.files) - 3
        super().__init__(', '.join(self.files[:3]) + (f' and {more} more' if more > 0 else '')
                         + ' changed while the step was running. Build it again.')


def capture_receipt(graph, step, paths, before, cache):
    """What a successful run read and wrote. Refuses when a dependency or saved input changed since *before*."""
    state = current_state(graph, step, paths, cache, entry=None)
    if state['deps'] != before['deps']:
        raise ChangedWhileRunning(name for name in state['deps'].keys() | before['deps'].keys()
                                  if state['deps'].get(name) != before['deps'].get(name))
    if any(value is None for group in state.values() for value in group.values()):
        raise ReproStateError(f'{step.name}: required input or output is missing after execution')
    unhashed = unread_nodes(state)
    if unhashed:
        raise ReproStateError(f'{step.name}: {unhashed[0][0]} cannot be hashed here after execution ({unhashed[0][1]})')
    receipt = {'state': state, 'snapshots': source_snapshots(step, paths, state),
               'spec': step.to_dict(), 'recorded_at': time.time(),
               'run': {key: value for key, value in dict(read_run_record(paths, step.name), outcome='success').items()
                       if key not in ATTEMPT_KEYS}}
    scope = getattr(graph, '_execution_names', {s.name for s in graph.steps})
    boundary = boundary_inputs(graph, scope, paths, cache, consumers=[step])
    old_boundary = before.get('boundary_inputs', [])
    fingerprints = lambda rows: {(r['logical'], r['resolved']): r['digest'] for r in rows}
    changed = fingerprints(boundary).items() ^ fingerprints(old_boundary).items()
    if changed:
        raise ChangedWhileRunning({logical for (logical, _), _ in changed})
    if any(item['digest'] is None for item in boundary):
        raise ReproStateError(f'{step.name}: saved input is missing or unreadable after execution')
    receipt['boundary_inputs'] = boundary
    receipt['execution_scope'] = sorted(scope)
    receipt['id'] = identity(receipt)
    atomic_json(receipt_path(paths, step.name), receipt)
    return receipt


def inspect_baseline(step, paths, entry, accepted, now):
    reviewed = None
    if accepted:
        diffs = [dict(row, diff=None, history='unavailable')
                 for row in state_differences(accepted['state'], now)]
        reviewed = {'available': True, 'basis': 'reviewed', 'receipt': None, 'diffs': diffs}
    try:
        before = baseline(step, paths, entry)
    except ReproStateError as exc:
        return reviewed or {'available': False, 'reason': str(exc), 'diffs': []}
    diffs = []
    by_logical = {d.logical: d for d in step.deps}
    for change in differences(before['lock']['deps'], now['deps']):
        row = dict(change, diff=None, history='unavailable')
        old = before.get('snapshots', {}).get(change['node'])
        dep = by_logical.get(change['node'])
        if old is not None and hashlib.sha256(old.encode()).hexdigest() == change['before'] and dep:
            try:
                path = absolute(paths.project_root, dep.resolved)
                if is_online_only(path, path.stat()):
                    raise OSError('online-only here')
                with path.open('rb') as handle:
                    raw = handle.read(SNAPSHOT_LIMIT + 1)
                if len(raw) <= SNAPSHOT_LIMIT and hashlib.sha256(raw).hexdigest() == change['after']:
                    row.update(history='verified snapshot', diff=''.join(difflib.unified_diff(old.splitlines(True), raw.decode().splitlines(True), fromfile='successful/' + dep.logical, tofile='current/' + dep.logical)))
            except (OSError, UnicodeError):
                pass
        if change['kind'] == 'spec' and before['spec']:
            row.update(history='verified receipt', before_spec=before['spec'], after_spec=step.to_dict())
        diffs.append(row)
    return {'available': True, 'receipt': before['receipt'], 'diffs': diffs, 'reviewed': reviewed}


class Heartbeat:
    """A stderr line per interval of reading file content, timed from the first read."""

    def __init__(self, cache, clock=time.monotonic):
        self.cache, self.clock, self.label, self.last = cache, clock, '', None
        cache.tick = self

    def step(self, name, position, total):
        self.label = f'{name} ({position} of {total})'

    def steps(self, total):
        self.label = f"{total} step{'' if total == 1 else 's'}"

    def __call__(self):
        now = self.clock()
        if self.last is None:
            self.last = now
        elif now - self.last >= HEARTBEAT_SECONDS:
            self.last = now
            print(f'accept: hashing {self.label}, {self.cache.bytes_read / 1e9:.1f} GB read', file=sys.stderr)


def _refuse_unfinished(step, paths, cache):
    """A failed run, or a stopped one that had started to change the outputs, leaves no result to accept."""
    run = settled_run(read_run_record(paths, step.name))
    if run.get('outcome') == 'failed':
        raise ReproStateError(f'{step.name}: the last run failed, so there is no result to accept; '
                              'fix the problem and build it')
    changed = outputs_changed_by_run(step, paths, cache, run) if run.get('outcome') == 'stopped' else []
    if changed:
        raise ReproStateError(f'{step.name}: the last run was stopped after it started to change {changed[0]}, '
                              'so the result is incomplete; build it')


def preview(graph, paths, targets, reason, reviews, cache=None, progress=None):
    cache = cache or HashCache(paths.cache_file)
    names, unknown = select_steps(graph, targets, include_ancestors=False)
    if unknown or not names or not targets:
        raise ReproStateError('select exact step or task targets: ' + ', '.join(unknown))
    if step_errors(graph, names)[0]:
        raise ReproStateError('invalid graph; acceptance is unavailable')
    paths.settled()
    ledger = read_ledger(paths)
    lock = read_lock(paths.lock_file)
    names = set(names)
    rows = []
    selected = [name for name in dependency_order(graph.parents(graph.by_name)) if name in names]
    if progress:
        progress.steps(len(selected))
    cache.warm_paths(path for step in map(graph.step, selected)
                     for path in state_paths(step, paths, *state_nodes(graph, step)))
    for position, name in enumerate(selected, 1):
        step = graph.step(name)
        if progress:
            progress.step(name, position, len(selected))
        _refuse_unfinished(step, paths, cache)
        entry = lock.get(name)
        before = baseline(step, paths, entry, required=step.kind == 'check')
        state = current_state(graph, step, paths, cache, entry=entry)
        if any(v is None for group in state.values() for v in group.values()):
            raise ReproStateError(f'{name}: required input or output is missing')
        unhashed = {node: (node, unread_phrase(value), value.size) for group in state.values()
                     for node, value in group.items() if unread(value)}
        if unhashed:
            ref = f"{step.task_path or '.'}#{name}"
            raise ReproStateError('\n'.join([f'{name}: cannot record {len(unhashed)} file(s) this machine cannot hash:',
                                             *unread_file_lines(list(unhashed.values()),
                                                                repro_command('status', [ref], '--json'))]))
        if step.kind == 'check' and state['products'] != before['lock']['products']:
            raise ReproStateError(f'{name}: check stamp differs from successful baseline; run the check')
        previous_record = ledger['steps'].get(name)
        previous_state = previous_record['state'] if previous_record else {
            'deps': (before['lock'] or {}).get('deps', {}),
            'products': (before['lock'] or {}).get('products', {}), 'outputs': before['outputs']}
        changes = state_differences(previous_state, state)
        boundary = boundary_inputs(graph, {name}, paths, cache, lock, consumers=[step])
        previous_boundary = {item['logical']: item for item in
                             (previous_record or before).get('boundary_inputs', [])}
        for item in boundary:
            previous = previous_boundary.get(item['logical'])
            if previous and previous['digest'] != item['digest']:
                changes.append({'node': item['logical'] + '::boundary', 'kind': 'boundary',
                                'before': previous['digest'], 'after': item['digest']})
        # A step its own status reads fresh keeps its evidence; anything that
        # status reports, such as an unverified saved input, is a change.
        local = local_status(graph, step, paths, cache, entry, previous_record, boundary, state=state)
        digests = {item['logical']: item['digest'] for item in boundary}
        for change in local.changes:
            node = change.node + '::boundary'
            if change.kind == 'boundary' and all(c['node'] != node for c in changes):
                changes.append({'node': node, 'kind': 'boundary', 'before': None, 'after': digests.get(change.node)})
        unchanged = local.local_status == 'fresh' and not local.acceptance_invalid and name not in ledger['set_aside']
        coverage = {change['node']: reviews[change['node']] for change in changes if change['node'] in reviews}
        record = None if unchanged else portable_record(
            {'lock': lock_digest(entry), 'state': state, 'boundary_inputs': boundary,
             'reason': reason, 'reviews': coverage})
        rows.append({'step': name, 'changes': changes, 'record': record,
                     'baseline_details': inspect_baseline(step, paths, entry, previous_record, state)})
    paths.settled()
    return {'steps': rows, 'reason': reason, 'ready': bool(reason.strip())}


def review_token(result):
    """Identifies the files a preview compared, whatever the reason given: an acceptance can require the same ones."""
    return identity([{key: value for key, value in (row['record'] or {}).items() if key not in ('id', 'reason', 'reviews')}
                     | {'step': row['step']} for row in result['steps']])


def accept(graph, paths, targets, reason, reviews, *, dry_run=False, cache=None, clock=time.monotonic, expect=None):
    """Record the reviewed current state in one call; *dry_run* previews and writes nothing.

    *expect* is the `review_token` of the preview the reviewer read; any other state is refused.

    Hashes come from the persisted size-and-mtime cache, as in `status`.
    """
    cache = HashCache(paths.cache_file) if cache is None else cache
    progress = Heartbeat(cache, clock)
    try:
        with mutation_lock(paths):
            check_sources(graph)
            result = preview(graph, paths, targets, reason, reviews, cache, progress)
            if dry_run:
                return result
            if expect is not None and review_token(result) != expect:
                raise ReproStateError('The files changed after you read this list, so nothing was accepted.')
            if not result['ready']:
                raise ReproStateError('acceptance requires --reason describing the reviewed current results')
            # Recheck every file immediately before writing; a changed size or mtime rehashes it.
            check_sources(graph)
            if preview(graph, paths, targets, reason, reviews, cache, progress) != result:
                raise ReproStateError('state changed during acceptance; inspect a new preview')
            for row in result['steps']:
                if row['record'] is not None:
                    write_record(paths, row['step'], row['record'])
            return dict(result, applied=True)
    finally:
        cache.tick = None
        cache.flush()


def load_graph(task_root, project_root, *, bound=True):
    """The current graph; when *bound*, tied to the declarations it was read from, as a build or an acceptance needs."""
    signature = source_signature(task_root) if bound else None
    graph = build_graph(task_root, project_root=project_root)
    if bound:
        bind_sources(graph, task_root, signature)
    return graph


def behind_selection(graph, paths, targets):
    """Producers behind the targets that are stale, missing, or failed."""
    report = compute_status(graph, paths, targets=targets, upstream=True, live_build=lock_holder(paths))
    return [entry for entry in report.producers if entry.status in BLOCKING]


def accept_targets(graph, paths, targets, reason, reviews, **options):
    """`accept` plus the producers behind *targets* that are still stale, missing or failed.

    The command line and the dashboard both record an acceptance here.
    """
    result = accept(graph, paths, targets, reason, reviews, **options)
    behind = behind_selection(graph, paths, targets)
    result.update(targets=targets,
                  behind=[{'name': e.step.name, 'task': e.step.task_path, 'status': e.status} for e in behind])
    return result, behind


def revoke(graph, paths, targets):
    names, unknown = select_steps(graph, targets, include_ancestors=False)
    with mutation_lock(paths):
        ledger = read_ledger(paths)
        stored = set(ledger['steps']) | set(ledger['set_aside'])
        names += [name for name in unknown if name in stored]
        unknown = [name for name in unknown if name not in stored]
        if unknown or not targets:
            raise ReproStateError('select known step, task, or stored record names: ' + ', '.join(unknown))
        removed = [name for name in names if name in stored]
        for name in removed:
            write_record(paths, name, None)
    return {'revoked': removed}


def _config_origins(graph, step, project_root, *, user=False) -> list[dict]:
    """Attribute each effective setting to the layer that supplies it."""
    from _repro import VAR_REF_RE
    from _repro_normalize import cleaner_patterns
    origins = []

    def add(key, name, label):
        if ((key, name) in graph.config.user_keys) == user:
            origins.append({'kind': 'config', 'via': label})

    if step.runner:
        add('runners', step.runner, f'runner {step.runner}')
    texts = [step.cmd_logical] + [d.logical for d in step.deps] + [
        ref.logical for out in step.outs for ref in (out.path, out.sidecar) if ref is not None]
    for name in sorted({name for text in texts for name in VAR_REF_RE.findall(text)}):
        add('vars', name, f'variable {name}')
    if graph.config.env_deps:
        add('env_deps', None, 'env_deps')
    for pattern in cleaner_patterns(step.outs, graph.config.normalize, project_root):
        add('normalize', pattern, f'normalize {pattern}')
    return origins


def impact(graph, paths, files, scope=(), config_file=None):
    """Steps a change to *files* would make stale: direct readers, their descendants, and recorded durations."""
    from _config import CONFIG_FILENAME, user_config_path
    from _repro import overlaps
    from _repro_signals import downstream_steps, step_durations
    selected, unknown = select_steps(graph, scope, include_ancestors=False)
    if unknown:
        raise ReproStateError('unknown scope: ' + ', '.join(unknown))
    resolved = {p: str(absolute(paths.project_root, p).resolve()) for p in files}
    config_file = str(Path(config_file or paths.project_root / 'superRA' / CONFIG_FILENAME).resolve())
    user_config = str(user_config_path().resolve())
    configs = [p for p, path in resolved.items() if path in (config_file, user_config)]
    direct = []
    root = str(paths.project_root.resolve())
    relative = [os.path.relpath(p, root) if p.startswith(root + os.sep) else p for p in resolved.values()]
    for step in graph.steps:
        reasons = []
        for dep in step.deps:
            if dep.glob:
                hit = any(overlaps(dep.resolved, p, glob=True) for p in relative)
            else:
                path = str(absolute(paths.project_root, dep.resolved).resolve())
                hit = any(overlaps(path, p, glob=False) for p in resolved.values())
            if dep.logical in files or hit:
                reasons.append({'path': dep.logical, 'origins': step.dependency_origins.get(dep.logical, [])})
        for path in configs:
            origins = _config_origins(graph, step, paths.project_root, user=resolved[path] == user_config)
            if origins:
                reasons.append({'path': path, 'origins': origins})
        if reasons:
            direct.append({'step': step.name, 'task': step.task_path, 'reasons': reasons,
                           'in_scope': not scope or step.name in selected})
    names = downstream_steps(graph, [r['step'] for r in direct])
    durations = step_durations(paths.project_root, names)
    affected = set(names)
    return {'paths': list(files), 'direct': direct,
            'affected': [{'step': name, 'task': graph.step(name).task_path, 'in_scope': not scope or name in selected,
                          'duration': durations[name]} for name in names],
            'edges': [edge for edge in graph.step_edges if edge[0] in affected],
            'findings': [f.to_dict() for f in graph.findings],
            'prediction': 'conservative invalidation; unchanged output bytes can stop a cascade'}


def format_impact(result) -> str:
    """One line per affected step: why it is affected and what its last run cost."""
    affected = result['affected']
    known = [row['duration'] for row in affected if row['duration']]
    unknown = len(affected) - len(known)
    lines = [f"{', '.join(result['paths'])}: {len(affected)} step(s) affected"
             + (f", {sum(known):.1f}s recorded" if known else '')
             + (f" ({unknown} with no recorded duration)" if unknown else '')]
    direct = {row['step']: row for row in result['direct']}
    via = {}
    for src, dst, path in result['edges']:
        via.setdefault(dst, f'{path} from {src}')
    width = max((len(row['step']) for row in affected), default=0)
    for row in affected:
        if row['step'] in direct:
            why = '; '.join(f"{reason['path']} ({', '.join(_origin_text(o) for o in reason['origins']) or 'declared'})"
                            for reason in direct[row['step']]['reasons'])
        else:
            why = f"reads {via.get(row['step'], 'an affected output')}"
        cost = f"{row['duration']:.1f}s" if row['duration'] else 'no recorded duration'
        scope = '' if row['in_scope'] else '  [outside scope]'
        lines.append(f"  {row['step']:<{width}}  {cost:>8}  {why}{scope}")
    errors = sum(f['severity'] == 'error' for f in result['findings'])
    if errors:
        lines.append(f"{errors} graph error(s); run `superra task check`.")
    lines.append(f"Prediction: {result['prediction']}.")
    return '\n'.join(lines)


def _origin_text(origin) -> str:
    if origin['kind'] == 'config':
        return origin['via']
    return origin['kind'] + (f" via {origin['via']}" if origin.get('via') else '')


def bind_sources(graph, root, signature=None):
    graph._acceptance_sources = (root, signature if signature is not None else source_signature(root), {})


def check_sources(graph):
    build_guard = getattr(graph, '_build_guard', None)
    if build_guard is not None:
        build_guard.check()
        return
    guard = getattr(graph, '_acceptance_sources', None)
    if guard is not None and source_signature(guard[0], guard[2]) != guard[1]:
        raise ReproStateError('task declarations or configuration changed during this operation; retry')
