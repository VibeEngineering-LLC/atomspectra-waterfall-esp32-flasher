import os
import threading
import hashlib
from time import monotonic
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest

from flasher import flasher, ui
from flasher.ports import PortInfo
from flasher.updater import FirmwareAsset, FirmwareRelease

THREAD_START = ui.QThread.start


@pytest.fixture
def window(monkeypatch, tmp_path):
    app = ui.QApplication.instance() or ui.QApplication([])
    def unavailable(**kwargs):
        raise OSError("synthetic unavailable port")

    monkeypatch.setattr("flasher.discovery.serial.Serial", unavailable)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(ui.FetchWorker, "start", lambda self: None)
    monkeypatch.setattr(ui.DownloadWorker, "start", ui.DownloadWorker.run)
    monkeypatch.setattr(ui, "list_candidates", lambda: [PortInfo("COM_TEST", "CH340", True, False)])
    monkeypatch.setattr(ui.QSettings, "value", lambda *a, **k: "")
    monkeypatch.setattr(ui.QMessageBox, "question", lambda *a: ui.QMessageBox.Yes)
    messages = []
    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(ui.QMessageBox, name, lambda w, title, msg: messages.append(msg))
    image = tmp_path / "mock.bin"
    image.write_bytes(b"test")
    monkeypatch.setattr(ui, "get_cached_or_download", lambda *a, **k: image)
    monkeypatch.setattr(flasher.esptool, "main", lambda argv: 0)
    # Крошечные данные имитируют передачу. Структура проверяется в test_factory.
    monkeypatch.setattr("flasher.factory.required_bytes", lambda *args: 4)
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *args: 16 << 20)
    w = ui.MainWindow()
    w.chk_wifi.setChecked(False)
    w.txt_wifi_pass.setText("test-Secret-42")
    asset = FirmwareAsset("firmware-usb.factory.bin", "", 4, hashlib.sha256(b"test").hexdigest())
    w._on_fetch_done([FirmwareRelease("test", (asset,), "")])
    yield w, messages
    w.close()
    app.processEvents()


def install(w):
    w.btn_install.click()
    assert not w.cbo_baud.isEnabled() and not w.row_wifi.isEnabled()
    assert not w.chk_prerelease.isEnabled()
    assert w._worker.wait(3000)
    ui.QApplication.processEvents()
    assert w.cbo_baud.isEnabled() and w.row_wifi.isEnabled()
    assert w.chk_prerelease.isEnabled()


@pytest.mark.parametrize("baud", [921600, 460800, 230400, 115200])
def test_baud_md5_and_next_attempt(window, monkeypatch, baud):
    w, messages = window
    assert w.cbo_baud.currentData() == 921600
    w.cbo_baud.setCurrentText(str(baud))
    w.chk_erase.setChecked(True)
    calls = []

    def simulate(argv):
        if "flash_id" in argv:
            print("Detected flash size: 16MB")
            return 0
        calls.append(int(argv[argv.index("--baud") + 1]))
        if "write_flash" in argv:
            print("File  md5: abc")
            print("Flash md5: def test-Secret-42")
            raise ValueError("MD5 of file does not match data in flash!")

    monkeypatch.setattr(flasher.esptool, "main", simulate)
    install(w)
    assert calls == [min(baud, 460800), baud]
    first = w._journal.path
    log = first.read_text(encoding="utf-8")
    assert ui.__version__ in log and "Flash md5: def" in log and "Проверка MD5" in log
    assert "test-Secret-42" not in log + w.txt_log.toPlainText()
    assert "MD5" in messages[-1] and str(first) in messages[-1]
    assert ("меньшую скорость" in messages[-1]) == (baud > 115200)
    opened = []
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or False)
    w.btn_log.click()
    assert opened == [first] and "Не удалось открыть" in messages[-1]
    monkeypatch.setattr(flasher.esptool, "main", lambda argv: 2)
    w.chk_erase.setChecked(False)
    install(w)
    assert "MD5" not in messages[-1]
    assert first != w._journal.path and first.read_text(encoding="utf-8") == log
    assert "Flash md5" not in w._journal.path.read_text(encoding="utf-8")


def test_success_and_download_error(window, monkeypatch):
    w, messages = window
    install(w)
    assert "Готово" in w._journal.path.read_text(encoding="utf-8")
    assert w.btn_log.isEnabled()

    def fail(*args, **kwargs):
        raise OSError("test-Secret-42 offline")

    monkeypatch.setattr(ui, "get_cached_or_download", fail)
    w.btn_install.click()
    log = w._journal.path.read_text(encoding="utf-8")
    assert "offline" in log and "test-Secret-42" not in log + messages[-1]
    assert w.btn_log.isEnabled() and w.cbo_baud.isEnabled()


def test_fetch_log_separate_and_redacted(window, monkeypatch):
    w, _ = window
    install(w)
    first = w._journal.path
    original = first.read_bytes()
    w._on_fetch_error("сбой test-Secret-42", "network")
    path = w._journal.path
    assert path != first and first.read_bytes() == original
    text = path.read_text(encoding="utf-8")
    assert path.suffix == ".log" and text.rstrip() == w.txt_log.toPlainText()
    assert ui.__version__ in text and w.cbo_project.currentData().title in text
    assert "сбой [скрыто]" in text and "test-Secret-42" not in text + w.lbl_firmware.toolTip()
    opened = []
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    w.btn_log.click()
    assert Path(opened[0].toLocalFile()) == path


def test_fetch_during_install_keeps_log(window, tmp_path):
    w, _ = window
    w._busy = True
    w._journal.begin()
    w._log("active")
    path = w._journal.path
    try:
        assert not w.btn_save_log.isEnabled()
        w._on_fetch_error("late", "network")
        w._log("done")
        assert w._journal.path == path and path.read_text(encoding="utf-8") == "active\ndone\n"
        assert list(tmp_path.rglob("*.log")) == [path]
    finally:
        w._journal.close()
        w._busy = False


def test_export_visible_log(window, monkeypatch, tmp_path):
    w, messages = window
    assert not w.btn_save_log.isEnabled()
    w._on_fetch_error("сбой", "network")
    source = w._journal.path
    original = source.read_bytes()
    text = w.txt_log.toPlainText()
    target = tmp_path / "копия.log"
    choices = iter(["", str(source), str(tmp_path / "mock.bin" / "bad.log"), str(target)])
    monkeypatch.setattr(ui.QFileDialog, "getSaveFileName", lambda *args: (next(choices), ""))
    count = len(messages)
    w.btn_save_log.click()
    assert len(messages) == count
    for _ in range(2):
        w.btn_save_log.click()
        count += 1
        assert len(messages) == count and w.txt_log.toPlainText() == text
    w.btn_save_log.click()
    assert target.read_text(encoding="utf-8") == text
    assert source.read_bytes() == original and source == w._journal.path


def test_export_refuses_existing_name_without_auto_log(window, monkeypatch, tmp_path):
    w, messages = window
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "mock.bin"))
    w._on_fetch_error("offline", "network")
    assert w._journal.path is None
    original = w.txt_log.toPlainText()
    path = tmp_path / "existing.log"
    path.write_bytes(b"previous log")
    monkeypatch.setattr(ui.QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
    count = len(messages)
    w.btn_save_log.click()
    assert path.read_bytes() == b"previous log" and len(messages) == count + 1
    assert w.txt_log.toPlainText() == original and w.btn_save_log.isEnabled()


def test_unsaved_fetch_export(window, monkeypatch, tmp_path):
    w, _ = window
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "mock.bin"))
    w._on_fetch_error("первая ошибка", "network")
    text = w.txt_log.toPlainText()
    assert "первая ошибка" in text and not w.btn_log.isEnabled()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    w._on_fetch_error("вторая ошибка", "network")
    assert w.txt_log.toPlainText() == text and w.btn_save_log.isEnabled()
    assert "вторая ошибка" in next(tmp_path.rglob("*.log")).read_text(encoding="utf-8")


def test_unavailable_folder(window, monkeypatch, tmp_path):
    w, messages = window
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "mock.bin"))
    install(w)
    assert not w.btn_log.isEnabled() and "Скопируйте" in w.txt_log.toPlainText()
    assert "Плата прошита" in messages[-1] and "Скопируйте" in messages[-1]


def simulate_log_file(monkeypatch, stream):
    original = Path.open

    def selective(path, *args, **kwargs):
        if path.suffix == ".log" and path.parent.name == "logs" and args == ("x",):
            return stream
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", selective)


def test_disk_full(window, monkeypatch):
    w, messages = window

    class Full:
        def write(self, line):
            raise OSError("full")

        def close(self):
            raise OSError("full")

    simulate_log_file(monkeypatch, Full())
    calls = []
    monkeypatch.setattr(flasher.esptool, "main", lambda argv: calls.append(argv) or 2)
    install(w)
    assert len(calls) == 1 and "write_flash" in calls[0]
    assert "Скопируйте" in messages[-1] and not w.btn_log.isEnabled()


def test_fallback_contains_only_current_attempt(window, monkeypatch, tmp_path):
    w, _ = window
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "mock.bin"))
    for marker in ("first-attempt", "second-attempt"):
        def simulate(argv):
            print(marker)
            return 2

        monkeypatch.setattr(flasher.esptool, "main", simulate)
        install(w)
        assert w._journal.failed and marker in w.txt_log.toPlainText()
    text = w.txt_log.toPlainText()
    w._refresh_ports()
    w.cbo_project.setCurrentIndex((w.cbo_project.currentIndex() + 1) % w.cbo_project.count())
    w._on_fetch_error("offline", "network")
    assert w.txt_log.toPlainText() == text
    assert "first-attempt" not in text
    assert text.count("AtomSpectra Waterfall Flasher") == 1


def test_fallback_retains_all_lines_on_late_disk_failure(window, monkeypatch):
    w, messages = window
    lines = [f"block-{i:05d}" for i in range(5010)]

    attempts = []
    calls = []

    class LateFailure:
        def write(self, line):
            if line.startswith("block-"):
                attempts.append(line.strip())
            if lines[-1] in line:
                raise OSError("full")

        def flush(self):
            pass

        def close(self):
            pass

    def simulate(argv):
        calls.append(argv)
        print("\n".join(lines))
        return 2

    simulate_log_file(monkeypatch, LateFailure())
    monkeypatch.setattr(flasher.esptool, "main", simulate)
    install(w)
    assert len(calls) == 1 and "write_flash" in calls[0]
    assert attempts == lines
    assert w._journal.failed and "Скопируйте" in messages[-1]
    text = w.txt_log.toPlainText()
    assert text.startswith("AtomSpectra Waterfall Flasher")
    assert [line for line in text.splitlines() if line.startswith("block-")] == lines
    assert "Ошибка при прошивке" in text


def test_old_fetch_ignored_even_after_return_to_same_profile(window):
    w, messages = window
    first = w._fetch_worker
    release = w._release
    w.cbo_project.setCurrentIndex(1)
    w.cbo_project.setCurrentIndex(0)
    first.done.emit([release])
    assert w._release is None and not w.btn_install.isEnabled()
    w._fetch_worker.done.emit([release])
    first.error.emit("stale", "network")
    assert not messages and w._release == release
    w._release_key = "other"
    w.btn_install.click()
    assert messages and not w._busy and not w._journal.path


def test_refresh_port_required(window, monkeypatch):
    w, _ = window
    candidates = ui.list_candidates()
    monkeypatch.setattr(ui, "list_candidates", lambda: [])
    w.btn_refresh.click()
    assert not w.btn_install.isEnabled()
    assert "Подключите" in w.progress.format()
    monkeypatch.setattr(ui, "list_candidates", lambda: candidates)
    w.btn_refresh.click()
    assert w.cbo_port.currentIndex() == -1 and not w.btn_install.isEnabled()
    w.cbo_port.setCurrentIndex(0)
    assert w.btn_install.isEnabled()


def test_refresh_keeps_device_then_requires_explicit_replacement(window, monkeypatch):
    w, _ = window
    w._on_fetch_done([FirmwareRelease("test", (FirmwareAsset(
        w.cbo_project.currentData().factory_asset_name, "", 4, "a" * 64),), "")])
    first = PortInfo("COM1", "CH340", True, False)
    chosen = PortInfo("COM9", "CH340", True, False)
    ports = [first, chosen]
    monkeypatch.setattr(ui, "list_candidates", lambda: ports)
    w.btn_refresh.click()
    w.cbo_port.setCurrentIndex(1)
    ports[:] = [first, PortInfo("COM2", "CH340", True, False),
                PortInfo("COM9", "updated", True, False)]
    w.btn_refresh.click()
    assert w.cbo_port.currentData() == ports[-1] and w.btn_install.isEnabled()
    ports.pop()
    for _ in range(2):
        w.btn_refresh.click()
        assert w.cbo_port.currentIndex() == -1 and not w.btn_install.isEnabled()
        assert "Выберите" in w.progress.format()
    ports.append(chosen)
    w.btn_refresh.click()
    assert w.cbo_port.currentData() is None and not w.btn_install.isEnabled()
    w.cbo_port.setCurrentIndex(0)
    assert w.btn_install.isEnabled()


def test_unknown_port_manual_selection_and_cancel(window, monkeypatch):
    w, _ = window
    w._on_fetch_done([FirmwareRelease("test", (FirmwareAsset(
        w.cbo_project.currentData().factory_asset_name, "", 4, "a" * 64),), "")])
    monkeypatch.setattr(ui, "list_candidates", lambda: [
        PortInfo("COM4", "unknown", False, False), PortInfo("COM8", "audio", False, True)])
    monkeypatch.setattr(w, "_start_flash", lambda *args: pytest.fail("cancelled"))
    asked = []
    monkeypatch.setattr(ui.QMessageBox, "question",
                        lambda parent, title, msg, *args: asked.append(msg) or ui.QMessageBox.No)
    w.btn_refresh.click()
    assert w.cbo_port.count() == 1 and not w.btn_install.isEnabled()
    w.cbo_port.setCurrentIndex(0)
    assert w.btn_install.isEnabled()
    w.btn_refresh.click()
    assert w.cbo_port.currentData().device == "COM4"
    w.btn_install.click()
    assert len(asked) == 1 and "COM4" in asked[0] and "не похож" in asked[0]
    assert w.btn_install.isEnabled() and not w._busy and not w._journal.path


def test_retry_preserves_update_and_wifi(window):
    w, _ = window
    w.txt_wifi_ssid.setText("test-net")
    w.chk_update.setChecked(True)
    assert not w.row_wifi.isEnabled()
    worker = w._fetch_worker
    w._on_fetch_error("offline", "network")
    assert "GitHub" in w.progress.format()
    w.btn_retry.click()
    assert w._fetch_worker is not worker and w.chk_update.isChecked()
    assert not w.row_wifi.isEnabled() and not w.btn_install.isEnabled()
    w.chk_update.setChecked(False)
    assert w.row_wifi.isEnabled() and w.txt_wifi_ssid.text() == "test-net"


def test_conflicting_modes_blocked(window):
    w, messages = window
    w.chk_erase.setChecked(True)
    w.chk_update.setChecked(True)
    assert not w.chk_erase.isChecked()
    w.chk_erase.blockSignals(True)
    w.chk_erase.setChecked(True)
    w.chk_erase.blockSignals(False)
    w._on_install()
    assert "один режим" in messages[-1] and not w._busy


def test_background_download_refuses_close(window, monkeypatch, tmp_path):
    w, messages = window
    started = threading.Event()
    resume = threading.Event()

    def download(*args, **kwargs):
        started.set()
        assert resume.wait(5)
        return tmp_path / "mock.bin"

    monkeypatch.setattr(ui, "get_cached_or_download", download)
    monkeypatch.setattr(ui.DownloadWorker, "start", THREAD_START)
    w.btn_install.click()
    try:
        assert started.wait(3)
        assert not w.close() and w._busy and not w.btn_refresh.isEnabled()
    finally:
        resume.set()
    deadline = monotonic() + 5
    while (w._busy or any(t.isRunning() for t in w._threads)) and monotonic() < deadline:
        ui.QApplication.processEvents()
    ui.QApplication.processEvents()
    assert not w._busy and "Плата прошита" in messages[-1]
    assert not any(isinstance(t, (ui.DownloadWorker, ui.FlashWorker)) for t in w._threads)


@pytest.mark.parametrize("erase", [False, True])
def test_wifi_failure_not_reported_as_success(window, monkeypatch, erase):
    w, messages = window
    monkeypatch.setattr(ui.QSettings, "setValue", lambda *a: None)
    w.chk_wifi.setChecked(True)
    w.txt_wifi_ssid.setText("x" * 33)
    w.chk_erase.setChecked(erase)
    calls = []
    monkeypatch.setattr(flasher.esptool, "main", lambda argv: calls.append(argv))
    w.btn_install.click()
    assert not calls and not w._busy
    assert "не начинались" in messages[-1] and "уже знает" not in messages[-1]
    assert "test-Secret-42" not in w._journal.path.read_text(encoding="utf8")


def test_fetch_dialog_categories(window, monkeypatch):
    w, _ = window
    titles = []
    monkeypatch.setattr(ui.QMessageBox, "critical", lambda parent, title, msg: titles.append(title))
    for kind in ("network", "format", "missing"):
        w._fetch_worker.error.emit("diagnostic-" + kind, kind)
        assert "diagnostic-" + kind in w.txt_log.toPlainText()
    assert len(set(titles)) == 3


def test_w38_github_confirmation_and_exact_ssid(window, monkeypatch):
    from flasher.projects import PROJECT_REGISTRY, W38
    w, messages = window
    profile = PROJECT_REGISTRY[W38]
    w.cbo_project.setCurrentIndex(w._projects.index(profile))
    assert w.chk_erase.isChecked() and not w.chk_erase.isEnabled() and w.chk_update.isHidden()
    monkeypatch.setattr(ui, "fetch_releases", lambda *a, **kw: (_ for _ in ()).throw(ui.ReleaseNotFoundError("W38")))
    w._fetch_worker.run()
    assert not w.btn_install.isEnabled() and messages
    asset = FirmwareAsset(profile.factory_asset_name, "https://example.org/w38", 4, "b" * 64)
    monkeypatch.setattr(ui, "fetch_releases", lambda *a, **kw: [FirmwareRelease("W38", (asset,), "")])
    w.btn_retry.click()
    w._fetch_worker.run()
    assert w.btn_install.isEnabled()
    w.chk_wifi.setChecked(True)
    w.txt_wifi_ssid.setText(" net ")
    w.txt_wifi_pass.clear()
    asked = []
    launched = []
    monkeypatch.setattr(w, "_start_flash", lambda *args: launched.append(args))
    monkeypatch.setattr(ui.QMessageBox, "question",
                        lambda parent, title, msg, *args: asked.append(msg) or ui.QMessageBox.No)
    w.btn_install.click()
    assert not launched and "Пароль Wi-Fi пуст" in asked[0] and profile.erase_warning in asked[0]
    assert profile.title in asked[0] and w.cbo_port.currentData().device in asked[0]
    monkeypatch.setattr(ui.QMessageBox, "question", lambda *args: ui.QMessageBox.Yes)
    w.txt_wifi_pass.setText("bad")
    w.btn_install.click()
    assert not launched
    w.txt_wifi_pass.setText("password")
    w.btn_install.click()
    assert launched[0][3] == (" net ", "password")
    w.cbo_project.setCurrentIndex(0)
    assert w.chk_erase.isEnabled() and not w.chk_erase.isChecked()


def test_esphome_empty_password_cancel(window, monkeypatch):
    w, _ = window
    w.cbo_project.setCurrentIndex(next(i for i, p in enumerate(w._projects)
                                       if p.supports_esphome_wifi))
    project = w.cbo_project.currentData()
    assets = tuple(FirmwareAsset(name, "", 4, None) for name in
                   (project.factory_asset_name, project.esphome_wifi_key_asset))
    w._fetch_worker.done.emit([FirmwareRelease("test", assets, "")])
    w.chk_wifi.setChecked(True)
    w.txt_wifi_ssid.setText("example")
    w.txt_wifi_pass.clear()
    questions = []
    monkeypatch.setattr(ui.QMessageBox, "question",
                        lambda parent, title, msg, *args: questions.append(msg) or ui.QMessageBox.No)
    w.btn_install.click()
    assert "раздел настроек" in questions[0] and "Пароль Wi-Fi пуст" in questions[0]
    assert not w._busy and not w._journal.path

@pytest.mark.parametrize("erase_ok", [True, False])
def test_erase_result_and_progress_recovery(window, monkeypatch, erase_ok):
    w, messages = window
    w.chk_erase.setChecked(True)
    calls = []

    def simulate(argv):
        if "flash_id" in argv:
            print("Detected flash size: 16MB")
            return 0
        calls.append(argv)
        return 0 if erase_ok and "erase_flash" in argv else 2

    monkeypatch.setattr(flasher.esptool, "main", simulate)
    install(w)
    assert len(calls) == (2 if erase_ok else 1)
    assert ("Память уже стёрта" in messages[-1]) == erase_ok
    assert ("частично" in messages[-1]) == (not erase_ok)
    assert w.progress.maximum() == 100 and w.progress.value() == 0
    w.chk_erase.setChecked(False)
    install(w)
    assert "уже стёрта" not in messages[-1] and "частично" not in messages[-1]


def test_prepare_cleanup_failure(window, monkeypatch):
    from flasher import wifi_flash
    w, messages = window
    monkeypatch.setattr(ui.QSettings, "setValue", lambda *a: None)
    w.chk_wifi.setChecked(True)
    w.txt_wifi_ssid.setText("example")

    def fail(*args):
        raise wifi_flash.SettingsCleanupError("test-Secret-42")

    monkeypatch.setattr(wifi_flash, "apply_wifi_nvs", fail)
    w.btn_install.click()
    assert "могут содержать пароль" in messages[-1]
    assert "test-Secret-42" not in messages[-1] + w.txt_log.toPlainText()


def test_delayed_old_fetch_stops_between_requests(window, monkeypatch):
    from flasher import updater
    from unittest.mock import MagicMock
    w, messages = window
    worker = w._fetch_worker
    worker._sums_asset = "sums"
    entered, resume = threading.Event(), threading.Event()
    calls = []
    response = MagicMock(status_code=200)
    response.json.return_value = [dict(tag_name="v1", assets=[
        dict(name=worker._asset_name, size=4, browser_download_url="https://example.invalid")
    ])] * 3
    monkeypatch.setattr(updater.requests, "get", lambda *a, **kw: response)

    def delayed(*args):
        calls.append(1)
        entered.set()
        resume.wait(5)

    monkeypatch.setattr(updater, "_apply_sums", delayed)
    THREAD_START(worker)
    try:
        assert entered.wait(3)
        w.cbo_project.setCurrentIndex(1)
        assert not w.close()
    finally:
        resume.set()
        assert worker.wait(3000)
    ui.QApplication.processEvents()
    assert calls == [1] and not messages and w.close()


def test_wifi_opt_out_across_profiles(window):
    w, _ = window
    w.chk_wifi.setChecked(False)
    w.cbo_project.setCurrentIndex(next(i for i, p in enumerate(w._projects)
                                       if p.supports_esphome_wifi))
    project = w.cbo_project.currentData()
    image = FirmwareAsset(project.factory_asset_name, "", 4, None)
    key = FirmwareAsset(project.esphome_wifi_key_asset, "", 4, None)
    for assets in ((image, key), (image,), (image, key)):
        w._on_fetch_done([FirmwareRelease("test", assets, "")])
        assert not w.chk_wifi.isChecked()
        assert w.chk_wifi.isEnabled() == (key in assets)
    w.cbo_project.setCurrentIndex(0)
    assert not w.chk_wifi.isChecked()


def test_slow_wifi_preparation(window, monkeypatch):
    from flasher import wifi_flash
    w, messages = window
    entered, resume = threading.Event(), threading.Event()

    def prepare(project, *args):
        entered.set()
        resume.wait(5)
        return project

    monkeypatch.setattr(wifi_flash, "prepare_wifi_nvs", prepare)
    monkeypatch.setattr(ui.DownloadWorker, "start", THREAD_START)
    monkeypatch.setattr(ui.QSettings, "setValue", lambda *a: None)
    w.chk_wifi.setChecked(True)
    w.txt_wifi_ssid.setText("example")
    w.btn_install.click()
    try:
        assert entered.wait(3)
        ui.QApplication.processEvents()
        assert not w.close() and w._busy
    finally:
        resume.set()
    deadline = monotonic() + 5
    while (w._busy or any(t.isRunning() for t in w._threads)) and monotonic() < deadline:
        ui.QApplication.processEvents()
    assert not w._busy and "не начинались" in messages[-1]


def test_prereleases_local_selection(window):
    from flasher.updater import _parse_release

    w, _ = window
    preview = _parse_release({"tag_name": "next", "assets": [], "prerelease": True})
    assert preview.prerelease
    stable = w._release
    worker = w._fetch_worker
    w._on_fetch_done([preview, stable, stable._replace(tag="old")])
    assert not w.chk_prerelease.isChecked()
    assert w.cbo_version.count() == 2
    w.cbo_version.setCurrentIndex(1)
    w.chk_prerelease.click()
    assert w._release.tag == "old"
    assert "пререлиз" in w.cbo_version.itemText(0)
    w.cbo_version.setCurrentIndex(0)
    assert w._release == preview
    w.chk_prerelease.click()
    assert w._release == stable and w.btn_install.isEnabled()
    assert w._fetch_worker is worker


def test_only_prereleases_and_error(window):
    w, _ = window
    preview = w._release._replace(prerelease=True)
    w._fetch_worker.skipped.append("other")
    w._on_fetch_done([preview])
    assert w._release is None and not w.btn_install.isEnabled()
    assert "пререлиз" in w.lbl_firmware.text()
    w.chk_prerelease.click()
    assert w._release == preview and "неполный" in w.lbl_firmware.text()
    w._on_fetch_error("offline", "network")
    w.chk_prerelease.setChecked(False)
    assert w.cbo_version.count() == 0 and not w.btn_install.isEnabled()
    assert "GitHub" in w.lbl_firmware.text()


def test_radoneye_esp32_only(window):
    w, _ = window
    w.cbo_project.setCurrentIndex(next(i for i, p in enumerate(w._projects)
                                       if p.key == "radon-gateway"))
    w.chk_prerelease.setChecked(True)
    assert w.cbo_version.count() == 0
    w._on_fetch_done([FirmwareRelease(tag, (), "") for tag in ("v0.1.1", "v0.1.0")])
    assert w.cbo_version.count() == 1 and w._release.tag == "v0.1.0"


@pytest.mark.parametrize("erase", [True, False])
def test_password_without_network(window, erase):
    w, messages = window
    w.chk_wifi.setChecked(True)
    w.chk_erase.setChecked(erase)
    name = w.cbo_project.currentData().factory_asset_name
    w._on_fetch_done([FirmwareRelease("test", (FirmwareAsset(name, "", 4, "a" * 64),), "")])
    w.txt_wifi_ssid.setText("   ")
    w._on_install()
    assert "имя сети" in messages[-1] and not w._busy and not w._journal.path
    assert "test-Secret-42" not in messages[-1]


def test_esphome_worker_missing_key(window, monkeypatch):
    w, messages = window
    w.cbo_project.setCurrentIndex(next(i for i, p in enumerate(w._projects)
                                       if p.supports_esphome_wifi))
    prj = w.cbo_project.currentData()
    assets = tuple(FirmwareAsset(name, "", 4, None) for name in
                   (prj.factory_asset_name, prj.esphome_wifi_key_asset))
    w._on_fetch_done([FirmwareRelease("test", assets, "")])
    w.chk_wifi.setChecked(True)
    w.txt_wifi_ssid.setText("example")
    monkeypatch.setattr(ui.QSettings, "setValue", lambda *a: None)
    monkeypatch.setattr(ui, "fetch_text_asset", lambda asset: "{}")
    w.btn_install.click()
    assert "не начинались" in messages[-1] and not w._busy and not w._worker


@pytest.mark.parametrize("size", [0x390000, 0x390001, 0x400000])
def test_esphome_factory_overwrites_settings(window, monkeypatch, size):
    w, messages = window
    w.cbo_project.setCurrentIndex(next(i for i, p in enumerate(w._projects)
                                       if p.supports_esphome_wifi))
    project = w.cbo_project.currentData()
    asset = FirmwareAsset(project.factory_asset_name, "", size, None)
    w._on_fetch_done([FirmwareRelease("test", (asset,), "")])
    started = []
    monkeypatch.setattr(w, "_start_flash", lambda *args: started.append(True))
    monkeypatch.setattr(ui.QMessageBox, "question", lambda parent, title, text, *a:
                        messages.append(text) or ui.QMessageBox.No)
    w._on_install()
    assert bool(started) == (size == 0x390000)
    if not started:
        assert "раздел настроек" in messages[-1]


def test_keep_reboot_disabled(window, monkeypatch):
    w, _ = window
    index = next(i for i, p in enumerate(w._projects) if p.pre_flash_http_reboot)
    w.cbo_project.setCurrentIndex(index)
    w.txt_ip.setText("192.0.2.1")
    w.chk_net_reboot.setChecked(True)
    w.chk_net_reboot.setChecked(False)
    w.cbo_project.setCurrentIndex(0)
    w.cbo_project.setCurrentIndex(index)
    assert not w.chk_net_reboot.isChecked()
    monkeypatch.setattr(w, "_launch_flash_worker", lambda *a: None)
    monkeypatch.setattr(ui, "RebootWorker", lambda *a: pytest.fail("unexpected network reboot"))
    w._maybe_network_reboot(w.cbo_project.currentData(), "COM_TEST", False)


def test_esphome_conflict_with_extra_segment(window):
    w, messages = window
    w.cbo_project.setCurrentIndex(next(i for i, p in enumerate(w._projects)
                                       if p.supports_esphome_wifi))
    project = w.cbo_project.currentData()
    assets = (FirmwareAsset(project.factory_asset_name, "", 0x390001, None),
              FirmwareAsset(project.esphome_wifi_key_asset, "", 4, None))
    w._on_fetch_done([FirmwareRelease("test", assets, "")])
    w.chk_wifi.setChecked(True)
    w.txt_wifi_ssid.setText("example")
    w.btn_install.click()
    assert "занимает раздел настроек" in messages[-1]
    assert not w._busy and not w._journal.path


def test_partial_list_label(window):
    w, _ = window
    w._fetch_worker.skipped.append("another")
    w._on_fetch_done([w._release])
    assert "неполный" in w.lbl_firmware.text()
    assert "последняя" not in w.cbo_version.currentText()


@pytest.mark.parametrize("size,enabled", [(0, False), (-1, False), (True, False), (1, True)])
def test_install_requires_positive_size(window, size, enabled):
    w, _ = window
    name = w.cbo_project.currentData().factory_asset_name
    asset = FirmwareAsset(name, "", size, "a" * 64)
    w._on_fetch_done([FirmwareRelease("test", (asset,), "")])
    assert w.btn_install.isEnabled() == enabled


def test_post_flash_search(window, monkeypatch):
    w, messages = window
    closed = []
    opened = []
    writes = []
    reply = b"IMPROV\x01\x04\x14\x03\x12\x11http://192.0.2.3/"
    reads = iter([b"secret-uart-password\nASNET/1 WIFI 192.0.2.4\r\nASNET/1 LAN DOWN\n",
                  b"IMPROV\x01\x01\x01\x04\xe4\n", reply + bytes([sum(reply) % 256, 10])])
    waiting = threading.Event()
    copied = []

    class Clipboard:
        setText = staticmethod(copied.append)

    monkeypatch.setattr(ui.QApplication, "clipboard", lambda: Clipboard)

    class Port:
        def __init__(self, **kwargs):
            assert kwargs == dict(port=None, baudrate=115200, bytesize=8, parity="N",
                                  stopbits=1, timeout=0.05, write_timeout=0.1)

        def open(self):
            assert self.port == "COM_TEST" and self.dtr is self.rts is False

        def write(self, data):
            writes.append(data)
            return len(data)

        def read(self, size):
            data = next(reads, None)
            if data is None:
                waiting.set()
                threading.Event().wait(0.01)
                return b""
            return data

        def close(self):
            closed.append(self.port)
            waiting.set()

    monkeypatch.setattr("flasher.discovery.serial.Serial", Port)
    monkeypatch.setattr("flasher.discovery.Search._resolve", lambda *args: None)
    monkeypatch.setattr(flasher.esptool, "main", lambda argv: print("MAC: 02:ab:cd:00:11:22"))
    monkeypatch.setattr(ui.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    install(w)
    panel = w.addresses
    assert waiting.wait(2)
    panel.poll()
    assert writes == [bytes.fromhex("494d50524f560103020300e60a")]
    assert panel.target == ("COM_TEST", "02abcd001122", "radex-usb")
    assert panel.values == {"WIFI": ("192.0.2.3", "COM")} and panel.search is None
    log = w._journal.path.read_text(encoding="utf8")
    assert "192.0.2.3" in log
    for raw in ("secret-uart", "IMPROV", "192.0.2.4", "LAN DOWN", "http://192.0.2.3"):
        assert raw not in log + w.txt_log.toPlainText()
    assert not opened and not panel.rows["LAN"][2].isEnabled()
    panel.rows["WIFI"][1].click()
    assert copied == ["192.0.2.3"]
    panel.rows["WIFI"][2].click()
    assert opened == ["http://192.0.2.3/"]
    waiting.clear()
    panel.retry.click()
    assert waiting.wait(2) and closed == ["COM_TEST"] and not panel.values
    panel.search.deadline = 0
    panel.poll()
    assert panel.search is None and "IP не найден" in panel.status.text()
    assert w.progress.value() == 100 and w.progress.format() == "готово"
    panel.retry.click()
    w.cbo_port.setCurrentIndex(-1)
    assert panel.search is panel.target is None and panel.isHidden()
    assert len(messages) == 1


def test_new_attempt_clears_old_mac_and_stops_reader(window, monkeypatch):
    w, _ = window
    monkeypatch.setattr("flasher.discovery.Search._resolve", lambda *args: None)
    monkeypatch.setattr(flasher.esptool, "main", lambda argv: print("BASE MAC: 02:00:11:22:33:44"))
    install(w)
    old = w.addresses.search
    assert w.addresses.target[1] == "020011223344"

    def next_attempt(argv):
        assert not old._reader.is_alive()
        return 0

    monkeypatch.setattr(flasher.esptool, "main", next_attempt)
    install(w)
    assert w.addresses.target[1] is None and not old._reader.is_alive()
    current = w.addresses.search
    w.cbo_project.setCurrentIndex(1)
    assert w.addresses.target is None and not current._reader.is_alive()


def test_update_starts_search_before_dialog_and_close_stops_it(window, monkeypatch):
    w, _ = window
    project = w.cbo_project.currentData()
    assets = tuple(FirmwareAsset(name, "", 4, "a" * 64) for name in
                   (project.app_asset_name, project.update_extra_assets[0][1]))
    w._on_fetch_done([FirmwareRelease("update", assets, "")])
    w.chk_update.setChecked(True)
    monkeypatch.setattr("flasher.worker.flash", lambda *args, **kwargs: True)
    observed = []
    monkeypatch.setattr(ui.QMessageBox, "information",
                        lambda *args: observed.append((args[-1], w.addresses.search)))
    w.btn_install.click()
    assert w._worker.wait(3000)
    ui.QApplication.processEvents()
    message, reader = observed[0]
    assert "Обновление завершено" in message and reader is not None
    assert w.close() and not reader._reader.is_alive()


def test_missing_journal_warns_instead_of_creating_partial_log(window, tmp_path):
    w, _ = window
    missing = tmp_path / "absent.log"
    w._journal.path = missing
    w.btn_log.setEnabled(True)
    w._log_address("LAN 192.0.2.3 (COM)")
    assert not missing.exists() and w._journal.failed
    assert "Журнал сохранён не полностью" in w.txt_log.toPlainText()
    assert not w.btn_log.isEnabled()


def test_ambiguous_mdns_clears_previous_address(window, monkeypatch):
    from flasher import discovery as d

    w, _ = window
    monkeypatch.setattr(d.Search, "_listen", lambda *args: None)
    panel = w.addresses
    search = panel.search = d.Search("COM_TEST", None, "other")
    search._values["LAN"] = (None, "COM")
    answers = ["192.0.2.3"]
    monkeypatch.setattr(d.socket, "getaddrinfo", lambda *args: [(0, 0, 0, "", (ip, 0)) for ip in answers])
    value, copy, browse = panel.rows["WIFI"]
    for expected in (True, False, True):
        waits = iter([False, True])
        monkeypatch.setattr(search._stop, "wait", lambda _: next(waits))
        search._resolve("021234567890")
        panel.poll()
        assert ("192.0.2.3" in value.text()) == expected
        assert copy.isEnabled() == browse.isEnabled() == expected
        assert panel.values["LAN"] == (None, "COM")
        answers[:] = ["192.0.2.3", "192.0.2.4"] if expected else ["192.0.2.3"]


@pytest.mark.parametrize("change", ["serial_number", "vid", "pid", "gone", "missing"])
def test_refresh_confirmed_usb_only(window, monkeypatch, change):
    from types import SimpleNamespace
    from flasher import ports

    w, _ = window
    device = SimpleNamespace(device="COM_TEST", description="CH340", manufacturer="test",
                             vid=1, pid=2, serial_number="PRIVATE_SERIAL")
    devices = [device]
    monkeypatch.setattr(ports.serial.tools.list_ports, "comports", lambda: devices)
    monkeypatch.setattr(ui, "list_candidates", ports.list_candidates)
    w.btn_refresh.click()
    install(w)
    original = w.addresses.search
    device.description = "CH340 updated"
    w.btn_refresh.click()
    assert w.addresses.target and w.addresses.search is original
    assert w.progress.value() == 100 and "PRIVATE_SERIAL" not in w.txt_log.toPlainText()
    w.addresses.retry.click()
    assert w.addresses.search is not original and not original._reader.is_alive()
    if change == "gone":
        devices.clear()
    elif change == "missing":
        device.serial_number = None
    else:
        setattr(device, change, "different" if change == "serial_number" else 3)
    w.btn_refresh.click()
    assert w.addresses.target is w.addresses.search is None


def test_refresh_unconfirmed_usb_resets_search(window):
    w, _ = window
    install(w)
    w.btn_refresh.click()
    assert w.addresses.target is w.addresses.search is None
