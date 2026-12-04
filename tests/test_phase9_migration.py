import json

import pytest

from apps.desktop.migration import migrate


def test_migration_preserves_project_files_and_declines_overwrite(tmp_path):
    source = tmp_path / "旧项目 数据"
    destination = tmp_path / "新项目 数据"
    identifier = "a" * 32
    directory = source / identifier
    directory.mkdir(parents=True)
    (directory / "project.json").write_text(json.dumps({"id": identifier}), encoding="utf-8")
    (directory / "financials.duckdb").write_bytes(b"frozen test fixture")
    assert migrate(source, destination) == {"projects": 1, "files": 2, "hash_verified": True}
    assert (destination / identifier / "financials.duckdb").read_bytes() == b"frozen test fixture"
    assert (source / identifier / "financials.duckdb").is_file()
    with pytest.raises(ValueError, match="迁移目标"):
        migrate(source, destination)
    (directory / "financials.duckdb.wal").write_bytes(b"incomplete test transaction")
    aborted = tmp_path / "不完整目标"
    with pytest.raises(ValueError, match="数据库日志"):
        migrate(source, aborted)
    assert not aborted.exists()
