#!/usr/bin/env python3
"""Companion-file discovery, security, API, watcher, and export regressions."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import shutil
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

SCRIPTS_DIR = Path(__file__).parents[1]
sys.path.insert(0, str(SCRIPTS_DIR))

import _artifacts
import _task_io
import _task_validate
import _dashboard_export
import _dashboard_files
import _dashboard_live
import _dashboard_render
import _dashboard_state
import plan_dashboard
import plan_migrate
import task_create
import task_hook
import task_link
import task_read
import task_rename
import task_update
from _task_io import walk_tree
from conftest import _write_task_md, _write_tiny_png


def _tree(tmp_path: Path, root_name: str = "superRA") -> Path:
    root = tmp_path / root_name
    root.mkdir(parents=True)
    _write_task_md(root / "task.md", "Root", "in-progress", objective="Root task.")
    child = root / "child"
    child.mkdir()
    _write_task_md(child / "task.md", "Child", "not-started", objective="Child task.")
    return root


def _task(root: Path, path: str = ""):
    tree = walk_tree(root)
    if not path:
        return tree
    return next(task for task in tree.children if task.path == path)


def _client_for(root: Path):
    from starlette.testclient import TestClient

    _dashboard_state.TASK_ROOT = root
    _dashboard_state._worktree_cache.clear()
    _dashboard_render._jinja_env = None
    _dashboard_state.rebuild_tree()
    return TestClient(plan_dashboard.app, raise_server_exceptions=True)


def _standalone_payload(html: str) -> dict:
    match = re.search(r"var STANDALONE_ARTIFACTS = (.*?);\n", html)
    assert match is not None
    return json.loads(match.group(1))


class TestArtifactDiscovery:
    def test_only_recursive_attachments_are_listed_for_the_owning_task(self, tmp_path):
        root = _tree(tmp_path)
        (root / "note.md").write_text("# note", encoding="utf-8")
        (root / "model.py").write_text("print('ok')\n", encoding="utf-8")
        (root / "analysis.R").write_text("summary(x)\n", encoding="utf-8")
        (root / "unexpected.bin").write_bytes(b"\x00\x01")
        (root / "superra").write_text("#!/bin/sh\n", encoding="utf-8")
        (root / "comments.yaml").write_text("comments: []\n", encoding="utf-8")
        (root / ".hidden.md").write_text("hidden", encoding="utf-8")
        (root / "child" / "child-note.md").write_text("child", encoding="utf-8")

        deep = root / "attachments" / "bundle"
        for level in range(12):
            deep /= f"level-{level:02d}"
        deep.mkdir(parents=True)
        (root / "attachments" / "task.md").write_text("opaque asset", encoding="utf-8")
        (root / "attachments" / "model.py").write_text("print('ok')\n", encoding="utf-8")
        (root / "attachments" / "analysis.R").write_text("summary(x)\n", encoding="utf-8")
        (root / "attachments" / "unexpected.bin").write_bytes(b"\x00\x01")
        (deep / "result.csv").write_text("x\n1\n", encoding="utf-8")
        (root / "attachments" / ".ipynb_checkpoints").mkdir()
        (root / "attachments" / ".ipynb_checkpoints" / "x.ipynb").write_text("{}")

        tree = walk_tree(root)
        assert [child.path for child in tree.children] == ["child"]
        manifest = _artifacts.build_manifest(root, tree)
        by_path = {entry["path"]: entry for entry in manifest["files"]}

        assert set(by_path) >= {
            "attachments/task.md",
            "attachments/model.py",
            "attachments/analysis.R",
            "attachments/unexpected.bin",
        }
        assert by_path["attachments/model.py"]["kind"] == "python"
        assert by_path["attachments/analysis.R"]["kind"] == "r"
        assert all("placement" not in entry for entry in by_path.values())
        assert any(path.endswith("/result.csv") for path in by_path)
        assert not {"note.md", "model.py", "analysis.R", "unexpected.bin"} & by_path.keys()
        assert not any(".ipynb_checkpoints" in path for path in by_path)

        child_manifest = _artifacts.build_manifest(root, _task(root, "child"))
        assert child_manifest["files"] == []

    def test_symlinks_and_ancillary_directories_are_ignored(self, tmp_path):
        root = _tree(tmp_path)
        outside = tmp_path / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        try:
            (root / "linked.txt").symlink_to(outside)
            (root / "attachments").mkdir()
            (root / "attachments" / "linked.txt").symlink_to(outside)
            (root / "attachments" / "linked-dir").symlink_to(tmp_path, target_is_directory=True)
        except OSError:
            pytest.skip("symlinks unavailable")
        scratch = root / "scratch"
        scratch.mkdir()
        (scratch / "ignored.md").write_text("scratch", encoding="utf-8")

        paths = {
            entry["path"]
            for entry in _artifacts.build_manifest(root, _task(root))["files"]
        }
        assert paths == set()

    def test_file_count_and_manifest_byte_budgets_truncate_deterministically(self, tmp_path):
        root = _tree(tmp_path)
        (root / "attachments").mkdir()
        for name in ("a.md", "b.py", "c.jl"):
            (root / "attachments" / name).write_text(name, encoding="utf-8")
        task = _task(root)

        count_limited = _artifacts.build_manifest(
            root,
            task,
            limits=_artifacts.ArtifactLimits(max_files=2),
        )
        assert [entry["path"] for entry in count_limited["files"]] == [
            "attachments/a.md",
            "attachments/b.py",
        ]
        assert count_limited["truncated"] is True
        assert count_limited["truncation_reason"] == "file-count-limit"

        byte_limited = _artifacts.build_manifest(
            root,
            task,
            limits=_artifacts.ArtifactLimits(
                max_manifest_bytes=280,
                manifest_entry_overhead=256,
            ),
        )
        assert len(byte_limited["files"]) == 1
        assert byte_limited["truncation_reason"] == "manifest-byte-limit"

    def test_traversal_budget_bounds_wide_entries_and_empty_directory_work(self, tmp_path):
        root = _tree(tmp_path)
        attachments = root / "attachments"
        attachments.mkdir()
        for index in range(24):
            (attachments / f"file-{index:02d}.bin").write_bytes(b"x")
        bounded = _artifacts.build_manifest(
            root,
            _task(root),
            limits=_artifacts.ArtifactLimits(max_traversal_entries=8),
        )
        assert bounded["traversal_entries"] == 8
        assert bounded["truncated"] is True
        assert bounded["truncation_reason"] == "traversal-entry-limit"

        empty_root = _tree(tmp_path / "empty")
        attachments = empty_root / "attachments"
        attachments.mkdir()
        for index in range(24):
            (attachments / f"empty-{index:02d}").mkdir()
        empty = _artifacts.build_manifest(
            empty_root,
            _task(empty_root),
            limits=_artifacts.ArtifactLimits(max_traversal_entries=8),
        )
        assert empty["files"] == []
        assert empty["traversal_entries"] == 8
        assert empty["truncation_reason"] == "traversal-entry-limit"


class TestAttachmentOpacity:
    def test_migrations_ignore_symlinked_task_directory_and_task_file(
        self, tmp_path
    ):
        root = _tree(tmp_path)
        external = tmp_path / "external-task"
        external.mkdir()
        external_task_md = external / "task.md"
        original = """---
title: "External"
status: not-started
review_status: revise
---

## Steps

- [ ] External content must stay untouched.

## Workflow Status

External state.
"""
        external_task_md.write_text(original, encoding="utf-8")
        try:
            (root / "linked-task").symlink_to(external, target_is_directory=True)
            file_link_task = root / "linked-task-file"
            file_link_task.mkdir()
            (file_link_task / "task.md").symlink_to(external_task_md)
        except OSError:
            pytest.skip("symlinks unavailable")

        assert [path.parent for path in _task_io.iter_task_markdown_files(root)] == [
            root,
            root / "child",
        ]
        assert plan_migrate.upgrade_v1_to_v2(root) == []
        assert plan_migrate.upgrade_status(root) == []
        assert external_task_md.read_text(encoding="utf-8") == original

    def test_create_rejects_symlink_alias_before_writing_inside_attachments(
        self, tmp_path
    ):
        root = _tree(tmp_path)
        attachments = root / "attachments"
        attachments.mkdir()
        _write_task_md(
            attachments / "task.md",
            "Opaque asset",
            "not-started",
            objective="Asset content.",
        )
        alias = root / "alias"
        try:
            alias.symlink_to(attachments, target_is_directory=True)
        except OSError:
            pytest.skip("symlinks unavailable")

        with pytest.raises(ValueError, match="symlink component"):
            _task_io.resolve_path(root, "alias/new-task")
        assert task_hook._task_path_from_file_path(alias / "task.md") is None
        with pytest.raises(SystemExit):
            task_create.create_task(root, "alias/new-task", "Must not be created")
        assert not (attachments / "new-task").exists()

    def test_task_scanners_mutators_hooks_and_migrations_share_opaque_rule(
        self, tmp_path
    ):
        root = _tree(tmp_path)
        attachments = root / "attachments"
        attachments.mkdir()
        asset_md = attachments / "task.md"
        original = """---
title: "Opaque asset"
status: not-started
depends_on:
  - missing
review_status: revise
---

## Steps

- [ ] This is asset content.

## Workflow Status

Do not rewrite.
"""
        asset_md.write_text(original, encoding="utf-8")

        assert [path.parent for path in _task_io.iter_task_markdown_files(root)] == [
            root,
            root / "child",
        ]
        assert _task_validate.validate_tree(walk_tree(root)) == []
        with pytest.raises(ValueError, match="reserved attachments"):
            _task_io.parse_task(asset_md, root)
        assert "attachments" not in task_read._sibling_map(root, _task(root, "child"))
        assert task_hook._task_path_from_file_path(asset_md) is None
        moved_asset = attachments / "renamed-bundle"
        moved_asset.mkdir()
        (moved_asset / "task.md").write_text("asset", encoding="utf-8")
        assert task_hook._detect_same_parent_rename(
            f"mv {attachments / 'bundle'} {moved_asset}",
            tmp_path,
            _task_io,
        ) is None
        assert _dashboard_state.rebuild_state_task(
            _dashboard_state._build_worktree_state("wt", root),
            "attachments",
        ) == (None, False)

        with pytest.raises(SystemExit):
            task_update.update_task(root, "attachments", status="approved")
        with pytest.raises(SystemExit):
            task_rename.rename_task(root, "attachments", "renamed-assets")
        with pytest.raises(SystemExit):
            task_create.create_task(root, "attachments/new-task", "Not a task")
        with pytest.raises(SystemExit):
            task_create.create_task(
                root,
                "new-task",
                "New task",
                depends_on=["attachments"],
            )
        with pytest.raises(SystemExit):
            task_link.link_task(root, "child", "attachments")

        assert plan_migrate.upgrade_v1_to_v2(root) == []
        assert plan_migrate.upgrade_status(root) == []
        assert asset_md.read_text(encoding="utf-8") == original


class TestArtifactResolution:
    @pytest.mark.parametrize(
        "requested",
        [
            "/etc/passwd",
            "../outside.txt",
            "attachments/../../outside.txt",
            ".hidden.md",
            "attachments/.hidden/x.txt",
            "child/child-note.md",
            "task.md",
        ],
    )
    def test_rejects_absolute_traversal_hidden_cross_task_and_reserved_paths(
        self, tmp_path, requested
    ):
        root = _tree(tmp_path)
        with pytest.raises(
            (_artifacts.ArtifactPathError, _artifacts.ArtifactSecurityError)
        ):
            _artifacts.resolve_artifact(root, _task(root), requested)

    def test_rejects_symlink_escape(self, tmp_path):
        root = _tree(tmp_path)
        outside = tmp_path / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        (root / "attachments").mkdir()
        try:
            (root / "attachments" / "escape.txt").symlink_to(outside)
        except OSError:
            pytest.skip("symlinks unavailable")
        with pytest.raises(_artifacts.ArtifactSecurityError):
            _artifacts.resolve_artifact(
                root, _task(root), "attachments/escape.txt"
            )


class TestArtifactAPI:
    def test_manifest_content_mime_download_and_exact_bytes(self, tmp_path):
        root = _tree(tmp_path)
        (root / "note.md").write_bytes(b"# caf\xc3\xa9\n")
        (root / "attachments").mkdir()
        (root / "attachments" / "note.md").write_bytes(b"# caf\xc3\xa9\n")
        (root / "attachments" / "analysis.R").write_text("summary(x)\n", encoding="utf-8")
        (root / "attachments" / "unsafe.html").write_text(
            "<script>alert(1)</script>", encoding="utf-8"
        )
        raw = b"\x00\xff\x10binary\r\n"
        (root / "attachments" / "raw.bin").write_bytes(raw)

        with _client_for(root) as client:
            manifest = client.get("/api/artifacts", params={"task": ""})
            assert manifest.status_code == 200
            assert {item["path"] for item in manifest.json()["files"]} == {
                "attachments/note.md",
                "attachments/analysis.R",
                "attachments/raw.bin",
                "attachments/unsafe.html",
            }
            assert "placement" not in manifest.json()["files"][0]
            assert client.get(
                "/api/artifact", params={"task": "", "path": "note.md"}
            ).status_code == 400

            note = client.get(
                "/api/artifact", params={"task": "", "path": "attachments/note.md"}
            )
            assert note.status_code == 200
            assert note.content == b"# caf\xc3\xa9\n"
            assert note.headers["content-type"].startswith("text/markdown")
            assert note.headers["x-content-type-options"] == "nosniff"
            assert note.headers["content-disposition"].startswith("inline")

            r_source = client.get(
                "/api/artifact", params={"task": "", "path": "attachments/analysis.R"}
            )
            assert r_source.headers["content-type"].startswith("text/x-r-source")

            unsafe = client.get(
                "/api/artifact", params={"task": "", "path": "attachments/unsafe.html"}
            )
            assert unsafe.status_code == 200
            assert unsafe.headers["content-disposition"].startswith("attachment")
            assert unsafe.headers["x-content-type-options"] == "nosniff"

            downloaded = client.get(
                "/api/artifact",
                params={"task": "", "path": "attachments/raw.bin", "download": "true"},
            )
            assert downloaded.status_code == 200
            assert downloaded.content == raw
            assert downloaded.headers["content-disposition"].startswith("attachment")

    def test_api_rejects_attacks_and_reports_oversized_preview(self, tmp_path, monkeypatch):
        root = _tree(tmp_path)
        (root / "attachments").mkdir()
        (root / "attachments" / "large.md").write_bytes(b"12345")
        monkeypatch.setattr(
            _artifacts,
            "DEFAULT_ARTIFACT_LIMITS",
            _artifacts.ArtifactLimits(max_preview_bytes=4),
        )
        with _client_for(root) as client:
            assert client.get(
                "/api/artifact", params={"task": "", "path": "../outside"}
            ).status_code == 400
            assert client.get(
                "/api/artifact", params={"task": "", "path": ".hidden"}
            ).status_code == 403
            too_large = client.get(
                "/api/artifact", params={"task": "", "path": "attachments/large.md"}
            )
            assert too_large.status_code == 413
            assert too_large.json()["detail"]["reason"] == "preview-byte-limit"
            assert client.get(
                "/api/artifact",
                params={
                    "task": "",
                    "path": "attachments/large.md",
                    "download": "true",
                },
            ).content == b"12345"

    @pytest.mark.parametrize(
        ("name", "download"),
        [
            ("explicit.txt", True),
            ("unsafe.html", False),
            ("preview.md", False),
        ],
    )
    def test_api_rejects_intermediate_component_symlink_swap(
        self, tmp_path, monkeypatch, name, download
    ):
        root = _tree(tmp_path)
        attachments = root / "attachments"
        nested = attachments / "nested"
        nested.mkdir(parents=True)
        candidate = nested / name
        candidate.write_bytes(b"safe")
        outside = tmp_path / "outside"
        outside.mkdir()
        secret = b"outside-secret"
        (outside / name).write_bytes(secret)
        original_describe = _artifacts.describe_resolved

        def swap_after_describe(path, relative, limits=None):
            item = original_describe(path, relative, limits)
            nested.rename(attachments / "nested-original")
            nested.symlink_to(outside, target_is_directory=True)
            return item

        monkeypatch.setattr(_artifacts, "describe_resolved", swap_after_describe)
        with _client_for(root) as client:
            response = client.get(
                "/api/artifact",
                params={
                    "task": "",
                    "path": f"attachments/nested/{name}",
                    "download": str(download).lower(),
                },
            )
        assert response.status_code == 403
        assert secret not in response.content

    def test_worktree_isolation_and_custom_root(self, tmp_path):
        root_a = _tree(tmp_path / "a", "tasks")
        root_b = _tree(tmp_path / "b", "tasks")
        (root_a / "attachments").mkdir()
        (root_b / "attachments").mkdir()
        (root_a / "attachments" / "note.md").write_text("from-a", encoding="utf-8")
        (root_b / "attachments" / "note.md").write_text("from-b", encoding="utf-8")

        with _client_for(root_a) as client:
            _dashboard_state._worktree_cache["other"] = _dashboard_state._build_worktree_state(
                "other", root_b
            )
            assert client.get(
                "/api/artifact", params={"task": "", "path": "attachments/note.md"}
            ).text == "from-a"
            assert client.get(
                "/api/artifact",
                params={
                    "task": "",
                    "path": "attachments/note.md",
                    "wt": "other",
                },
            ).text == "from-b"

    def test_rootless_forest_exposes_real_tasks_not_synthetic_container(self, tmp_path):
        root = tmp_path / "superRA"
        child = root / "alpha"
        child.mkdir(parents=True)
        _write_task_md(child / "task.md", "Alpha", "not-started", objective="A.")
        (child / "attachments").mkdir()
        (child / "attachments" / "note.md").write_text("alpha", encoding="utf-8")

        with _client_for(root) as client:
            assert client.get("/api/artifacts", params={"task": ""}).status_code == 404
            manifest = client.get("/api/artifacts", params={"task": "alpha"})
            assert manifest.status_code == 200
            assert manifest.json()["files"][0]["path"] == "attachments/note.md"


# The execution environment the html-artifacts task fixes for every host,
# written out here rather than read from the constant under test.
CONVENTION_SANDBOX = {"allow-scripts", "allow-popups", "allow-popups-to-escape-sandbox", "allow-downloads"}
CONVENTION_CSP = {
    "default-src": {"'none'"},
    "script-src": {"'unsafe-inline'", "'unsafe-eval'", "https://cdnjs.cloudflare.com",
                   "https://cdn.jsdelivr.net/npm/", "https://unpkg.com"},
    "style-src": {"'unsafe-inline'", "https://fonts.googleapis.com"},
    "font-src": {"https://fonts.gstatic.com", "data:"},
    "img-src": {"data:", "blob:"},
    "connect-src": {"'none'"},
    "form-action": {"'none'"},
}


def _csp_directives(policy: str) -> dict[str, set[str]]:
    directives = {}
    for part in policy.split(";"):
        name, *values = part.split()
        directives[name] = set(values)
    return directives


def _html_tree(tmp_path: Path) -> Path:
    root = _tree(tmp_path)
    (root / "attachments").mkdir()
    (root / "attachments" / "page.html").write_text(
        "<!doctype html><html><head><title>P</title></head><body>hi</body></html>",
        encoding="utf-8",
    )
    (root / "attachments" / "plain.htm").write_text("<p>no doctype</p>", encoding="utf-8")
    (root / "attachments" / "app.js").write_text("alert(1)", encoding="utf-8")
    (root / "attachments" / "note.md").write_text("# n", encoding="utf-8")
    return root


class TestHtmlArtifactFrame:
    def test_html_is_its_own_previewable_kind_and_other_active_types_stay_download_only(self):
        assert _artifacts.classify(Path("a.html")) == ("html", "text/html", True)
        assert _artifacts.classify(Path("a.HTM"))[0] == "html"
        for name in ("a.js", "a.mjs", "a.svg", "a.xml"):
            assert _artifacts.classify(Path(name))[2] is False, name

    def test_frame_serves_html_inline_under_the_convention_sandbox_and_csp(self, tmp_path):
        root = _html_tree(tmp_path)
        with _client_for(root) as client:
            frame = client.get("/api/artifact-frame",
                               params={"task": "", "path": "attachments/page.html", "theme": "dark"})
        assert frame.status_code == 200
        assert frame.headers["content-type"].startswith("text/html")
        assert frame.headers["content-disposition"].startswith("inline")
        assert frame.headers["x-content-type-options"] == "nosniff"
        directives = _csp_directives(frame.headers["content-security-policy"])
        assert directives.pop("sandbox") == CONVENTION_SANDBOX
        assert directives == CONVENTION_CSP
        assert "allow-same-origin" not in frame.headers["content-security-policy"]
        assert "nonce-" not in frame.headers["content-security-policy"]
        assert "sha256-" not in frame.headers["content-security-policy"]
        body = frame.text
        assert body.startswith("<!doctype html><script>")
        assert "set(\"dark\")" in body
        assert body.endswith("<html><head><title>P</title></head><body>hi</body></html>")

    def test_frame_theme_and_insertion_point(self, tmp_path):
        root = _html_tree(tmp_path)
        with _client_for(root) as client:
            unset = client.get("/api/artifact-frame",
                               params={"task": "", "path": "attachments/plain.htm", "theme": "x\"</script>"})
        assert unset.text.startswith("<script>")
        assert "set(\"\")" in unset.text and "x\"" not in unset.text
        assert unset.text.endswith("</script><p>no doctype</p>")

    def test_theme_script_follows_leading_comments_and_doctype(self):
        page = b"\xef\xbb\xbf<!-- generated -->\n<!-- by a tool -->\n<!DOCTYPE html><html>"
        injected = _artifacts.inject_theme_script(page, "light")
        prefix = b"\xef\xbb\xbf<!-- generated -->\n<!-- by a tool -->\n<!DOCTYPE html><script>"
        assert injected.startswith(prefix)
        assert injected.endswith(b"</script><html>")
        # HTML closes these comments early, so what follows is page content and
        # the script goes before it.
        for opener in (b"<!-->", b"<!--->", b"<!-- a --!>"):
            page = opener + b"<script src=x></script><!-- -->\n<!doctype html><html>"
            injected = _artifacts.inject_theme_script(page, "")
            assert injected.startswith(opener + b"<script>(function"), opener
            assert injected.endswith(b"</script>" + page[len(opener):]), opener

    def test_markup_media_types_download_whatever_the_suffix(self, tmp_path, monkeypatch):
        """A host mime table can map another suffix to text/html (Debian's maps
        .shtml); served inline, it would run unsandboxed on the dashboard origin."""
        import mimetypes

        mimetypes.guess_type("x.txt")  # initialize the table before patching it
        monkeypatch.setitem(mimetypes.types_map, ".shtml", "text/html")
        monkeypatch.setitem(mimetypes.types_map, ".xhtml", "application/xhtml+xml")
        assert mimetypes.guess_type("x.shtml")[0] == "text/html"
        root = _html_tree(tmp_path)
        for name in ("x.shtml", "x.xhtml"):
            (root / "attachments" / name).write_text("<script>1</script>", encoding="utf-8")
            assert _artifacts.classify(Path(name))[2] is False, name
        with _client_for(root) as client:
            for name in ("x.shtml", "x.xhtml"):
                response = client.get("/api/artifact", params={"task": "", "path": f"attachments/{name}"})
                assert response.status_code == 200, name
                assert response.headers["content-disposition"].startswith("attachment"), name
                assert client.get("/api/artifact-frame", params={
                    "task": "", "path": f"attachments/{name}"}).status_code == 404, name

    def test_frame_refuses_non_html_traversal_and_oversized(self, tmp_path, monkeypatch):
        root = _html_tree(tmp_path)
        with _client_for(root) as client:
            for path in ("attachments/app.js", "attachments/note.md"):
                assert client.get("/api/artifact-frame",
                                  params={"task": "", "path": path}).status_code == 404
            assert client.get("/api/artifact-frame",
                              params={"task": "", "path": "../page.html"}).status_code == 400
            monkeypatch.setattr(_artifacts, "DEFAULT_ARTIFACT_LIMITS",
                                _artifacts.ArtifactLimits(max_preview_bytes=8))
            too_large = client.get("/api/artifact-frame",
                                   params={"task": "", "path": "attachments/page.html"})
        assert too_large.status_code == 413
        assert too_large.json()["detail"]["reason"] == "preview-byte-limit"

    def test_html_outside_the_frame_route_downloads_or_is_sandboxed(self, tmp_path):
        """A top-level GET of an HTML attachment that bypasses the frame route
        downloads from /api/artifact and is CSP-sandboxed from /files/."""
        root = _html_tree(tmp_path)
        with _client_for(root) as client:
            for download in ("false", "true"):
                direct = client.get("/api/artifact", params={
                    "task": "", "path": "attachments/page.html", "download": download})
                assert direct.status_code == 200
                assert direct.headers["content-disposition"].startswith("attachment")
            files = client.get(f"/files/{root.name}/attachments/page.html")
        policy = files.headers["content-security-policy"]
        assert policy == _dashboard_files.FILES_SANDBOX
        assert "allow-same-origin" not in policy

    def test_project_file_peek_of_html_stays_a_text_peek(self, tmp_path):
        root = _html_tree(tmp_path)
        (root.parent / "site.html").write_text("<p>project page</p>", encoding="utf-8")
        with _client_for(root) as client:
            project = client.get("/api/file-peek", params={"path": "site.html"}).json()
            attachment = client.get("/api/artifacts", params={"task": ""}).json()
        assert (project["kind"], project["previewable"], project["download_only"]) == ("text", False, True)
        assert project["head"] == "<p>project page</p>"
        page = next(f for f in attachment["files"] if f["path"] == "attachments/page.html")
        assert (page["kind"], page["previewable"], page["download_only"]) == ("html", True, False)

    def test_standalone_export_carries_the_same_frame_policy(self, tmp_path):
        root = _html_tree(tmp_path)
        html = _dashboard_export.render_standalone_html(root)
        match = re.search(r"var HTML_FRAME = (.*?);\n", html)
        frame = json.loads(match.group(1))
        assert set(frame["sandbox"].split()) == CONVENTION_SANDBOX
        assert _csp_directives(frame["csp"]) == CONVENTION_CSP
        assert frame["theme_script"] == _artifacts.HTML_THEME_SCRIPT
        payload = _standalone_payload(html)
        page = payload["contents"][""]["attachments/page.html"]
        assert base64.b64decode(page["data"]).startswith(b"<!doctype html>")

    def test_authoring_guidance_allows_exactly_the_frame_csp_hosts(self):
        """html.md's §Libraries names each CSP host under its directive's role:
        script hosts, then the stylesheet host, then the font host. No URL in
        the file, bare or linked, falls outside that list."""
        text = (SCRIPTS_DIR.parents[1] / "communicate" / "references" / "html.md").read_text(encoding="utf-8")
        url = r"https?://[^\s`)\]>\"']+"
        libraries = text.split("\n## Libraries\n", 1)[1].split("\n## ", 1)[0]
        scripts, styles = libraries.split("**Stylesheets", 1)
        styles, fonts = styles.split("font files from", 1)
        named = {"script-src": set(re.findall(url, scripts)),
                 "style-src": set(re.findall(url, styles)),
                 "font-src": set(re.findall(url, fonts))}
        for directive, sources in _csp_directives(_artifacts.HTML_FRAME_CSP).items():
            hosts = {source for source in sources if source.startswith("https://")}
            assert named.get(directive, set()) == hosts, directive
        assert set(re.findall(url, text)) == set().union(*named.values())


class TestArtifactWatcher:
    def _events(self, state, changes):
        broadcaster = AsyncMock()
        with patch.object(_dashboard_state, "_broadcast", broadcaster):
            asyncio.run(_dashboard_live._rebuild_and_broadcast(state, changes))
        return [(call.args[0], call.args[1], call.args[2]) for call in broadcaster.await_args_list]

    def test_a_new_task_folder_is_found_wherever_the_project_lives(self, tmp_path):
        watchfiles = pytest.importorskip("watchfiles")
        root = _tree(tmp_path / "attachments" / "project")
        state = _dashboard_state._build_worktree_state("chosen", root)
        shutil.copytree(root / "child", root / "new")
        outside = tmp_path / "outside"
        shutil.copytree(root / "child", outside)
        assert self._events(state, {(watchfiles.Change.added, str(outside))}) == []
        events = self._events(state, {(watchfiles.Change.added, str(root / "new"))})
        assert "full-reload" in [event[0] for event in events]

    def test_add_modify_delete_emit_owner_only_without_global_reload(self, tmp_path):
        watchfiles = pytest.importorskip("watchfiles")
        root = _tree(tmp_path)
        state = _dashboard_state._build_worktree_state("chosen", root)
        attachment_dir = root / "child" / "attachments"
        attachment_dir.mkdir()
        note = attachment_dir / "note.md"

        note.write_text("one", encoding="utf-8")
        added = self._events(state, {(watchfiles.Change.added, str(note))})
        note.write_text("two", encoding="utf-8")
        modified = self._events(state, {(watchfiles.Change.modified, str(note))})
        note.unlink()
        deleted = self._events(state, {(watchfiles.Change.deleted, str(note))})

        for events in (added, modified, deleted):
            assert [event[0] for event in events] == ["artifacts:child"]
            assert events[0][2] == "chosen"
            assert "full-reload" not in [event[0] for event in events]
        assert json.loads(added[0][1])["files"][0]["path"] == "attachments/note.md"
        assert json.loads(modified[0][1])["files"][0]["size"] == 3
        assert json.loads(deleted[0][1])["files"] == []

        direct = root / "child" / "direct.md"
        direct.write_text("ignored", encoding="utf-8")
        assert self._events(
            state, {(watchfiles.Change.added, str(direct))}
        ) == []

    def test_task_md_inside_attachments_is_artifact_not_subtask(self, tmp_path):
        watchfiles = pytest.importorskip("watchfiles")
        root = _tree(tmp_path)
        state = _dashboard_state._build_worktree_state("wt", root)
        embedded = root / "child" / "attachments" / "bundle" / "task.md"
        embedded.parent.mkdir(parents=True)
        embedded.write_text("asset", encoding="utf-8")

        events = self._events(state, {(watchfiles.Change.added, str(embedded))})
        assert [event[0] for event in events] == ["artifacts:child"]
        assert "child/attachments" not in state.task_index

    def test_deep_attachment_round_trip_manifest_content_watcher_and_export(
        self, tmp_path
    ):
        watchfiles = pytest.importorskip("watchfiles")
        root = _tree(tmp_path)
        relative = Path("attachments")
        for level in range(16):
            relative /= f"level-{level:02d}"
        relative /= "deep.csv"
        deepest = root / "child" / relative
        deepest.parent.mkdir(parents=True)
        raw = b"x,y\r\n1,2\r\n"
        deepest.write_bytes(raw)
        relative_path = relative.as_posix()

        manifest = _artifacts.build_manifest(root, _task(root, "child"))
        assert relative_path in {
            entry["path"]
            for entry in manifest["files"]
        }

        with _client_for(root) as client:
            response = client.get(
                "/api/artifact",
                params={
                    "task": "child",
                    "path": relative_path,
                    "download": "true",
                },
            )
            assert response.status_code == 200
            assert response.content == raw

        state = _dashboard_state._build_worktree_state("deep-wt", root)
        events = self._events(
            state,
            {(watchfiles.Change.modified, str(deepest))},
        )
        assert [event[0] for event in events] == ["artifacts:child"]
        assert relative_path in {
            entry["path"]
            for entry in json.loads(events[0][1])["files"]
        }

        payload = _standalone_payload(
            _dashboard_export.render_standalone_html(root, root="child")
        )
        assert relative_path in {
            entry["path"]
            for entry in payload["manifests"][""]["files"]
        }
        packed = payload["contents"][""][relative_path]
        assert base64.b64decode(packed["data"]) == raw


class TestStandaloneArtifacts:
    def test_scoped_export_embeds_sources_reuses_figures_and_marks_size_fallback(
        self, tmp_path, monkeypatch
    ):
        root = _tree(tmp_path)
        child = root / "child"
        (child / "attachments").mkdir()
        (child / "attachments" / "note.md").write_text("# source\n", encoding="utf-8")
        (child / "attachments" / "model.ipynb").write_text(
            '{"cells":[]}', encoding="utf-8"
        )
        _write_tiny_png(child / "attachments" / "figure.png")
        (child / "attachments" / "large.bin").write_bytes(b"x" * 20)
        sibling = root / "sibling"
        sibling.mkdir()
        _write_task_md(sibling / "task.md", "Sibling", "not-started", objective="S.")
        (sibling / "other.md").write_text("outside scope", encoding="utf-8")
        task_md = child / "task.md"
        task_md.write_text(
            task_md.read_text(encoding="utf-8")
            + "\n## Results\n\n![figure](attachments/figure.png)\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(
            _artifacts,
            "DEFAULT_ARTIFACT_LIMITS",
            _artifacts.ArtifactLimits(
                max_export_file_bytes=12,
                max_export_total_bytes=24,
            ),
        )

        html = _dashboard_export.render_standalone_html(
            root,
            root="child",
            repo_file_base="https://github.example/repo/blob/deadbeef",
            repo_root_prefix="superRA",
        )
        payload = _standalone_payload(html)
        assert set(payload["manifests"]) == {""}
        entries = {
            entry["path"]: entry
            for entry in payload["manifests"][""]["files"]
        }
        assert entries["attachments/figure.png"]["export"]["status"] == "figure"
        assert entries["attachments/large.bin"]["export"] == {
            "bytes": 20,
            "reason": "per-file-byte-limit",
            "status": "omitted",
        }
        assert entries["attachments/large.bin"]["repo_url"].endswith(
            "/superRA/child/attachments/large.bin"
        )
        assert "other.md" not in entries

        note = payload["contents"][""]["attachments/note.md"]
        notebook = payload["contents"][""]["attachments/model.ipynb"]
        assert base64.b64decode(note["data"]) == b"# source\n"
        assert base64.b64decode(notebook["data"]) == b'{"cells":[]}'
        figure_b64 = base64.b64encode(
            (child / "attachments" / "figure.png").read_bytes()
        ).decode("ascii")
        assert html.count(figure_b64) == 1
        assert "attachments/figure.png" not in payload["contents"].get("", {})

    def test_total_export_budget_marks_later_files_omitted(self, tmp_path, monkeypatch):
        root = _tree(tmp_path)
        (root / "attachments").mkdir()
        (root / "attachments" / "a.md").write_bytes(b"aaaa")
        (root / "attachments" / "b.py").write_bytes(b"bbbb")
        monkeypatch.setattr(
            _artifacts,
            "DEFAULT_ARTIFACT_LIMITS",
            _artifacts.ArtifactLimits(
                max_export_file_bytes=10,
                max_export_total_bytes=4,
            ),
        )

        payload = _standalone_payload(
            _dashboard_export.render_standalone_html(root)
        )
        entries = {
            entry["path"]: entry
            for entry in payload["manifests"][""]["files"]
        }
        assert entries["attachments/a.md"]["export"]["status"] == "embedded"
        assert entries["attachments/b.py"]["export"] == {
            "bytes": 4,
            "reason": "total-byte-limit",
            "status": "omitted",
        }

    def test_figure_reuse_requires_bytes_in_actual_standalone_image_map(
        self, tmp_path, monkeypatch
    ):
        root = _tree(tmp_path)
        child = root / "child"
        (child / "attachments").mkdir()
        unsupported = child / "attachments" / "unsupported.txt"
        unreadable = child / "attachments" / "unreadable.png"
        unsupported.write_bytes(b"not an image extension")
        unreadable.write_bytes(b"png bytes retained for download")
        task_md = child / "task.md"
        task_md.write_text(
            task_md.read_text(encoding="utf-8")
            + "\n## Results\n\n"
            + "![unsupported](attachments/unsupported.txt)\n"
            + "![temporarily unreadable](attachments/unreadable.png)\n",
            encoding="utf-8",
        )

        original_open_artifact_file = _artifacts.open_artifact_file
        failed_figure_read = False

        def selective_open_artifact_file(task_root, task, requested_path):
            nonlocal failed_figure_read
            if (
                requested_path == "attachments/unreadable.png"
                and not failed_figure_read
            ):
                failed_figure_read = True
                raise OSError("simulated image read failure")
            return original_open_artifact_file(
                task_root,
                task,
                requested_path,
            )

        monkeypatch.setattr(
            _artifacts,
            "open_artifact_file",
            selective_open_artifact_file,
        )
        payload = _standalone_payload(
            _dashboard_export.render_standalone_html(root, root="child")
        )
        entries = {
            entry["path"]: entry
            for entry in payload["manifests"][""]["files"]
        }
        assert entries["attachments/unsupported.txt"]["export"]["status"] == "embedded"
        assert entries["attachments/unreadable.png"]["export"]["status"] == "embedded"
        assert base64.b64decode(
            payload["contents"][""]["attachments/unsupported.txt"]["data"]
        ) == b"not an image extension"
        assert base64.b64decode(
            payload["contents"][""]["attachments/unreadable.png"]["data"]
        ) == b"png bytes retained for download"

    def test_standalone_figure_rejects_intermediate_component_symlink_swap(
        self, tmp_path, monkeypatch
    ):
        root = _tree(tmp_path)
        child = root / "child"
        attachments = child / "attachments"
        nested = attachments / "nested"
        nested.mkdir(parents=True)
        _write_tiny_png(nested / "figure.png")
        outside = tmp_path / "outside-images"
        outside.mkdir()
        secret = b"outside-image-secret"
        (outside / "figure.png").write_bytes(secret)
        task_md = child / "task.md"
        task_md.write_text(
            task_md.read_text(encoding="utf-8")
            + "\n## Results\n\n"
            + "![figure](attachments/nested/figure.png)\n",
            encoding="utf-8",
        )
        original_resolve = _artifacts.resolve_artifact
        swapped = False

        def swap_after_resolve(task_root, task, requested_path):
            nonlocal swapped
            resolved = original_resolve(task_root, task, requested_path)
            if (
                not swapped
                and requested_path == "attachments/nested/figure.png"
            ):
                nested.rename(attachments / "nested-original")
                nested.symlink_to(outside, target_is_directory=True)
                swapped = True
            return resolved

        monkeypatch.setattr(_artifacts, "resolve_artifact", swap_after_resolve)
        html = _dashboard_export.render_standalone_html(root, root="child")

        assert base64.b64encode(secret).decode("ascii") not in html

    def test_standalone_figure_rejects_non_attachment_intermediate_symlink_swap(
        self, tmp_path, monkeypatch
    ):
        root = _tree(tmp_path)
        child = root / "child"
        figures = child / "figures"
        figures.mkdir(parents=True)
        _write_tiny_png(figures / "figure.png")
        outside = tmp_path / "outside-images"
        outside.mkdir()
        secret = b"outside-image-secret"
        (outside / "figure.png").write_bytes(secret)
        task_md = child / "task.md"
        task_md.write_text(
            task_md.read_text(encoding="utf-8")
            + "\n## Results\n\n"
            + "![figure](figures/figure.png)\n",
            encoding="utf-8",
        )
        original_open = _artifacts.open_regular_file_nofollow
        swapped = False

        def swap_before_open(root_path, parts):
            nonlocal swapped
            if not swapped and parts[-2:] == ("figures", "figure.png"):
                figures.rename(child / "figures-original")
                figures.symlink_to(outside, target_is_directory=True)
                swapped = True
            return original_open(root_path, parts)

        monkeypatch.setattr(
            _artifacts, "open_regular_file_nofollow", swap_before_open
        )
        html = _dashboard_export.render_standalone_html(root, root="child")

        assert base64.b64encode(secret).decode("ascii") not in html
