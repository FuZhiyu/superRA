"""Build selection and input availability for execution and snapshot estimates."""

from graphlib import CycleError, TopologicalSorter

from _repro_evidence import BLOCKING, select_steps, step_nodes
from _repro_render import capped_join, repro_command
from _repro_scope import boundary_sources


def selection(graph, targets, only):
    requested, unknown = select_steps(graph, targets)
    names = requested if only else select_steps(graph, targets, include_ancestors=True)[0]
    return names, requested, unknown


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


def uncertain(graph, planned, changes):
    """Planned steps whose only recorded changes are inputs that another planned step writes again."""
    outputs = graph.outputs.nodes
    writers = {node[0]: name for name in planned for node in step_nodes(graph.step(name), outputs)[1]}
    return {name for name in planned if changes(name) and all(
        kind == "dependency" and writers.get(node, name) != name for node, kind in changes(name))}


def estimates(graph, steps, target):
    """The three ways to build *target*, read from one status snapshot without opening any file.

    Each names the steps that run, those that may, and those that cannot run here with the files they need.
    """
    entries = {row["name"]: row for row in steps}
    names, requested, unknown = selection(graph, [target], False)
    if unknown or not requested or not set(names) <= entries.keys():
        return {}
    asked = set(named_checks(graph, [target]))

    def local(name):
        entry = entries[name]
        return entry.get("local_status") or entry["status"]

    def unavailable(name):
        return [(row["node"], row["why"], row.get("size")) for row in entries[name]["unavailable"]]

    def timed(rows):
        return [{"name": name, "duration": entries[name].get("duration")} for name in names if name in rows]

    def needs(name, rows, planned=frozenset()):
        """The files *name* lacks; when only another step's output is lacking, that step."""
        writers = {row["node"]: [p for p in row["producers"] if p in planned] for row in entries[name]["unavailable"]}
        files = {node: size for node, _, size in rows if not writers.get(node)}
        known = [size for size in files.values() if size is not None]
        return {"name": name, "files": sorted(files)[:3], "file_count": len(files),
                "bytes": sum(known) if known else None,
                "after": None if files else next((p for names in writers.values() for p in names), None)}

    def estimate(scope, forced, only=False):
        if only:
            absent = {name: {node for node, why, _ in unavailable(name) if why == "missing"}
                      for name in scope}
            # A direct alias uses its writer's portable node. A glob or a read
            # inside a directory uses the declaration, not each member's state.
            missing = [(step.name, dep.logical) for step, dep, _, _ in boundary_sources(graph, scope)
                       if graph.outputs.nodes.get(dep.resolved, (dep.logical,))[0] in absent[step.name]]
            if missing:  # a missing saved input stops the whole selection, as in `run_build`
                return dict(run=[], maybe=[], refused=True, cannot=[
                    needs(name, [(node, "missing", None) for reader, node in missing if reader == name])
                    for name in dict.fromkeys(reader for reader, _ in missing)])
        parents = graph.parents(scope)
        planned = set(will_run(scope, forced, local))
        gated = {reader for row in gate_rows(graph, planned, unavailable).values() for reader in row[3]}
        running, maybe, failed, cannot = set(), set(), set(), {}
        for name in TopologicalSorter(parents).static_order():
            if failed.intersection(parents[name]):
                failed.add(name)
                continue
            rows = unavailable(name)
            if name not in planned:
                if local(name) == "unverified":
                    cannot[name] = needs(name, rows)
                elif entries[name].get("origin") in parents:
                    maybe.add(name)
                continue
            writers = {row["node"]: set(row["producers"]) for row in entries[name]["unavailable"]}
            missing = unwritten(rows, writers.__getitem__, running)
            if name not in gated and not missing:
                running.add(name)
                continue
            if local(name) == "failed" or entries[name].get("incomplete"):
                failed.add(name)
            cannot[name] = needs(name, missing, planned)
        doubtful = uncertain(graph, running - forced, lambda name: [] if local(name) == "failed" else [
            (change["node"], change["kind"]) for change in entries[name].get("changes") or ()])
        return dict(run=timed(running - doubtful), maybe=timed(maybe | doubtful), refused=False,
                    cannot=[cannot[name] for name in names if name in cannot])

    return {"": estimate(names, asked), "only": estimate(requested, asked, only=True),
            "force": estimate(names, set(requested))}
