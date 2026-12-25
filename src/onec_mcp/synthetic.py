"""Синтетическая конфигурация для кода, переданного текстом (параметр module у check_code).

У кода текстом нет места в выгрузке, и BSL LS считает модуль модулем неизвестного типа.
Если модель указала вид модуля, во временной папке собирается конфигурация из одного
объекта (документ, общий модуль или общая команда), и код кладётся туда, где BSL LS ждёт
модуль этого вида. Состав конфигурации — только этот объект, поэтому таблицы запросов с ней
не сверяются (см. PARTIAL_ONLY в module_context).
"""

from __future__ import annotations

from pathlib import Path

from .module_context import CONFIGURATION, ModuleContext

NAME = "Проверка"
NS = (
    'xmlns="http://v8.1c.ru/8.3/MDClasses" xmlns:v8="http://v8.1c.ru/8.1/data/core" '
    'xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" '
    'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="2.17"'
)
FORM_NS = (
    'xmlns="http://v8.1c.ru/8.3/xcf/logform" xmlns:v8="http://v8.1c.ru/8.1/data/core" '
    'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="2.17"'
)

# Вид модуля → (как назвать в ответе, вид объекта, путь модуля в выгрузке)
KINDS: dict[str, tuple[str, str, str]] = {
    "объект": ("модуль объекта документа", "Document", f"Documents/{NAME}/Ext/ObjectModule.bsl"),
    "менеджер": (
        "модуль менеджера документа",
        "Document",
        f"Documents/{NAME}/Ext/ManagerModule.bsl",
    ),
    "форма": (
        "модуль формы документа",
        "Document",
        f"Documents/{NAME}/Forms/Форма/Ext/Form/Module.bsl",
    ),
    "общий": ("общий модуль (сервер)", "CommonModule", f"CommonModules/{NAME}/Ext/Module.bsl"),
    "команда": (
        "модуль общей команды",
        "CommonCommand",
        f"CommonCommands/{NAME}/Ext/CommandModule.bsl",
    ),
}
ALIASES = {
    "object": "объект",
    "manager": "менеджер",
    "form": "форма",
    "common": "общий",
    "command": "команда",
    "модульобъекта": "объект",
    "модульменеджера": "менеджер",
    "модульформы": "форма",
    "общиймодуль": "общий",
    "модулькоманды": "команда",
}
UNKNOWN = (
    "Тип модуля неизвестен, часть диагностик может быть ложной: укажите module "
    "(объект, менеджер, форма, общий, команда)."
)


def kind_of(module: str) -> str | None:
    """Вид модуля из параметра module; None — значение не распознано."""
    key = module.strip().lower().replace("ё", "е").replace(" ", "")
    key = ALIASES.get(key, key)
    return key if key in KINDS else None


def _configuration(tag: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<MetaDataObject {NS}>
\t<Configuration uuid="2b6c1f0e-8d3a-4e5b-9c7d-1a2b3c4d5e01">
\t\t<Properties>
\t\t\t<Name>Проверка</Name>
\t\t\t<Synonym/>
\t\t\t<Comment/>
\t\t\t<DefaultRunMode>ManagedApplication</DefaultRunMode>
\t\t\t<ScriptVariant>Russian</ScriptVariant>
\t\t\t<CompatibilityMode>Version8_3_24</CompatibilityMode>
\t\t</Properties>
\t\t<ChildObjects>
\t\t\t<{tag}>{NAME}</{tag}>
\t\t</ChildObjects>
\t</Configuration>
</MetaDataObject>
"""


def _document(with_form: bool) -> str:
    children = (
        "\t\t<ChildObjects>\n\t\t\t<Form>Форма</Form>\n\t\t</ChildObjects>\n"
        if with_form
        else "\t\t<ChildObjects/>\n"
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<MetaDataObject {NS}>
\t<Document uuid="2b6c1f0e-8d3a-4e5b-9c7d-1a2b3c4d5e02">
\t\t<Properties>
\t\t\t<Name>{NAME}</Name>
\t\t\t<Synonym/>
\t\t\t<Comment/>
\t\t</Properties>
{children}\t</Document>
</MetaDataObject>
"""


FORM = f"""<?xml version="1.0" encoding="UTF-8"?>
<MetaDataObject {NS}>
\t<Form uuid="2b6c1f0e-8d3a-4e5b-9c7d-1a2b3c4d5e03">
\t\t<Properties>
\t\t\t<Name>Форма</Name>
\t\t\t<Synonym/>
\t\t\t<Comment/>
\t\t\t<FormType>Managed</FormType>
\t\t\t<IncludeHelpInContents>false</IncludeHelpInContents>
\t\t</Properties>
\t</Form>
</MetaDataObject>
"""

FORM_BODY = f"""<?xml version="1.0" encoding="UTF-8"?>
<Form {FORM_NS}>
\t<AutoCommandBar name="ФормаКоманднаяПанель" id="-1"/>
</Form>
"""

COMMON_MODULE = f"""<?xml version="1.0" encoding="UTF-8"?>
<MetaDataObject {NS}>
\t<CommonModule uuid="2b6c1f0e-8d3a-4e5b-9c7d-1a2b3c4d5e04">
\t\t<Properties>
\t\t\t<Name>{NAME}</Name>
\t\t\t<Synonym/>
\t\t\t<Comment/>
\t\t\t<Global>false</Global>
\t\t\t<ClientManagedApplication>false</ClientManagedApplication>
\t\t\t<Server>true</Server>
\t\t\t<ExternalConnection>false</ExternalConnection>
\t\t\t<ClientOrdinaryApplication>false</ClientOrdinaryApplication>
\t\t\t<ServerCall>false</ServerCall>
\t\t\t<Privileged>false</Privileged>
\t\t\t<ReturnValuesReuse>DontUse</ReturnValuesReuse>
\t\t</Properties>
\t</CommonModule>
</MetaDataObject>
"""

COMMON_COMMAND = f"""<?xml version="1.0" encoding="UTF-8"?>
<MetaDataObject {NS}>
\t<CommonCommand uuid="2b6c1f0e-8d3a-4e5b-9c7d-1a2b3c4d5e05">
\t\t<Properties>
\t\t\t<Name>{NAME}</Name>
\t\t\t<Synonym/>
\t\t\t<Comment/>
\t\t\t<Group>ActionsPanelTools</Group>
\t\t\t<Representation>Auto</Representation>
\t\t\t<ToolTip/>
\t\t\t<IncludeHelpInContents>false</IncludeHelpInContents>
\t\t\t<ParameterUseMode>Single</ParameterUseMode>
\t\t\t<ModifiesData>false</ModifiesData>
\t\t</Properties>
\t</CommonCommand>
</MetaDataObject>
"""


def _write(path: Path, text: str, *, bom: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8-sig" if bom else "utf-8")


def prepare_code(code: str, kind: str, workdir: Path) -> ModuleContext:
    """Конфигурация из одного объекта с кодом на месте модуля вида kind."""
    title, tag, module = KINDS[kind]
    _write(workdir / CONFIGURATION, _configuration(tag))
    if tag == "Document":
        _write(workdir / "Documents" / f"{NAME}.xml", _document(kind == "форма"))
        if kind == "форма":
            forms = workdir / "Documents" / NAME / "Forms"
            _write(forms / "Форма.xml", FORM)
            _write(forms / "Форма" / "Ext" / "Form.xml", FORM_BODY)
    elif tag == "CommonModule":
        _write(workdir / "CommonModules" / f"{NAME}.xml", COMMON_MODULE)
    else:
        _write(workdir / "CommonCommands" / f"{NAME}.xml", COMMON_COMMAND)
    _write(workdir / module, code, bom=True)
    note = (
        f"Контекст: код проверен как {title} в конфигурации из одного объекта; таблицы "
        "запросов с конфигурацией не сверялись — это делает 1c-query-validate."
    )
    return ModuleContext(workdir, module, note)
