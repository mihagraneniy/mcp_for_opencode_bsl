from __future__ import annotations

from pathlib import Path

from dump_fixture import write_dump

from onec_mcp.module_context import RESTORED, find_dump_root, inside, prepare


def _dump(tmp_path: Path) -> Path:
    return write_dump(tmp_path / "dumps" / "erp" / "cf")


def test_object_module_gets_object_context(tmp_path: Path) -> None:
    root = _dump(tmp_path)
    work = tmp_path / "work" / "context"
    context = prepare(root / "Documents/Заказ/Ext/ObjectModule.bsl", tmp_path / "dumps", work)
    assert context is not None
    assert context.src == work
    assert context.prefix == "Documents/Заказ/Ext/ObjectModule.bsl"
    assert context.note == RESTORED
    configuration = (work / "Configuration.xml").read_text(encoding="utf-8")
    assert "<Document>Заказ</Document>" in configuration
    assert "<CommonModule>" not in configuration and "<Catalog>" not in configuration
    assert "<Name>Тест</Name>" in configuration
    assert (work / "Documents/Заказ.xml").is_file()
    assert (work / "Documents/Заказ/Ext/ManagerModule.bsl").is_file()
    assert not (work / "Documents/Заказ/Templates").exists()


def test_common_module_and_configuration_modules(tmp_path: Path) -> None:
    root = _dump(tmp_path)
    common = prepare(root / "CommonModules/Общий/Ext/Module.bsl", root, tmp_path / "a")
    assert common is not None
    assert "<CommonModule>Общий</CommonModule>" in (tmp_path / "a/Configuration.xml").read_text(
        encoding="utf-8"
    )
    session = prepare(root / "Ext/SessionModule.bsl", root, tmp_path / "b")
    assert session is not None and session.prefix == "Ext/SessionModule.bsl"
    assert "<ChildObjects/>" in (tmp_path / "b/Configuration.xml").read_text(encoding="utf-8")


def test_whole_dump_and_unsupported_targets(tmp_path: Path) -> None:
    root = _dump(tmp_path)
    whole = prepare(root, root, tmp_path / "a")
    assert whole is not None and whole.src == root and whole.prefix == "" and whole.note == ""
    # Папка вида объектов — это много объектов, контекст не собираем
    assert prepare(root / "Documents", root, tmp_path / "b") is None
    loose = tmp_path / "dumps" / "loose" / "Module.bsl"
    loose.parent.mkdir(parents=True)
    loose.write_text("", encoding="utf-8")
    assert find_dump_root(loose, tmp_path / "dumps") is None
    assert prepare(loose, tmp_path / "dumps", tmp_path / "c") is None


def test_inside() -> None:
    module = "Documents/Заказ/Ext/ObjectModule.bsl"
    assert inside(module, "") == module
    assert inside(module, module) == "ObjectModule.bsl"
    assert inside(module, "Documents/Заказ") == "Ext/ObjectModule.bsl"
    assert inside("Documents/Заказник/Ext/ObjectModule.bsl", "Documents/Заказ") is None
