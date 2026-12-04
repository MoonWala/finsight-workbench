"""Copy and verify a closed Workbench workspace without altering its source."""

import json
import re
import shutil
from hashlib import file_digest
from pathlib import Path
from uuid import uuid4


def inventory(root: Path) -> dict[str, str]:
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or path.is_junction():
            raise ValueError("工作区含链接，无法安全迁移")
        if path.suffix.lower() == ".wal" or path.name.endswith(("-wal", "-journal")):
            raise ValueError("工作区有数据库日志，请关闭原工作台并完成数据库检查后重试")
        if path.is_file():
            with path.open("rb") as source:
                files[path.relative_to(root).as_posix()] = file_digest(source, "sha256").hexdigest()
    return files


def migrate(source: Path, target: Path) -> dict:
    source, target = source.resolve(), target.resolve()
    if not source.is_dir() or target.is_relative_to(source) or source.is_relative_to(target):
        raise ValueError("迁移源和目标必须是不同且互不包含的目录")
    if target.exists():
        raise ValueError("迁移目标必须是新目录，已有工作空间保持原样")
    entries = [path for path in source.iterdir() if re.fullmatch(r"[a-f0-9]{32}", path.name)]
    if not entries:
        raise ValueError("迁移源没有 FinSight 研究项目")
    for project in entries:
        if project.is_symlink() or project.is_junction() or not (project / "project.json").is_file():
            raise ValueError("迁移源项目结构无效")
        if json.loads((project / "project.json").read_bytes())["id"] != project.name:
            raise ValueError("项目 ID 与目录不一致")
    before = inventory(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.parent / f".migration-{uuid4().hex}"
    try:
        temporary.mkdir()
        for project in entries:
            shutil.copytree(project, temporary / project.name)
        expected = {name: digest for name, digest in before.items() if name.split("/")[0] in {p.name for p in entries}}
        if inventory(source) != before or inventory(temporary) != expected:
            raise ValueError("迁移校验失败，原工作区保留")
        record = {"projects": len(entries), "files": len(expected), "hash_verified": True}
        (temporary / "migration-receipt.json").write_text(json.dumps(record) + "\n", encoding="utf-8")
        temporary.rename(target)
        return record
    finally:
        if temporary.is_dir():
            shutil.rmtree(temporary)
