from __future__ import annotations

from pathlib import Path

import pytest

from onec_mcp.projects import (
    Project,
    ProjectError,
    load_projects,
    resolve_project,
    to_container_path,
    to_host_path,
)

ROOT = "/projects"
HOST = "C:/1c/dumps"
ERP = Project(name="erp", path="/projects/erp/cf")


def _write(tmp_path: Path, text: str) -> Path:
    file = tmp_path / "projects.yaml"
    file.write_text(text, encoding="utf-8")
    return file


def test_load_projects(tmp_path: Path) -> None:
    file = _write(
        tmp_path,
        "projects:\n"
        "  - name: erp\n    path: erp\\cf\n    extensions: [erp/ext/Расш]\n"
        "  - name: bp\n    path: bp/cf\n",
    )
    projects = load_projects(file, ROOT)
    assert list(projects) == ["erp", "bp"]
    assert projects["erp"].path == "/projects/erp/cf"
    assert projects["erp"].extensions == ("/projects/erp/ext/Расш",)


def test_no_file_means_no_projects(tmp_path: Path) -> None:
    assert load_projects(tmp_path / "missing.yaml", ROOT) == {}


@pytest.mark.parametrize(
    "text",
    [
        "projects: erp",
        "projects:\n  - name: erp\n",
        "projects:\n  - name: a\n    path: a\n  - name: a\n    path: b\n",
        "projects:\n  - name: a\n    path: ../outside\n",
        "projects:\n  - name: a\n    path: C:/abs\n",
        "projects:\n  - name: a\n    path: a\n    extensions: x\n",
    ],
)
def test_bad_projects_file(tmp_path: Path, text: str) -> None:
    with pytest.raises(ProjectError):
        load_projects(_write(tmp_path, text), ROOT)


def test_resolve_project() -> None:
    projects = {"erp": ERP}
    assert resolve_project(projects, None) is ERP
    assert resolve_project(projects, "erp") is ERP
    assert resolve_project({}, None) is None
    assert resolve_project({"erp": ERP, "bp": ERP}, None) is None
    with pytest.raises(ProjectError, match="erp"):
        resolve_project(projects, "zup")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("C:\\1C\\Dumps\\erp\\cf\\Module.bsl", "/projects/erp/cf/Module.bsl"),
        ("c:/1c/dumps", "/projects"),
        ("/projects/erp/cf/CommonModules", "/projects/erp/cf/CommonModules"),
        ("CommonModules/Общий/Module.bsl", "/projects/erp/cf/CommonModules/Общий/Module.bsl"),
        ("CommonModules/../Catalogs", "/projects/erp/cf/Catalogs"),
    ],
)
def test_to_container_path(raw: str, expected: str) -> None:
    assert to_container_path(raw, root=ROOT, host_root=HOST, project=ERP) == expected


def test_relative_path_without_project_is_from_root() -> None:
    assert to_container_path("bp/cf", root=ROOT, host_root=HOST, project=None) == "/projects/bp/cf"


@pytest.mark.parametrize(
    "raw",
    ["", "D:/other/Module.bsl", "/etc/passwd", "../../../etc", "C:/1c/dumps-old/x.bsl"],
)
def test_paths_outside_root_are_rejected(raw: str) -> None:
    with pytest.raises(ProjectError):
        to_container_path(raw, root=ROOT, host_root=HOST, project=ERP)


def test_to_host_path() -> None:
    host = to_host_path("/projects/erp/cf/A.bsl", root=ROOT, host_root=HOST)
    assert host == "C:/1c/dumps/erp/cf/A.bsl"
    assert to_host_path("/projects", root=ROOT, host_root=HOST) == "C:/1c/dumps"
    assert to_host_path("/projects/x", root=ROOT, host_root="") == "/projects/x"
    assert to_host_path("/tmp/x", root=ROOT, host_root=HOST) == "/tmp/x"
