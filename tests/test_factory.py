"""Границы полного сброса. Файлы синтетические, COM и плата не используются."""
from dataclasses import replace
import hashlib
import struct
import subprocess
import sys

import pytest
from esptool.bin_image import ESP32S3FirmwareImage, ImageSegment

from flasher import factory, flasher, projects


# Таблица Radex USB v1.14.6 и BLE v1.14.5. Содержимое приложений синтетическое.
RADEX_LAYOUT = (
    (1, 2, 0x9000, 0x6000, b"nvs"),
    (1, 0, 0xf000, 0x2000, b"otadata"),
    (1, 1, 0x11000, 0x1000, b"phy_init"),
    (0, 16, 0x20000, 0x300000, b"ota_0"),
    (0, 17, 0x320000, 0x300000, b"ota_1"),
    (1, 130, 0x620000, 0x200000, b"storage"),
)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing")
@pytest.mark.parametrize("key", ["radex-usb", projects.W38, "radex-update"])
def test_flash_holds_every_image_until_esptool_returns(tmp_path, monkeypatch, key):
    profile = projects.PROJECT_REGISTRY["radex-usb" if key == "radex-update" else key]
    offsets = [0xf000, 0x20000] if key == "radex-update" else [0]
    segments = []
    for offset in offsets:
        path = tmp_path / f"image-{offset}.bin"
        data = f"synthetic-{offset}".encode()
        path.write_bytes(data)
        segments.append(projects.FlashSegment(offset, path, False, len(data), hashlib.sha256(data).hexdigest()))
    project = replace(profile, segments=tuple(segments))
    probe = """
from pathlib import Path
import sys
import _winapi
for filename in sys.argv[1:]:
    path = Path(filename)
    assert path.read_bytes()
    try:
        path.rename(path.with_suffix(".moved"))
    except PermissionError as exc:
        assert exc.winerror == 32, exc
    else:
        raise AssertionError("rename allowed")
    try:
        handle = _winapi.CreateFile(str(path), 0x40000000, 3, 0, 3, 0, 0)
    except PermissionError as exc:
        assert exc.winerror == 32, exc
    else:
        _winapi.CloseHandle(handle)
        raise AssertionError("write access allowed")
"""
    phases = []

    def check(phase):
        phases.append(phase)
        result = subprocess.run([sys.executable, "-I", "-B", "-c", probe, *(s.path for s in segments)],
                                capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        return project.required_flash

    def tool(argv, log):
        if "write_flash" in argv:
            for segment in segments:
                assert str(segment.path) in argv and segment.path.read_bytes()
            check("write")
        else:
            assert "erase_flash" in argv
            check("erase")
        return True

    monkeypatch.setattr(factory, "required_bytes", lambda *args: project.required_flash)
    monkeypatch.setattr(factory, "verify_update", lambda *args: None)
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *args: check("capacity"))
    monkeypatch.setattr(flasher, "_run_esptool", tool)
    assert flasher.flash(project, "TEST", print, erase_first=offsets == [0])
    assert phases == (["capacity", "erase", "write"] if offsets == [0] else ["capacity", "write"])
    for segment in segments:
        with segment.path.open("r+b"):
            pass


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing")
def test_open_writer_refuses_before_erase_and_releases_other_images(tmp_path, monkeypatch):
    files = [tmp_path / "first.bin", tmp_path / "busy.bin"]
    for path in files:
        path.write_bytes(b"test")
    project = replace(projects.PROJECT_REGISTRY["radex-usb"],
                      segments=tuple(projects.FlashSegment(i * 0x20000, path) for i, path in enumerate(files)))
    monkeypatch.setattr(factory, "required_bytes", lambda *args: pytest.fail("validation started"))
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *args: pytest.fail("device access"))
    with files[1].open("r+b"):
        assert not flasher.flash(project, "TEST", print, erase_first=True)
    with files[0].open("r+b"):
        pass


def radex_table(layout):
    rows = b"".join(struct.pack("<HBBII16sI", 0x50aa, *row, 0) for row in layout)
    checksum = hashlib.md5(rows, usedforsecurity=False).digest()
    return (rows + bytes([235, 235]) + bytes([255]) * 14 + checksum).ljust(4096, bytes([255]))


@pytest.fixture
def merged(tmp_path):
    part = tmp_path / "component.bin"
    image = ESP32S3FirmwareImage()
    image.segments = [ImageSegment(0x3fc90000, bytes(16))]
    image.segments[0].name = "test"
    image.save(str(part))
    raw = part.read_bytes()
    table = radex_table(RADEX_LAYOUT)
    return (raw.ljust(0x8000, b"\xff") + table).ljust(0x20000, b"\xff") + raw


@pytest.mark.parametrize("damage", ["empty", "short", "family", "layout", "digest", "ok"])
def test_factory_before_erase(merged, tmp_path, monkeypatch, damage):
    data = bytearray(merged)
    if damage == "empty":
        data.clear()
    elif damage == "short":
        data = data[:4]
    elif damage == "family":
        data[12] = 0
    elif damage == "layout":
        data[0x8000] = 0
    elif damage == "digest":
        data[-1] ^= 1
    file = tmp_path / "factory.bin"
    file.write_bytes(data)
    seg = projects.FlashSegment(0, file, False, len(data), hashlib.sha256(data).hexdigest())
    project = replace(projects.PROJECT_REGISTRY["radex-usb"], segments=(seg,))
    calls = []
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *args: 16 << 20)
    monkeypatch.setattr(flasher, "_run_esptool", lambda argv, log: calls.append(argv) or True)
    assert flasher.flash(project, "COM_TEST", print, erase_first=True) == (damage == "ok")
    assert len(calls) == (2 if damage == "ok" else 0)


@pytest.mark.parametrize("key", ["radex-usb", "radex-gateway", "atomfast-gateway-idf",
                                 "atomfast-gateway-s3", "atomspectra-waveshare-s3-eth"])
@pytest.mark.parametrize("capacity", [0, 8, 16])
@pytest.mark.parametrize("erase", [False, True])
def test_required_flash(key, capacity, tmp_path, monkeypatch, erase):
    file = tmp_path / "factory.bin"
    file.write_bytes(b"x")
    project = replace(projects.PROJECT_REGISTRY[key], segments=(projects.FlashSegment(0, file),))
    seen = []
    monkeypatch.setattr(factory, "required_bytes", lambda *args: 1)
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *args: capacity << 20)
    monkeypatch.setattr(flasher, "_run_esptool", lambda argv, log: seen.append(argv) or True)
    assert flasher.flash(project, "COM_TEST", print, erase_first=erase) == (capacity == 16)
    assert len(seen) == ((1 + int(erase)) if capacity == 16 else 0)


@pytest.mark.parametrize("key", ["radex-usb", "radex-gateway"])
@pytest.mark.parametrize("extra", [0, 1])
def test_radex_storage_boundary(merged, tmp_path, monkeypatch, key, extra):
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *args: 16 << 20)
    path = tmp_path / "radex.bin"
    data = merged.ljust(0x620000 + extra, bytes([255]))
    path.write_bytes(data)
    seg = projects.FlashSegment(0, path, False, len(data), hashlib.sha256(data).hexdigest())
    project = replace(projects.PROJECT_REGISTRY[key], segments=(seg,))
    calls = []
    monkeypatch.setattr(flasher, "_run_esptool", lambda argv, log: calls.append(argv) or True)
    assert flasher.flash(project, "COM_TEST", print) == (extra == 0)
    assert len(calls) == 1 - extra


def test_wrong_nvs_layout_before_settings(merged, tmp_path, monkeypatch):
    from flasher import ui, wifi_flash
    from flasher.updater import FirmwareAsset
    from unittest.mock import MagicMock
    data = bytearray(merged)
    data[0x8000:0x9000] = radex_table([(1, 1, 0x9000, 0x6000, b"nvs"), *RADEX_LAYOUT[1:]])
    source = tmp_path / "image.bin"
    source.write_bytes(data)
    asset = FirmwareAsset("image.bin", "", len(data), hashlib.sha256(data).hexdigest())
    project = projects.PROJECT_REGISTRY["radex-usb"]
    prepare = MagicMock(return_value=project)
    monkeypatch.setattr(ui, "get_cached_or_download", lambda *a, **kw: source)
    monkeypatch.setattr(ui.QSettings, "setValue", lambda *a: None)
    monkeypatch.setattr(wifi_flash, "prepare_wifi_nvs", prepare)
    job = ui.DownloadWorker(project, "test", (asset,), False, None, ("example", ""), "")
    errors = []
    job.error.connect(errors.append)
    job.run()
    assert errors and not prepare.called
    run = MagicMock(return_value=True)
    monkeypatch.setattr(flasher, "_run_esptool", run)
    assert not flasher.flash(replace(project, segments=project.resolve(source)), "COM_TEST", print)
    assert not run.called


@pytest.mark.parametrize("detected", ["Unknown", "8MB", "16MB"])
def test_update_checks_physical_capacity(merged, tmp_path, monkeypatch, detected):
    file = tmp_path / "app.bin"
    file.write_bytes(merged[0x20000:])
    project = projects.PROJECT_REGISTRY["atomfast-gateway-idf"]
    prj = replace(project, segments=project.resolve_app(file))
    calls = []

    def tool(argv):
        if "flash_id" in argv:
            calls.append("probe")
            print("Detected flash size:", detected)
        elif "write_flash" in argv:
            calls.append("write")
        else:
            pytest.fail("unexpected operation")

    monkeypatch.setattr(flasher.esptool, "main", tool)
    assert flasher.flash(prj, "COM_TEST", lambda line: None) == (detected == "16MB")
    assert calls == (["probe", "write"] if detected == "16MB" else ["probe"])


@pytest.mark.parametrize("case", ["ok", "malformed", "wrong_family", "short_ota", "wrong_ota", "missing"])
def test_update_contract_before_port(case, merged, tmp_path, monkeypatch):
    app = bytearray(merged[0x20000:])
    if case == "malformed":
        app[0] = 0
    if case == "wrong_family":
        app[12] = 0
    ota = bytes([0 if case == "wrong_ota" else 255]) * (4096 if case == "short_ota" else 8192)
    segments = []
    for name, offset, data in [("app", 0x20000, app), ("ota", 0xf000, ota)]:
        path = tmp_path / name
        path.write_bytes(data)
        segments.append(projects.FlashSegment(offset, path, False, len(data), hashlib.sha256(data).hexdigest()))
    if case == "missing":
        segments.pop()
    prj = replace(projects.PROJECT_REGISTRY["radex-usb"], segments=tuple(segments))
    calls = []
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *a: calls.append("probe") or 16 << 20)
    monkeypatch.setattr(flasher, "_run_esptool", lambda *a: calls.append("write") or True)
    assert flasher.flash(prj, "COM_TEST", print) == (case == "ok")
    assert calls == (["probe", "write"] if case == "ok" else [])


@pytest.mark.parametrize("key", ["radex-usb", "radex-gateway"])
@pytest.mark.parametrize("erase", [False, True])
@pytest.mark.parametrize("case", ["valid", "factory", "no_second", "duplicate", "shifted",
                                   "other_ota", "first_page", "second_page"])
def test_radex_boot_layout(key, erase, case, merged, tmp_path, monkeypatch):
    data = bytearray(merged)
    layout = list(RADEX_LAYOUT)
    if case == "factory":
        layout[3] = (0, 0, *layout[3][2:])
    elif case == "no_second":
        layout.pop(4)
    elif case == "duplicate":
        layout[4] = (0, 16, *layout[4][2:])
    elif case == "shifted":
        layout[4] = (0, 17, 0x330000, 0x2f0000, b"ota_1")
    elif case == "other_ota":
        layout.append((1, 0, 0x12000, 0x2000, b"other"))
    elif case == "first_page":
        data[0xf000] = 0
    elif case == "second_page":
        data[0x10fff] = 0
    data[0x8000:0x9000] = radex_table(layout)
    path = tmp_path / "radex.bin"
    path.write_bytes(data)
    segment = projects.FlashSegment(0, path, False, len(data), hashlib.sha256(data).hexdigest())
    project = replace(projects.PROJECT_REGISTRY[key], segments=(segment,))
    calls = []
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *args: calls.append("probe") or 16 << 20)
    monkeypatch.setattr(flasher, "_run_esptool", lambda argv, log:
                        calls.append("erase" if "erase_flash" in argv else "write") or True)
    assert flasher.flash(project, "COM_TEST", print, erase_first=erase) == (case == "valid")
    expected = ["probe", "erase", "write"] if erase else ["probe", "write"]
    assert calls == (expected if case == "valid" else [])
