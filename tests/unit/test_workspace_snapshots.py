import gzip
import json

import pytest

from runtime.nodes.workspace_snapshots import checkpoint_files, checkpoint_workspace, file_changes, restore_workspace


def test_node_workspace_checkpoint_restores_files_and_keeps_safety_point(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "main.py").write_text("before\n", encoding="utf-8")
    checkpoint_root = tmp_path / "node-state" / "checkpoints"
    checkpoint_id = checkpoint_workspace(workspace, checkpoint_root)
    (workspace / "src" / "main.py").write_text("after\n", encoding="utf-8")
    (workspace / "created.txt").write_text("new\n", encoding="utf-8")

    changes = file_changes(checkpoint_files(checkpoint_root, checkpoint_id), {"src/main.py": b"after\n", "created.txt": b"new\n"}, checkpoint_id)
    assert {item["path"] for item in changes} == {"created.txt", "src/main.py"}
    safety_id, restore_changes = restore_workspace(workspace, checkpoint_root, checkpoint_id)
    assert (workspace / "src" / "main.py").read_text(encoding="utf-8") == "before\n"
    assert not (workspace / "created.txt").exists()
    assert restore_changes[0]["checkpoint_id"] == safety_id
    assert checkpoint_files(checkpoint_root, safety_id)["created.txt"] == b"new\n"


def test_node_workspace_restore_does_not_follow_symlinks_outside_workspace(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    checkpoint_root = tmp_path / "node-state" / "checkpoints"
    checkpoint_id = checkpoint_workspace(workspace, checkpoint_root)
    outside = tmp_path / "secret.txt"
    outside.write_text("keep", encoding="utf-8")
    (workspace / "link.txt").symlink_to(outside)
    restore_workspace(workspace, checkpoint_root, checkpoint_id)
    assert outside.read_text(encoding="utf-8") == "keep"
    assert (workspace / "link.txt").is_symlink()


def test_node_workspace_restore_rejects_checkpoint_paths_through_symlinks(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    checkpoint_root = tmp_path / "node-state" / "checkpoints"
    checkpoint_root.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (workspace / "link").symlink_to(outside, target_is_directory=True)
    checkpoint_id = "01234567-89ab-cdef-0123-456789abcdef"
    payload = {"link/secret.txt": "cGF5bG9hZA=="}
    (checkpoint_root / f"{checkpoint_id}.json.gz").write_bytes(gzip.compress(json.dumps(payload).encode()))

    with pytest.raises(ValueError, match="符号链接"):
        restore_workspace(workspace, checkpoint_root, checkpoint_id)
    assert not (outside / "secret.txt").exists()


def test_file_changes_caps_number_of_embedded_diffs():
    before = {}
    after = {f"file-{index:03}.txt": b"new\n" for index in range(105)}
    changes = file_changes(before, after)
    assert len(changes) == 101
    assert changes[-1]["path"] == "…"
    assert "5 个文件变化未附加差异" in changes[-1]["diff"]
