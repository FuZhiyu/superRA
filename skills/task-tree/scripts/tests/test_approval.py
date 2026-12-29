"""Who checked an approved task: the record, the ways to change it, and what the agent hears of it."""
import json
import os
import subprocess
import sys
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


def test_only_the_page_itself_can_approve(client, root, monkeypatch):  # noqa: F811
    url = "/api/task/02-analysis/approval"
    body = {"action": "approve", "seen": client.get(url).json()["seen"]}
    assert client.post(url, json=body, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post(url, json=body, headers={"Host": "attacker.example"}).status_code == 403
    assert client.post(url, content=json.dumps(body), headers={"Content-Type": "text/plain"}).status_code == 415
    assert client.post(url, json={"action": "archive"}).status_code == 400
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
            self.commit()

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.base), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def call(self, session, **data):
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "task_hook.py")],
            input=json.dumps({"session_id": session, "cwd": str(self.base), **data}),
            capture_output=True, text=True, cwd=self.base, env=self.env)
        assert (result.returncode, result.stderr) == (0, "")
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] if result.stdout.strip() else ""

    def message(self, session="s1"):
        return self.call(session, hook_event_name="UserPromptSubmit", prompt="go on")

    def edit(self, path, old, new, session="s1"):
        file = self.root / path / "task.md"
        file.write_text(file.read_text().replace(old, new, 1))
        return self.call(session, hook_event_name="PostToolUse", tool_name="Edit",
                         tool_input={"file_path": str(file), "old_string": old, "new_string": new})


@pytest.fixture
def agent(root):
    return Session(root)


def test_the_agent_hears_of_an_approval_once_and_which_files_to_commit(root, agent):
    assert agent.message() == ""
    approve(root, "02-analysis")
    assert agent.message() == (
        "The user changed the approval of tasks in the superRA dashboard. The task files already say so:\n\n"
        "- `02-analysis`: approved by the user\n\n"
        "Include the changed files in your next commit: `superRA/02-analysis/task.md`, `superRA/task.md`.")
    assert agent.message() == ""
    _approval.change(root, "02-analysis", "undo")
    assert "- `02-analysis`: approval undone by the user, so the task is `implemented` again" in agent.message()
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


def test_an_open_session_hears_of_an_approval_that_was_committed_with_other_work(root, agent):
    agent.message()
    approve(root, "02-analysis")
    agent.commit()
    text = agent.message()
    assert "approved by the user" in text and "commit" not in text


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
    assert len(text) < 10_000  # what Claude Code passes on whole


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


def test_an_unfinished_merge_is_left_alone(root, agent):
    write(root, "02-analysis", "approved", "reviewer")
    (root.parent / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n")
    agent.edit("02-analysis", "status: approved", "status: revise")
    assert head(root, "02-analysis") == ["status: revise", "approved_by: reviewer"]
