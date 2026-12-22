"""Offline tests for the library-writing commands of zotero_tool.py.

A small in-memory library stands in for Zotero, so no test needs Zotero, a
network, or pyzotero. All papers are invented.
"""

from __future__ import annotations

import copy
import json
import sys
from types import ModuleType

import pytest
import zotero_tool as zt


class FakeZotero:
    """The part of the pyzotero client that the commands use."""

    def __init__(self) -> None:
        self.cols = {
            "COLROOT1": ("Review", ""),
            "COLSCRN1": ("To screen", "COLROOT1"),
            "COLKEPT1": ("Kept", "COLROOT1"),
            "COLOTHR1": ("Other", ""),
            "COLKEPT2": ("Kept", "COLOTHR1"),
        }
        self.store: dict[str, dict] = {}
        self.writes = 0
        self.put("PAPER001", title="Slow Moving Prices", DOI="10.1000/Slow.1", collections=["COLSCRN1"], tags=["mine"])
        self.put("PAPER002", title="A Working Paper", collections=["COLKEPT1"], tags=["read-agent"])
        self.put("NOTE0001", itemType="note", parentItem="PAPER001", note="<h1>Old</h1>")
        self.put("ATTACH01", itemType="attachment", parentItem="PAPER001", title="pdf")

    def put(self, key: str, tags=(), **data) -> dict:
        data = {
            "key": key,
            "version": 1,
            "itemType": "journalArticle",
            "collections": [],
            **data,
            "tags": [t if isinstance(t, dict) else {"tag": t} for t in tags],
        }
        self.store[key] = {"key": key, "data": data}
        return self.store[key]

    def everything(self, result):
        return result

    def collections(self):
        return [
            {"data": {"key": k, "name": n, "parentCollection": p or False}}
            for k, (n, p) in self.cols.items()
        ]

    def create_collections(self, payload):
        key = f"COLNEW{len(self.cols):02d}"
        self.cols[key] = (payload[0]["name"], payload[0]["parentCollection"])
        self.writes += 1
        return {"success": {"0": key}}

    def top(self):
        return copy.deepcopy([i for i in self.store.values() if not i["data"].get("parentItem")])

    def collection_items_top(self, col):
        return [i for i in self.top() if col in i["data"]["collections"]]

    def item(self, key):
        return copy.deepcopy(self.store[key])

    def children(self, key):
        return copy.deepcopy([i for i in self.store.values() if i["data"].get("parentItem") == key])

    def update_item(self, item):
        item["data"]["version"] += 1
        self.store[item["data"]["key"]] = copy.deepcopy(item)
        self.writes += 1

    def create_items(self, payload):
        key = f"NEWITEM{len(self.store)}"
        self.put(key, **copy.deepcopy(payload[0]))
        self.writes += 1
        return {"success": {"0": key}}

    def item_type_fields(self, _type):
        return []

    def item_creator_types(self, _type):
        return []


@pytest.fixture
def zot(monkeypatch):
    fake = FakeZotero()
    monkeypatch.setattr(zt, "make_client", lambda **_: (fake, "local"))
    return fake


def run(capsys, *argv: str) -> "tuple[int, dict | None, str]":
    code = zt.main(list(argv))
    out = capsys.readouterr()
    return code, json.loads(out.out) if out.out else None, out.err


def test_no_command_deletes():
    commands = zt.build_parser()._subparsers._group_actions[0].choices
    assert not [c for c in commands if "delete" in c or "trash" in c]


def test_local_write_without_a_key_names_the_authorize_command(monkeypatch):
    package, client, helpers = (ModuleType(f"pyzotero{n}") for n in ("", ".zotero", "._helpers"))
    client.Zotero = None
    helpers.load_local_key = lambda: (None, None)
    for module in (package, client, helpers):
        monkeypatch.setitem(sys.modules, module.__name__, module)
    with pytest.raises(RuntimeError, match="authorize"):
        zt.make_client(prefer="local", write=True)


def test_collection_resolves_by_key_path_or_unique_name(zot):
    paths = zt.collection_paths(zot)
    assert paths["COLKEPT1"] == "Review/Kept"
    assert zt.resolve_collection(paths, "review/kept") == "COLKEPT1"
    assert zt.resolve_collection(paths, "COLKEPT1") == "COLKEPT1"
    assert zt.resolve_collection(paths, "To screen") == "COLSCRN1"
    with pytest.raises(RuntimeError, match="ambiguous"):
        zt.resolve_collection(paths, "Kept")
    with pytest.raises(RuntimeError, match="create-collection"):
        zt.resolve_collection(paths, "Missing")


def test_create_collection_reuses_existing_parts(zot, capsys):
    code, out, _ = run(capsys, "create-collection", "Review/Dropped", "Review/Kept")
    assert code == 0
    assert [(c["path"], c["created"]) for c in out["collections"]] == [
        ("Review/Dropped", True),
        ("Review/Kept", False),
    ]
    assert zot.writes == 1


def test_list_filters_by_collection_and_tag(zot, capsys):
    _, out, _ = run(capsys, "list", "--collection", "Review")
    assert out["count"] == 0
    _, out, _ = run(capsys, "list", "--collection", "Review", "--recursive")
    assert {i["key"] for i in out["items"]} == {"PAPER001", "PAPER002"}
    _, out, _ = run(
        capsys, "list", "--collection", "Review", "--recursive", "--without-tag", "read-agent"
    )
    assert [i["key"] for i in out["items"]] == ["PAPER001"]
    assert out["items"][0]["collections"] == ["Review/To screen"]
    assert run(capsys, "list")[0] == 1


def test_move_changes_only_the_named_collections(zot, capsys):
    zot.store["PAPER001"]["data"]["collections"] = ["COLSCRN1", "COLOTHR1"]
    _, out, _ = run(
        capsys, "move", "PAPER001", "--from", "Review/To screen", "--to", "Review/Kept"
    )
    assert out["items"][0]["collections"] == ["Other", "Review/Kept"]
    _, out, _ = run(capsys, "move", "PAPER001", "--to", "Review/Kept")
    assert out["items"][0]["changed"] is False
    assert zot.writes == 1


def test_tag_keeps_the_other_tags(zot, capsys):
    run(capsys, "tag", "PAPER001", "--add", "read-agent", "--add", "mine")
    assert [t["tag"] for t in zot.store["PAPER001"]["data"]["tags"]] == ["mine", "read-agent"]
    run(capsys, "tag", "PAPER001", "--remove", "read-agent")
    assert [t["tag"] for t in zot.store["PAPER001"]["data"]["tags"]] == ["mine"]


@pytest.mark.parametrize(
    ("new", "status"),
    [
        ({"title": "Renamed", "DOI": "https://doi.org/10.1000/slow.1"}, "exists"),
        ({"title": "Renamed", "extra": "DOI: 10.1000/SLOW.1"}, "exists"),
        ({"title": "A working paper.", "DOI": "10.1000/published"}, "possible_duplicate"),
        ({"title": "Something Else", "DOI": "10.1000/other"}, "new"),
    ],
)
def test_match_existing(zot, new, status):
    assert zt.match_existing(new, zot.top())[0] == status


def add_one(zot, item, *flags):
    args = zt.build_parser().parse_args(["add", "x", "--tag", "new", *flags])
    return zt.add_one(
        zot, zt.collection_paths(zot), zot.top(), "x",
        {"itemType": "journalArticle", **item}, ["COLSCRN1"], args,
        lambda item, *_: (dict(item), []),
    )


def test_add_files_the_copy_the_library_already_has(zot):
    zot.store["PAPER001"]["data"]["collections"] = ["COLOTHR1"]
    out = add_one(zot, {"title": "Slow Moving Prices", "DOI": "10.1000/slow.1"})
    assert out["status"] == "exists" and out["key"] == "PAPER001"
    assert out["collections"] == ["Other", "Review/To screen"]
    assert out["tags"] == ["mine", "new"]


def test_add_reports_a_title_match_without_saving(zot):
    out = add_one(zot, {"title": "A Working Paper", "DOI": "10.1000/published"})
    assert out["status"] == "possible_duplicate"
    assert [m["key"] for m in out["matches"]] == ["PAPER002"]
    assert zot.writes == 0
    out = add_one(zot, {"title": "A Working Paper", "DOI": "10.1000/published"}, "--allow-duplicate")
    assert out["status"] == "created" and out["collections"] == ["Review/To screen"]


def test_note_is_created_then_replaced_only_when_unchanged(zot, capsys, tmp_path):
    html = tmp_path / "note.html"
    html.write_text("<h1>Review</h1><p>New</p>")
    code, out, _ = run(capsys, "note", "PAPER001", "--html", str(html))
    assert code == 0 and out["replaced"] is False and out["key"] != "NOTE0001"

    _, notes, _ = run(capsys, "notes", "PAPER001")
    version = next(n["version"] for n in notes["notes"] if n["key"] == "NOTE0001")
    zot.update_item(zot.item("NOTE0001"))  # the researcher edits it meanwhile
    replace = ("note", "PAPER001", "--html", str(html), "--replace", "NOTE0001", "--version")
    code, _, err = run(capsys, *replace, str(version))
    assert code == 1 and "changed since" in err
    assert zot.store["NOTE0001"]["data"]["note"] == "<h1>Old</h1>"
    code, _, _ = run(capsys, *replace, str(version + 1))
    assert code == 0 and "New" in zot.store["NOTE0001"]["data"]["note"]


def test_note_refuses_plain_text_and_a_note_of_another_paper(zot, capsys, tmp_path):
    text = tmp_path / "note.txt"
    text.write_text("plain")
    assert run(capsys, "note", "PAPER001", "--html", str(text))[0] == 1
    text.write_text("<p>x</p>")
    code, _, err = run(
        capsys, "note", "PAPER002", "--html", str(text), "--replace", "NOTE0001", "--version", "1"
    )
    assert code == 1 and "not a note of" in err


def test_grep_searches_only_the_given_papers(zot, capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(zt, "STORAGE_DIR", tmp_path)
    (tmp_path / "ATTACH01").mkdir()
    (tmp_path / "ATTACH01" / ".zotero-ft-cache").write_text("The price\nelasticity is 2. Elasticity again.")
    code, out, _ = run(
        capsys, "grep", "elasticity", "--collection", "Review", "--recursive", "--max-per-paper", "1"
    )
    assert code == 0
    assert out["hits"][0]["key"] == "PAPER001" and out["hits"][0]["matches"] == 2
    assert out["hits"][0]["snippets"] == ["The price elasticity is 2. Elasticity again."]
    assert [p["key"] for p in out["without_text"]] == ["PAPER002"]
    (tmp_path / "ATTACH01" / "converted.md").write_text("Elasticity in Markdown.")
    _, out, _ = run(capsys, "grep", "markdown", "--item-key", "PAPER001")
    assert out["hits"][0]["snippets"] == ["Elasticity in Markdown."]
    assert run(capsys, "grep", "elasticity")[0] == 1
