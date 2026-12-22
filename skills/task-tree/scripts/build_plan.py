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
    """Price the three menu choices from one status snapshot without reading any files."""
    entries = {row["name"]: row for row in steps}
    names, requested, unknown = selection(graph, [target], False)
    if unknown or not requested or not set(names) <= entries.keys():
        return {}
    targets = set(requested)

    def local(name):
        entry = entries[name]
        return entry.get("local_status") or entry["status"]

    def unavailable(name):
        return [(row["node"], row["why"], row.get("size")) for row in entries[name]["unavailable"]]

    def estimate(scope, forced, only=False):
        if only:
            absent = {name: {node for node, why, _ in unavailable(name) if why == "missing"}
                      for name in scope}
            # A direct alias uses its writer's portable node. A glob or a read
            # inside a directory uses the declaration, not each member's state.
            missing = [(dep.logical, producer.name)
                       for step, dep, producer, _ in boundary_sources(graph, scope)
                       if graph.outputs.nodes.get(dep.resolved, (dep.logical,))[0] in absent[step.name]]
            refusal = saved_input_error(missing, repro_command("status", [target], "--only", "--json"))
            if refusal:
                files = sorted({logical for logical, _ in missing})
                return dict(run=0, blocked=len(scope), files=files[:3], file_count=len(files), refusal=refusal)
        parents = graph.parents(scope)
        planned = set(will_run(scope, forced, local))
        files = gate_rows(graph, planned, unavailable)
        gated = {reader for row in files.values() for reader in row[3]}
        running, failed, blocked = set(), set(), set()
        maybe = needs = online = 0
        for name in TopologicalSorter(parents).static_order():
            if failed.intersection(parents[name]):
                failed.add(name)
                continue
            if name not in planned:
                upstream = entries[name].get("origin") in parents
                if local(name) == "unverified":
                    needs += upstream
                    online += not upstream
                else:
                    maybe += upstream
                continue
            writers = {row["node"]: set(row["producers"]) for row in entries[name]["unavailable"]}
            missing = unwritten(unavailable(name), writers.__getitem__, running)
            if name in gated or missing:
                blocked.add(name)
                if local(name) == "failed":
                    failed.add(name)
                for node, why, size in missing:
                    if not writers[node] & planned:
                        files.setdefault(node, (node, why, size, []))
            else:
                running.add(name)
        durations = [entries[name]["duration"] for name in running if entries[name].get("duration") is not None]
        sizes = [row[2] for row in files.values() if row[2] is not None]
        return dict(run=len(running), duration=sum(durations), unknown=len(running) - len(durations),
                    maybe=maybe, needs=needs, online=online, blocked=len(blocked),
                    files=sorted(files)[:3], file_count=len(files), bytes=sum(sizes) if sizes else None)

    return {"": estimate(names, set()), "only": estimate(requested, set(), only=True), "force": estimate(names, targets)}
