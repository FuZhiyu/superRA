"""Build selection and input availability for execution and snapshot estimates."""

from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter

from _repro import step_errors
from _repro_evidence import BLOCKING, select_steps, step_nodes
from _repro_render import capped_join, repro_command
from _repro_store import ReproStateError
from _task_dependencies import dependency_order


@dataclass
class Plan:
    """The steps of a selection by what a build does with them; a step that stays as it is appears in none."""

    planned: set = field(default_factory=set)  # its own state, or a force, sets it to run
    run: set = field(default_factory=set)
    maybe: set = field(default_factory=set)  # it runs if an earlier step here changes what it reads
    cannot: dict = field(default_factory=dict)  # name -> (node, why, size) per file it lacks
    left: set = field(default_factory=set)  # of `cannot`, those a build passes over: nothing says they must run
    unusable: dict = field(default_factory=dict)  # outputs not to be built on -> the step that made them so, or None


def selection(graph, targets, only):
    requested, unknown = select_steps(graph, targets)
    names = requested if only else select_steps(graph, targets, include_ancestors=True)[0]
    return names, requested, unknown


def refusals(graph, targets, only):
    """The definition errors that keep a build of *targets* from starting, and notes on inputs it cannot vouch for."""
    tasks = {"" if t in (".", "./") else t.partition("#")[0].removeprefix("./").rstrip("/") for t in targets}
    try:
        names = selection(graph, targets, only)[0]
    except ReproStateError:
        names = []
    return step_errors(graph, names, tasks)


def named_checks(graph, targets):
    """The checks *targets* name themselves. Asking for a check runs it, even when its last verdict still counts."""
    named = []
    for target in filter(None, targets):
        names, _ = select_steps(graph, [target])
        if names == [target.rpartition("#")[2]] and graph.step(names[0]).kind == "check":
            named += names
    return named


def saved_input_error(missing, command):
    """A missing saved input stops the entire selection before any step runs."""
    rows = [f"{logical} (producer {owner})" for logical, owner in dict.fromkeys(missing)]
    if rows:
        return ("missing saved inputs: " + capped_join(rows, command)
                + "; build without --only to include their producers")
    return None


def will_run(names, forced, local_status):
    return [name for name in names if name in forced or local_status(name) in BLOCKING]


def gate_rows(graph, planned, unavailable):
    """Files unavailable before a build, grouped with the steps that need them."""
    outputs = graph.outputs.nodes
    written = {node[0] for name in planned for node in step_nodes(graph.step(name), outputs)[1]}
    rows = {}
    for name in planned:
        for node, why, size in unavailable(name):
            if why != "missing" and node not in written:
                rows.setdefault(node, (node, why, size, []))[3].append(name)
    return rows


def unwritten(rows, writers, running):
    """Recheck a reader after its producers have settled, including blocked producers."""
    return [row for row in rows if not writers(row[0]) & running]


def plan(graph, names, forced, entries):
    """What building *names* does, worked out from their status rows (`StepStatus.to_dict`).

    `build --dry-run` and the dashboard's Build panel both show this. A build applies the same rules,
    and settles a step that may run when its turn comes.
    """
    def local(name):
        return entries[name].get("local_status") or entries[name]["status"]

    def lacking(name):
        return [(row["node"], row["why"], row.get("size")) for row in entries[name]["unavailable"]]

    parents = graph.parents(names)
    found = Plan(planned=set(will_run(names, forced, local)))
    gated = {reader for row in gate_rows(graph, found.planned, lacking).values() for reader in row[3]}
    starting = set()  # steps that run or may run, so whatever they write may change
    for name in TopologicalSorter(parents).static_order():
        culprit = next((parent for parent in parents[name] if parent in found.unusable), None)
        if culprit is not None:
            found.unusable[name] = culprit
            continue
        planned = name in found.planned
        if not planned and starting.isdisjoint(parents[name]):
            if local(name) == "unverified":
                found.cannot[name] = lacking(name)
                found.left.add(name)
            continue
        writers = {row["node"]: set(row["producers"]) for row in entries[name]["unavailable"]}
        missing = unwritten(lacking(name), writers.__getitem__, starting)
        if not missing and name not in gated:
            starting.add(name)
            (found.run if planned else found.maybe).add(name)
            continue
        found.cannot[name] = missing
        if local(name) == "failed" or entries[name].get("incomplete"):
            found.unusable[name] = None
    # A step whose only recorded changes are inputs that another step here writes again may turn out current.
    rewritten = {(reader, node) for writer, reader, node in graph.step_edges if writer in starting}
    for name in found.run - set(forced):
        changes = entries[name].get("changes") if local(name) != "failed" else None
        if changes and all(c["kind"] in ("dependency", "boundary") and (name, c["node"]) in rewritten for c in changes):
            found.run.remove(name)
            found.maybe.add(name)
    return found


def behind(graph, names, entries):
    """The steps outside *names* whose own state keeps a result of *names* from being current, earliest first."""
    parents, names = graph.parents(graph.by_name), set(names)
    seen, waiting = set(), list(names)
    while waiting:
        for parent in parents[waiting.pop()]:
            if parent not in seen:
                seen.add(parent)
                waiting.append(parent)
    return [name for name in dependency_order(parents) if name in seen - names and name in entries
            and (entries[name].get("local_status") or entries[name]["status"]) in BLOCKING]


def missing_saved_inputs(boundary):
    """The saved inputs a build cannot start without."""
    return [item for item in boundary if item["digest"] is None and not item.get("here")]


def _shown(names, found, entries, after=()):
    """A plan as the page lists it: each step with its last duration, and the files a blocked one needs."""
    def timed(rows):
        return [{"name": name, "duration": entries[name].get("duration")} for name in names if name in rows]

    return dict(run=timed(found.run), maybe=timed(found.maybe), refused=False, behind=list(after),
                cannot=[_needs(name, found.cannot[name], entries, found.planned) for name in names if name in found.cannot])


def _needs(name, rows, entries, planned=frozenset()):
    """The files *name* lacks; when only another step's output is lacking, that step."""
    writers = {row["node"]: [p for p in row["producers"] if p in planned] for row in entries[name]["unavailable"]}
    files = {node: size for node, _, size in rows if not writers.get(node)}
    known = [size for size in files.values() if size is not None]
    return {"name": name, "files": sorted(files)[:3], "file_count": len(files),
            "bytes": sum(known) if known else None,
            "after": None if files else next((p for names in writers.values() for p in names), None)}


def _refused(graph, target, only=False):
    errors, _ = refusals(graph, [target], only)
    return errors and {"run": [], "maybe": [], "errors": [{"task_path": f.task_path, "message": f.message} for f in errors]}


def estimates(graph, steps, target):
    """What building *target* with its earlier steps, and forcing it, would do, from one status snapshot. Opens no file."""
    if errors := _refused(graph, target):
        return {"": errors, "force": errors}
    entries = {row["name"]: row for row in steps}
    names, requested, unknown = selection(graph, [target], False)
    if unknown or not requested or not set(names) <= entries.keys():
        return {}
    return {mode: _shown(names, plan(graph, names, forced, entries), entries)
            for mode, forced in (("", named_checks(graph, [target])), ("force", requested))}


def only_estimate(graph, report, steps, target):
    """What building *target* alone would do. *report* is the status of the target by itself, as `build --only` takes it,
    since saved inputs are compared only there; *steps* is a snapshot of every step."""
    if errors := _refused(graph, target, only=True):
        return errors
    entries = {entry.step.name: entry.to_dict() for entry in report.entries}
    names = list(entries)
    missing = missing_saved_inputs(report.boundary_inputs)
    if missing:  # it stops the whole selection, as in `run_build`
        readers = dict.fromkeys(reader for item in missing for reader in item["consumers"])
        return dict(run=[], maybe=[], refused=True, behind=[], cannot=[
            _needs(name, [(item["logical"], "missing", None) for item in missing if name in item["consumers"]], entries)
            for name in readers])
    after = behind(graph, names, {row["name"]: row for row in steps})
    return _shown(names, plan(graph, names, named_checks(graph, [target]), entries), entries, after)
