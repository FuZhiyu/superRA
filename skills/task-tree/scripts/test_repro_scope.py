"""Task-scoped execution and concurrent declaration edits, using real commands."""
import json
import time

import pytest

from _repro_state import compute_status, known_status, read_run_record, select_steps
from _repro_acceptance import receipt_path
from _repro_render import display_state
from test_repro_acceptance import review
from test_repro_runner import CHAIN, project, TASK_X  # noqa: F401


def test_task_and_qualified_step_targets(project):
    assert select_steps(project.graph(), ['02-b'])[0] == ['build-b', 'check-b']
    assert select_steps(project.graph(), ['02-b#check-b'])[0] == ['check-b']
    assert select_steps(project.graph(), ['02-b#build-a'])[1]
    assert set(select_steps(project.graph(), ['.'])[0]) == {'build-a', 'build-b', 'check-b', 'build-x'}


def test_scoped_build_survives_failed_upstream_and_rebuilds_changed_inputs(project):
    assert project.run('build', *CHAIN) == 0
    project.write('Code/a.sh', 'exit 1\n')
    assert project.run('build', '01-a') == 1
    failed = read_run_record(project.paths, 'build-a')
    project.write('output/a.txt', 'changed saved input\n')
    assert project.run('build', '02-b', '--only') == 0
    assert project.read('output/b.txt') == 'changed saved input\n' * 2
    assert read_run_record(project.paths, 'build-a') == failed
    assert compute_status(project.graph(), project.paths, targets=['02-b']).ok


def test_only_refuses_a_missing_saved_input_and_the_default_builds_its_producer(project, capsys):
    assert project.run('build', '02-b', '--only') == 1
    err = capsys.readouterr().err
    assert 'missing saved inputs: ${OUT}/a.txt (producer build-a)' in err
    assert 'build without --only to include their producers' in err
    assert not (project.root / 'output/a.txt').exists()
    assert project.run('build', '02-b') == 0
    assert set(project.run_times()) == {'build-a', 'build-b', 'check-b'}


def test_unrelated_task_creation_during_execution_is_allowed(project):
    project.write('new-task.txt', TASK_X.replace('build-x', 'build-new').replace('x.txt', 'new.txt'))
    project.write('Code/a.sh', project.read('Code/a.sh') + 'mkdir -p superRA/unrelated\ncp new-task.txt superRA/unrelated/task.md\n')
    assert project.run('build', '01-a', '-j', '2') == 0
    assert read_run_record(project.paths, 'build-a')['outcome'] == 'success'


def test_saved_input_evidence_and_unchanged_repeat(project):
    project.write('output/a.txt', 'unverified\n')
    assert project.run('build', '02-b', '--only') == 0
    assert set(project.run_times()) == {'build-b', 'check-b'}
    graph = project.graph()
    assert compute_status(graph, project.paths, targets=['02-b']).ok
    assert not compute_status(graph, project.paths, targets=['02-b'], upstream=True).ok
    receipt = json.loads(receipt_path(project.paths, 'build-b').read_text())
    assert receipt['boundary_inputs'][0]['provenance'] == 'no successful build recorded'
    assert receipt['boundary_inputs'][0]['digest']
    before = project.run_times()
    project.write('Code/a.sh', 'exit 1\n')
    assert project.run('build', '02-b', '--only') == 0
    assert project.run_times() == before
    assert project.run('status', '02-b', '--only') == 3
    assert project.run('status', '02-b') == 3  # build-b's own state is fresh; only its producer is not


def test_receipt_history_and_current_lock_evidence_are_distinct(project):
    from _repro_acceptance import matching_receipt, read_receipt
    from _repro_state import read_lock

    assert project.run('build', *CHAIN) == 0
    lock = read_lock(project.paths.lock_file)
    receipt = read_receipt(project.paths, 'build-a')
    assert receipt and matching_receipt(project.paths, 'build-a', lock['build-a']) == receipt
    assert not matching_receipt(project.paths, 'build-a', lock['build-b'])
    assert not matching_receipt(project.paths, 'build-a', None)
    receipt['snapshots']['Code/a.sh'] = 'changed since the run'
    receipt_path(project.paths, 'build-a').write_text(json.dumps(receipt))
    assert not read_receipt(project.paths, 'build-a')
    assert not matching_receipt(project.paths, 'build-a', lock['build-a'])


def test_task_reader_preserves_global_freshness_and_local_evidence(project):
    from task_read import _reproduction_view, _render_reproduction_human
    from _task_snapshot import step_states
    project.write('output/a.txt', 'saved\n')
    assert project.run('build', '02-b', '--only') == 0
    graph = project.graph()
    view = _reproduction_view(project.root / 'superRA', graph.dependencies.tasks['02-b'],
                              graph.dependencies.tasks[''], graph=graph)
    row = next(item for item in view['steps'] if item['name'] == 'build-b')
    assert row['status'] == 'stale'
    assert row['local_status'] == 'fresh'
    assert row['boundary_inputs'][0]['provenance'] == 'no successful build recorded'
    states, _ = step_states(graph, project.root / 'superRA', {'build-b'})
    assert '- build-b: affected — by build-a [outs:' in '\n'.join(_render_reproduction_human(view, states))


def test_saved_input_mutation_during_execution_rejects_receipt(project):
    project.write('output/a.txt', 'old\n')
    project.write('Code/b.sh', project.read('Code/b.sh') + 'echo new > output/a.txt\n')
    assert project.run('build', '02-b') == 1
    assert not receipt_path(project.paths, 'build-b').exists()


def test_sidecar_does_not_hide_saved_input_change(project):
    from test_repro_runner import _use_a_sidecar
    _use_a_sidecar(project)
    assert project.run('build', *CHAIN) == 0
    before = project.run_times()
    project.write('output/a.txt', 'changed without updating sidecar\n')
    assert not compute_status(project.graph(), project.paths, targets=['02-b']).ok
    assert project.run('build', '02-b', '--only') == 0
    assert project.run_times()['build-a'] == before['build-a']
    assert project.read('output/b.txt') == 'changed without updating sidecar\n' * 2
    assert project.run('status', '02-b', '--only') == 0
    after = project.run_times()
    assert project.run('build', '02-b', '--only') == 0
    assert project.run_times() == after


def test_acceptance_cannot_hide_changed_saved_bytes(project):
    from test_repro_runner import _use_a_sidecar
    from test_repro_acceptance import review
    _use_a_sidecar(project)
    assert project.run('build', *CHAIN) == 0
    assert project.run('build', '02-b') == 0
    project.write('Code/b.sh', project.read('Code/b.sh') + '# harmless\n')
    review(project, ['02-b#build-b'])
    assert project.run('status', '02-b') == 0
    project.write('output/a.txt', 'changed with unchanged sidecar\n')
    assert project.run('status', '02-b') == 1
    assert project.run('status', '02-b', '--upstream') == 1
    before = project.run_times()
    assert project.run('build', '02-b') == 0
    assert project.run_times()['build-a'] == before['build-a']
    assert project.read('output/b.txt') == 'changed with unchanged sidecar\n' * 2


def test_batch_acceptance_tracks_inputs_between_accepted_steps(project):
    from test_repro_runner import _use_a_sidecar
    from test_repro_acceptance import review
    _use_a_sidecar(project)
    assert project.run('build', *CHAIN) == 0
    for script in ['Code/a.sh', 'Code/b.sh']:
        project.write(script, project.read(script) + '# harmless\n')
    review(project, ['01-a#build-a', '02-b#build-b'])
    assert project.run('status', '02-b') == 0
    project.write('output/a.txt', 'changed after batch acceptance\n')
    assert project.run('status', '02-b') == 1


@pytest.mark.parametrize('accepted', [False, True])
def test_saved_input_evidence_follows_logical_path_relocation(project, accepted):
    import shutil
    from test_repro_runner import _use_a_sidecar
    from test_repro_acceptance import review
    _use_a_sidecar(project)
    assert project.run('build', *CHAIN) == 0
    assert project.run('build', '02-b', '--only') == 0
    if accepted:
        project.write('Code/b.sh', project.read('Code/b.sh') + '# harmless\n')
        review(project, ['02-b#build-b'])
    shutil.copytree(project.root / 'output', project.root / 'relocated')
    project.write('superRA/config.yaml', project.read('superRA/config.yaml').replace('OUT: output', 'OUT: relocated'))
    assert project.run('status', '02-b', '--only') == 0
    project.write('relocated/a.txt', 'new bytes with old sidecar\n')
    assert project.run('status', '02-b', '--only') == 1
    assert project.run('status', '02-b') == 1


def test_partial_selection_leaves_intervening_producer_untouched(project):
    assert project.run('build', *CHAIN) == 0
    before = project.run_times()
    project.write('Code/a.sh', 'echo changed > output/a.txt\n')
    assert project.run('build', '01-a', '02-b#check-b', '--force', '--only') == 0
    assert project.run_times()['build-b'] == before['build-b']
    assert project.read('output/b.txt') == 'hello\nhello\n'
    assert project.run('status', '02-b#check-b', '--only') == 3
    assert project.run('status', '02-b#check-b') == 3  # check-b's own state is fresh


@pytest.mark.parametrize('change', ['path', 'ownership', 'archive'])
def test_relevant_declaration_change_during_execution_is_rejected(project, change):
    if change == 'path':
        project.write('replacement.txt', project.read('superRA/config.yaml').replace('OUT: output', 'OUT: elsewhere'))
        edit = 'cp replacement.txt superRA/config.yaml\n'
    elif change == 'ownership':
        project.write('replacement.txt', TASK_X.replace('x.txt', 'a.txt'))
        edit = 'cp replacement.txt superRA/03-x/task.md\n'
    else:
        project.write('replacement.txt', project.read('superRA/01-a/task.md').replace('status: not-started', 'status: archived'))
        edit = 'cp replacement.txt superRA/01-a/task.md\n'
    project.write('Code/a.sh', project.read('Code/a.sh') + edit)
    assert project.run('build', '01-a') == 1
    assert not receipt_path(project.paths, 'build-a').exists()


def _known(project):
    """The state words of all steps bar build-x as far as the saved hashes tell."""
    report, running = known_status(project.graph(), project.paths, None, time.time())
    assert not running
    return {entry.step.name: display_state(entry) for entry in report.entries if entry.step.name != 'build-x'}


def _words(project):
    report = compute_status(project.graph(), project.paths, upstream=True)
    return {entry.step.name: display_state(entry) for entry in report.entries}


SAME, NEW = '# again\n', 'echo new >> output/a.txt\n'


@pytest.mark.parametrize('before, a, after, b, check', [
    (None, NEW, '', 'stale', 'affected'),
    (None, SAME, '', 'fresh', 'passed'),
    ('stale', SAME, '', 'stale', 'affected'),
    ('stale', NEW, '', 'stale', 'affected'),
    ('failed', SAME, '', 'failed', 'affected'),
    ('failed', NEW, '', 'failed', 'affected'),
    ('missing', NEW, '', 'missing', 'stale'),
    ('accepted', SAME, '', 'accepted', 'passed'),
    ('accepted', NEW, '', 'stale', 'affected'),
    ('never run', NEW, '', 'never run', 'never run'),
    ('changed input', '', '', 'fresh', 'passed'),
    (None, SAME, 'declaration', 'stale', 'affected'),
])
def test_after_a_build_the_saved_hashes_tell_every_state_as_a_full_read_finds_it(project, before, a, after, b, check):
    first, script = project.read('Code/a.sh'), project.read('Code/b.sh')
    assert project.run('build', '01-a' if before == 'never run' else '.') == 0
    if before in ('stale', 'accepted'):
        project.write('Code/b.sh', script + '# edited\n')
    if before == 'accepted':
        review(project, ('02-b#build-b',))
    if before == 'failed':
        project.write('Code/b.sh', 'exit 1\n')
        assert project.run('build', '02-b') == 1
    if before == 'missing':
        (project.root / 'output/b.txt').unlink()
    if before == 'changed input':
        project.write('Code/a.sh', first + NEW)
        assert project.run('build', '01-a') == 0 and _known(project)['build-b'] == 'stale'
    _words(project)
    if after == 'declaration':
        project.write('later.md', project.read('superRA/02-b/task.md').replace('/a.txt"\n', '/a.txt"\n      - Code/x.sh\n'))
        a += 'cp later.md superRA/02-b/task.md\n'
    project.write('Code/a.sh', first + a)
    assert project.run('build', '01-a') == 0
    assert _known(project) == {'build-a': 'fresh', 'build-b': b, 'check-b': check}
    assert _known(project).items() <= _words(project).items()


@pytest.mark.parametrize('a, b, check', [(SAME, 'unknown', 'unknown'), (NEW, 'stale', 'affected')])
def test_a_file_that_nothing_has_read_makes_a_step_unknown_when_that_matters(project, reads, a, b, check):
    assert project.run('build', '.') == 0
    project.write('Code/a.sh', project.read('Code/a.sh') + a + "echo '# edited' >> Code/b.sh\n")
    assert project.run('build', '01-a') == 0
    reads.clear()
    assert _known(project) == {'build-a': 'fresh', 'build-b': b, 'check-b': check}
    assert not reads
    assert _words(project)['build-b'] == 'stale'
