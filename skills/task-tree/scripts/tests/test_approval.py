"""Who checked an approved task: the record, the ways to change it, and what the agent hears of it."""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _approval
import _dashboard_live
import _dashboard_state
import _task_io
import task_check
from _comments import add_comment
from _task_status import blocking_findings
from _task_validate import validate_tree
from dashboard_fixtures import client  # noqa: F401
from task_update import fix_status_consistency, propagate_all, update_task

SCRIPTS = Path(__file__).resolve().parents[1]
BODY = "## Objective\n\nDo it.\n\n## Results\n\nDone.\n"
BLOCKING = "\n## Review Notes\n\n> 1. **[BLOCKING]** The sample stops in `2019`.\n> 2. [ADVISORY] Shorten the title.\n"


def write(root, path, status="implemented", record="", body=BODY):
    folder = root / path
    folder.mkdir(parents=True, exist_ok=True)
    line = f"approved_by: {record}\n" if record else ""
    (folder / "task.md").write_text(f'---\ntitle: "{path or "Study"}"\nstatus: {status}\n{line}depends_on: []\n---\n{body}', encoding="utf-8")


def text(root, path):
    return (root / path / "task.md").read_text(encoding="utf-8")


def head(root, path):
    return [line for line in text(root, path).split("---")[1].splitlines() if line.startswith(("status", "approved_by"))]


def log_file(root):
    return _approval.state_dir(root.parent, root) / "approvals.json"


def approve(root, path):
    return _approval.change(root, path, "approve", _approval.read_state(root, path)["seen"])


@pytest.fixture
def root(tmp_path):
    root = tmp_path / "study" / "superRA"
    write(root, "", "in-progress")
    write(root, "01-data", "implemented")
    for name in ("01-raw", "02-panel"):
        write(root, f"01-data/{name}")
    write(root, "02-analysis")
    return root


@pytest.fixture
def task_root(root):
    """The tree that the dashboard's `client` fixture serves."""
    return root


# --- The record ---


def test_the_record_stays_while_the_task_is_approved_and_goes_with_the_status(root):
    write(root, "02-analysis", "approved", "reviewer")
    update_task(root, "02-analysis", title="The analysis")
    assert head(root, "02-analysis") == ["status: approved", "approved_by: reviewer"]
    update_task(root, "02-analysis", status="revise")
    assert head(root, "02-analysis") == ["status: revise"]


@pytest.mark.parametrize("status, record, counts", [
    ("approved", "researcher", "researcher"), ("approved", "reviewer", "reviewer"), ("approved", "agent", "agent"),
    ("approved", "", ""), ("approved", "Julia", ""), ("in-progress", "researcher", ""),
])
def test_a_record_counts_only_with_a_known_value_on_an_approved_task(root, status, record, counts):
    write(root, "02-analysis", status, record)
    assert _task_io.walk_tree(root).children[1].checked_by == counts


def test_an_old_record_does_not_come_back_with_a_new_approval(root):
    write(root, "02-analysis", "in-progress", "researcher")
    update_task(root, "02-analysis", status="approved")
    assert head(root, "02-analysis") == ["status: approved"]


def test_the_check_names_a_record_that_cannot_count(root):
    write(root, "01-data", "approved", "researcher")
    write(root, "01-data/01-raw", "approved", "Julia")
    write(root, "01-data/02-panel", "approved", "agent")
    write(root, "02-analysis", "revise", "reviewer")
    tree = _task_io.walk_tree(root)
    found = {f.task_path: f.message for f in task_check.check_status_validity(tree, root)}
    assert set(found) == {"01-data", "01-data/01-raw", "02-analysis"}
    assert "with subtasks" in found["01-data"]
    assert "invalid approved_by 'Julia'; expected one of ['agent', 'reviewer', 'researcher']" in found["01-data/01-raw"]
    assert "left over" in found["02-analysis"]
    assert [w for w in validate_tree(tree) if "approved_by" in w] == [
        "01-data: approved_by does not count on a task with subtasks; remove the line",
        "01-data/01-raw: " + found["01-data/01-raw"]]


@pytest.mark.parametrize("first, second", [("researcher", "agent"), ("agent", "agent"), ("", "reviewer")])
def test_two_records_count_as_none_and_are_named(root, first, second):
    write(root, "02-analysis", "approved", second)
    file = root / "02-analysis" / "task.md"
    file.write_text(text(root, "02-analysis").replace("status: approved", f"status: approved\napproved_by: {first}"))
    tree = _task_io.walk_tree(root)
    assert tree.children[1].checked_by == ""
    problem = f"more than one approved_by ({first}, {second}), so none counts; keep one line, with who checked"
    assert [f.message for f in task_check.check_status_validity(tree, root)] == [problem]
    assert f"02-analysis: {problem}" in validate_tree(tree)
    approve(root, "02-analysis")
    assert head(root, "02-analysis") == ["status: approved", "approved_by: researcher"]


@pytest.mark.parametrize("roll_up", [propagate_all, fix_status_consistency,
                                     lambda root: _task_io.propagate_parent_status(root, "01-data/01-raw")])
def test_a_parent_never_gets_a_record(root, roll_up):
    for name in ("01-raw", "02-panel"):
        write(root, f"01-data/{name}", "approved", "researcher")
    write(root, "01-data", "implemented", "researcher")
    roll_up(root)
    assert head(root, "01-data") == ["status: approved"]
    write(root, "01-data", "approved", "researcher")
    assert _task_io.walk_tree(root).children[0].checked_by == ""
    roll_up(root)
    assert head(root, "01-data") == ["status: approved"]  # also where its status does not change


def test_propagate_removes_what_a_merge_left_behind(root):
    propagate_all(root)
    write(root, "02-analysis", "implemented", "researcher")
    assert propagate_all(root) == 1
    assert head(root, "02-analysis") == ["status: implemented"]
    assert propagate_all(root) == 0


# --- superra task update, superra task status cascade ---


def test_update_records_who_checked(root, capsys):
    update_task(root, "02-analysis", status="approved", approved_by="reviewer")
    assert head(root, "02-analysis") == ["status: approved", "approved_by: reviewer"]
    assert "not recorded" not in capsys.readouterr().out
    update_task(root, "02-analysis", approved_by="researcher")
    assert head(root, "02-analysis") == ["status: approved", "approved_by: researcher"]


def test_update_without_a_name_says_so(root, capsys):
    update_task(root, "02-analysis", status="approved")
    assert head(root, "02-analysis") == ["status: approved"]
    assert "Add `--approved-by researcher|reviewer|agent`." in capsys.readouterr().out


def test_update_keeps_a_stronger_check(root, capsys):
    write(root, "02-analysis", "approved", "researcher")
    update_task(root, "02-analysis", status="approved", approved_by="agent", title="The analysis")
    assert head(root, "02-analysis") == ["status: approved", "approved_by: researcher"]
    assert "Kept `approved_by: researcher`, a stronger check than agent." in capsys.readouterr().out
    update_task(root, "02-analysis", status="revise")
    update_task(root, "02-analysis", status="approved", approved_by="agent")
    assert head(root, "02-analysis") == ["status: approved", "approved_by: agent"]


@pytest.mark.parametrize("path, options, problem", [
    ("02-analysis", {"approved_by": "agent"}, "needs --status approved"),
    ("02-analysis", {"approved_by": "agent", "status": "revise"}, "needs --status approved"),
    ("01-data", {"approved_by": "agent", "status": "approved"}, "superra task status cascade"),
])
def test_update_refuses_a_record_that_would_not_count(root, capsys, path, options, problem):
    before = text(root, path)
    with pytest.raises(SystemExit):
        update_task(root, path, **options)
    assert problem in capsys.readouterr().err and text(root, path) == before


def test_update_and_cascade_refuse_an_open_blocking_finding(root, capsys):
    write(root, "01-data/02-panel", body=BODY + BLOCKING)
    before = {path: text(root, path) for path in ("01-data/01-raw", "01-data/02-panel")}
    for path, cascade in (("01-data/02-panel", False), ("01-data", True)):
        with pytest.raises(SystemExit):
            update_task(root, path, status="approved", cascade=cascade, approved_by="agent")
        assert "01-data/02-panel: The sample stops in 2019." in capsys.readouterr().err
    assert {path: text(root, path) for path in before} == before


@pytest.mark.parametrize("path, options", [
    ("01-data/02-panel", {}), ("01-data/02-panel", {"status": "approved"}), ("01-data", {"status": "approved", "cascade": True}),
])
def test_an_approved_task_with_an_open_finding_gets_no_new_check(root, capsys, path, options):
    write(root, "01-data/02-panel", "approved", "agent", body=BODY + BLOCKING)
    before = text(root, "01-data/02-panel")
    with pytest.raises(SystemExit):
        update_task(root, path, approved_by="researcher", **options)
    assert "The sample stops in 2019." in capsys.readouterr().err and text(root, "01-data/02-panel") == before


@pytest.mark.parametrize("by, records", [
    (None, ["", "agent", "reviewer", "researcher"]), ("agent", ["agent", "agent", "reviewer", "researcher"]),
    ("reviewer", ["reviewer", "reviewer", "reviewer", "researcher"]), ("researcher", ["researcher"] * 4),
])
def test_a_cascade_replaces_a_weaker_record_and_never_a_stronger_one(root, by, records):
    for n, record in enumerate(["", "agent", "reviewer", "researcher"]):
        write(root, f"03-more/{n}", "approved" if record else "implemented", record)
    write(root, "03-more", "implemented")
    write(root, "03-more/9", "archived")
    update_task(root, "03-more", status="approved", cascade=True, approved_by=by)
    tasks = _task_io.walk_tree(root).children[2].children
    assert [t.checked_by for t in tasks] == [*records, ""] and [t.status for t in tasks] == ["approved"] * 4 + ["archived"]
    assert head(root, "03-more") == ["status: implemented"]
    update_task(root, "03-more", status="not-started", cascade=True)
    assert all("approved_by" not in text(root, f"03-more/{n}") for n in range(4))


# --- Approve and Undo ---


@pytest.mark.parametrize("prefix, newline", [("", "\n"), ("\N{ZERO WIDTH NO-BREAK SPACE}", "\r\n")])
def test_an_approval_changes_two_lines_and_keeps_every_other_byte(root, prefix, newline):
    file = root / "02-analysis" / "task.md"
    before = prefix + '---\ntitle: "A"\nowner: me\nstatus:  implemented\ndepends_on:\n  - 01-data\n---\nstatus: x\n\napproved_by: y\n'
    file.write_bytes(before.replace("\n", newline).encode())
    file.chmod(0o600)
    approve(root, "02-analysis")
    approved = before.replace("status:  implemented\n", "status: approved\napproved_by: researcher\n")
    assert file.read_bytes() == approved.replace("\n", newline).encode() and file.stat().st_mode & 0o777 == 0o600
    _approval.change(root, "02-analysis", "undo")
    assert file.read_bytes() == before.replace("status:  ", "status: ").replace("\n", newline).encode()


def test_the_parents_follow_and_the_log_names_them(root):
    approve(root, "01-data/01-raw")
    approve(root, "01-data/02-panel")
    approve(root, "02-analysis")
    assert head(root, "01-data") == head(root, "") == ["status: approved"]
    log = json.loads(log_file(root).read_text())
    assert [changes[0]["parents"] for changes in log.values()] == [[""], ["01-data"], [""]]
    _approval.change(root, "01-data/01-raw", "undo")
    assert head(root, "01-data") == head(root, "") == ["status: implemented"]


@pytest.mark.parametrize("record", ["", "agent", "reviewer"])
def test_the_researcher_can_approve_what_somebody_else_checked(root, record):
    write(root, "02-analysis", "approved", record)
    assert _approval.read_state(root, "02-analysis")["approved_by"] == record
    approve(root, "02-analysis")
    assert head(root, "02-analysis") == ["status: approved", "approved_by: researcher"]


@pytest.mark.parametrize("path, task, reason", [
    ("01-data", {}, "follows from its subtasks"),
    ("02-analysis", {"status": "in-progress"}, "This one is now in-progress."),
    ("02-analysis", {"status": "approved", "record": "researcher"}, "already approved this task"),
    ("02-analysis", {"body": BODY + BLOCKING}, "a blocking review finding is open"),
    ("02-analysis", {"body": BODY + BLOCKING, "status": "approved", "record": "agent"}, "a blocking review finding is open"),
    ("02-analysis", {"body": BODY + BLOCKING + BLOCKING.replace("## Review Notes", "")}, "2 blocking review findings are open"),
])
def test_the_server_refuses_what_cannot_be_approved(root, path, task, reason):
    write(root, path, **task)
    before = text(root, path)
    with pytest.raises(_approval.Refused, match=reason):
        approve(root, path)
    assert text(root, path) == before
    findings = _approval.read_state(root, path)["findings"]
    assert findings == (["The sample stops in 2019."] * len(findings) if "finding" in reason else [])
    assert bool(findings) == ("finding" in reason)


def test_a_change_after_the_panel_opened_is_neither_lost_nor_approved(root):
    seen = _approval.read_state(root, "02-analysis")["seen"]
    write(root, "02-analysis", body=BODY + "\nThe agent added this.\n")
    after = text(root, "02-analysis")
    with pytest.raises(_approval.Refused, match="has changed since you opened this"):
        _approval.change(root, "02-analysis", "approve", seen)
    assert text(root, "02-analysis") == after


@pytest.mark.parametrize("action, status", [("approve", "implemented"), ("undo", "approved")])
def test_an_edit_at_the_very_moment_is_not_lost(root, monkeypatch, action, status):
    write(root, "02-analysis", status)
    seen = _approval.read_state(root, "02-analysis")["seen"]
    real = Path.write_bytes

    def agent_writes_too(self, data):
        write(root, "02-analysis", "revise")
        return real(self, data)
    monkeypatch.setattr(Path, "write_bytes", agent_writes_too)
    with pytest.raises(_approval.Refused, match="nothing was saved"):
        _approval.change(root, "02-analysis", action, seen)
    assert head(root, "02-analysis") == ["status: revise"]
    assert [p.name for p in (root / "02-analysis").iterdir()] == ["task.md"]


def test_undo_needs_an_approval(root):
    for path in ("02-analysis", "01-data"):
        write(root, "01-data", "approved")
        with pytest.raises(_approval.Refused, match="no approval to undo"):
            _approval.change(root, path, "undo")


def test_a_file_with_two_status_lines_is_refused(root):
    file = root / "02-analysis" / "task.md"
    file.write_text(text(root, "02-analysis").replace("status: ", "status: revise\nstatus: ", 1))
    before = file.read_text()
    with pytest.raises(_approval.Refused, match="cannot be read"):
        approve(root, "02-analysis")
    assert file.read_text() == before


def test_a_finding_without_text_still_counts():
    assert blocking_findings("- [blocking]\n") == ["(no text on this line)"]


# --- The routes ---


def test_the_page_reads_approves_and_undoes(client, root):  # noqa: F811
    url = "/api/task/02-analysis/approval"
    state = client.get(url).json()
    assert (state["status"], state["refusal"]) == ("implemented", "")
    assert client.post(url, json={"action": "approve"}).status_code == 409
    assert client.post(url, json={"action": "approve", "seen": state["seen"]}).json() == {"status": "approved", "approved_by": "researcher"}
    assert client.post(url, json={"action": "approve", "seen": state["seen"]}).status_code == 409
    assert client.post(url, json={"action": "undo"}).json() == {"status": "implemented", "approved_by": ""}
    answer = client.post(url, json={"action": "undo"})
    assert (answer.status_code, answer.json()["detail"]) == (409, "There is no approval to undo. This task is now implemented.")


@pytest.mark.parametrize("action", ["archive", ["approve"], {"approve": 1}, None, 1])
def test_a_malformed_action_is_refused(client, root, action):  # noqa: F811
    answer = client.post("/api/task/02-analysis/approval", json={"action": action})
    assert (answer.status_code, answer.json()["detail"]) == (400, "Expected the action approve or undo")


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write everywhere")
@pytest.mark.parametrize("name, mode", [("task.md", 0o444), ("", 0o555)])
def test_a_read_only_task_is_left_alone(client, root, name, mode):  # noqa: F811
    url, locked = "/api/task/02-analysis/approval", root / "02-analysis" / name
    seen, before = client.get(url).json()["seen"], locked.stat().st_mode
    locked.chmod(mode)
    try:
        answer = client.post(url, json={"action": "approve", "seen": seen})
    finally:
        locked.chmod(before)
    assert (answer.status_code, answer.json()["detail"]) == (
        409, "This task file or its folder is read-only, so nothing was saved. Make it writable, then try again.")
    assert head(root, "02-analysis") == ["status: implemented"] and not log_file(root).exists()


def test_only_the_page_itself_can_approve(client, root, monkeypatch):  # noqa: F811
    url = "/api/task/02-analysis/approval"
    body = {"action": "approve", "seen": client.get(url).json()["seen"]}
    assert client.post(url, json=body, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post(url, json=body, headers={"Host": "attacker.example"}).status_code == 403
    assert client.post(url, content=json.dumps(body), headers={"Content-Type": "text/plain"}).status_code == 415
    assert client.post("/api/task/09-none/approval", json=body).status_code == 404
    monkeypatch.setattr(_dashboard_state, "DOC_MODE", True)
    assert client.get(url).status_code == client.post(url, json=body).status_code == 403
    assert head(root, "02-analysis") == ["status: implemented"]


def test_a_page_that_connects_again_gets_a_change_of_the_record_alone(root):
    write(root, "02-analysis", "approved", "agent")
    before = _dashboard_live._tree_snapshot(_dashboard_state._build_worktree_state("w", root))
    write(root, "02-analysis", "approved", "reviewer")
    assert _dashboard_live._tree_snapshot(_dashboard_state._build_worktree_state("w", root)) != before


# --- What the agent sees ---


class Session:
    """Hook calls as Claude Code makes them, in a project under git unless told otherwise."""

    def __init__(self, root, git=True):
        self.root, self.base = root, root.parent
        self.env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        if git:
            self.git("init", "-q")
            self.commit_before()

    def git(self, *args, fails=False, **env):
        run = subprocess.run(["git", "-C", str(self.base), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                             capture_output=True, env={**self.env, "GIT_EDITOR": "true", **env})
        assert bool(run.returncode) == fails, run.stderr

    def commit(self, **env):
        self.git("add", "-A")
        self.git("commit", "-qm", "x", **env)

    def commit_before(self):
        """A commit from before the user's clicks."""
        self.commit(GIT_COMMITTER_DATE="2026-01-01T12:00:00")

    def call(self, session, **data):
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "task_hook.py")],
            input=json.dumps({"session_id": session, "cwd": str(self.base), **data}),
            capture_output=True, text=True, cwd=self.base, env=self.env)
        assert (result.returncode, result.stderr) == (0, "")
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] if result.stdout.strip() else ""

    def message(self, session="s1"):
        return self.call(session, hook_event_name="UserPromptSubmit", prompt="go on")

    def bash(self, command, session="s1"):
        return self.call(session, hook_event_name="PostToolUse", tool_name="Bash", tool_input={"command": command})

    def edit(self, path, old, new, session="s1"):
        file = self.root / path / "task.md"
        file.write_text(file.read_text().replace(old, new, 1))
        return self.call(session, hook_event_name="PostToolUse", tool_name="Edit",
                         tool_input={"file_path": str(file), "old_string": old, "new_string": new})


@pytest.fixture
def agent(root):
    return Session(root)


def dashboard(root, path, *actions):
    """The user's clicks, a minute ago: git keeps the time of a commit only to the second."""
    for action in actions:
        _approval.change(root, path, action, _approval.read_state(root, path)["seen"])
    log = json.loads(log_file(root).read_text())
    for change in log[path]:
        change["time"] = (datetime.fromisoformat(change["time"]) - timedelta(minutes=1)).isoformat()
    log_file(root).write_text(json.dumps(log))


def test_the_agent_hears_of_an_approval_once_and_which_files_to_commit(root, agent):
    assert agent.message() == ""
    approve(root, "02-analysis")
    assert agent.message() == (
        "The user changed the approval of tasks in the superRA dashboard. The task files already say so:\n\n"
        "- `02-analysis`: approved by the user\n\n"
        "Include the changed files in your next commit: `superRA/02-analysis/task.md`, `superRA/task.md`.")
    assert agent.message() == ""
    _approval.change(root, "02-analysis", "undo")
    assert ("- `02-analysis`: approval undone by the user, so the task is `implemented` again. "
            "Approve it again only when the user asks for it.") in agent.message()
    assert agent.message() == ""


def test_an_approval_that_was_undone_before_the_next_message_is_no_news(root, agent):
    agent.message()
    approve(root, "02-analysis")
    _approval.change(root, "02-analysis", "undo")
    assert agent.message() == ""
    write(root, "02-analysis", "approved", "reviewer")
    approve(root, "02-analysis")
    _approval.change(root, "02-analysis", "undo")
    assert "approval undone" in agent.message()


def test_a_new_session_hears_only_of_what_is_not_committed(root, agent):
    approve(root, "02-analysis")
    assert "approved by the user" in agent.message("s1") and "approved by the user" in agent.message("s2")
    agent.commit()
    assert agent.message("s3") == ""


def test_a_committed_approval_is_no_news_in_an_open_session_either(root, agent):
    agent.message()
    approve(root, "02-analysis")
    agent.commit()
    assert agent.message() == ""


# An old change must not pass for a new one, nor the agent's change for the user's.


@pytest.mark.parametrize("actions, now", [(["approve"], ["approved", "researcher"]), (["approve", "undo"], ["implemented"])])
def test_other_edits_of_a_task_do_not_make_a_committed_change_news(root, agent, actions, now):
    dashboard(root, "02-analysis", *actions)
    agent.commit()
    write(root, "02-analysis", *now, body=BODY + "\nThe agent added this.\n")
    assert agent.message("s1") == agent.message("s2") == ""


def test_an_undo_is_not_the_cause_of_what_the_agent_did_later(root, agent):
    dashboard(root, "02-analysis", "approve", "undo")
    agent.commit()
    write(root, "02-analysis", "in-progress")
    agent.commit()
    write(root, "02-analysis", "implemented")
    assert agent.message() == ""


@pytest.mark.parametrize("edits_reach", ["the hook", "the hook, by a script", "a commit"])
def test_a_task_that_the_agent_reopened_was_not_undone_by_the_user(root, agent, edits_reach):
    """The user undoes an approval, approves in chat after all, and the agent reopens the task later."""
    write(root, "02-analysis", "approved", "researcher")
    agent.commit_before()
    dashboard(root, "02-analysis", "undo")
    if edits_reach == "the hook":
        agent.edit("02-analysis", "status: implemented", "status: approved\napproved_by: researcher")
    elif edits_reach == "the hook, by a script":
        assert "approval undone by the user" in agent.message()
        write(root, "02-analysis", "approved", "researcher")
        agent.bash("python3 set_status.py")
    else:
        agent.commit()
        write(root, "02-analysis", "approved", "researcher")
        agent.commit()
    write(root, "02-analysis", "implemented")
    assert agent.message("s2") == ""


def test_a_status_set_by_command_is_not_the_users(root, agent):
    write(root, "01-data/01-raw", "approved", "researcher")
    write(root, "02-analysis", "approved", "researcher")
    agent.commit_before()
    for path, parent, options in (("02-analysis", "02-analysis", {}), ("01-data/01-raw", "01-data", {"cascade": True})):
        dashboard(root, path, "undo")
        update_task(root, parent, status="approved", approved_by="researcher", **options)
        write(root, path, "implemented")
    assert agent.message() == ""


def test_an_approval_stays_news_when_only_the_text_is_committed(root, agent):
    dashboard(root, "02-analysis", "approve")
    approved = text(root, "02-analysis")
    write(root, "02-analysis", "implemented", body=BODY + "\nMore.\n")
    agent.commit()
    (root / "02-analysis" / "task.md").write_text(approved + "\nMore.\n")
    assert "`02-analysis`: approved by the user" in agent.message()


def test_only_files_with_another_status_are_to_be_committed(root, agent):
    agent.message()
    write(root, "", "in-progress", body=BODY + "\nSomebody is writing here.\n")
    write(root, "01-data", "implemented", body=BODY + "\nAnd here.\n")
    approve(root, "01-data/01-raw")
    assert agent.message().endswith("next commit: `superRA/01-data/01-raw/task.md`, `superRA/task.md`.")


def test_a_file_with_somebody_elses_text_is_not_to_be_committed(root, agent):
    """The task above gets its committed status back, so only the text that is being written differs."""
    write(root, "02-analysis/01-only", "implemented")
    propagate_all(root)
    agent.commit_before()
    agent.message()
    file = root / "02-analysis" / "task.md"
    file.write_text(file.read_text() + "\nSomebody is writing here.\n")
    approve(root, "02-analysis/01-only")
    assert "`superRA/02-analysis/task.md`" in agent.message()
    _approval.change(root, "02-analysis/01-only", "undo")
    message = agent.message()
    assert "approval undone" in message and "commit" not in message


@pytest.mark.parametrize("now", [["revise"], ["approved", "agent"], ["approved"]])
def test_an_approval_that_somebody_changed_since_is_no_news(root, agent, now):
    dashboard(root, "02-analysis", "approve")
    write(root, "02-analysis", *now)
    assert agent.message() == ""


def test_an_entry_of_an_earlier_version_silences_no_other(root, agent):
    dashboard(root, "01-data/01-raw", "approve")
    dashboard(root, "02-analysis", "approve")
    log = json.loads(log_file(root).read_text())
    del log["01-data/01-raw"][0]["title"], log["01-data/01-raw"][0]["committed"]
    log_file(root).write_text(json.dumps(log))
    message = agent.message()
    assert "`02-analysis`: approved by the user" in message and "01-raw" not in message


def test_an_approval_is_told_when_its_file_is_on_this_computer_again(root, monkeypatch):
    """Opening a file that is stored online only would download it while the message waits."""
    dashboard(root, "02-analysis", "approve")
    news = lambda: _approval.news(root, lambda key: False, lambda key: False, True, lambda: False)  # noqa: E731
    monkeypatch.setattr(_approval, "path_online_only", lambda path: Path(path) == root / "02-analysis" / "task.md")
    monkeypatch.setattr(_approval, "read_state", lambda *a: pytest.fail("opened"))
    assert news() == ([], [])
    monkeypatch.undo()
    items, keys = news()
    assert [item["path"] for item in items] == ["02-analysis"] and len(keys) == 1


def test_a_stashed_approval_is_told_once_it_is_back(root, agent):
    dashboard(root, "02-analysis", "approve")
    agent.git("stash")
    assert agent.message("s1") == ""
    agent.git("stash", "pop")
    assert "approved by the user" in agent.message("s2")


def test_another_branch_has_its_own_approvals(root, agent):
    """The user approved and undid it on one branch. On the other the agent approved it, then reopens it."""
    agent.git("switch", "-qc", "other")
    write(root, "02-analysis", "approved", "agent")
    agent.commit_before()
    agent.git("switch", "-q", "-")
    dashboard(root, "02-analysis", "approve", "undo")
    agent.git("switch", "-q", "other")
    write(root, "02-analysis", "implemented")
    assert agent.message() == ""


def test_an_undo_on_one_branch_is_not_the_cause_on_another(root, agent):
    """Both branches start from the approved task. The user's undo is committed on one of them."""
    write(root, "02-analysis", "approved", "researcher")
    agent.commit_before()
    agent.git("branch", "other")
    dashboard(root, "02-analysis", "undo")
    agent.commit()
    agent.git("switch", "-q", "other")
    write(root, "02-analysis", "implemented")
    assert agent.message() == ""


def test_an_uncommitted_approval_moves_to_another_branch(root, agent):
    dashboard(root, "02-analysis", "approve")
    agent.git("switch", "-qc", "other")
    assert "approved by the user" in agent.message()


@pytest.mark.parametrize("operation, finish", [
    (["merge", "--no-ff", "side"], ["commit", "-qm", "merged"]), (["cherry-pick", "side"], ["cherry-pick", "--continue"]),
    (["rebase", "start"], ["rebase", "--continue"]),
])
def test_an_unfinished_merge_or_rebase_brings_no_news(root, agent, operation, finish):
    """The approval comes in with a commit. The message comes while another file still has a conflict."""
    notes = root.parent / "notes.txt"
    notes.write_text("old\n")
    agent.commit()
    main = "start"
    agent.git("switch", "-qc", main)
    agent.git("switch", "-qc", "side")
    dashboard(root, "02-analysis", "approve")
    notes.write_text("side\n")
    agent.commit()
    agent.git("switch", "-q", main)
    notes.write_text("main\n")
    agent.commit()
    if operation[0] == "rebase":
        agent.git("switch", "-q", "side")
    agent.git(*operation, fails=True)
    assert head(root, "02-analysis") == ["status: approved", "approved_by: researcher"]
    assert agent.message("s1") == ""
    notes.write_text("both\n")
    agent.git("add", "-A")
    agent.git(*finish)
    assert agent.message("s1") == agent.message("s2") == ""


def test_an_approval_that_git_sets_aside_during_a_rebase_is_told_afterwards(root, agent):
    notes = root.parent / "notes.txt"
    for branch, words in (("start", "old"), ("side", "side"), ("start", "main")):
        agent.git("switch", "-q", *([] if words == "main" else ["-c"]), branch)
        notes.write_text(words)
        agent.commit()
    agent.git("switch", "-q", "side")
    agent.message()
    dashboard(root, "02-analysis", "approve")
    agent.git("rebase", "-q", "--autostash", "start", fails=True)
    assert head(root, "02-analysis") == ["status: implemented"] and agent.message() == ""
    notes.write_text("both")
    agent.git("add", "notes.txt")
    agent.git("rebase", "--continue")
    assert "approved by the user" in agent.message() and agent.message() == ""


@pytest.mark.parametrize("title", ["02-analysis", "Another task"])
def test_another_task_in_the_same_folder_was_not_approved(root, agent, title):
    write(root, "02-analysis", "approved", "researcher")
    agent.commit_before()
    dashboard(root, "02-analysis", "undo")
    (root / "02-analysis").rename(root / "04-analysis")
    write(root, "02-analysis", "implemented")
    file = root / "02-analysis" / "task.md"
    file.write_text(file.read_text().replace('"02-analysis"', f'"{title}"'))
    assert bool(agent.message()) == (title == "02-analysis")


@pytest.mark.parametrize("ignored", [False, True])
def test_without_git_one_session_hears_of_it(root, ignored):
    agent = Session(root, git=ignored)
    if ignored:
        (root.parent / ".gitignore").write_text("superRA/\n")
        agent.git("rm", "-rq", "--cached", "superRA")
        agent.commit()
    approve(root, "02-analysis")
    text = agent.message("s1")
    assert "approved by the user" in text and "commit" not in text
    assert agent.message("s2") == ""


def test_what_the_agent_changes_itself_is_never_announced(root, agent):
    agent.message()
    agent.edit("02-analysis", "status: implemented", "status: approved\napproved_by: researcher")
    update_task(root, "01-data/01-raw", status="approved", approved_by="reviewer")
    assert agent.message() == ""
    approve(root, "01-data/02-panel")
    agent.edit("01-data/02-panel", "status: approved", "status: revise")
    assert agent.message() == ""


def test_a_damaged_log_or_a_task_that_moved_costs_no_message(root, agent):
    agent.message()
    approve(root, "02-analysis")
    (root / "02-analysis").rename(root / "04-analysis")
    assert agent.message() == ""
    log = log_file(root)
    for damaged in ("{", "[]", '{"04-analysis": []}'):
        log.write_text(damaged)
        add_comment(root / "04-analysis", "Objective", 0, "Do it.", damaged, author="A")
        assert damaged in agent.message()


def test_many_approvals_and_long_comments_fit_in_one_message(root, agent):
    write(root, "05-more")
    for n in range(12):
        path = f"05-more/{n:02d}-a-task-with-quite-a-long-name-of-its-own"
        write(root, path)
        add_comment(root / path, "Objective", 0, "Do it.", "x" * 900, author="Coauthor with a long name")
    for task in _task_io.walk_tree(root).children[-1].children:
        approve(root, task.path)
    text = agent.message()
    assert text.count("approved by the user") == 10 and "- and 2 earlier change(s)" in text
    assert "and 4 more, which `git status` lists" in text and text.count("- Comment ") == 10
    assert "2 older open comment(s) are not shown." in text
    assert len(text) < 10_000  # what Claude Code passes on whole


def test_long_task_names_do_not_push_the_message_over_its_size(root, agent):
    parent = "/".join(["06-" + "n" * 100] * 6)
    for n in range(1, 7):
        write(root, "/".join(parent.split("/")[:n]))
    for n in range(12):
        write(root, f"{parent}/{n:02d}")
        add_comment(root / parent / f"{n:02d}", "Objective", 0, "<b>" * 40, "<i>\n" * 300, author="<u>" * 40)
        approve(root, f"{parent}/{n:02d}")
    text = agent.message()
    assert "approved by the user" in text and "- Comment " in text and "older open comment(s) are not shown" in text
    assert len(text) < 10_000


# --- The hook after an edit ---


@pytest.mark.parametrize("path, old, new", [
    ("02-analysis", "status: approved", "status: revise"),
    ("01-data", "depends_on: []", "depends_on:\n  - 02-analysis"),
])
def test_an_edit_that_leaves_an_old_record_behind_loses_it(root, agent, path, old, new):
    write(root, path, "approved", "reviewer")
    before = text(root, path)
    feedback = agent.edit(path, old, new)
    assert f"{path}: removed `approved_by`, because it counts only on an approved task without subtasks." in feedback
    assert "approved_by" not in text(root, path)
    if path == "02-analysis":
        assert text(root, path) == before.replace(old, new).replace("approved_by: reviewer\n", "")


def test_an_edit_that_records_a_check_keeps_it(root, agent):
    feedback = agent.edit("02-analysis", "status: implemented", "status: approved\napproved_by: reviewer")
    assert head(root, "02-analysis") == ["status: approved", "approved_by: reviewer"] and "approved_by" not in feedback
    assert "invalid approved_by 'Julia'" in agent.edit("02-analysis", "approved_by: reviewer", "approved_by: Julia")


def test_a_leftover_goes_before_the_next_message_too(root, agent):
    """The status is changed by hand between two messages, and the agent approves the task later."""
    dashboard(root, "02-analysis", "approve")
    agent.message()
    file = root / "02-analysis" / "task.md"
    file.write_text(file.read_text().replace("status: approved", "status: implemented"))
    assert agent.message() == (
        "superRA corrected task files that changed since your last step:\n\n"
        "- 02-analysis: removed `approved_by`, because it counts only on an approved task without subtasks.")
    assert head(root, "02-analysis") == ["status: implemented"] and agent.message() == ""
    assert "approved_by" not in agent.edit("02-analysis", "status: implemented", "status: approved")
    assert _approval.read_state(root, "02-analysis")["approved_by"] == ""


def test_a_first_subtask_made_by_hand_takes_the_record_too(root, agent):
    write(root, "02-analysis", "approved", "researcher")
    agent.message()
    write(root, "02-analysis/01-first", "approved", "agent")
    assert "- 02-analysis: removed `approved_by`" in agent.message()
    assert head(root, "02-analysis") == ["status: approved"]


def test_the_correction_does_not_pass_for_an_edit_of_the_agent(root, agent):
    write(root, "02-analysis", "approved", "researcher")
    agent.message()
    file = root / "02-analysis" / "task.md"
    file.write_text(file.read_text().replace("status: approved", "status: implemented").replace(
        "depends_on: []", "depends_on: [09-missing]"))
    assert "removed `approved_by`" in agent.message()
    assert agent.bash("ls") == ""


def test_a_second_record_is_named_after_the_edit(root, agent):
    write(root, "02-analysis", "approved", "researcher")
    assert "more than one approved_by (agent, researcher)" in agent.edit(
        "02-analysis", "status: approved", "status: approved\napproved_by: agent")


@pytest.mark.parametrize("status", ["approved", "implemented"])
def test_the_first_subtask_takes_the_record_from_its_parent(root, agent, status):
    write(root, "02-analysis", status, "researcher")
    agent.message()
    write(root, "02-analysis/01-first", "approved", "agent")
    agent.edit("02-analysis/01-first", "Done.", "Done well.")
    assert head(root, "02-analysis") == ["status: approved"]


def test_an_unfinished_merge_is_left_alone(root, agent):
    write(root, "02-analysis", "approved", "reviewer")
    (root.parent / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n")
    agent.edit("02-analysis", "status: approved", "status: revise")
    assert head(root, "02-analysis") == ["status: revise", "approved_by: reviewer"]
    (root / "02-analysis" / "task.md").write_text(text(root, "02-analysis").replace("revise", "implemented"))
    assert agent.message() == "" and head(root, "02-analysis") == ["status: implemented", "approved_by: reviewer"]
