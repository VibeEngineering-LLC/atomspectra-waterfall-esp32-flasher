"""Минимальный UI AtomSpectra Flasher. Один экран."""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt, QSettings, QSignalBlocker, QThread, Signal, QUrl
from PySide6.QtGui import QCloseEvent, QDesktopServices, QFont
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout,
                               QFileDialog, QLabel, QLineEdit, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton,
                               QVBoxLayout, QWidget)

_PROGRESS_RE = re.compile(r"\((\d{1,3})\s*%\)")

from . import __version__
from .address_panel import AddressPanel
from .discovery import base_mac
from .journal import Journal
from .ports import list_candidates, pick_default
from .esphome_nvs_ui import EsphomeNvsMixin
from .projects import Project, all_projects, RADEX_ERASE_WARNING, W38
from .selection import SelectionError, build_segments, select_assets
from .worker import FlashWorker, RebootWorker
from .updater import (FirmwareRelease, NetworkError, ReleaseFormatError, ReleaseNotFoundError,
                      fetch_releases, fetch_text_asset,
                      get_cached_or_download)


class FetchWorker(QThread):
    """Фоновый поток: GET списка релизов с GitHub API."""
    done = Signal(object)   # list[FirmwareRelease], новые первыми
    error = Signal(str, str)

    def __init__(self, owner_repo: str, asset_name: str, sums_asset: str = "") -> None:
        super().__init__()
        self._owner_repo = owner_repo
        self._asset_name = asset_name
        self._sums_asset = sums_asset
        self.skipped = []

    def run(self) -> None:
        try:
            releases = fetch_releases(self._owner_repo, self._asset_name, self._sums_asset,
                                      cancelled=self.isInterruptionRequested, skipped=self.skipped.append)
            if self.isInterruptionRequested():
                return
            self.done.emit(releases)
        except ReleaseNotFoundError as e:
            self.error.emit(str(e), "missing")
        except ReleaseFormatError as e:
            self.error.emit(str(e), "format")
        except NetworkError as e:
            self.error.emit(str(e), "network")
        except Exception as e:
            self.error.emit(str(e), "format")


class DownloadWorker(QThread, EsphomeNvsMixin):
    log = Signal(str)
    progress = Signal(object, object)
    ready = Signal(object)
    error = Signal(str)

    def _log(self, message):
        self.log.emit(message)

    def __init__(self, project, tag, assets, update, key_asset, wifi, mac):
        super().__init__()
        self.project, self.tag, self.assets = project, tag, assets
        self.update, self.key_asset = update, key_asset
        self.wifi, self.mac = wifi, mac
        self._settings_failed = False

    def run(self):
        import dataclasses
        try:
            paths = []
            for asset in self.assets:
                self.log.emit(f"=== Загрузка {asset.name} ({self.tag}) ===")
                paths.append(get_cached_or_download(
                    self.project.github_repo, self.tag, asset, progress_cb=self.progress.emit))
            segments = build_segments(self.project, tuple(paths), self.update)
            by_path = dict(zip(paths, self.assets, strict=True))
            checked = tuple(dataclasses.replace(s, expected_size=by_path[s.path].size,
                                                 expected_sha256=by_path[s.path].sha256)
                            for s in segments)
            project = dataclasses.replace(self.project, segments=checked)
            if not self.update:
                from .factory import required_bytes
                try:
                    original = paths[0].read_bytes()
                    if project.key == W38:
                        from hashlib import sha256
                        if (original[0x9000:0xf000] != b"\xff" * 0x6000 or
                                sha256(original).hexdigest() != checked[0].expected_sha256):
                            raise ValueError("W38 checksum or NVS")
                    required_bytes(project, original)
                except Exception as exc:
                    raise ValueError("Заводской образ повреждён или несовместим с профилем.") from exc
        except Exception as exc:
            self.wifi = None
            self.error.emit(str(exc))
            return
        key = None
        if self.key_asset is not None:
            try:
                from .esphome_wifi import parse_pref_key
                key = parse_pref_key(fetch_text_asset(self.key_asset))
            except Exception:
                self.log.emit("[wifi] Не удалось загрузить ключ настроек Wi-Fi.")
        try:
            if self.wifi and project.key != W38:
                QSettings("VibeEngineering-LLC", "esp32-flasher").setValue("wifi/last_ssid", self.wifi[0])
            if self.wifi and project.wifi_nvs_offset is not None:
                from .wifi_flash import prepare_wifi_nvs
                prepared = prepare_wifi_nvs(project, *self.wifi, self._log)
                self._settings_failed = prepared is project
                project = prepared
            elif self.wifi and key is None:
                self._settings_failed = True
            elif self.wifi or self.mac:
                project = self._prepare_esphome(project, self.wifi, key, self.mac)
        except (Exception, SystemExit):
            self._settings_failed = True
        finally:
            self.wifi = None
        if self._settings_failed:
            from .wifi_flash import wipe_secret_segments
            from .wifi_nvs import CLEANUP_WARNING
            if not wipe_secret_segments(project.segments):
                self._log(CLEANUP_WARNING)
            self.error.emit("Настройки не подготовлены. Стирание и запись не начинались. "
                            "Проверьте параметры или отключите запись настроек.")
            return
        self.ready.emit(project)


class MainWindow(EsphomeNvsMixin, QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"AtomSpectra Waterfall Flasher {__version__}")
        self.resize(750, 530)
        self._worker: FlashWorker | None = None
        self._journal = Journal()
        self._md5_mismatch = False
        self._reboot_worker: RebootWorker | None = None
        self._active_project: Project | None = None
        self._projects: list[Project] = all_projects()
        self._release: FirmwareRelease | None = None
        self._fetch_worker: FetchWorker | None = None
        self._threads = set()
        self._busy = False
        self._release_key = None
        self._update_mode = False
        cw = QWidget()
        self.setCentralWidget(cw)
        root = QVBoxLayout(cw)
        root.setContentsMargins(18, 14, 18, 16)
        root.setSpacing(8)
        self.setStyleSheet("""
            QMainWindow { background: #f4f6fa; }
            QLabel, QCheckBox { color: #203249; }
            QLabel[heading="true"] { color: #344d6c; font-weight: 600; }
            QCheckBox:disabled, QLabel:disabled { color: #64758b; }
            QComboBox, QLineEdit, QPlainTextEdit, QPushButton {
                background: white; color: #182c44; border: 1px solid #b9c6d6;
                border-radius: 5px; padding: 4px 8px;
            }
            QComboBox, QLineEdit, QPushButton { min-height: 20px; }
            QComboBox:disabled, QLineEdit:disabled, QPushButton:disabled {
                background: #e8edf3; color: #637287; border-color: #d6dfe9;
            }
            QPushButton:hover:enabled { background: #e6effc; }
            QPushButton:focus, QComboBox:focus, QLineEdit:focus { border-color: #1258ad; }
            QPushButton#install { background: #165fbe; color: white; border: 2px solid #165fbe; }
            QPushButton#install:hover { background: #104f9f; }
            QPushButton#install:focus { border-color: #092f62; }
            QPushButton#install:disabled { background: #d8e1ed; color: #52637a; border-color: #d8e1ed; }
            QProgressBar { background: #e4ebf5; color: #183656; text-align: center;
                           min-height: 24px; border-radius: 4px; }
            QProgressBar::chunk { background: #99c9fc; border-radius: 4px; }
        """)
        root.addWidget(self._heading("Прошивка и подключение"))
        self._build_row_project(root)
        self._build_row_firmware(root)
        self._build_row_port(root)
        root.addSpacing(3)
        root.addWidget(self._heading("Параметры установки"))
        self._build_row_erase(root)
        self._build_row_reboot(root)
        self._build_row_wifi(root)
        self._build_row_mac(root)
        self._build_row_install(root)
        self._build_row_progress(root)
        self.addresses = AddressPanel()
        self.addresses.log.connect(self._log_address)
        self.cbo_port.currentIndexChanged.connect(self.addresses.reset)
        root.addWidget(self.addresses)
        self._build_log(root)
        self._refresh_ports(initial=True)
        self._on_project_changed(0)

    @staticmethod
    def _heading(text):
        label = QLabel(text)
        label.setProperty("heading", True)
        return label

    @staticmethod
    def _field_row(root, text):
        row = QHBoxLayout()
        label = QLabel(text)
        label.setMinimumWidth(label.fontMetrics().horizontalAdvance("COM-порт:") + 6)
        row.addWidget(label)
        root.addLayout(row)
        return row

    def _build_row_project(self, root: QVBoxLayout) -> None:
        row = self._field_row(root, "Проект:")
        self.cbo_project = QComboBox()
        for p in self._projects:
            self.cbo_project.addItem(p.title, p)
        self.cbo_project.currentIndexChanged.connect(self._on_project_changed)
        row.addWidget(self.cbo_project, 1)

    def _build_row_firmware(self, root: QVBoxLayout) -> None:
        row = self._field_row(root, "Версия:")
        self.cbo_version = QComboBox()
        self.cbo_version.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cbo_version.setEnabled(False)
        self.cbo_version.currentIndexChanged.connect(self._on_version_changed)
        row.addWidget(self.cbo_version, 1)
        self.chk_prerelease = QCheckBox("Показывать пререлизы")
        self.chk_prerelease.toggled.connect(self._show_versions)
        row.addWidget(self.chk_prerelease)
        self.lbl_firmware = QLabel("загрузка...")
        row.addWidget(self.lbl_firmware)
        self.btn_retry = QPushButton("Повторить")
        self.btn_retry.setToolTip("Загрузить список версий с GitHub ещё раз")
        self.btn_retry.clicked.connect(self._load_versions)
        self.btn_retry.hide()
        row.addWidget(self.btn_retry)

    def _build_row_port(self, root: QVBoxLayout) -> None:
        row = self._field_row(root, "COM-порт:")
        self.cbo_port = QComboBox()
        self.cbo_port.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cbo_port.setPlaceholderText("Нет доступных портов")
        self.cbo_port.currentIndexChanged.connect(lambda _: self._refresh_install())
        row.addWidget(self.cbo_port, 1)
        row.addWidget(QLabel("Скорость, бод:"))
        self.cbo_baud = QComboBox()
        for baud in (921600, 460800, 230400, 115200):
            self.cbo_baud.addItem(str(baud), baud)
        row.addWidget(self.cbo_baud)
        btn = self.btn_refresh = QPushButton("Обновить порты")
        btn.clicked.connect(self._refresh_ports)
        row.addWidget(btn)

    def _build_row_erase(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        self.chk_erase = QCheckBox(
            "Полный сброс (стереть все данные)")
        self.chk_erase.setToolTip("Стираются и настройки Wi-Fi. Займёт ещё около 30–60 с.")
        self.chk_erase.setChecked(False)
        row.addWidget(self.chk_erase)
        # #RADEX-186 шаг Б: обновление БЕЗ потери настроек. Полный образ идёт
        # на 0x0 сплошняком и накрывает раздел nvs — плата после него просит
        # заново выбрать сеть и прибор (W-065). Для проектов, у которых в
        # релизе есть отдельный файл приложения, здесь появляется выбор.
        self.chk_update = QCheckBox(
            "Обновить с сохранением настроек")
        self.chk_update.setChecked(False)
        self._leaving_update = False
        self.chk_update.toggled.connect(self._track_update)
        self.chk_erase.toggled.connect(lambda on: on and self.chk_update.setChecked(False))
        self.chk_update.toggled.connect(lambda on: on and self.chk_erase.setChecked(False))
        self.chk_update.toggled.connect(self._refresh_install)
        self.chk_update.setVisible(False)
        row.addWidget(self.chk_update)
        row.addStretch(1)
        root.addLayout(row)

    def _track_update(self, checked):
        self._leaving_update = not checked
        self.row_wifi.setEnabled(not checked and not self._busy)

    def _build_row_reboot(self, root: QVBoxLayout) -> None:
        # Опциональный шаг для проектов с pre_flash_http_reboot=True
        # (сейчас — только atomspectra-waterfall-esp32). Скрыт по умолчанию,
        # показывается в _on_project_changed.
        self.row_reboot = QWidget()
        row = QHBoxLayout(self.row_reboot)
        row.setContentsMargins(0, 0, 0, 0)
        self.chk_net_reboot = QCheckBox(
            "Перезагрузить плату по сети перед прошивкой "
            "(сохранить открытый сегмент)")
        row.addWidget(self.chk_net_reboot)
        row.addWidget(QLabel("IP платы:"))
        self.txt_ip = QLineEdit()
        self.txt_ip.setPlaceholderText("192.168.x.x")
        self.txt_ip.setMaximumWidth(140)
        settings = QSettings("VibeEngineering-LLC", "esp32-flasher")
        last_ip = settings.value("atomspectra/last_ip", "", type=str)
        if last_ip:
            self.txt_ip.setText(last_ip)
        self.chk_net_reboot.setChecked(bool(self.txt_ip.text().strip()))
        row.addWidget(self.txt_ip)
        row.addStretch(1)
        root.addWidget(self.row_reboot)
        self.row_reboot.setVisible(False)

    def _build_row_wifi(self, root: QVBoxLayout) -> None:
        # Строка ввода Wi-Fi сети для записи в плату
        self.row_wifi = QWidget()
        row = QHBoxLayout(self.row_wifi)
        row.setContentsMargins(0, 0, 0, 0)
        self.chk_wifi = QCheckBox("Записать Wi-Fi в плату")
        self.chk_wifi.setChecked(True)
        self._wifi_requested = True
        self.chk_wifi.toggled.connect(self._remember_wifi_choice)
        row.addWidget(self.chk_wifi)
        row.addWidget(QLabel("Сеть:"))
        self.txt_wifi_ssid = QLineEdit()
        self.txt_wifi_ssid.setPlaceholderText("имя сети Wi-Fi")
        self.txt_wifi_ssid.setMaximumWidth(200)
        settings = QSettings("VibeEngineering-LLC", "esp32-flasher")
        last_ssid = settings.value("wifi/last_ssid", "", type=str)
        if last_ssid:
            self.txt_wifi_ssid.setText(last_ssid)
        row.addWidget(self.txt_wifi_ssid)
        row.addWidget(QLabel("Пароль:"))
        self.txt_wifi_pass = QLineEdit()
        self.txt_wifi_pass.setPlaceholderText("пароль")
        self.txt_wifi_pass.setMaximumWidth(200)
        self.txt_wifi_pass.setEchoMode(QLineEdit.EchoMode.Password)
        row.addWidget(self.txt_wifi_pass)
        root.addWidget(self.row_wifi)
        self.row_wifi.setVisible(False)
        self.lbl_wifi_hint = QLabel("")
        self.lbl_wifi_hint.setWordWrap(True)
        self.lbl_wifi_hint.setStyleSheet("color: #a15c00;")
        self.lbl_wifi_hint.setVisible(False)
        root.addWidget(self.lbl_wifi_hint)

    def _build_row_mac(self, root: QVBoxLayout) -> None:
        # MAC BLE-прибора для записи в NVS (только проекты с supports_esphome_mac)
        self.row_mac = QWidget()
        row = QHBoxLayout(self.row_mac)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("MAC прибора (AA:BB:CC:DD:EE:FF):"))
        self.txt_mac = QLineEdit()
        self.txt_mac.setPlaceholderText("AA:BB:CC:DD:EE:FF")
        self.txt_mac.setMaximumWidth(200)
        row.addWidget(self.txt_mac)
        hint = QLabel("необязательно: можно задать позже в Web UI платы")
        hint.setStyleSheet("color: #666666;")
        row.addWidget(hint)
        row.addStretch(1)
        root.addWidget(self.row_mac)
        self.row_mac.setVisible(False)

    def _esphome_key_asset(self, prj: Project) -> object | None:
        if not prj.supports_esphome_wifi or self._release is None:
            return None
        return next((a for a in self._release.assets
                     if a.name == prj.esphome_wifi_key_asset), None)

    def _remember_wifi_choice(self, checked: bool) -> None:
        self._wifi_requested = checked

    def _show_wifi_choice(self, available: bool) -> None:
        previous = self.chk_wifi.blockSignals(True)
        self.chk_wifi.setChecked(available and self._wifi_requested)
        self.chk_wifi.blockSignals(previous)

    def _refresh_wifi_availability(self) -> None:
        prj: Project | None = self.cbo_project.currentData()
        if prj is None or not prj.supports_esphome_wifi:
            return
        have = self._esphome_key_asset(prj) is not None
        self._show_wifi_choice(have)
        for w in (self.chk_wifi, self.txt_wifi_ssid, self.txt_wifi_pass):
            w.setEnabled(have)
        show = (not have) and self._release is not None
        hint = ("В этой версии прошивки запись Wi-Fi недоступна (нет файла ключа в релизе). "
                "Прошивка будет работать: плата поднимет свою точку доступа для настройки с телефона.")
        self.lbl_wifi_hint.setText(hint if show else "")
        self.lbl_wifi_hint.setVisible(show)

    def _build_row_install(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        self.btn_install = QPushButton("Установить")
        self.btn_install.setObjectName("install")
        self.btn_install.setMinimumHeight(44)
        f = QFont()
        f.setBold(True)
        f.setPointSize(11)
        self.btn_install.setFont(f)
        self.btn_install.clicked.connect(self._on_install)
        row.addWidget(self.btn_install, 1)
        self.btn_log = QPushButton("Открыть журнал")
        self.btn_log.setEnabled(False)
        self.btn_log.clicked.connect(self._open_log)
        root.addLayout(row)

    def _build_row_progress(self, root: QVBoxLayout) -> None:
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.progress.setFormat("Загрузка версий…")
        root.addWidget(self.progress)

    def _build_log(self, root: QVBoxLayout) -> None:
        header = QHBoxLayout()
        header.addWidget(self._heading("Журнал"), 1)
        header.addWidget(self.btn_log)
        self.btn_save_log = QPushButton("Сохранить как…")
        self.btn_save_log.clicked.connect(self._save_log_as)
        header.addWidget(self.btn_save_log)
        root.addLayout(header)
        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.textChanged.connect(self._refresh_save_log)
        self._refresh_save_log()
        # Файл может отказать на последней строке. В окне нужна вся попытка.
        self.txt_log.setMaximumBlockCount(0)
        mono = QFont("Consolas", 9)
        mono.setStyleHint(QFont.Monospace)
        self.txt_log.setFont(mono)
        root.addWidget(self.txt_log, 1)

    def _refresh_save_log(self):
        self.btn_save_log.setEnabled(not self._busy and not self.txt_log.document().isEmpty())

    def _save_log_as(self):
        text = self.txt_log.toPlainText()
        if self._busy or not text:
            return
        name, _ = QFileDialog.getSaveFileName(self, "Сохранить журнал", "AtomSpectra.log",
                                              "Журнал (*.log)")
        if not name:
            return
        target = Path(name)
        try:
            if not target.suffix:
                target = target.with_suffix(".log")
            with target.open("xb") as output:
                output.write(text.encode("utf-8"))
        except FileExistsError:
            QMessageBox.warning(self, "Журнал", "Файл уже существует. Выберите другое имя для журнала.")
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, "Журнал", f"Не удалось сохранить журнал.\n{exc}")

    def _open_log(self) -> None:
        path = self._journal.path
        if not path or not path.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.warning(self, "Журнал", f"Не удалось открыть файл {path}.\n"
                                "Скопируйте текст из нижнего поля (Ctrl+A, Ctrl+C).")

    def _finish_log(self) -> str:
        self._journal.close()
        if self._journal.failed:
            self.btn_log.setEnabled(False)
            self.txt_log.appendPlainText("Журнал сохранён не полностью. Скопируйте текст из окна.")
            return "Скопируйте журнал из нижнего поля (Ctrl+A, Ctrl+C)."
        return f"Нажмите «Открыть журнал».\n{self._journal.path}"

    def _redact(self, s: str) -> str:
        password = self.txt_wifi_pass.text()
        return s.replace(password, "[скрыто]") if password else s

    def _log(self, s: str) -> None:
        if s.startswith("[cleanup]"):
            self._cleanup_warning = s
        if s.startswith("[ОШИБКА esptool]") and "MD5 of file does not match data in flash!" in s:
            self._md5_mismatch = True
        s = self._redact(s)
        self.txt_log.appendPlainText(s)
        self._journal.append(s)
        m = _PROGRESS_RE.search(s)
        if m:
            v = int(m.group(1))
            if 0 <= v <= 100:
                self.progress.setValue(v)
                self.progress.setFormat(f"{v}%")

    def _log_address(self, message):
        line = self._redact(f"[IP] {message}")
        self.txt_log.appendPlainText(line)
        if not self._journal.failed:
            self._journal.append_result(line)
            if self._journal.failed:
                self._finish_log()

    def _refresh_ports(self, *, initial: bool = False) -> None:
        items = list_candidates()
        selected = pick_default(items) if initial else self.cbo_port.currentData()
        with QSignalBlocker(self.cbo_port):
            self.cbo_port.clear()
            index = -1
            for pi in items:
                if pi.is_blacklisted:
                    continue
                if selected and pi.device == selected.device:
                    index = self.cbo_port.count()
                self.cbo_port.addItem(pi.display, pi)
            self.cbo_port.setPlaceholderText("Выберите COM-порт" if self.cbo_port.count()
                                             else "Нет доступных портов")
            self.cbo_port.setCurrentIndex(index)
        self.btn_refresh.setToolTip(f"Показано портов {self.cbo_port.count()} из {len(items)}")
        current = self.cbo_port.currentData()
        if not (self.addresses.target and current and selected
                and self.addresses.target[0] == current.device == selected.device
                and current.usb_identity and current.usb_identity == selected.usb_identity
                and sum(item.usb_identity == current.usb_identity for item in items) == 1):
            self.addresses.reset()
        self._refresh_install(preserve_result=self.addresses.target is not None)

    def _start_thread(self, thread):
        # Qt может доставить результат до полного завершения run().
        self._threads.add(thread)
        thread.finished.connect(self._thread_finished)
        thread.start()

    def _thread_finished(self):
        thread = self.sender()
        if thread in self._threads:
            thread.wait()
            self._threads.remove(thread)
            if thread is self._fetch_worker:
                self._fetch_worker = None
            thread.deleteLater()

    def _on_project_changed(self, _index: int = 0) -> None:
        self.addresses.reset()
        prj: Project | None = self.cbo_project.currentData()
        if prj is None:
            return
        self._release = None
        self._releases: list[FirmwareRelease] = []
        self._partial_list = False
        self._release_key = None
        if self._fetch_worker is not None:
            self._fetch_worker.requestInterruption()
        self._fetch_worker = None
        self.chk_update.setChecked(False)
        self.chk_erase.setChecked(prj.key == W38)
        self.chk_erase.setEnabled(prj.key != W38)
        self.cbo_version.blockSignals(True)
        self.cbo_version.clear()
        self.cbo_version.blockSignals(False)
        self.cbo_version.setEnabled(False)
        self.btn_install.setEnabled(False)
        self.btn_install.setToolTip("")
        self.row_reboot.setVisible(bool(prj.pre_flash_http_reboot))
        self.row_wifi.setVisible(
            prj.wifi_nvs_offset is not None or prj.supports_esphome_wifi)
        self.row_mac.setVisible(prj.supports_esphome_mac)
        # Возврат полей в рабочее состояние (после ESPHome-проекта без ключа);
        # для ESPHome доступность решит _refresh_wifi_availability по релизу.
        for w in (self.chk_wifi, self.txt_wifi_ssid, self.txt_wifi_pass):
            w.setEnabled(True)
        self.lbl_wifi_hint.setText("")
        self.lbl_wifi_hint.setVisible(False)
        if prj.supports_esphome_wifi:
            self._refresh_wifi_availability()
        else:
            self._show_wifi_choice(True)
        # #RADEX-186 шаг Б: режим обновления есть только у проектов с отдельным
        # файлом приложения в релизе; у ESPHome-прошивок его нет.
        self.chk_update.setVisible(prj.supports_update)
        if not prj.supports_update:
            self.chk_update.setChecked(False)
        self._load_versions()

    def _load_versions(self):
        prj = self.cbo_project.currentData()
        if self._busy or not prj:
            return
        self.btn_retry.hide()
        self.progress.setValue(0)
        self.progress.setFormat("Загрузка версий…")
        if not prj.github_repo:
            self.lbl_firmware.setText("-")
            self.progress.setFormat("Нет источника прошивок")
            return
        self.lbl_firmware.setText("загрузка...")
        self._fetch_worker = FetchWorker(prj.github_repo, prj.factory_asset_name,
                                    prj.sums_asset_name)
        self._fetch_worker.project_key = prj.key
        self._fetch_worker.done.connect(self._on_fetch_done)
        self.lbl_firmware.setToolTip("")
        self._fetch_worker.error.connect(self._on_fetch_error)
        self._start_thread(self._fetch_worker)

    def _current_fetch(self):
        worker = self.sender()
        return worker is None or (worker is self._fetch_worker and
                                  worker.project_key == self.cbo_project.currentData().key)

    def _on_fetch_done(self, releases: object) -> None:
        if not self._current_fetch():
            return
        releases_list: list[FirmwareRelease] = releases  # type: ignore[assignment]
        if self.cbo_project.currentData().key == "radon-gateway":
            # v0.1.1 с тем же именем файла предназначен для XIAO ESP32-C3.
            releases_list = [r for r in releases_list if r.tag == "v0.1.0"]
        if not releases_list:
            self._on_fetch_error("пустой список релизов", "missing")
            return
        self._releases = releases_list
        self._partial_list = bool(self._fetch_worker and self._fetch_worker.skipped)
        self._release_key = self.cbo_project.currentData().key
        self._show_versions()

    def _show_versions(self) -> None:
        if self._busy or not self._releases:
            return
        self.addresses.reset()
        visible = [r for r in self._releases if self.chk_prerelease.isChecked() or not r.prerelease]
        self.cbo_version.blockSignals(True)
        self.cbo_version.clear()
        for i, rel in enumerate(visible):
            label = rel.tag + (" (пререлиз)" if rel.prerelease else "")
            if i == 0 and not self._partial_list:
                label += " (последняя доступная)"
            self.cbo_version.addItem(label, rel)
        if visible:
            self.cbo_version.setCurrentIndex(visible.index(self._release) if self._release in visible else 0)
        self.cbo_version.blockSignals(False)
        self.cbo_version.setEnabled(bool(visible))
        self._release = self.cbo_version.currentData()
        self._refresh_wifi_availability()
        if not visible:
            summary = "Только пререлизы"
            if self._partial_list:
                summary += " (список неполный)"
            self.lbl_firmware.setText(summary)
            self.lbl_firmware.setToolTip("Включите «Показывать пререлизы».")
            self.progress.setFormat("Чтобы выбрать версию, включите «Показывать пререлизы»")
            self.btn_install.setToolTip("")
        self._refresh_install()

    def _refresh_install(self, *, preserve_result=False):
        if self._busy or self._release is None:
            self.btn_install.setEnabled(False)
            return
        project = self.cbo_project.currentData()
        if not project or project.key != self._release_key:
            self.btn_install.setEnabled(False)
            return
        reason = ""
        try:
            select_assets(project, self._release, self.chk_update.isChecked())
        except SelectionError as exc:
            reason = str(exc)
        if not self.cbo_port.count():
            reason_port = "Подключите плату и нажмите «Обновить порты»"
        elif self.cbo_port.currentData() is None:
            reason_port = "Выберите COM-порт подключённой платы"
        else:
            reason_port = ""
        if not preserve_result:
            self.progress.setValue(0)
            self.progress.setFormat(reason_port or reason or "Можно установить прошивку")
        self.btn_install.setToolTip(reason_port or reason)
        self.btn_install.setEnabled(not reason and not reason_port)
        summary = "Неполный комплект" if reason else f"релизов: {self.cbo_version.count()}"
        if self._partial_list:
            summary += " (список неполный)"
            reason = (reason + " Не удалось получить часть контрольных сумм.").strip()
        self.lbl_firmware.setText(summary)
        self.lbl_firmware.setToolTip(reason)

    def _on_version_changed(self, _index: int = 0) -> None:
        self.addresses.reset()
        rel = self.cbo_version.currentData()
        if rel is not None:
            self._release = rel
            self._refresh_wifi_availability()
            self._refresh_install()

    def _on_fetch_error(self, msg: str, kind: str) -> None:
        if not self._current_fetch():
            return
        self.addresses.reset()
        self._release_key = None
        self._release = None
        self._releases = []
        self._partial_list = False
        self.cbo_version.clear()
        self.cbo_version.setEnabled(False)
        self.btn_install.setToolTip("")
        self._refresh_wifi_availability()
        title, hint = {
            "missing": ("Нет подходящего выпуска", "Проверьте проект и наличие файлов и контрольных сумм в выпуске."),
            "format": ("Ошибка данных", "Не удалось прочитать данные выпуска GitHub."),
            "network": ("Ошибка доступа к GitHub", "Проверьте подключение и доступ к GitHub."),
        }[kind]
        self.lbl_firmware.setText(title)
        self.progress.setFormat(title)
        self.btn_retry.show()
        self.lbl_firmware.setToolTip(self._redact(msg))
        if not self._busy:
            journal = Journal()
            journal.begin(prefix="fetch")
            lines = [
                f"AtomSpectra Waterfall Flasher {__version__}",
                f"Проект: {self.cbo_project.currentData().title}",
                self._redact(f"[fetch] {title}: {msg}"),
            ]
            for line in lines:
                journal.append(line)
            journal.close()
            if not self._journal.failed:
                self._journal = journal
                self.txt_log.setPlainText("\n".join(lines))
                hint += "\n\n" + self._finish_log()
                self.btn_log.setEnabled(not journal.failed)
                self.btn_log.setToolTip(str(journal.path or ""))
            elif not journal.failed:
                hint += f"\n\nОшибка записана в {journal.path}"
            else:
                hint += "\n\nЗапись журнала недоступна. В окне остался текст предыдущей попытки."
        self.btn_install.setEnabled(False)
        QMessageBox.critical(self, title, hint)

    def _on_install(self) -> None:
        if self._busy:
            return
        if self.chk_update.isChecked() and self.chk_erase.isChecked():
            QMessageBox.warning(self, "Установка", "Выберите один режим записи.")
            return
        self.btn_install.setEnabled(False)
        pi = self.cbo_port.currentData()
        prj: Project | None = self.cbo_project.currentData()
        if pi is None or prj is None:
            self.btn_install.setEnabled(True)
            QMessageBox.warning(self, "Установка", "Выбери проект и COM-порт.")
            return
        if pi.is_blacklisted:
            self.btn_install.setEnabled(True)
            QMessageBox.critical(self, "Установка",
                                 f"Порт {pi.device} — не ESP-устройство. Отказ.")
            return
        if not pi.is_esp_likely:
            r = QMessageBox.question(self, "Установка",
                                     f"Порт {pi.device} не похож на ESP.\n"
                                     "Всё равно прошить?", QMessageBox.Yes | QMessageBox.No,
                                     QMessageBox.No)
            if r != QMessageBox.Yes:
                self.btn_install.setEnabled(True)
                return
        if (self._release is None or self._release_key != prj.key
                or self._release != self.cbo_version.currentData()):
            self.btn_install.setEnabled(True)
            QMessageBox.critical(self, "Установка",
                                 "Прошивка не загружена. Проверьте соединение.")
            return
        if prj.supports_esphome_mac and self.txt_mac.text().strip():
            from .esphome_wifi import parse_mac
            try:
                parse_mac(self.txt_mac.text())
            except Exception as e:
                self.btn_install.setEnabled(True)
                QMessageBox.warning(self, "Установка", f"MAC прибора: {e}")
                return
        # #RADEX-186 шаг Б: что шьём — полный образ или только приложение.
        # Взаимоисключающе с «Полным сбросом»: тот стирает флеш целиком, и
        # сохранять настройки после него нечего.
        want_update = (prj.supports_update and self.chk_update.isChecked()
                       and not self.chk_erase.isChecked())
        try:
            assets = select_assets(prj, self._release, want_update)
        except SelectionError as e:
            self._refresh_install()
            QMessageBox.critical(self, "Установка", str(e))
            return
        # erase_flash стирает весь чип, включая разделы данных - только после явного «да».
        erase = self.chk_erase.isChecked()
        if prj.key == W38 and (not erase or self.chk_update.isChecked()):
            self._refresh_install()
            QMessageBox.warning(self, "W38", "Требуется полный сброс с подтверждением.")
            return
        warning = (prj.erase_warning or RADEX_ERASE_WARNING) if erase else prj.factory_warning
        wifi = mac = False
        ssid = ""
        if not want_update:
            from .nvs_warnings import nvs_warning_lines, needs_empty_password_confirm
            ssid = self.txt_wifi_ssid.text()
            if prj.key != W38:
                ssid = ssid.strip()
            wants_wifi = (prj.supports_esphome_wifi or prj.wifi_nvs_offset is not None) and self.chk_wifi.isChecked()
            if wants_wifi and self.txt_wifi_pass.text() and not ssid:
                self._refresh_install()
                QMessageBox.warning(self, "Wi-Fi", "Введите имя сети или отключите запись Wi-Fi.")
                return
            wifi = wants_wifi and bool(ssid)
            if prj.key == W38 and wants_wifi:
                from .w38 import validate_wifi
                try:
                    validate_wifi(ssid, self.txt_wifi_pass.text())
                except ValueError as exc:
                    self._refresh_install()
                    QMessageBox.warning(self, "Wi-Fi", str(exc))
                    return
            mac = prj.supports_esphome_mac and bool(self.txt_mac.text().strip())
            notices = []
            if self._leaving_update and not erase:
                notices.append("Режим сохранения настроек выключен. Будет записан заводской "
                               "образ. Прежние настройки могут быть потеряны.")
            covers_settings = ((prj.supports_esphome_wifi or prj.supports_esphome_mac)
                               and assets[0].size > prj.esphome_nvs_offset)
            if covers_settings and (wifi or mac):
                self._refresh_install()
                QMessageBox.warning(self, "Установка", "Образ занимает раздел настроек. "
                                    "Отключите запись Wi-Fi и очистите поле MAC или выберите другой выпуск.")
                return
            if covers_settings:
                notices.append("Заводской образ затрагивает раздел настроек ESPHome. "
                               "Сеть, адрес прибора и другие настройки могут быть потеряны.")
            if (prj.supports_esphome_wifi and wifi) or mac:
                notices.extend(line.removeprefix("[nvs] ") for line in nvs_warning_lines(wifi, mac))
            if (needs_empty_password_confirm(ssid, self.txt_wifi_pass.text(), wifi)
                    or (prj.key == W38 and wifi and not self.txt_wifi_pass.text())):
                notices.append("Пароль Wi-Fi пуст. Продолжайте только для открытой сети.")
            if notices:
                warning = "\n\n".join(notices + [warning or "Продолжить?"])
        if not want_update and warning:
            title = "Полный сброс" if erase else "Установка полного образа"
            if erase:
                warning = f"Проект: {prj.title}\nПорт: {pi.device}\n\n{warning}"
            r = QMessageBox.question(self, title, warning,
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                self.btn_install.setEnabled(True)
                return
        self._leaving_update = False
        self._update_mode = want_update
        wifi_data = (ssid, self.txt_wifi_pass.text()) if not want_update and wifi else None
        mac_data = self.txt_mac.text().strip() if not want_update and mac else ""
        self._start_flash(prj, pi.device, assets, wifi_data, mac_data)

    def _start_flash(self, prj: Project, port: str, assets: tuple, wifi_data, mac_data) -> None:
        if not self.addresses.reset():
            self._refresh_install(preserve_result=True)
            QMessageBox.warning(self, "COM", "Порт освобождается. Повторите установку позже.")
            return
        self._busy = True
        self._cleanup_warning = ""
        self._erase_started = False
        self._erased = False
        self.progress.setRange(0, 100)
        self.btn_refresh.setEnabled(False)
        self.row_mac.setEnabled(False)
        self.txt_log.clear()
        self._journal.begin()
        self._md5_mismatch = False
        self.btn_log.setEnabled(False)
        self.btn_log.setToolTip("")
        self.cbo_baud.setEnabled(False)
        self.row_wifi.setEnabled(False)
        self._log(f"AtomSpectra Waterfall Flasher {__version__} • {self.cbo_baud.currentData()} бод")
        self.cbo_project.setEnabled(False)
        self.chk_prerelease.setEnabled(False)
        self.cbo_version.setEnabled(False)
        self.cbo_port.setEnabled(False)
        self.chk_erase.setEnabled(False)
        self.chk_update.setEnabled(False)
        self.row_reboot.setEnabled(False)
        self.progress.setValue(0)
        self.progress.setFormat("прошивка…")
        erase = self.chk_erase.isChecked()
        mode = "полный сброс + прошивка" if erase else (
            "обновление" if self._update_mode else "установка полного образа")
        self._log(f"=== {mode.capitalize()} «{prj.title}» на {port} ===")
        self.progress.setFormat("загрузка прошивки...")
        self._target = (port, erase)
        key_asset = (self._esphome_key_asset(prj)
                     if not self._update_mode and self.chk_wifi.isChecked()
                     and self.txt_wifi_ssid.text().strip() else None)
        job = DownloadWorker(prj, self._release.tag, assets, self._update_mode, key_asset,
                             wifi_data, mac_data)
        job.log.connect(self._log)
        job.progress.connect(self._on_download_progress)
        job.ready.connect(self._download_ready)
        job.error.connect(self._prepare_error)
        self._start_thread(job)

    def _prepare_error(self, message):
        if self._cleanup_warning:
            message += "\n" + self._cleanup_warning
        self._log(f"[подготовка] ошибка: {message}")
        self.progress.setFormat("ошибка подготовки")
        hint = self._finish_log()
        self._restore_controls()
        QMessageBox.critical(self, "Установка", f"Не удалось подготовить прошивку.\n{self._redact(message)}\n\n{hint}")

    def _download_ready(self, project):
        self._active_project = project
        self._maybe_network_reboot(self._active_project, *self._target)

    def _maybe_network_reboot(self, prj: Project, port: str, erase: bool) -> None:
        ip = self.txt_ip.text().strip() if prj.pre_flash_http_reboot else ""
        do_reboot = (prj.pre_flash_http_reboot
                     and self.chk_net_reboot.isChecked() and bool(ip))
        if not do_reboot:
            self._launch_flash_worker(prj, port, erase)
            return
        settings = QSettings("VibeEngineering-LLC", "esp32-flasher")
        settings.setValue("atomspectra/last_ip", ip)
        self.progress.setRange(0, 0)
        self.progress.setFormat("сетевой ребут платы...")
        self._log(f"=== Сетевой ребут платы {ip} перед прошивкой ===")
        self._reboot_worker = RebootWorker(ip)
        self._reboot_worker.log.connect(self._log)
        self._reboot_worker.done.connect(self._on_reboot_done)
        self._start_thread(self._reboot_worker)

    def _on_download_progress(self, done: int, total: int) -> None:
        if total > 0:
            pct = int(done * 100 / total)
            self.progress.setValue(pct)
            self.progress.setFormat(f"загрузка {pct}%")

    def _on_phase(self, kind: str) -> None:
        if kind == "erase":
            self._erase_started = True
            self.progress.setRange(0, 0)
            self.progress.setFormat("стирание…")
        elif kind == "erased":
            self._erased = True
        elif kind == "write":
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.progress.setFormat("прошивка…")

    def _on_reboot_done(self, ok: bool) -> None:
        self._reboot_worker = None
        self.progress.setRange(0, 100)
        self._launch_flash_worker(self._active_project, *self._target)

    def _launch_flash_worker(self, prj: Project, port: str, erase: bool) -> None:
        self.progress.setValue(0)
        self.progress.setFormat("прошивка...")
        self._worker = FlashWorker(prj, port, baud=self.cbo_baud.currentData(), erase_first=erase)
        self._flash_macs = set()
        self._worker.log.connect(self._flash_log)
        self._worker.phase.connect(self._on_phase)
        self._worker.done.connect(self._on_done)
        self._start_thread(self._worker)

    def _flash_log(self, line):
        if self.sender() is self._worker:
            if mac := base_mac(line):
                self._flash_macs.add(mac)
            self._log(line)

    def _after_success(self):
        hint = self._finish_log()
        self._restore_controls()
        selected = self.cbo_port.currentData()
        if (selected and selected.device == self._target[0]
                and self.cbo_project.currentData().key == self._active_project.key):
            mac = next(iter(self._flash_macs)) if len(self._flash_macs) == 1 else None
            self.addresses.target = selected.device, mac, self._active_project.key
            self.addresses.start()
        return hint

    def _restore_controls(self) -> None:
        self._busy = False
        self.btn_refresh.setEnabled(True)
        self._refresh_save_log()
        self.row_mac.setEnabled(True)
        self.cbo_baud.setEnabled(True)
        self.row_wifi.setEnabled(not self.chk_update.isChecked())
        self.btn_log.setEnabled(self._journal.path is not None and not self._journal.failed)
        self.btn_log.setToolTip(str(self._journal.path or ""))
        self.cbo_project.setEnabled(True)
        self.chk_prerelease.setEnabled(True)
        self.cbo_version.setEnabled(self.cbo_version.count() > 0)
        self._refresh_install(preserve_result=True)
        self.cbo_port.setEnabled(True)
        self.chk_erase.setEnabled(self.cbo_project.currentData().key != W38)
        self.chk_update.setEnabled(True)
        self.row_reboot.setEnabled(True)

    def _on_done(self, ok: bool) -> None:
        self._worker = None
        self.progress.setRange(0, 100)
        if ok:
            self.progress.setValue(100)
            self.progress.setFormat("готово")
            self._log("=== Готово. Плата прошита. ===")
            if self._update_mode or self._cleanup_warning:
                note = ("Обновление завершено. Новые параметры сети не записывались."
                        if self._update_mode else "")
                if self._cleanup_warning:
                    note = (note + "\n" + self._cleanup_warning).strip()
                self._log(note)
                hint = self._after_success()
                show = QMessageBox.warning if self._cleanup_warning else QMessageBox.information
                show(self, "Установка", f"Плата прошита.\n{note}\n\n{hint}")
                return
            steps = (self._active_project.next_steps or "").strip()
            if steps:
                self._log("")
                for line in steps.splitlines():
                    self._log(line)
            body = "Плата прошита.\n\n" + (steps if steps else "")
            hint = self._after_success()
            if self._journal.failed:
                body += "\n\n" + hint
            QMessageBox.information(self, "Установка", body.rstrip())
        else:
            self.progress.setValue(0)
            self.progress.setFormat("ошибка")
            message = "Ошибка при прошивке."
            if self._md5_mismatch:
                message = ("Проверка MD5 не пройдена. Данные во флеш-памяти отличаются "
                           "от отправленных. Установка не подтверждена.\n"
                           "Проверьте питание и USB-кабель.")
                if self.cbo_baud.currentData() > 115200:
                    message += " При повторной попытке выберите меньшую скорость."
                if not self._erase_started:
                    message += "\nПолный сброс сотрёт настройки платы."
            if self._erased:
                message += ("\nПамять уже стёрта. Прошивальщик не может восстановить прежние данные. "
                            "Повторите установку полного образа.")
            elif self._erase_started:
                message += ("\nРезультат стирания неизвестен. Память могла быть стёрта частично "
                            "или полностью. Проверьте подключение и повторите установку полного образа.")
            if self._cleanup_warning:
                message += "\n" + self._cleanup_warning
            self._log(message)
            hint = self._finish_log()
            self._restore_controls()
            QMessageBox.critical(self, "Установка", f"{message}\n\n{hint}")

    def closeEvent(self, e: QCloseEvent) -> None:
        if self._busy or any(t.isRunning() for t in self._threads):
            e.ignore()
            self.statusBar().showMessage("Дождитесь завершения операции перед выходом.", 5000)
            return
        if not self.addresses.reset():
            e.ignore()
            self.statusBar().showMessage("Порт освобождается. Повторите выход.", 3000)
            return
        super().closeEvent(e)

