"""Проекты (выгрузки конфигураций) и перевод путей между машиной пользователя и контейнером.

Все выгрузки лежат в одной папке на машине пользователя (HOST_PROJECTS_ROOT), она смонтирована
в контейнер как PROJECTS_ROOT. Агент присылает пути в своём виде (например,
C:\\1c\\dumps\\erp\\...), сервер переводит их в пути контейнера и обратно, чтобы ответы
ссылались на файлы агента.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_DRIVE = re.compile(r"^[A-Za-z]:(/|$)")


class ProjectError(ValueError):
    """Ошибка в настройке проектов или в переданном пути."""


@dataclass(frozen=True)
class Project:
    name: str
    path: str  # путь выгрузки в контейнере (POSIX)
    extensions: tuple[str, ...] = field(default_factory=tuple)


def _norm(path: str) -> str:
    return path.strip().replace("\\", "/")


def _inside(path: str, root: str) -> bool:
    return root == "/" or path == root or path.startswith(root.rstrip("/") + "/")


def _under_root(root: str, relative: str, what: str) -> str:
    rel = _norm(relative)
    if not rel or rel.startswith("/") or _DRIVE.match(rel):
        raise ProjectError(
            f"projects.yaml: {what} — путь должен быть относительным от PROJECTS_ROOT"
        )
    full = posixpath.normpath(posixpath.join(root, rel))
    if not _inside(full, root):
        raise ProjectError(f"projects.yaml: {what} — путь выходит за пределы PROJECTS_ROOT")
    return full


def load_projects(file: Path, root: str) -> dict[str, Project]:
    """Читает projects.yaml. Нет файла — нет проектов."""
    if not file.is_file():
        return {}
    data = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ProjectError("projects.yaml: ожидается ключ projects со списком проектов")
    items = data.get("projects") or []
    if not isinstance(items, list):
        raise ProjectError("projects.yaml: ключ projects должен быть списком")

    result: dict[str, Project] = {}
    for number, item in enumerate(items, start=1):
        if not isinstance(item, dict) or not item.get("name") or not item.get("path"):
            raise ProjectError(f"projects.yaml: у проекта №{number} нужны name и path")
        name = str(item["name"]).strip()
        if name in result:
            raise ProjectError(f"projects.yaml: проект «{name}» указан дважды")
        extensions = item.get("extensions") or []
        if not isinstance(extensions, list):
            raise ProjectError(f"projects.yaml: у проекта «{name}» extensions должен быть списком")
        result[name] = Project(
            name=name,
            path=_under_root(root, str(item["path"]), f"проект «{name}»"),
            extensions=tuple(
                _under_root(root, str(ext), f"расширение проекта «{name}»") for ext in extensions
            ),
        )
    return result


def resolve_project(projects: dict[str, Project], name: str | None) -> Project | None:
    """Проект по имени; без имени — единственный проект или None."""
    if name:
        if name not in projects:
            known = ", ".join(projects) or "нет ни одного"
            raise ProjectError(f"Проект «{name}» не найден. Проекты: {known}")
        return projects[name]
    if len(projects) == 1:
        return next(iter(projects.values()))
    return None


def _starts_with_host(path: str, host_root: str) -> bool:
    if _DRIVE.match(host_root):  # пути Windows регистр не различают
        path, host_root = path.casefold(), host_root.casefold()
    return path == host_root or path.startswith(host_root + "/")


def to_container_path(
    raw: str, *, root: str, host_root: str, project: Project | None
) -> str:
    """Переводит путь агента в путь контейнера и проверяет, что он внутри PROJECTS_ROOT.

    Принимает путь на машине пользователя (внутри HOST_PROJECTS_ROOT), путь контейнера
    или относительный путь — от выгрузки проекта, а без проекта — от PROJECTS_ROOT.
    """
    path = _norm(raw)
    if not path:
        raise ProjectError("Пустой путь")
    host = _norm(host_root).rstrip("/")

    if host and _starts_with_host(path, host):
        candidate = posixpath.join(root, path[len(host):].lstrip("/"))
    elif _inside(path, root) and path.startswith("/"):
        candidate = path
    elif path.startswith("/") or _DRIVE.match(path):
        raise ProjectError(
            f"Путь {raw} вне папки с выгрузками. Допустимы пути внутри "
            f"{host_root or root} или относительные от выгрузки проекта"
        )
    else:
        candidate = posixpath.join(project.path if project else root, path)

    candidate = posixpath.normpath(candidate)
    if not _inside(candidate, root):
        raise ProjectError(f"Путь {raw} выходит за пределы папки с выгрузками")
    return candidate


def to_host_path(container_path: str, *, root: str, host_root: str) -> str:
    """Путь контейнера в виде, понятном агенту на машине пользователя."""
    host = _norm(host_root).rstrip("/")
    if not host or not _inside(container_path, root):
        return container_path
    rest = container_path[len(root.rstrip("/")):].lstrip("/")
    return f"{host}/{rest}" if rest else host
