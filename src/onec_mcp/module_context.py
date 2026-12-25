"""Контекст выгрузки для проверки части конфигурации через BSL LS.

BSL LS берёт тип модуля (модуль объекта, общий, формы…) из метаданных: корнем
конфигурации считается --srcDir, а модули сопоставляются объектам по Configuration.xml и
XML объектов. Файл, скопированный во временную папку один, получает тип UNKNOWN, и часть
диагностик даёт ложные срабатывания: например, UnusedLocalVariable на реквизитах в модуле
объекта.

Поэтому во временной папке воспроизводится кусок выгрузки: Configuration.xml, в котором
оставлен только нужный объект, XML объекта и вся его папка (модули, формы, команды) по тем
же относительным путям. Находки других модулей объекта потом отбрасываются.

В таком составе нет других объектов, поэтому диагностики, которые ищут их в конфигурации,
надо смотреть отдельно. По исходникам BSL LS 1.0.7 ложные срабатывания даёт только
QueryToMissingMetadata: она сверяет таблицы запроса с составом и сочла бы отсутствующей любую
таблицу, кроме самого объекта. Остальные (MissingCommonModuleMethod, UnsafeFindByCode,
RefOveruse, PrivilegedModuleMethodCall) при отсутствии объекта молчат, как и без
конфигурации. Поэтому при неполном составе QueryToMissingMetadata отбрасывается (PARTIAL_ONLY).
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

CONFIGURATION = "Configuration.xml"
_CHILDREN = re.compile(r"<ChildObjects>.*?</ChildObjects>|<ChildObjects\s*/>", re.DOTALL)
_OBJECT_TAG = re.compile(r"<MetaDataObject\b[^>]*>\s*<([A-Za-z]+)[\s>/]")
# Макеты для проверки кода не нужны, а весят много
_SKIP = shutil.ignore_patterns("Templates")

# Диагностики, которые верны только на полном составе конфигурации
PARTIAL_ONLY = frozenset({"querytomissingmetadata"})
RESTORED = (
    "Контекст: проверено вместе с Configuration.xml и XML объекта из выгрузки; таблицы "
    "запросов с конфигурацией не сверялись (в составе только этот объект) — это делает "
    "1c-query-validate."
)
NOT_RESTORED = (
    "Контекст модуля не восстановлен (нет Configuration.xml или XML объекта, либо проверяется "
    "больше одного объекта): тип модуля неизвестен, часть диагностик может быть ложной."
)


@dataclass(frozen=True)
class ModuleContext:
    src: Path  # что передать BSL LS как --srcDir
    prefix: str  # путь цели относительно src через «/»; пусто — весь src
    note: str  # строка для ответа; пусто — контекст полный и без оговорок

    @property
    def partial(self) -> bool:
        """В составе конфигурации только проверяемый объект."""
        return bool(self.note)


def find_dump_root(path: Path, stop: Path) -> Path | None:
    """Ближайшая вверх папка с Configuration.xml, не выше stop."""
    start = path if path.is_dir() else path.parent
    for folder in (start, *start.parents):
        if (folder / CONFIGURATION).is_file():
            return folder
        if folder == stop or stop not in folder.parents:
            break
    return None


def _children(tag: str | None, name: str | None) -> str:
    if not tag:
        return "<ChildObjects/>"
    return f"<ChildObjects>\n\t\t\t<{tag}>{name}</{tag}>\n\t\t</ChildObjects>"


def configuration_for(text: str, tag: str | None, name: str | None) -> str | None:
    """Configuration.xml, в котором из состава оставлен только объект tag/name."""
    replaced, count = _CHILDREN.subn(lambda _: _children(tag, name), text, count=1)
    return replaced if count else None


def object_tag(xml_path: Path) -> str | None:
    """Вид объекта из его XML: Document, Catalog, CommonModule…"""
    head = xml_path.read_text("utf-8-sig", errors="replace")[:4000]
    match = _OBJECT_TAG.search(head)
    return match.group(1) if match else None


def prepare(target: Path, stop: Path, workdir: Path) -> ModuleContext | None:
    """Готовит папку для BSL LS. None — контекст восстановить нельзя.

    target — файл или папка внутри выгрузки, stop — граница поиска корня выгрузки,
    workdir — пустая временная папка.
    """
    root = find_dump_root(target, stop)
    if root is None:
        return None
    relative = target.relative_to(root)
    parts = relative.parts
    if not parts:
        # Вся выгрузка: контекст уже полный
        return ModuleContext(root, "", "")
    config = (root / CONFIGURATION).read_text("utf-8-sig", errors="replace")
    tag = name = None
    if parts[0] == "Ext":
        # Модули конфигурации: сеанса, приложения, внешнего соединения
        source = root / "Ext"
        shutil.copytree(source, workdir / "Ext", ignore=_SKIP)
    elif len(parts) >= 2 and (root / parts[0] / f"{parts[1]}.xml").is_file():
        xml = root / parts[0] / f"{parts[1]}.xml"
        tag, name = object_tag(xml), parts[1]
        if tag is None:
            return None
        (workdir / parts[0]).mkdir(parents=True)
        shutil.copy2(xml, workdir / parts[0] / xml.name)
        folder = root / parts[0] / parts[1]
        if folder.is_dir():
            shutil.copytree(folder, workdir / parts[0] / parts[1], ignore=_SKIP)
    else:
        return None
    configuration = configuration_for(config, tag, name)
    if configuration is None:
        return None
    (workdir / CONFIGURATION).write_text(configuration, encoding="utf-8")
    if not (workdir / relative).exists():
        return None
    return ModuleContext(workdir, relative.as_posix(), RESTORED)


def inside(path: str, prefix: str) -> str | None:
    """Путь относительно prefix, если path внутри него; иначе None."""
    if not prefix:
        return path
    if path == prefix:
        return Path(path).name
    if path.startswith(prefix + "/"):
        return path[len(prefix) + 1 :]
    return None
