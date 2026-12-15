#!/usr/bin/env python3
"""Tests for worktree-data-sync scripts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).parent
sys.path.insert(0, str(SCRIPTS_DIR))

import sync_worktree_data
import worktree_data_discovery


@pytest.fixture
def repo_with_worktrees(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)

    (repo / "README.md").write_text("# Test\n", encoding="utf-8")
    (repo / ".gitignore").write_text("output/\ndata/\ndata/  # data-sync:symlink\n", encoding="utf-8")

    subprocess.run(["git", "add", "README.md", ".gitignore"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    (repo / "output").mkdir()
    (repo / "output" / "result.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (repo / "output" / "new.csv").write_text("x,y\n7,8\n", encoding="utf-8")

    shared_data = tmp_path / "shared-data"
    shared_data.mkdir()
    (shared_data / "shared.txt").write_text("shared\n", encoding="utf-8")
    (repo / "data").symlink_to(shared_data)

    wt_a = tmp_path / "repo-a"
    wt_b = tmp_path / "repo-b"

    subprocess.run(["git", "worktree", "add", str(wt_a), "-b", "feat-a"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "worktree", "add", str(wt_b), "-b", "feat-b"], cwd=repo, check=True, capture_output=True)

    return {"main": repo, "a": wt_a, "b": wt_b}


@pytest.fixture
def second_repo_worktree(tmp_path):
    repo = tmp_path / "repo2"
    repo.mkdir()

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)

    (repo / "README.md").write_text("# Repo2\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    wt = tmp_path / "repo2-a"
    subprocess.run(["git", "worktree", "add", str(wt), "-b", "feat-a"], cwd=repo, check=True, capture_output=True)

    return wt


class TestEndpointResolution:
    def test_defaults_from_to_cwd_worktree_when_omitted(self, repo_with_worktrees):
        source, destination = worktree_data_discovery.resolve_endpoints(
            repo_with_worktrees["a"],
            to_path=str(repo_with_worktrees["b"]),
            from_path=None,
        )

        assert source == repo_with_worktrees["a"].resolve()
        assert destination == repo_with_worktrees["b"].resolve()

    def test_defaults_from_to_main_worktree_when_cwd_is_main(self, repo_with_worktrees):
        source, destination = worktree_data_discovery.resolve_endpoints(
            repo_with_worktrees["main"],
            to_path=str(repo_with_worktrees["b"]),
            from_path=None,
        )

        assert source == repo_with_worktrees["main"].resolve()
        assert destination == repo_with_worktrees["b"].resolve()

    def test_rejects_cwd_outside_any_worktree(self, repo_with_worktrees, monkeypatch, tmp_path):
        # A cwd inside the repo's git checkout always resolves under some known
        # worktree root, so the "outside" branch is reached by making
        # list_worktrees report roots that do not cover cwd (e.g. stale
        # worktree metadata git has not pruned yet).
        monkeypatch.setattr(
            worktree_data_discovery,
            "list_worktrees",
            lambda cwd: [repo_with_worktrees["main"].resolve(), repo_with_worktrees["b"].resolve()],
        )
        outside = tmp_path / "not-a-worktree"
        outside.mkdir()

        with pytest.raises(RuntimeError):
            worktree_data_discovery.resolve_endpoints(
                outside,
                to_path=str(repo_with_worktrees["b"]),
                from_path=None,
            )

    def test_worktree_containing_returns_deepest_match(self, tmp_path):
        root = tmp_path / "repo-a"
        nested = root / "sub" / "dir"
        nested.mkdir(parents=True)

        result = worktree_data_discovery.get_worktree_containing(nested, [root])

        assert result == root.resolve()

    def test_accepts_explicit_from_to_worktrees(self, repo_with_worktrees):
        source, destination = worktree_data_discovery.resolve_endpoints(
            repo_with_worktrees["a"],
            to_path=str(repo_with_worktrees["b"]),
            from_path=str(repo_with_worktrees["a"]),
        )

        assert source == repo_with_worktrees["a"].resolve()
        assert destination == repo_with_worktrees["b"].resolve()

    def test_rejects_missing_to_worktree(self, repo_with_worktrees, tmp_path):
        with pytest.raises(ValueError):
            worktree_data_discovery.resolve_endpoints(
                repo_with_worktrees["a"],
                to_path=str(tmp_path / "not-a-worktree"),
                from_path=None,
            )

    def test_rejects_different_repo_endpoint(self, repo_with_worktrees, second_repo_worktree):
        with pytest.raises(ValueError):
            worktree_data_discovery.resolve_endpoints(
                repo_with_worktrees["a"],
                to_path=str(second_repo_worktree),
                from_path=None,
            )

    def test_rejects_same_from_to(self, repo_with_worktrees):
        with pytest.raises(ValueError):
            worktree_data_discovery.resolve_endpoints(
                repo_with_worktrees["a"],
                to_path=str(repo_with_worktrees["a"]),
                from_path=str(repo_with_worktrees["a"]),
            )


class TestSeedDiffApply:
    def test_seed_copies_missing_without_overwrite(self, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        (target / "output").mkdir(parents=True, exist_ok=True)
        (target / "output" / "result.csv").write_text("local,keep\n", encoding="utf-8")

        entries = worktree_data_discovery.discover_managed_entries(main)
        summary = sync_worktree_data.run_seed(entries, target, verbose=False)

        assert summary.copied >= 1
        assert (target / "output" / "new.csv").exists()
        assert (target / "output" / "result.csv").read_text(encoding="utf-8") == "local,keep\n"
        assert (target / "data").is_symlink()
        assert (target / "data").resolve() == (main / "data").resolve()

    def test_seed_force_cow_copies_symlink_only_roots(self, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        entries = worktree_data_discovery.discover_managed_entries(main)
        summary = sync_worktree_data.run_seed(entries, target, seed_sync_mode="force-cow", verbose=False)

        assert summary.copied >= 1
        assert (target / "data").is_dir()
        assert not (target / "data").is_symlink()
        assert (target / "data" / "shared.txt").read_text(encoding="utf-8") == "shared\n"

    def test_seed_force_symlink_creates_shared_root_symlink(self, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        entries = worktree_data_discovery.discover_managed_entries(main)
        summary = sync_worktree_data.run_seed(entries, target, seed_sync_mode="force-symlink", verbose=False)

        assert summary.symlinked >= 1
        assert (target / "data").is_symlink()
        assert (target / "data").resolve() == (main / "data").resolve()

    def test_seed_force_symlink_creates_regular_root_symlink(self, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        entries = worktree_data_discovery.discover_managed_entries(main)
        summary = sync_worktree_data.run_seed(entries, target, seed_sync_mode="force-symlink", verbose=False)

        assert summary.symlinked >= 1
        assert (target / "output").is_symlink()
        assert (target / "output").resolve() == (main / "output").resolve()

    def test_seed_force_symlink_skips_existing_root(self, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        (target / "output").mkdir(parents=True, exist_ok=True)
        (target / "output" / "local.txt").write_text("keep\n", encoding="utf-8")

        entries = worktree_data_discovery.discover_managed_entries(main)
        summary = sync_worktree_data.run_seed(entries, target, seed_sync_mode="force-symlink", verbose=False)

        assert summary.skipped_existing >= 1
        assert (target / "output").is_dir()
        assert not (target / "output").is_symlink()
        assert (target / "output" / "local.txt").read_text(encoding="utf-8") == "keep\n"

    def test_diff_outputs_stable_change_records(self, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        (target / "output").mkdir(parents=True, exist_ok=True)
        (target / "output" / "result.csv").write_text("a,b\n9,9\n", encoding="utf-8")

        entries = worktree_data_discovery.discover_managed_entries(main)
        changes = sync_worktree_data.collect_changes(
            entries,
            target,
            include_unmodified=True,
            use_hash=True,
            verbose=False,
        )

        assert any(change.status == "modified" for change in changes)

        first = asdict(changes[0])
        assert "source_path" in first
        assert "destination_path" in first
        assert "target_path" in first
        assert "directory" in first

    def test_apply_overwrite_copies_source_to_target(self, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        (target / "output").mkdir(parents=True, exist_ok=True)
        (target / "output" / "result.csv").write_text("old\n", encoding="utf-8")

        entries = worktree_data_discovery.discover_managed_entries(main)
        changes = [
            asdict(change)
            for change in sync_worktree_data.collect_changes(entries, target, include_unmodified=False, use_hash=True, verbose=False)
        ]

        success, failure = sync_worktree_data.process_changes(changes, "overwrite", "_unused")

        assert success >= 1
        assert failure == 0
        assert (target / "output" / "result.csv").read_text(encoding="utf-8") == "a,b\n1,2\n"

    def test_apply_rename_keeps_existing_target_and_writes_copy(self, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        (target / "output").mkdir(parents=True, exist_ok=True)
        (target / "output" / "result.csv").write_text("old\n", encoding="utf-8")

        entries = worktree_data_discovery.discover_managed_entries(main)
        changes = [
            asdict(change)
            for change in sync_worktree_data.collect_changes(entries, target, include_unmodified=False, use_hash=True, verbose=False)
        ]

        success, failure = sync_worktree_data.process_changes(changes, "rename", "_copy")

        assert success >= 1
        assert failure == 0
        assert (target / "output" / "result.csv").read_text(encoding="utf-8") == "old\n"
        assert (target / "output" / "result_copy.csv").read_text(encoding="utf-8") == "a,b\n1,2\n"

    def test_diff_json_round_trip_with_apply_from_json(self, repo_with_worktrees, tmp_path):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        (target / "output").mkdir(parents=True, exist_ok=True)
        (target / "output" / "result.csv").write_text("old\n", encoding="utf-8")

        entries = worktree_data_discovery.discover_managed_entries(main)
        changes = [asdict(change) for change in sync_worktree_data.collect_changes(entries, target, use_hash=True, verbose=False)]

        payload = {
            "from_worktree": str(main),
            "to_worktree": str(target),
            "changes": changes,
            "summary": sync_worktree_data.summarize_changes([
                sync_worktree_data.FileChange(**change) for change in changes
            ]),
        }
        json_path = tmp_path / "changes.json"
        json_path.write_text(json.dumps(payload), encoding="utf-8")

        success, failure = sync_worktree_data.process_from_json(json_path, "overwrite", "_unused")
        assert success >= 1
        assert failure == 0
        assert (target / "output" / "result.csv").read_text(encoding="utf-8") == "a,b\n1,2\n"

    def test_apply_files_rejects_parent_traversal(self, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]
        entries = worktree_data_discovery.discover_managed_entries(main)

        success, failure = sync_worktree_data.process_files(
            entries,
            target,
            ["output/../escape.txt"],
            "overwrite",
            "_unused",
            verbose=False,
        )
        assert success == 0
        assert failure == 1
        assert not (target.parent / "escape.txt").exists()

    def test_apply_from_json_rejects_endpoint_mismatch(self, repo_with_worktrees, tmp_path):
        main = repo_with_worktrees["main"]
        target_a = repo_with_worktrees["a"]
        target_b = repo_with_worktrees["b"]
        entries = worktree_data_discovery.discover_managed_entries(main)

        payload = {
            "from_worktree": str(main),
            "to_worktree": str(target_a),
            "changes": [],
            "summary": {"new": 0, "modified": 0, "unchanged": 0},
        }
        json_path = tmp_path / "mismatch.json"
        json_path.write_text(json.dumps(payload), encoding="utf-8")

        with pytest.raises(ValueError):
            sync_worktree_data.process_from_json(
                json_path,
                "overwrite",
                "_unused",
                source_root=main,
                destination_root=target_b,
                entries=entries,
            )

    def test_apply_from_json_ignores_external_target_path_and_re_roots_to_to(self, repo_with_worktrees, tmp_path):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]
        entries = worktree_data_discovery.discover_managed_entries(main)

        (target / "output").mkdir(parents=True, exist_ok=True)
        (target / "output" / "result.csv").write_text("old\n", encoding="utf-8")

        outside_target = tmp_path / "outside.csv"
        payload = {
            "from_worktree": str(main),
            "to_worktree": str(target),
            "changes": [
                {
                    "status": "modified",
                    "source_path": str(main / "output" / "result.csv"),
                    "target_path": str(outside_target),
                    "destination_path": str(outside_target),
                    "relative_path": "result.csv",
                    "directory": "output",
                    "size_source": 8,
                    "size_destination": 4,
                    "mtime_source": 0,
                    "mtime_destination": 0,
                }
            ],
            "summary": {"new": 0, "modified": 1, "unchanged": 0},
        }
        json_path = tmp_path / "reroot.json"
        json_path.write_text(json.dumps(payload), encoding="utf-8")

        success, failure = sync_worktree_data.process_from_json(
            json_path,
            "overwrite",
            "_unused",
            source_root=main,
            destination_root=target,
            entries=entries,
            verbose=False,
        )

        assert success == 1
        assert failure == 0
        assert not outside_target.exists()
        assert (target / "output" / "result.csv").read_text(encoding="utf-8") == "a,b\n1,2\n"

    def test_apply_from_json_rejects_source_outside_managed_roots(self, repo_with_worktrees, tmp_path):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]
        entries = worktree_data_discovery.discover_managed_entries(main)

        outside_source = tmp_path / "outside-source.txt"
        outside_source.write_text("bad\n", encoding="utf-8")

        payload = {
            "from_worktree": str(main),
            "to_worktree": str(target),
            "changes": [
                {
                    "status": "modified",
                    "source_path": str(outside_source),
                    "target_path": str(target / "output" / "result.csv"),
                    "destination_path": str(target / "output" / "result.csv"),
                    "relative_path": "result.csv",
                    "directory": "output",
                    "size_source": 4,
                    "size_destination": 4,
                    "mtime_source": 0,
                    "mtime_destination": 0,
                }
            ],
            "summary": {"new": 0, "modified": 1, "unchanged": 0},
        }
        json_path = tmp_path / "outside-source.json"
        json_path.write_text(json.dumps(payload), encoding="utf-8")

        with pytest.raises(ValueError):
            sync_worktree_data.process_from_json(
                json_path,
                "overwrite",
                "_unused",
                source_root=main,
                destination_root=target,
                entries=entries,
                verbose=False,
            )


class TestSeedFastPath:
    def test_fresh_clean_root_seeds_via_single_clone(self, monkeypatch, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        entries = worktree_data_discovery.discover_managed_entries(main)

        real_run = subprocess.run
        cp_calls: list[list[str]] = []

        def spy(cmd, *args, **kwargs):
            if isinstance(cmd, (list, tuple)) and cmd and cmd[0] == "cp":
                cp_calls.append([str(c) for c in cmd])
            return real_run(cmd, *args, **kwargs)

        monkeypatch.setattr(sync_worktree_data.subprocess, "run", spy)
        summary = sync_worktree_data.run_seed(entries, target, verbose=False)

        # The clean `output` root clones in a single recursive cp; `data` is symlinked (no cp).
        recursive_clones = [cmd for cmd in cp_calls if "-R" in cmd]
        assert len(recursive_clones) == 1
        assert len(cp_calls) == 1
        assert summary.errors == 0
        assert not summary.failures
        assert (target / "output" / "new.csv").exists()
        assert (target / "output" / "result.csv").read_text(encoding="utf-8") == "a,b\n1,2\n"
        assert (target / "data").is_symlink()

    def test_nested_dataless_yields_dirs_symlink_clones_and_batches(self, monkeypatch, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]
        out = main / "output"

        (out / "loose.txt").write_text("loose\n", encoding="utf-8")
        (out / "clean").mkdir()
        (out / "clean" / "keep.csv").write_text("k\n", encoding="utf-8")
        (out / "deep" / "mid").mkdir(parents=True)
        (out / "deep" / "mid" / "placeholder.bin").write_text("cloud\n", encoding="utf-8")
        (out / "deep" / "mid" / "other.txt").write_text("real\n", encoding="utf-8")

        monkeypatch.setattr(
            sync_worktree_data,
            "is_online_only",
            lambda path, info: Path(path).name == "placeholder.bin",
        )

        entries = worktree_data_discovery.discover_managed_entries(main)
        summary = sync_worktree_data.run_seed(entries, target, verbose=False)

        dst = target / "output"
        # Real directories along the contaminated path.
        assert dst.is_dir() and not dst.is_symlink()
        assert (dst / "deep").is_dir() and not (dst / "deep").is_symlink()
        assert (dst / "deep" / "mid").is_dir() and not (dst / "deep" / "mid").is_symlink()
        # Symlink for the dataless file; no materialization.
        assert (dst / "deep" / "mid" / "placeholder.bin").is_symlink()
        # Clean sibling cloned wholesale.
        assert (dst / "clean").is_dir()
        assert (dst / "clean" / "keep.csv").read_text(encoding="utf-8") == "k\n"
        # Loose files copied (batched) at both the root and the contaminated dir.
        assert (dst / "loose.txt").read_text(encoding="utf-8") == "loose\n"
        assert (dst / "result.csv").read_text(encoding="utf-8") == "a,b\n1,2\n"
        assert (dst / "deep" / "mid" / "other.txt").read_text(encoding="utf-8") == "real\n"
        assert summary.errors == 0

    def test_mostly_dataless_root_seeds_per_file(
        self, monkeypatch, repo_with_worktrees
    ):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]
        out = main / "output"

        for name in ("dl_1.csv", "dl_2.csv", "dl_3.csv"):
            (out / name).write_text("cloud\n", encoding="utf-8")

        monkeypatch.setattr(
            sync_worktree_data,
            "is_online_only",
            lambda path, info: Path(path).name.startswith("dl_"),
        )

        entries = worktree_data_discovery.discover_managed_entries(main)
        summary = sync_worktree_data.run_seed(entries, target, verbose=False)

        dst = target / "output"
        assert dst.is_dir() and not dst.is_symlink()
        assert (dst / "dl_1.csv").is_symlink()
        assert (dst / "new.csv").is_file() and not (dst / "new.csv").is_symlink()
        assert (dst / "new.csv").read_text(encoding="utf-8") == "x,y\n7,8\n"
        assert summary.errors == 0

    def test_mostly_dataless_root_recreates_directory_symlink(
        self, monkeypatch, tmp_path, repo_with_worktrees
    ):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]
        out = main / "output"

        for name in ("dl_1.csv", "dl_2.csv", "dl_3.csv"):
            (out / name).write_text("cloud\n", encoding="utf-8")

        external = tmp_path / "external"
        external.mkdir()
        (external / "inside.txt").write_text("ext\n", encoding="utf-8")
        (out / "linkdir").symlink_to(external)

        monkeypatch.setattr(
            sync_worktree_data,
            "is_online_only",
            lambda path, info: Path(path).name.startswith("dl_"),
        )

        entries = worktree_data_discovery.discover_managed_entries(main)
        summary = sync_worktree_data.run_seed(entries, target, verbose=False)

        dst = target / "output"
        # The directory symlink is recreated verbatim, not silently dropped or followed.
        assert (dst / "linkdir").is_symlink()
        assert os.readlink(dst / "linkdir") == str(external)
        assert (dst / "linkdir" / "inside.txt").read_text(encoding="utf-8") == "ext\n"
        assert summary.errors == 0

    def test_injected_copy_failure_records_per_path_reason(self, monkeypatch, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        # Existing destination routes through the merge walk, whose loose copies batch.
        (target / "output").mkdir(parents=True, exist_ok=True)
        (target / "output" / "result.csv").write_text("local\n", encoding="utf-8")

        entries = worktree_data_discovery.discover_managed_entries(main)

        def fail_cp(cmd, *args, **kwargs):
            raise subprocess.CalledProcessError(1, cmd)

        monkeypatch.setattr(sync_worktree_data.subprocess, "run", fail_cp)
        monkeypatch.setattr(sync_worktree_data, "cow_copy_file", lambda *a, **k: False)

        summary = sync_worktree_data.run_seed(entries, target, verbose=False)

        assert summary.errors >= 1
        assert summary.failures
        assert summary.errors == len(summary.failures)
        assert any("new.csv" in path for path, _reason in summary.failures)

    def test_cli_seed_nonzero_exit_on_failure(self, monkeypatch, repo_with_worktrees):
        main = repo_with_worktrees["main"]
        target = repo_with_worktrees["a"]

        failing = sync_worktree_data.SeedSummary()
        failing.record_failure(str(main / "output" / "new.csv"), "copy failed")
        monkeypatch.setattr(sync_worktree_data, "run_seed", lambda *a, **k: failing)
        monkeypatch.setattr(
            sync_worktree_data.sys,
            "argv",
            ["sync_worktree_data.py", "--to", str(target), "--mode", "seed"],
        )
        monkeypatch.chdir(main)

        with pytest.raises(SystemExit) as excinfo:
            sync_worktree_data.main()

        assert excinfo.value.code == 1


class TestCliSurface:
    def test_cli_rejects_delete_action(self, repo_with_worktrees):
        script = SCRIPTS_DIR / "sync_worktree_data.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--to",
                str(repo_with_worktrees["a"]),
                "--mode",
                "apply",
                "--action",
                "delete",
            ],
            cwd=repo_with_worktrees["main"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode != 0

    def test_cli_has_no_sandbox_option(self, repo_with_worktrees):
        script = SCRIPTS_DIR / "sync_worktree_data.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--to",
                str(repo_with_worktrees["a"]),
                "--mode",
                "diff",
                "--deny-sandbox-bypass",
            ],
            cwd=repo_with_worktrees["main"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode != 0

    def test_cli_rejects_seed_sync_mode_with_diff(self, repo_with_worktrees):
        script = SCRIPTS_DIR / "sync_worktree_data.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--to",
                str(repo_with_worktrees["a"]),
                "--mode",
                "diff",
                "--seed-sync-mode",
                "force-cow",
            ],
            cwd=repo_with_worktrees["main"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode != 0

    def test_cli_rejects_seed_sync_mode_with_apply(self, repo_with_worktrees):
        script = SCRIPTS_DIR / "sync_worktree_data.py"
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--to",
                str(repo_with_worktrees["a"]),
                "--mode",
                "apply",
                "--action",
                "overwrite",
                "--seed-sync-mode",
                "force-symlink",
            ],
            cwd=repo_with_worktrees["main"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode != 0

    def test_cli_seed_dry_run_reports_seed_mode_without_mutation(self, repo_with_worktrees):
        script = SCRIPTS_DIR / "sync_worktree_data.py"
        target = repo_with_worktrees["a"]
        proc = subprocess.run(
            [
                sys.executable,
                str(script),
                "--to",
                str(target),
                "--mode",
                "seed",
                "--seed-sync-mode",
                "force-symlink",
                "--dry-run",
            ],
            cwd=repo_with_worktrees["main"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0
        assert not (target / "output").exists()
        assert not (target / "data").exists()

    def test_cli_seed_defaults_from_cwd_worktree_without_from_flag(self, repo_with_worktrees):
        script = SCRIPTS_DIR / "sync_worktree_data.py"
        wt_a = repo_with_worktrees["a"]
        wt_b = repo_with_worktrees["b"]

        (wt_a / "output").mkdir(parents=True, exist_ok=True)
        (wt_a / "output" / "from_a.csv").write_text("a-only\n", encoding="utf-8")

        proc = subprocess.run(
            [sys.executable, str(script), "--to", str(wt_b), "--mode", "seed"],
            cwd=wt_a,
            capture_output=True,
            text=True,
        )

        assert proc.returncode == 0
        assert (wt_b / "output" / "from_a.csv").exists()
        assert not (wt_b / "output" / "result.csv").exists()


class TestAnnotationCompatibility:
    def test_supports_new_and_legacy_annotation_tags(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / ".gitignore").write_text(
            "data/\n"
            "data/  # data-sync:symlink\n"
            "cache/**\n"
            "cache/**  # worktree:symlink\n",
            encoding="utf-8",
        )

        annotations = worktree_data_discovery.parse_data_sync_annotations(repo)
        assert "data" in annotations
        assert "cache" in annotations


class TestDiscoveryPrecision:
    """Built-in denylist and tracked-symlink exclusion for managed-path discovery."""

    @staticmethod
    def _init_repo(repo: Path) -> None:
        repo.mkdir()
        subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True, capture_output=True)

    def test_denylisted_entries_excluded_data_dir_kept(self, tmp_path):
        repo = tmp_path / "repo"
        self._init_repo(repo)

        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        (repo / ".gitignore").write_text(
            ".venv/\n__pycache__/\n.DS_Store\ndata/\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "README.md", ".gitignore"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

        (repo / ".venv").mkdir()
        (repo / ".venv" / "pyvenv.cfg").write_text("home = /usr\n", encoding="utf-8")
        (repo / "__pycache__").mkdir()
        (repo / "__pycache__" / "mod.cpython-311.pyc").write_bytes(b"\x00")
        (repo / ".DS_Store").write_bytes(b"\x00")
        (repo / "data").mkdir()
        (repo / "data" / "real.csv").write_text("a,b\n1,2\n", encoding="utf-8")

        entries = worktree_data_discovery.discover_managed_entries(repo)
        paths = {e["path"] for e in entries}

        assert ".venv" not in paths
        assert "__pycache__" not in paths
        assert ".DS_Store" not in paths
        assert "data" in paths

    def test_denylisted_root_with_annotation_is_symlink_only(self, tmp_path):
        repo = tmp_path / "repo"
        self._init_repo(repo)

        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        (repo / ".gitignore").write_text(
            ".cache/\n.cache/  # data-sync:symlink\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "README.md", ".gitignore"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

        (repo / ".cache").mkdir()
        (repo / ".cache" / "big.bin").write_bytes(b"\x00" * 8)

        entries = worktree_data_discovery.discover_managed_entries(repo)
        by_path = {e["path"]: e for e in entries}

        assert ".cache" in by_path
        assert by_path[".cache"]["symlink_only"] is True

    def test_tracked_internal_symlink_excluded_external_symlink_kept(self, tmp_path):
        repo = tmp_path / "repo"
        self._init_repo(repo)

        (repo / "CLAUDE.md").write_text("# Guidelines\n", encoding="utf-8")
        (repo / "AGENTS.md").symlink_to("CLAUDE.md")

        external = tmp_path / "external-notes"
        external.mkdir()
        (external / "note.txt").write_text("note\n", encoding="utf-8")
        (repo / "notes").symlink_to(external)

        subprocess.run(["git", "add", "CLAUDE.md", "AGENTS.md"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

        entries = worktree_data_discovery.discover_managed_entries(repo)
        paths = {e["path"] for e in entries}

        assert "AGENTS.md" not in paths
        assert "notes" in paths


class TestSafeJoinUnder:
    """Tests for _safe_join_under path validation."""

    def test_symlinked_directory_component(self, tmp_path):
        """_safe_join_under should succeed when a directory component is a symlink pointing outside base."""
        base = tmp_path / "worktree"
        base.mkdir()
        external = tmp_path / "external_data"
        external.mkdir()
        (external / "file.csv").write_text("data", encoding="utf-8")

        # Create symlink: worktree/Data -> ../external_data
        (base / "Data").symlink_to(external)

        # Should succeed — logical path stays within base
        result = sync_worktree_data._safe_join_under(base, Path("Data/file.csv"))
        assert result == Path(base / "Data" / "file.csv").absolute()

    def test_dotdot_traversal_rejected(self, tmp_path):
        """_safe_join_under should reject .. traversal that escapes base."""
        base = tmp_path / "worktree"
        base.mkdir()

        with pytest.raises(ValueError):
            sync_worktree_data._safe_join_under(base, Path("../etc/passwd"))

    def test_normal_relative_path(self, tmp_path):
        """_safe_join_under should accept a normal relative path."""
        base = tmp_path / "worktree"
        base.mkdir()

        result = sync_worktree_data._safe_join_under(base, Path("src/main.py"))
        assert result == Path(base / "src" / "main.py").absolute()


class TestNestedWorktreeSelfReference:
    """Guard against self-referential links when --to is nested under a
    gitignored folder of --from (e.g., /repo/nested-worktrees/foo seeded from /repo).

    Uses a non-denylisted directory name so this exercises the self-reference
    guard specifically, independent of TestDiscoveryPrecision's denylist coverage
    of the conventional ".worktrees" name.
    """

    @pytest.fixture
    def repo_with_nested_worktree(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True, capture_output=True)

        (repo / "README.md").write_text("# Test\n", encoding="utf-8")
        (repo / ".gitignore").write_text("nested-worktrees/\noutput/\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

        (repo / "output").mkdir()
        (repo / "output" / "result.csv").write_text("a,b\n", encoding="utf-8")

        (repo / "nested-worktrees").mkdir()
        child = repo / "nested-worktrees" / "foo"
        subprocess.run(
            ["git", "worktree", "add", str(child), "-b", "foo"],
            cwd=repo, check=True, capture_output=True,
        )

        return {"main": repo, "child": child}

    def test_nested_worktree_excluded_from_managed_entries(self, repo_with_nested_worktree):
        main = repo_with_nested_worktree["main"]
        child = repo_with_nested_worktree["child"]

        entries = worktree_data_discovery.discover_managed_entries(main, dest_worktree=child)
        paths = {e["path"] for e in entries}

        assert "nested-worktrees" not in paths
        assert "output" in paths

    def test_nested_worktree_seed_does_not_self_reference(self, repo_with_nested_worktree):
        main = repo_with_nested_worktree["main"]
        child = repo_with_nested_worktree["child"]

        entries = worktree_data_discovery.discover_managed_entries(main, dest_worktree=child)
        sync_worktree_data.run_seed(entries, child, verbose=False)

        assert not (child / "nested-worktrees").exists()
        assert (child / "output" / "result.csv").exists()

    def test_no_dest_preserves_legacy_behavior(self, repo_with_nested_worktree):
        main = repo_with_nested_worktree["main"]

        entries = worktree_data_discovery.discover_managed_entries(main)
        paths = {e["path"] for e in entries}

        assert "nested-worktrees" in paths


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    """Fail at any attempted hash, copy or enumeration of placeholder contents."""
    import builtins
    import _online_only

    source = tmp_path / "main" / "output"
    target = tmp_path / "branch" / "output"
    source.mkdir(parents=True)
    target.parent.mkdir()
    (source / "legacy").touch()
    (source / "empty").touch()
    (source / "file").write_bytes(b"remote")
    (source / "folder").mkdir()
    (source / "folder" / "unseen").touch()
    entries = [{"source": str(source), "path": "output", "entry_kind": "directory"}]
    dataless = {source / "file", source / "folder"}
    legacy = {source / "legacy"}
    flags = {path.stat().st_ino for path in dataless}
    monkeypatch.setattr(_online_only, "file_flags",
                        lambda info: _online_only.SF_DATALESS if info.st_ino in flags else 0)
    monkeypatch.setattr(_online_only, "has_placeholder_xattr", lambda path: path in legacy)

    def check(path):
        if isinstance(path, int):
            return
        path = Path(path)
        assert all(path != p and p not in path.parents for p in dataless | legacy), path

    for owner, attr in ((builtins, "open"), (Path, "open"), (os, "scandir"),
                        (os, "listdir"), (sync_worktree_data.shutil, "copy2")):
        original = getattr(owner, attr)

        def guarded(path, *args, original=original, **kwargs):
            check(path)
            return original(path, *args, **kwargs)

        monkeypatch.setattr(owner, attr, guarded)

    real_run = subprocess.run

    def spy(cmd, *args, **kwargs):
        if cmd[0] == "cp":
            for arg in cmd[1:-1]:
                if not arg.startswith("-"):
                    check(arg)
                    if "-R" in cmd:
                        assert not any(Path(arg) in p.parents for p in dataless | legacy)
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    return source, target, entries, flags, legacy


@pytest.mark.parametrize("existing", [True, False])
def test_cloud_seed_links_files_and_folders_without_reading(cloud, existing):
    source, target, entries, _, _ = cloud
    if existing:
        target.mkdir()
        (target / "legacy").write_text("keep")
    dry = sync_worktree_data.run_seed(entries, target.parent, dry_run=True)
    assert not (target / "empty").exists()
    seeded = sync_worktree_data.run_seed(entries, target.parent)
    assert seeded == dry
    assert seeded.errors == 0 and seeded.copied == 1
    assert (target / "empty").read_bytes() == b"" and not (target / "empty").is_symlink()
    if existing:
        assert (target / "legacy").read_text() == "keep"
    else:
        assert (target / "legacy").readlink() == source / "legacy"
    assert (target / "file").readlink() == source / "file"
    assert (target / "folder").readlink() == source / "folder"


def test_online_root_and_individual_placeholder_seed_without_scanning(cloud):
    source, target, entries, flags, _ = cloud
    flags.add(source.stat().st_ino)
    seeded = sync_worktree_data.run_seed(entries, target.parent, seed_sync_mode="force-cow")
    assert seeded.symlinked == 1 and target.readlink() == source
    flags.remove(source.stat().st_ino)
    entry = {"source": str(source / "legacy"), "path": "single", "entry_kind": "file"}
    seeded = sync_worktree_data.run_seed([entry], target.parent)
    assert seeded.symlinked == 1 and (target.parent / "single").readlink() == source / "legacy"


def test_hash_diff_and_json_apply_block_both_sides_and_keep_real_empty_files(cloud, tmp_path, capsys):
    source, target, entries, _, legacy = cloud
    target.mkdir()
    for name in ("empty", "legacy", "destination"):
        (target / name).touch()
    (target / "file").write_bytes(b"local!")
    (source / "destination").touch()
    legacy.add(target / "destination")
    changes = sync_worktree_data.collect_changes(entries, target.parent, include_unmodified=True, use_hash=True)
    assert {row.relative_path: row.status for row in changes} == {
        "file": "blocked", "folder": "blocked", "legacy": "blocked", "destination": "blocked", "empty": "unchanged",
    }
    sync_worktree_data.print_diff_report(source.parent, target.parent, changes)
    assert "Blocked 4" in capsys.readouterr().err
    report = tmp_path / "diff.json"
    report.write_text(json.dumps({"changes": [asdict(row) for row in changes]}))
    assert sync_worktree_data.process_from_json(report, "overwrite", "_copy", entries=entries) == (1, 4)
    assert (target / "file").read_bytes() == b"local!"


@pytest.mark.parametrize("dry_run", [False, True])
def test_explicit_apply_prunes_online_directories_and_rechecks_old_selections(cloud, dry_run):
    source, target, entries, _, legacy = cloud
    target.mkdir()
    (target / "legacy").write_text("keep")
    args = (entries, target.parent, ["output"], "overwrite", "_copy")
    assert sync_worktree_data.process_files(*args, dry_run=dry_run) == (1, 3)
    assert (target / "empty").exists() != dry_run
    assert (target / "legacy").read_text() == "keep"
    assert sync_worktree_data.process_files(entries, target.parent, ["output/folder/unseen"],
                                           "overwrite", "", dry_run=dry_run) == (0, 1)
    legacy.add(source / "empty")
    stale = [{"status": "new", "source_path": str(source / "empty"), "target_path": str(target / "copy")}]
    assert sync_worktree_data.process_changes(stale, "rename", "_new", dry_run=dry_run) == (0, 1)
    assert not (target / "copy_new").exists()


@pytest.mark.parametrize("side", ["source", "destination"])
def test_nested_root_under_online_parent_is_never_inspected(tmp_path, monkeypatch, side):
    import _online_only

    source, target = tmp_path / "main", tmp_path / "branch"
    for folder in (source, target):
        (folder / "data" / "subdir").mkdir(parents=True)
    (source / ".gitignore").write_text("data/subdir/  # data-sync:symlink\n")
    online = (source if side == "source" else target) / "data"
    inode = online.stat().st_ino
    monkeypatch.setattr(_online_only, "file_flags",
                        lambda info: _online_only.SF_DATALESS if info.st_ino == inode else 0)
    stat = os.stat

    def guard(path, *args, **kwargs):
        if not isinstance(path, int):
            assert online not in Path(path).parents
        return stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", guard)
    entries = worktree_data_discovery.discover_managed_entries(source, target)
    assert len(entries) == 1 and entries[0]["symlink_only"]
    assert sync_worktree_data.run_seed(entries, target).errors == 1
    assert not sync_worktree_data.collect_changes(entries, target)
    entries[0]["symlink_only"] = False
    [row] = sync_worktree_data.collect_changes(entries, target)
    assert row.status == "blocked" and str(online) in row.reason
    assert sync_worktree_data.process_files(entries, target, ["data/subdir"], "overwrite", "") == (0, 1)


def test_local_directory_cannot_replace_a_destination_file(tmp_path):
    source, target = tmp_path / "main", tmp_path / "branch"
    source.mkdir()
    target.mkdir()
    (source / "file").touch()
    (target / "dir").write_text("keep")
    entries = [{"path": "dir", "source": str(source)}]
    [row] = sync_worktree_data.collect_changes(entries, target)
    assert row.status == "blocked" and "conflict" in row.reason
    assert sync_worktree_data.process_files(entries, target, ["dir"], "overwrite", "") == (0, 1)
    assert (target / "dir").read_text() == "keep"


def test_cli_diff_json_explains_blocked_paths_and_dry_apply_fails_visibly(cloud, monkeypatch, capsys):
    source, target, entries, _, _ = cloud
    monkeypatch.setattr(sync_worktree_data, "resolve_endpoints", lambda *_: (source.parent, target.parent))
    monkeypatch.setattr(sync_worktree_data, "discover_managed_entries", lambda *_a, **_kw: entries)
    argv = ["sync_worktree_data.py", "--to", str(target.parent), "--quiet", "--mode"]
    monkeypatch.setattr(sys, "argv", argv + ["diff", "--json", "--use-hash"])
    sync_worktree_data.main()
    report = json.loads(capsys.readouterr().out)
    assert report["summary"] == {"new": 1, "blocked": 3, "modified": 0, "unchanged": 0}
    for change in report["changes"]:
        if change["status"] == "blocked":
            assert change["reason"] == "online-only source"
        else:
            assert change["relative_path"] == "empty" and "reason" not in change
    monkeypatch.setattr(sys, "argv", argv + ["apply", "--action", "overwrite", "--dry-run"])
    with pytest.raises(SystemExit) as exit_code:
        sync_worktree_data.main()
    assert exit_code.value.code == 1
    output = capsys.readouterr()
    assert "1 success, 3 failed" in output.out and "Blocked 3" in output.err
    assert not target.exists()


@pytest.mark.parametrize("action", ["overwrite", "rename"])
@pytest.mark.parametrize("dry_run", [True, False])
def test_apply_never_writes_through_a_seeded_folder_link(tmp_path, monkeypatch, action, dry_run):
    import _online_only

    main, branch = tmp_path / "main", tmp_path / "branch"
    source = main / "data" / "test.csv"
    source.parent.mkdir(parents=True)
    source.write_text("original")
    entries = [{"source": str(source.parent), "path": "data", "entry_kind": "directory"}]
    rows = sync_worktree_data.collect_changes(entries, branch)
    report = tmp_path / "diff.json"
    report.write_text(json.dumps({"changes": [row.to_dict() for row in rows]}))
    inode = source.parent.stat().st_ino
    with monkeypatch.context() as patch:
        patch.setattr(_online_only, "file_flags", lambda info: _online_only.SF_DATALESS if info.st_ino == inode else 0)
        assert sync_worktree_data.run_seed(entries, branch, seed_sync_mode="force-cow").symlinked == 1
    assert (branch / "data").is_symlink()
    monkeypatch.setattr(sync_worktree_data, "cow_copy_file", lambda *a, **kw: pytest.fail("unsafe copy"))
    assert sync_worktree_data.process_files(entries, branch, ["data/test.csv"], action, "_copy",
                                            dry_run=dry_run) == (0, 1)
    assert sync_worktree_data.process_from_json(report, action, "_copy", destination_root=branch,
                                               entries=entries, dry_run=dry_run) == (0, 1)
    assert source.read_text() == "original" and not source.with_name("test_copy.csv").exists()


def test_apply_rejects_same_inode_before_copy(tmp_path, monkeypatch):
    source, target = tmp_path / "source", tmp_path / "target"
    source.write_text("original")
    target.hardlink_to(source)
    monkeypatch.setattr(sync_worktree_data, "cow_copy_file", lambda *a, **kw: pytest.fail("unsafe copy"))
    assert not sync_worktree_data.process_file(source, target, "overwrite", "")
    assert not sync_worktree_data.process_file(source, tmp_path / "tar", "rename", "get", dry_run=True)


def test_failed_copy_preserves_destination_and_removes_partial_output(tmp_path, monkeypatch):
    source, target = tmp_path / "source", tmp_path / "target"
    source.write_text("new")
    target.write_text("original")

    def fail_clone(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd)

    def fail_copy(src, dst):
        Path(dst).write_text("partial")
        raise OSError("copy failed")

    monkeypatch.setattr(subprocess, "run", fail_clone)
    monkeypatch.setattr(sync_worktree_data.shutil, "copy2", fail_copy)
    assert not sync_worktree_data.process_file(source, target, "overwrite", "")
    assert source.read_text() == "new" and target.read_text() == "original"
    assert set(tmp_path.iterdir()) == {source, target}


@pytest.mark.parametrize("relative", [True, False])
def test_discovery_stops_at_a_cloud_ancestor_of_a_link_target(tmp_path, monkeypatch, relative):
    import _online_only

    main, target, cloud = tmp_path / "main", tmp_path / "branch", tmp_path / "cloud"
    main.mkdir()
    (cloud / "archived").mkdir(parents=True)
    (tmp_path / "alias").symlink_to("cloud")
    (main / "data").symlink_to("../alias/archived" if relative else cloud / "archived")
    monkeypatch.setattr(worktree_data_discovery, "get_gitignored_paths", lambda _: [(Path("data"), True)])
    inode = cloud.stat().st_ino
    monkeypatch.setattr(_online_only, "file_flags", lambda info: _online_only.SF_DATALESS if info.st_ino == inode else 0)
    for attr in ("stat", "lstat", "scandir", "readlink"):
        original = getattr(os, attr)

        def guard(path, *args, original=original, **kwargs):
            if not isinstance(path, int):
                assert "archived" not in Path(path).parts, path
            return original(path, *args, **kwargs)

        monkeypatch.setattr(os, attr, guard)

    entries = worktree_data_discovery.discover_managed_entries(main)
    [entry] = entries
    assert entry["entry_kind"] == "blocked"
    assert sync_worktree_data.run_seed(entries, target).errors == 1
    [row] = sync_worktree_data.collect_changes(entries, target)
    assert row.status == "blocked" and "cloud" in row.reason
    assert sync_worktree_data.process_files(entries, target, ["data/file"], "rename", "_copy") == (0, 1)


def test_discovery_reports_link_cycles(tmp_path):
    (tmp_path / "a").symlink_to("b")
    (tmp_path / "b").symlink_to("a")
    entries = worktree_data_discovery.discover_managed_entries(tmp_path)
    assert len(entries) == 2 and all("cycle" in entry["blocked_reason"] for entry in entries)


def test_saved_selection_cannot_escape_managed_source_through_dotdot(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    (tmp_path / "outside").write_text("outside")
    changes = [{"source_path": str(root / ".." / "outside"), "target_path": str(tmp_path / "copy")}]
    with pytest.raises(ValueError, match="outside managed roots"):
        sync_worktree_data.process_changes(changes, "overwrite", "", allowed_source_roots=[root])
    assert not (tmp_path / "copy").exists()


def test_tracked_link_inside_cloud_folder_is_not_probed(tmp_path, monkeypatch):
    import _online_only

    cloud = tmp_path / "cloud"
    cloud.mkdir()
    (cloud / "link").symlink_to("../elsewhere")
    inode = cloud.stat().st_ino
    monkeypatch.setattr(_online_only, "file_flags", lambda info: _online_only.SF_DATALESS if info.st_ino == inode else 0)
    monkeypatch.setattr(worktree_data_discovery, "_tracked_symlink_paths", lambda _: ["cloud/link"])
    original = Path.lstat

    def guard(path):
        assert cloud not in path.parents
        return original(path)

    monkeypatch.setattr(Path, "lstat", guard)
    [entry] = worktree_data_discovery.discover_managed_entries(tmp_path)
    assert "online-only" in entry["blocked_reason"]
