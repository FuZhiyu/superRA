"""Tests for the offline export and the artifact publishing workflow."""

from __future__ import annotations

import json
import re

import pytest

import dashboard_artifact_workflow
import _dashboard_export
import _dashboard_state
import plan_dashboard
import cli
from conftest import _write_task_md, _write_tiny_png
from dashboard_fixtures import task_root, require_chromium, _export_page


# ---------------------------------------------------------------------------
# Dashboard export, standalone, and artifact-workflow tests
# (moved from test_task_tree.py)
# ---------------------------------------------------------------------------

# --- Dashboard tests ---

class TestDashboard:
    """The static `generate` path renders base.html in standalone mode — one
    template, server-less, with all fragments embedded inline."""

    def test_generate_dashboard(self, task_root):
        output = task_root / "dashboard.html"
        ret = _dashboard_export.generate_dashboard(task_root, output)
        assert ret == output
        html = output.read_text(encoding="utf-8")
        # Rendered from base.html: real titles, not the old fallback string.
        assert "Test Project" in html
        assert "First Task" in html
        assert "window.STANDALONE = true" in html
        assert "STANDALONE_FRAGMENTS =" in html

    def test_generate_defaults_output_into_task_root(self, task_root):
        ret = _dashboard_export.generate_dashboard(task_root)
        assert ret == task_root / "dashboard.html"
        assert ret.exists()

    def test_generate_has_no_live_server_calls(self, task_root):
        """The export must make zero network/SSE calls for task data. The
        htmx SSE extension is inlined (like every other render library — see
        vendor/README.md), but it only opens a connection for an element
        carrying `sse-connect`/`hx-ext="sse"`, and no such element is emitted
        in standalone output, so the inlined (inert) library code is not a
        live call."""
        html = _dashboard_export.generate_dashboard(task_root).read_text("utf-8")
        assert "sse-connect=" not in html
        assert 'hx-ext="sse"' not in html
        assert "new WebSocket" not in html
        # No live server-only affordances rendered.
        assert 'id="worktree-selector"' not in html
        assert 'id="worktree-open-btn"' not in html
        assert 'id="sse-full-reload"' not in html

    def test_generate_embeds_fragments_inline(self, task_root):
        """Every fragment the standalone client fetches is pre-rendered inline."""
        html = _dashboard_export.generate_dashboard(task_root).read_text("utf-8")
        # Nav tree and per-node bodies.
        assert "/nav" in html
        assert "/node/01-first" in html
        # The embedded data carries the section markdown payloads.
        assert "Found 100 rows" in html

    def test_export_opens_a_linked_task_in_place(self, task_root, require_chromium):
        _write_task_md(task_root / "01-first" / "task.md", "First Task", "approved",
                       objective="Feeds [the second step](../02-second/task.md).")
        with _export_page(task_root, "#/01-first") as page:
            page.locator("#active-node a", has_text="the second step").click()
            page.wait_for_selector('#active-node [data-path="02-second"]')
            assert page.evaluate("location.hash") == "#/02-second"

    def test_generate_accepts_repo_file_base_for_static_links(self, task_root):
        """GitHub artifact exports carry a repository blob base so standalone
        file links and the task-file button open GitHub instead of local editor
        links."""
        out = task_root / "dashboard.html"
        _dashboard_export.generate_dashboard(
            task_root,
            out,
            repo_file_base="https://github.com/owner/repo/blob/abc123/",
        )
        html = out.read_text("utf-8")
        assert 'var REPO_FILE_BASE = "https://github.com/owner/repo/blob/abc123";' in html

    def test_cli_dashboard_export_forwards_repo_file_base(self, task_root, monkeypatch):
        calls = []

        def fake_module_main(module_name, argv=None, *, pass_argv=True):
            calls.append((module_name, argv, pass_argv))

        monkeypatch.setattr(cli, "_module_main", fake_module_main)
        cli.main([
            "dashboard",
            "export",
            "--root",
            str(task_root),
            "--repo-file-base",
            "https://github.com/owner/repo/blob/abc123",
        ])

        assert calls == [(
            "plan_dashboard",
            [
                "generate",
                "--task-root",
                str(task_root),
                "--repo-file-base",
                "https://github.com/owner/repo/blob/abc123",
            ],
            True,
        )]

    def test_generate_repo_file_prefix_for_nested_root(self, task_root):
        """--repo-file-prefix sets the repo-root-relative prefix for repo links,
        so a tree below the repo root keeps its leading path instead of the bare
        basename; default keeps the basename (REPO_ROOT_PREFIX falls back)."""
        out = task_root / "dashboard.html"
        _dashboard_export.generate_dashboard(
            task_root, out,
            repo_file_base="https://github.com/owner/repo/blob/abc123",
            repo_root_prefix="docs/showcase-demo",
        )
        html = out.read_text("utf-8")
        assert 'var REPO_ROOT_PREFIX = "docs/showcase-demo" || ROOT_PREFIX;' in html

    def test_generate_repo_file_prefix_default_falls_back(self, task_root):
        """No --repo-file-prefix -> empty literal, so REPO_ROOT_PREFIX || ROOT_PREFIX
        resolves to the basename (a tree at the repo root is unaffected)."""
        out = task_root / "dashboard.html"
        _dashboard_export.generate_dashboard(task_root, out)
        assert 'var REPO_ROOT_PREFIX = "" || ROOT_PREFIX;' in out.read_text("utf-8")

    def test_cli_dashboard_export_forwards_repo_file_prefix(self, task_root, monkeypatch):
        calls = []
        monkeypatch.setattr(
            cli, "_module_main",
            lambda mod, argv, **kw: calls.append(argv),
        )
        cli.main([
            "dashboard", "export", "--root", str(task_root),
            "--repo-file-base", "https://github.com/owner/repo/blob/abc123",
            "--repo-file-prefix", "docs/showcase-demo",
        ])
        argv = calls[0]
        assert "--repo-file-prefix" in argv
        assert argv[argv.index("--repo-file-prefix") + 1] == "docs/showcase-demo"

    def test_build_standalone_fragments_match_server_routes(self, task_root):
        """Pre-rendered fragments are byte-identical to the live route output."""
        pytest.importorskip("httpx")
        from fastapi.testclient import TestClient

        _dashboard_state.TASK_ROOT = task_root
        _dashboard_export.generate_dashboard(task_root)
        # render_standalone_html builds its render state as parameters rather
        # than module globals, so build the same whole-tree state here to
        # reproduce its fragment map.
        state = _dashboard_state.WorktreeState(
            wt_id="", task_root=task_root,
            project_root=str(task_root.resolve().parent),
            root_task=_dashboard_state.walk_tree(task_root),
        )
        fragments = _dashboard_export._build_standalone_fragments(state)

        with TestClient(plan_dashboard.app) as c:
            assert fragments["/nav"] == c.get("/nav").text
            assert fragments["/node/01-first"] == c.get("/node/01-first").text

    def test_standalone_embeds_root_node_body(self, tree_with_branches):
        """The root's OWN /node/ body must be embedded, not just descendants'.

        collect_all_tasks excludes the root, so without including it the root
        card fetches a missing /node/ fragment and renders "Could not load this
        task" — and a leaf-only subtree export (a re-based root with no children)
        embeds no node body at all.
        """
        _dashboard_state.TASK_ROOT = tree_with_branches

        # Whole tree: the root's /node/ (empty path) fragment is embedded.
        whole = _dashboard_export.render_standalone_html(tree_with_branches, root=None)
        assert '"/node/"' in whole

        # Leaf subtree: the re-based root has the empty path; its body must be
        # present and reachable (the exact case that rendered "Could not load").
        leaf = _dashboard_export.render_standalone_html(
            tree_with_branches, root="01-data-prep/02-merge"
        )
        assert '"/node/"' in leaf
        assert "Merge Data" in leaf

    def test_subtree_export_scopes_paths_to_subtree(self, tree_with_branches):
        """A --root export re-bases every embedded task path so the subtree node
        is the root: paths are relative to it and out-of-subtree siblings are
        absent."""
        out = tree_with_branches / "sub.html"
        _dashboard_export.generate_dashboard(
            tree_with_branches, out, root="01-data-prep"
        )
        html = out.read_text("utf-8")
        m = re.search(r"var SEARCH_INDEX = (\[.*?\]);", html)
        assert m is not None
        paths = {record["path"] for record in json.loads(m.group(1))}
        # Re-based: the subtree's children appear under their relative paths.
        assert "01-load" in paths
        assert "02-merge" in paths
        # The full tree path of the subtree root is gone (re-based to "").
        assert not any(p.startswith("01-data-prep") for p in paths)
        # The out-of-subtree sibling never enters the embedded path set.
        assert "02-estimation" not in paths

    def test_subtree_export_fragments_cover_only_subtree(self, tree_with_branches):
        """The pre-rendered fragment map covers exactly the subtree, keyed by
        re-based paths, with no whole-tree-only fragments leaking in."""
        out = tree_with_branches / "sub.html"
        _dashboard_export.generate_dashboard(
            tree_with_branches, out, root="01-data-prep"
        )
        html = out.read_text("utf-8")
        assert '"/node/01-load"' in html
        assert '"/node/02-merge"' in html
        # Out-of-subtree node fragment must not be embedded.
        assert '"/node/02-estimation"' not in html
        # No un-rebased full-path fragment keys survive.
        assert '/node/01-data-prep/' not in html

    def test_subtree_export_is_offline_clean(self, tree_with_branches):
        """The subtree export inherits the standalone offline-clean property:
        embedded data, no SSE/worktree controls. (The inlined htmx SSE
        extension is inert without a `sse-connect`/`hx-ext="sse"` element —
        see test_generate_has_no_live_server_calls.)"""
        out = tree_with_branches / "sub.html"
        _dashboard_export.generate_dashboard(
            tree_with_branches, out, root="01-data-prep"
        )
        html = out.read_text("utf-8")
        assert "window.STANDALONE = true" in html
        assert "STANDALONE_FRAGMENTS =" in html
        assert "sse-connect=" not in html
        assert 'hx-ext="sse"' not in html
        assert 'id="worktree-selector"' not in html
        assert 'id="sse-full-reload"' not in html

    def test_subtree_export_unknown_root_raises(self, tree_with_branches):
        with pytest.raises(KeyError):
            _dashboard_export.generate_dashboard(
                tree_with_branches, tree_with_branches / "x.html", root="no/such"
            )

    def test_whole_tree_export_unchanged_by_root_param(self, task_root):
        """generate_dashboard(root=None) is byte-identical to the bare call —
        adding the subtree-scoping branch did not perturb the whole-tree path."""
        output_dir = task_root.parent / "exports"
        output_dir.mkdir()
        a = _dashboard_export.generate_dashboard(task_root, output_dir / "a.html")
        b = _dashboard_export.generate_dashboard(
            task_root, output_dir / "b.html", root=None
        )
        assert a.read_text("utf-8") == b.read_text("utf-8")


class TestDashboardArtifactWorkflow:
    def test_sanitize_artifact_slug_matches_workflow_contract(self):
        assert dashboard_artifact_workflow.sanitize_artifact_slug("Feature/Foo Bar") == "feature-foo-bar"
        assert dashboard_artifact_workflow.sanitize_artifact_slug("analysis/task_tree.v2") == "analysis-task_tree.v2"
        assert dashboard_artifact_workflow.sanitize_artifact_slug("!!!") == "ref"

    def test_artifact_name_for_ref_uses_branch_stable_prefix(self):
        assert (
            dashboard_artifact_workflow.artifact_name_for_ref("Plan/GitHub Dashboard")
            == "superra-dashboard-plan-github-dashboard-e5f9ea141877"
        )

    def test_artifact_name_resists_slug_collisions(self):
        slash = dashboard_artifact_workflow.artifact_name_for_ref("feature/foo")
        hyphen = dashboard_artifact_workflow.artifact_name_for_ref("feature-foo")
        assert slash.startswith("superra-dashboard-feature-foo-")
        assert hyphen.startswith("superra-dashboard-feature-foo-")
        assert slash != hyphen

    def test_generated_workflow_preserves_schema_and_step_order(self):
        workflow = dashboard_artifact_workflow.render_workflow(
            dashboard_artifact_workflow.WorkflowConfig(
                branch_patterns=("main", "feature/**"),
            )
        )
        lines = workflow.splitlines()

        on_idx = lines.index("on:")
        push_idx = lines.index("  push:")
        branches_idx = lines.index("    branches:")
        dispatch_idx = lines.index("  workflow_dispatch:")
        permissions_idx = lines.index("permissions:")
        assert on_idx < push_idx < branches_idx < dispatch_idx < permissions_idx
        assert lines[permissions_idx + 1:permissions_idx + 3] == [
            "  contents: read",
            "  actions: write",
        ]
        assert branches_idx < lines.index('      - "main"') < dispatch_idx
        assert branches_idx < lines.index('      - "feature/**"') < dispatch_idx
        assert workflow.index("actions/github-script@v7") < workflow.index(
            "actions/upload-artifact@v4"
        )

    def test_install_workflow_creates_default_managed_file(self, tmp_path):
        result = dashboard_artifact_workflow.install_workflow(
            tmp_path,
            preview_ref="feature/foo",
        )
        assert result.created is True
        assert result.path == tmp_path / ".github/workflows/superra-dashboard-artifact.yml"
        content = result.path.read_text(encoding="utf-8")
        assert dashboard_artifact_workflow.MANAGED_MARKER in content
        assert result.artifact_name_preview.startswith("superra-dashboard-feature-foo-")

    def test_install_workflow_is_idempotent_for_managed_file(self, tmp_path):
        first = dashboard_artifact_workflow.install_workflow(tmp_path)
        second = dashboard_artifact_workflow.install_workflow(tmp_path)
        assert first.created is True
        assert second.created is False
        assert first.path.read_text(encoding="utf-8") == second.path.read_text(encoding="utf-8")

    def test_install_workflow_refuses_unmanaged_overwrite(self, tmp_path):
        target = tmp_path / ".github/workflows/superra-dashboard-artifact.yml"
        target.parent.mkdir(parents=True)
        target.write_text("name: existing\n", encoding="utf-8")
        with pytest.raises(FileExistsError):
            dashboard_artifact_workflow.install_workflow(tmp_path)

    def test_install_workflow_force_overwrites_unmanaged_file(self, tmp_path):
        target = tmp_path / ".github/workflows/custom.yml"
        target.parent.mkdir(parents=True)
        target.write_text("name: existing\n", encoding="utf-8")
        result = dashboard_artifact_workflow.install_workflow(
            tmp_path,
            workflow_path=".github/workflows/custom.yml",
            force=True,
        )
        assert result.created is False
        assert dashboard_artifact_workflow.MANAGED_MARKER in target.read_text(encoding="utf-8")

    def test_cli_dashboard_artifact_setup_writes_configured_workflow(self, tmp_path):
        cli.main([
            "dashboard",
            "artifact",
            "setup",
            "--repo-root",
            str(tmp_path),
            "--workflow-path",
            ".github/workflows/custom.yml",
            "--task-root",
            "customRA",
            "--output",
            "build/dashboard.html",
            "--artifact-prefix",
            "custom-dashboard",
            "--retention-days",
            "5",
            "--branch",
            "main",
            "--branch",
            "analysis/**",
            "--skip-missing-task-root",
            "--preview-ref",
            "Feature/Foo",
        ])
        target = tmp_path / ".github/workflows/custom.yml"
        content = target.read_text(encoding="utf-8")
        assert '--root "customRA"' in content
        assert '--output "build/dashboard.html"' in content
        assert "custom-dashboard-$slug-$ref_hash" in content
        assert "retention-days: 5" in content
        assert '      - "main"' in content
        assert '      - "analysis/**"' in content

    def test_cli_dashboard_artifact_setup_reports_guard_errors(self, tmp_path):
        with pytest.raises(SystemExit) as excinfo:
            cli.main([
                "dashboard",
                "artifact",
                "setup",
                "--repo-root",
                str(tmp_path),
                "--workflow-path",
                "../escape.yml",
            ])
        assert excinfo.value.code == 1

    def test_dashboard_export_payload_path_from_minimal_tree(self, tmp_path):
        repo = tmp_path / "repo"
        task_root = repo / "superRA"
        task_root.mkdir(parents=True)
        _write_task_md(task_root / "task.md", "Artifact Smoke", "not-started", objective="Smoke tree.")
        output = repo / ".superra-dashboard" / "dashboard.html"
        output.parent.mkdir(parents=True)
        cli.main([
            "dashboard",
            "export",
            "--root",
            str(task_root),
            "--output",
            str(output),
        ])
        html = output.read_text(encoding="utf-8")
        assert "Artifact Smoke" in html
        assert "window.STANDALONE = true" in html


class TestStandaloneSelfContained:
    """The standalone export embeds figures (base64 data URIs) and inlines the
    vendored render libraries (markdown-it/texmath/KaTeX + woff2 fonts) so a
    moved/offline single file renders figures and math with no CDN fetch.
    """

    @pytest.fixture
    def fig_math_tree(self, tmp_path):
        """Export the child as root to exercise rebasing and offline rendering."""
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Embed Project", "not-started",
                       objective="Root overview.")
        child = root / "01-figmath"
        child.mkdir()
        _write_tiny_png(child / "attachments" / "demo.png")
        _write_task_md(
            child / "task.md", "Figure and Math", "not-started",
            objective="Math $e^{i\\pi}+1=0$ and a figure.\n\n"
                      "![red square](attachments/demo.png)\n\n"
                      "```julia\nfunction square(x)\n x^2\nend\n```\n\n"
                      "```unregistered\n<example>\n```\n\n"
                      '<div class="sample" style="color:red">Note<iframe></iframe></div>',
        )
        return root

    def test_figure_embedded_as_data_uri(self, fig_math_tree):
        """A relative figure in a task body is base64-embedded under the exact
        client key, and its data URI carries the correct PNG MIME."""
        out = fig_math_tree / "export.html"
        _dashboard_export.generate_dashboard(
            fig_math_tree, out, root="01-figmath"
        )
        html = out.read_text("utf-8")
        # The map var is present and contains a PNG data URI for the figure.
        assert "var STANDALONE_IMAGES =" in html
        assert "data:image/png;base64," in html
        # Re-based root key: the child becomes the root (path ""), so the figure
        # key is the bare src, not a task-path-prefixed one.
        assert "attachments/demo.png" in html

    def test_image_map_keys_and_mime(self, fig_math_tree):
        """_build_standalone_images keys by the client-computed string and picks
        MIME by extension; the bytes round-trip through the data URI."""
        import base64

        full = _dashboard_state.walk_tree(fig_math_tree)
        # Whole-tree (un-rebased) tree: the child keeps its real path "01-figmath",
        # so the key is "01-figmath/attachments/demo.png".
        images = _dashboard_export._build_standalone_images(full)
        key = "01-figmath/attachments/demo.png"
        assert key in images
        assert images[key].startswith("data:image/png;base64,")
        # Decoding the data URI yields a valid PNG (magic bytes).
        b64 = images[key].split(",", 1)[1]
        assert base64.b64decode(b64).startswith(b"\x89PNG\r\n\x1a\n")

    def test_image_map_skips_remote_and_absolute(self, tmp_path):
        """http(s)/absolute/data srcs are never embedded; only resolvable
        relative figures are."""
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "not-started")
        child = root / "01-mixed"
        child.mkdir()
        _write_tiny_png(child / "local.png")
        _write_task_md(
            child / "task.md", "Mixed", "not-started",
            objective="![a](local.png) ![b](https://x/y.png) "
                      "![c](/abs.png) ![d](data:image/png;base64,AAAA)",
        )
        images = _dashboard_export._build_standalone_images(
            _dashboard_state.walk_tree(root)
        )
        assert "01-mixed/local.png" in images
        assert not any("https://x/y.png" in k for k in images)
        assert not any(k.endswith("/abs.png") for k in images)
        assert "01-mixed/data:image/png;base64,AAAA" not in images

    def test_image_map_handles_html_img_tag(self, tmp_path):
        """`<img src=...>` references are embedded the same as `![alt](src)`."""
        root = tmp_path / "superRA"
        root.mkdir()
        _write_task_md(root / "task.md", "Root", "not-started")
        child = root / "01-html"
        child.mkdir()
        _write_tiny_png(child / "pic.png")
        _write_task_md(
            child / "task.md", "Html", "not-started",
            objective='An image: <img src="pic.png" alt="p">',
        )
        images = _dashboard_export._build_standalone_images(
            _dashboard_state.walk_tree(root)
        )
        assert "01-html/pic.png" in images

    def test_standalone_inlines_render_libraries(self, fig_math_tree):
        """Standalone output inlines the vendored markdown-it/texmath/KaTeX/htmx/sse
        JS and the font-inlined KaTeX CSS — and drops the CDN tags for all of
        them (every render library is offline-functional)."""
        out = fig_math_tree / "export.html"
        _dashboard_export.generate_dashboard(fig_math_tree, out, root="01-figmath")
        html = out.read_text("utf-8")
        assets = _dashboard_export._build_standalone_assets()
        for key in ("htmx_js", "sse_js", "markdown_it_js", "katex_js", "texmath_js",
                    "hljs_js", "hljs_julia_js", "purify_js", "notebook_js", "dashboard_js"):
            assert assets[key] and assets[key] in html, key
        assert "DOMPurify" in assets["purify_js"]
        assert 'id="table-renderer"' not in html
        assert "data:font/woff2;base64," in html
        assert not re.search(r'(?:src|href)="https://cdn\.jsdelivr\.net', html)
        # Google Fonts is the one CDN tag left (allowed by scope).
        assert "fonts.googleapis.com" in html
        assert 'display=swap" rel="stylesheet">' in html  # the export keeps the blocking link

    def test_export_renders_offline(self, fig_math_tree, require_chromium):
        from playwright.sync_api import sync_playwright

        out = fig_math_tree / "export.html"
        _dashboard_export.generate_dashboard(fig_math_tree, out, root="01-figmath")
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(offline=True)
            page.goto(out.as_uri(), wait_until="domcontentloaded")
            body = page.locator("#active-node")
            body.locator(".katex").first.wait_for(timeout=5000)
            image = body.locator('img[alt="red square"]')
            assert image.evaluate(
                "async img => { await img.decode(); return img.src.startsWith('data:image/png;') }"
            )
            assert body.locator("code.language-julia .hljs-keyword").first.text_content() == "function"
            plain = body.locator("code.language-unregistered")
            assert plain.text_content().strip() == "<example>"
            assert plain.locator("*").count() == 0
            sample = body.locator(".sample")
            assert sample.evaluate("el => el.style.color") == "red"
            assert sample.locator("iframe").count() == 0
            browser.close()

    def test_inline_katex_css_uses_woff2_only(self):
        """The CSS font-inlining rewrites every @font-face to one base64 woff2
        data URI and emits no remaining url(fonts/...woff2) reference."""
        assets = _dashboard_export._build_standalone_assets()
        css = assets["katex_css"]
        assert "data:font/woff2;base64," in css
        # Every original url(fonts/KaTeX_*.woff2) is replaced by a data URI.
        assert "url(fonts/KaTeX_" not in css
        # All 20 KaTeX font faces are inlined.
        assert css.count("data:font/woff2;base64,") == 20
