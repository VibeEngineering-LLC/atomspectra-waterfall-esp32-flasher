# PyInstaller spec — onefile Windows build.
# Название .exe по конвенции проектов оператора (repo-version), см. VibeEngineering-LLC/
# waterfall-viewer: atomspectra-waterfall-esp32-flasher-X.Y.Z.exe (платформа не дублируется
# в имени — расширение .exe уже говорит, что это Windows-сборка; в waterfall-viewer суффикс
# windows-x64 нужен внутри .zip, у нас .exe — сразу платформо-специфичный файл).
# (issue #2: без версии имя совпадало с репо самой прошивки atomspectra-waterfall-esp32 —
# путало пользователя; версия дописана, чтобы разные скачанные .exe не путались между собой)
# -*- mode: python ; coding: utf-8 -*-

import os
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve()
ICON = ROOT / "assets" / "icon.ico"

# Версия читается из flasher/__init__.py напрямую (regex, не импорт) — spec-контекст
# PyInstaller не обязан иметь установленным сам пакет flasher.
_init_src = (ROOT / "flasher" / "__init__.py").read_text(encoding="utf-8")
_m = re.search(r'__version__\s*=\s*"([^"]+)"', _init_src)
if not _m:
    raise RuntimeError("flasher/__init__.py: __version__ не найден")
APP_VERSION = _m.group(1)
EXE_NAME = f"atomspectra-waterfall-esp32-flasher-{APP_VERSION}"

# Каждый профиль загружает образ из своего релиза после выбора версии.
_esp_datas, _esp_bin, _esp_hidden = collect_all("esptool")
# #RADEX-186: генератор образа NVS (запись домашней сети в плату при прошивке).
_nvs_datas, _nvs_bin, _nvs_hidden = collect_all("esp_idf_nvs_partition_gen")

onedir = os.environ.get("FLASHER_ONEDIR") == "1"
if onedir:
    # Static Qt imports are discovered by the standard PyInstaller hooks.
    a = Analysis(
        ["run_flasher.py"],
        pathex=[str(ROOT)],
        binaries=_esp_bin + _nvs_bin,
        datas=_esp_datas + _nvs_datas,
        hiddenimports=_esp_hidden + _nvs_hidden,
        hookspath=[],
        runtime_hooks=[],
        excludes=["tkinter", "matplotlib", "numpy", "pytest",
                  "espefuse", "espsecure"],
        noarchive=False,
    )
else:
    _qt_datas, _qt_bin, _qt_hidden = collect_all("PySide6")

    # Модули PySide6 не нужны Flasher-у: только QtCore/QtGui/QtWidgets.
    _QT_MODULE_EXCLUDES = [
        "WebEngineCore", "WebEngineWidgets", "WebEngineQuick",
        "WebChannel", "WebSockets", "WebView", "NetworkAuth",
        "Qml", "Quick", "Quick3D", "QuickWidgets", "QuickControls2",
        "QuickEffects", "QuickLayouts", "QuickParticles", "QuickShapes",
        "QuickTest", "QuickTimeline", "QuickVectorImage",
        "Multimedia", "MultimediaWidgets", "MultimediaQuick",
        "Charts", "ChartsQml", "DataVisualization", "DataVisualizationQml",
        "Graphs", "GraphsWidgets", "Pdf", "PdfWidgets", "PdfQuick",
        "Sql", "Bluetooth", "Positioning", "PositioningQuick",
        "3DCore", "3DRender", "3DAnimation", "3DInput", "3DLogic", "3DExtras",
        "Sensors", "SensorsQuick", "SerialBus", "SerialPort",
        "RemoteObjects", "RemoteObjectsQml", "Test", "Designer",
        "DesignerComponents", "SvgWidgets", "OpenGL", "OpenGLWidgets",
        "Help", "HttpServer", "SpatialAudio",
        "StateMachine", "StateMachineQml", "TextToSpeech",
        "Scxml", "ScxmlQml", "Location", "Nfc",
        "PrintSupport", "UiTools", "VirtualKeyboard", "VirtualKeyboardQml",
        "VirtualKeyboardSettings", "CanvasPainter", "Concurrent",
        "Lottie", "LottieVectorImageGenerator", "LottieVectorImageHelpers",
        "LabsAnimation", "LabsFolderListModel", "LabsPlatform",
        "LabsQmlModels", "LabsSettings", "LabsSharedImage",
        "LabsStyleKit", "LabsStyleKitImpl", "LabsSynchronizer",
        "LabsWavefrontMesh", "ShaderTools",
    ]

    def _is_excluded_qt(path_str):
        for m in _QT_MODULE_EXCLUDES:
            # Prefix-match без разделителя, чтобы ловить Qt6WebChannelQuick.dll,
            # Qt6QuickTimelineBlendTrees.dll и т.п.
            if f"Qt6{m}" in path_str:
                return True
            # Python-модуль: PySide6\QtWebEngineCore.pyd
            if f"Qt{m}." in path_str:
                return True
        # QML / WebEngine поддеревья (plugins/qml/, Qt6QmlX).
        subtree_hits = ("\\qml\\", "/qml/",
                        "\\WebEngine", "/WebEngine",
                        "Qt6QmlCompiler", "Qt6QmlMeta", "Qt6QmlCore",
                        "Qt6QmlNetwork", "Qt6QmlLocalStorage",
                        "Qt6QmlModels", "Qt6QmlWorkerScript",
                        "Qt6QmlXmlListModel", "Qt6Qml.dll")
        return any(h in path_str for h in subtree_hits)

    _QT_HIDDEN_EXCLUDES = [f"PySide6.Qt{m}" for m in _QT_MODULE_EXCLUDES]

    a = Analysis(
        ["run_flasher.py"],
        pathex=[str(ROOT)],
        binaries=_esp_bin + _nvs_bin + _qt_bin,
        datas=_esp_datas + _nvs_datas + _qt_datas,
        hiddenimports=_esp_hidden + _nvs_hidden + _qt_hidden,
        hookspath=[],
        runtime_hooks=[],
        excludes=["tkinter", "matplotlib", "numpy", "pytest",
                  "espefuse", "espsecure"] + _QT_HIDDEN_EXCLUDES,
        noarchive=False,
    )

    # Post-Analysis фильтр: убираем ненужные Qt6*.dll / модули / QML / plugins.
    def _flt(items):
        out = []
        for entry in items:
            src = entry[1] if len(entry) >= 2 else ""
            dst = entry[0] if len(entry) >= 1 else ""
            s = str(src) + "|" + str(dst)
            if _is_excluded_qt(s):
                continue
            out.append(entry)
        return out

    a.binaries = _flt(a.binaries)
    a.datas = _flt(a.datas)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    *([] if onedir else [a.binaries, a.zipfiles, a.datas]),
    [],
    name=EXE_NAME,
    exclude_binaries=onedir,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ICON),
)

if onedir:
    app = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=False,
        name=EXE_NAME,
    )
