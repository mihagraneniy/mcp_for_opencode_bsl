"""Модули выгрузки конфигурации (формат Конфигуратора) и процедуры в них."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

# Папка выгрузки → вид объекта по-русски и по-английски (как в коде: Справочники.X)
KINDS = {
    "AccountingRegisters": ("РегистрБухгалтерии", "AccountingRegister"),
    "AccumulationRegisters": ("РегистрНакопления", "AccumulationRegister"),
    "BusinessProcesses": ("БизнесПроцесс", "BusinessProcess"),
    "CalculationRegisters": ("РегистрРасчета", "CalculationRegister"),
    "Catalogs": ("Справочник", "Catalog"),
    "ChartsOfAccounts": ("ПланСчетов", "ChartOfAccounts"),
    "ChartsOfCalculationTypes": ("ПланВидовРасчета", "ChartOfCalculationTypes"),
    "ChartsOfCharacteristicTypes": ("ПланВидовХарактеристик", "ChartOfCharacteristicTypes"),
    "CommandGroups": ("ГруппаКоманд", "CommandGroup"),
    "CommonCommands": ("ОбщаяКоманда", "CommonCommand"),
    "CommonForms": ("ОбщаяФорма", "CommonForm"),
    "CommonModules": ("ОбщийМодуль", "CommonModule"),
    "Constants": ("Константа", "Constant"),
    "DataProcessors": ("Обработка", "DataProcessor"),
    "DocumentJournals": ("ЖурналДокументов", "DocumentJournal"),
    "Documents": ("Документ", "Document"),
    "Enums": ("Перечисление", "Enum"),
    "EventSubscriptions": ("ПодпискаНаСобытие", "EventSubscription"),
    "ExchangePlans": ("ПланОбмена", "ExchangePlan"),
    "ExternalDataSources": ("ВнешнийИсточникДанных", "ExternalDataSource"),
    "FilterCriteria": ("КритерийОтбора", "FilterCriterion"),
    "HTTPServices": ("HTTPСервис", "HTTPService"),
    "InformationRegisters": ("РегистрСведений", "InformationRegister"),
    "Reports": ("Отчет", "Report"),
    "ScheduledJobs": ("РегламентноеЗадание", "ScheduledJob"),
    "SettingsStorages": ("ХранилищеНастроек", "SettingsStorage"),
    "Tasks": ("Задача", "Task"),
    "WebServices": ("WebСервис", "WebService"),
    "WSReferences": ("WSСсылка", "WSReference"),
}
_MODULE_NAMES = {
    "ObjectModule": "МодульОбъекта",
    "ManagerModule": "МодульМенеджера",
    "RecordSetModule": "МодульНабораЗаписей",
    "ValueManagerModule": "МодульМенеджераЗначения",
    "CommandModule": "МодульКоманды",
    "Module": "Модуль",
    "ManagedApplicationModule": "МодульУправляемогоПриложения",
    "OrdinaryApplicationModule": "МодульОбычногоПриложения",
    "SessionModule": "МодульСеанса",
    "ExternalConnectionModule": "МодульВнешнегоСоединения",
}
_NAME = r"[A-Za-zА-Яа-яЁё_][0-9A-Za-zА-Яа-яЁё_]*"
_START = re.compile(
    rf"^[ \t]*(?:(Асинх|Async)[ \t]+)?(Процедура|Функция|Procedure|Function)[ \t]+({_NAME})"
    r"[ \t]*\(",
    re.IGNORECASE,
)
_END = re.compile(r"^[ \t]*(КонецПроцедуры|КонецФункции|EndProcedure|EndFunction)\b", re.I)
_REGION = re.compile(rf"^[ \t]*#(?:Область|Region)[ \t]+({_NAME})", re.IGNORECASE)
_END_REGION = re.compile(r"^[ \t]*#(?:КонецОбласти|EndRegion)\b", re.IGNORECASE)
_ANNOTATION = re.compile(rf"^[ \t]*&({_NAME})")
_EXPORT = re.compile(r"\)\s*(?:Экспорт|Export)\b", re.IGNORECASE)
_API_REGIONS = {"программныйинтерфейс", "public", "служебныйпрограммныйинтерфейс", "internal"}


@dataclass(frozen=True)
class ModuleInfo:
    path: Path
    # Справочник.Товары.МодульОбъекта, ОбщийМодуль.ОбщегоНазначения.Модуль, ...
    title: str
    # Ключи для фильтра module: имя объекта, вид.имя (рус. и англ.), полное имя модуля
    keys: tuple[str, ...]


@dataclass(frozen=True)
class Method:
    name: str
    signature: str
    line: int
    end_line: int
    export: bool
    comment: str
    region: str
    annotation: str
    body: str

    @property
    def api(self) -> bool:
        return self.export and any(
            part.lower() in _API_REGIONS for part in self.region.split("/") if part
        )


def describe_module(root: Path, path: Path) -> ModuleInfo:
    """Имя модуля по его пути в выгрузке."""
    parts = path.relative_to(root).parts
    module = _MODULE_NAMES.get(path.stem, path.stem)
    if len(parts) >= 2 and parts[0] in KINDS:
        kind_ru, kind_en = KINDS[parts[0]]
        obj = parts[1]
        title = f"{kind_ru}.{obj}"
        keys = [obj, f"{kind_ru}.{obj}", f"{kind_en}.{obj}"]
        if "Forms" in parts[2:]:
            form = parts[parts.index("Forms", 2) + 1]
            title += f".Форма.{form}"
            keys.append(f"{kind_ru}.{obj}.Форма.{form}")
            module = "МодульФормы"
        elif parts[0] == "CommonForms":
            module = "МодульФормы"
        elif "Commands" in parts[2:]:
            command = parts[parts.index("Commands", 2) + 1]
            title += f".Команда.{command}"
        title += f".{module}"
    else:
        title = f"Конфигурация.{module}"
        keys = [module]
    keys.append(title)
    return ModuleInfo(path=path, title=title, keys=tuple(dict.fromkeys(keys)))


def iter_modules(root: Path) -> Iterator[Path]:
    yield from sorted(p for p in root.rglob("*.bsl") if p.is_file())


def parse_methods(text: str, *, body_limit: int = 1500) -> list[Method]:
    """Процедуры и функции модуля с комментарием над ними, областью и аннотацией."""
    lines = text.lstrip("\ufeff").splitlines()
    methods: list[Method] = []
    regions: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if match := _REGION.match(line):
            regions.append(match.group(1))
        elif _END_REGION.match(line):
            if regions:
                regions.pop()
        elif match := _START.match(line):
            start = index
            # Сигнатура может занимать несколько строк — до закрывающей скобки
            signature_lines = [line.strip()]
            while ")" not in " ".join(signature_lines) and index + 1 < len(lines):
                index += 1
                signature_lines.append(lines[index].strip())
            signature = " ".join(signature_lines)
            body_start = index + 1
            end = body_start
            while end < len(lines) and not _END.match(lines[end]):
                end += 1
            annotation, comment = _header(lines, start)
            methods.append(
                Method(
                    name=match.group(3),
                    signature=_short_signature(signature),
                    line=start + 1,
                    end_line=min(end, len(lines) - 1) + 1,
                    export=bool(_EXPORT.search(signature)),
                    comment=comment,
                    region="/".join(regions),
                    annotation=annotation,
                    body="\n".join(lines[body_start:end])[:body_limit],
                )
            )
            index = end
        index += 1
    return methods


def _header(lines: list[str], start: int) -> tuple[str, str]:
    """Аннотация (&НаСервере) и комментарий-описание над процедурой."""
    annotation = ""
    comment: list[str] = []
    index = start - 1
    while index >= 0:
        stripped = lines[index].strip()
        if match := _ANNOTATION.match(lines[index]):
            annotation = annotation or match.group(1)
        elif stripped.startswith("//"):
            comment.append(stripped.lstrip("/").strip())
        else:
            break
        index -= 1
    text = "\n".join(reversed(comment)).strip()
    return annotation, text


def _short_signature(signature: str) -> str:
    signature = re.sub(r"\s+", " ", signature).strip()
    match = _EXPORT.search(signature)
    if match:
        signature = signature[: match.end()]
    elif ")" in signature:
        signature = signature[: signature.rindex(")") + 1]
    return signature
