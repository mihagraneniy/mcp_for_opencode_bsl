from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from onec_mcp.config import Settings


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Настройки с выгрузками во временной папке и путями хоста в стиле Windows."""
    root = tmp_path / "projects"
    (root / "erp" / "cf").mkdir(parents=True)
    projects_file = tmp_path / "projects.yaml"
    projects_file.write_text(
        "projects:\n  - name: erp\n    path: erp/cf\n", encoding="utf-8"
    )
    return replace(
        Settings(),
        projects_file=projects_file,
        projects_root=root.as_posix(),
        host_projects_root="C:/1c/dumps",
        bsl_ls_version="test",
        qdrant_url=":memory:",
        platform_version="8.5.0.1",
    )
