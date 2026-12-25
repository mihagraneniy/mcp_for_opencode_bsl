"""Маленькая выгрузка конфигурации в формате Конфигуратора для тестов контекста модуля."""

from __future__ import annotations

from pathlib import Path

NS = (
    'xmlns="http://v8.1c.ru/8.3/MDClasses" xmlns:v8="http://v8.1c.ru/8.1/data/core" '
    'xmlns:xr="http://v8.1c.ru/8.3/xcf/readable" '
    'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" version="2.17"'
)

CONFIGURATION = f"""<?xml version="1.0" encoding="UTF-8"?>
<MetaDataObject {NS}>
\t<Configuration uuid="0c1b6c2e-4d4b-4f53-9b5e-7d3a1f0e9a01">
\t\t<Properties>
\t\t\t<Name>Тест</Name>
\t\t\t<Synonym/>
\t\t\t<Comment/>
\t\t\t<DefaultRunMode>ManagedApplication</DefaultRunMode>
\t\t\t<ScriptVariant>Russian</ScriptVariant>
\t\t\t<CompatibilityMode>Version8_3_24</CompatibilityMode>
\t\t</Properties>
\t\t<ChildObjects>
\t\t\t<CommonModule>Общий</CommonModule>
\t\t\t<Document>Заказ</Document>
\t\t\t<Catalog>Товары</Catalog>
\t\t</ChildObjects>
\t</Configuration>
</MetaDataObject>
"""

DOCUMENT = f"""<?xml version="1.0" encoding="UTF-8"?>
<MetaDataObject {NS}>
\t<Document uuid="5f0a8c3d-1e2b-4c5d-8e9f-0a1b2c3d4e05">
\t\t<Properties>
\t\t\t<Name>Заказ</Name>
\t\t\t<Synonym/>
\t\t\t<Comment/>
\t\t</Properties>
\t\t<ChildObjects>
\t\t\t<Attribute uuid="7a1b2c3d-4e5f-4a6b-9c7d-8e9f0a1b2c06">
\t\t\t\t<Properties>
\t\t\t\t\t<Name>Комментарий</Name>
\t\t\t\t\t<Synonym/>
\t\t\t\t\t<Comment/>
\t\t\t\t\t<Type>
\t\t\t\t\t\t<v8:Type>xs:string</v8:Type>
\t\t\t\t\t</Type>
\t\t\t\t</Properties>
\t\t\t</Attribute>
\t\t</ChildObjects>
\t</Document>
</MetaDataObject>
"""

COMMON_MODULE = f"""<?xml version="1.0" encoding="UTF-8"?>
<MetaDataObject {NS}>
\t<CommonModule uuid="9c1d2e3f-4a5b-4c6d-8e7f-9a0b1c2d3e07">
\t\t<Properties>
\t\t\t<Name>Общий</Name>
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

# Присваивание реквизиту в модуле объекта и та же строка в общем модуле, где это
# настоящая неиспользуемая локальная переменная
ASSIGN = "Процедура Заполнить() Экспорт\n\tКомментарий = \"x\";\nКонецПроцедуры\n"


def write_dump(root: Path) -> Path:
    """Пишет выгрузку в root и возвращает его."""
    files = {
        "Configuration.xml": CONFIGURATION,
        "Documents/Заказ.xml": DOCUMENT,
        "Documents/Заказ/Ext/ObjectModule.bsl": ASSIGN,
        "Documents/Заказ/Ext/ManagerModule.bsl": ASSIGN,
        "Documents/Заказ/Templates/Печать/Ext/Template.xml": "<x/>",
        "CommonModules/Общий.xml": COMMON_MODULE,
        "CommonModules/Общий/Ext/Module.bsl": ASSIGN,
        "Ext/SessionModule.bsl": "Процедура УстановкаПараметровСеанса(Параметры)\nКонецПроцедуры\n",
    }
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8-sig")
    return root
