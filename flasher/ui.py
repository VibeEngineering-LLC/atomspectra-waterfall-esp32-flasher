"""Минимальный UI AtomSpectra Flasher. Один экран."""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, QSettings, QThread, Signal
from PySide6.QtGui import QCloseEvent, QFont
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QHBoxLayout,
                               QLabel, QLineEdit, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton,
                               QVBoxLayout, QWidget)

_PROGRESS_RE = re.compile(r"\((\d{1,3})\s*%\)")

from . import __version__
from .ports import list_candidates, pick_default
from .esphome_nvs_ui import EsphomeNvsMixin
from .projects import Project, all_projects
from .selection import SelectionError, build_segments, select_assets
from .worker import FlashWorker, RebootWorker
from .updater import (FirmwareRelease, NetworkError, ReleaseNotFoundError,
                      fetch_releases, fetch_text_asset,
                      get_cached_or_download)


class FetchWorker(QThread):
    """Фоновый поток: GET списка релизов с GitHub API."""
    done = Signal(object)   # list[FirmwareRelease], новые первыми
    error = Signal(str)

    def __init__(self, owner_repo: str, asset_name: str, sums_asset: str = "") -> None:
        super().__init__()
        self._owner_repo = owner_repo
        self._asset_name = asset_name
        self._sums_asset = sums_asset

    def run(self) -> None:
        try:
            releases = fetch_releases(self._owner_repo, self._asset_name, self._sums_asset)
            self.done.emit(releases)
        except (NetworkError, ReleaseNotFoundError) as e:
            self.error.emit(str(e))


class MainWindow(EsphomeNvsMixin, QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"AtomSpectra Waterfall Flasher {__version__}")
        self.resize(720, 460)
        self._worker: FlashWorker | None = None
        self._reboot_worker: RebootWorker | None = None
        self._active_project: Project | None = None
        self._projects: list[Project] = all_projects()
        self._release: FirmwareRelease | None = None
        self._fetch_worker: FetchWorker | None = None
        cw = QWidget()
        self.setCentralWidget(cw)
        root = QVBoxLayout(cw)
        self._build_row_project(root)
        self._build_row_firmware(root)
        self._build_row_port(root)
        self._build_row_erase(root)
        self._build_row_reboot(root)
        self._build_row_wifi(root)
        self._build_row_mac(root)
        self._build_row_install(root)
        self._build_row_progress(root)
        self._build_log(root)
        self._refresh_ports()
        self._on_project_changed(0)

    def _build_row_project(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.addWidget(QLabel("Проект:"))
        self.cbo_project = QComboBox()
        for p in self._projects:
            self.cbo_project.addItem(p.title, p)
        self.cbo_project.currentIndexChanged.connect(self._on_project_changed)
        row.addWidget(self.cbo_project, 1)
        root.addLayout(row)

    def _build_row_firmware(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.addWidget(QLabel("Версия:"))
        self.cbo_version = QComboBox()
        self.cbo_version.setEnabled(False)
        self.cbo_version.currentIndexChanged.connect(self._on_version_changed)
        row.addWidget(self.cbo_version, 1)
        self.lbl_firmware = QLabel("загрузка...")
        row.addWidget(self.lbl_firmware)
        root.addLayout(row)

    def _build_row_port(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.addWidget(QLabel("COM-порт:"))
        self.cbo_port = QComboBox()
        row.addWidget(self.cbo_port, 1)
        btn = QPushButton("Обновить")
        btn.clicked.connect(self._refresh_ports)
        row.addWidget(btn)
        root.addLayout(row)

    def _build_row_erase(self, root: QVBoxLayout) -> None:
        row = QHBoxLayout()
        self.chk_erase = QCheckBox(
            "Полный сброс перед прошивкой "
            "(стереть настройки WiFi, ~30-60с дольше)")
        self.chk_erase.setChecked(False)
        row.addWidget(self.chk_erase)
        # #RADEX-186 шаг Б: обновление БЕЗ потери настроек. Полный образ идёт
        # на 0x0 сплошняком и накрывает раздел nvs — плата после него просит
        # заново выбрать сеть и прибор (W-065). Для проектов, у которых в
        # релизе есть отдельный файл приложения, здесь появляется выбор.
        self.chk_update = QCheckBox(
            "Обновление: сохранить настройки "
            "(шить только приложение, сеть и прибор останутся)")
        self.chk_update.setChecked(False)
        self.chk_update.setVisible(False)
        row.addWidget(self.chk_update)
        row.addStretch(1)
        root.addLayout(row)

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
        self.chk_net_reboot.setChecked(True)
        row.addWidget(self.chk_net_reboot)
        row.addWidget(QLabel("IP платы:"))
        self.txt_ip = QLineEdit()
        self.txt_ip.setPlaceholderText("192.168.x.x")
        self.txt_ip.setMaximumWidth(140)
        settings = QSettings("VibeEngineering-LLC", "esp32-flasher")
        last_ip = settings.value("atomspectra/last_ip", "", type=str)
        if last_ip:
            self.txt_ip.setText(last_ip)
        row.addWidget(self.txt_ip)
        row.addStretch(1)
        root.addWidget(self.row_reboot)
        self.row_reboot.setVisible(False)

    def _build_row_wifi(self, root: QVBoxLayout) -> None:
        # Строка ввода Wi-Fi сети для записи в плату
        self.row_wifi = QWidget()
        row = QHBoxLayout(self.row_wifi)
        row.setContentsMargins(0, 0, 0, 0)
        self.chk_wifi = QCheckBox("Записать домашнюю сеть в плату (без настройки с телефона)")
        self.chk_wifi.setChecked(True)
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
        row.addStretch(1)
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

    def _wifi_nvs_segment(self, prj: Project) -> Project:
        # Добавляет в проект сегмент NVS с Wi-Fi сетью, если нужно
        if (prj.wifi_nvs_offset is None and not prj.supports_esphome_wifi
                and not prj.supports_esphome_mac):
            return prj
        # #RADEX-186 шаг Б: в режиме обновления раздел nvs не трогаем вовсе —
        # записать туда сеть значило бы стереть остальные настройки платы
        # (привязку прибора, параметры критерия), ради сохранения которых режим
        # и существует.
        if getattr(self, '_update_mode', False):
            return prj
        if prj.supports_esphome_wifi or prj.supports_esphome_mac:
            return self._esphome_nvs_segment(prj)
        if not self.chk_wifi.isChecked():
            return prj
        ssid = self.txt_wifi_ssid.text().strip()
        if not ssid:
            return prj
        password = self.txt_wifi_pass.text()
        settings = QSettings("VibeEngineering-LLC", "esp32-flasher")
        settings.setValue("wifi/last_ssid", ssid)
        # NVS-образ собирается в памяти и вклеивается в КОПИЮ factory (T-33: иначе
        # esptool видит перекрытие 0x9000); копию с паролем flash() удаляет сам (T-32).
        try:
            from .wifi_flash import prepare_wifi_nvs
        except Exception as e:
            self._log(f"[wifi] генератор NVS недоступен, сеть не записываю: {e}")
            return prj
        return prepare_wifi_nvs(prj, ssid, password, self._log)

    def _esphome_key_asset(self, prj: Project) -> object | None:
        if not prj.supports_esphome_wifi or self._release is None:
            return None
        return next((a for a in self._release.assets
                     if a.name == prj.esphome_wifi_key_asset), None)

    def _refresh_wifi_availability(self) -> None:
        prj: Project | None = self.cbo_project.currentData()
        if prj is None or not prj.supports_esphome_wifi:
            return
        have = self._esphome_key_asset(prj) is not None
        if have and not self.chk_wifi.isEnabled():
            self.chk_wifi.setChecked(True)
        if not have:
            self.chk_wifi.setChecked(False)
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
        self.btn_install.setMinimumHeight(44)
        f = QFont()
        f.setBold(True)
        f.setPointSize(11)
        self.btn_install.setFont(f)
        self.btn_install.clicked.connect(self._on_install)
        row.addWidget(self.btn_install, 1)
        root.addLayout(row)

    def _build_row_progress(self, root: QVBoxLayout) -> None:
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.progress.setFormat("готов")
        root.addWidget(self.progress)

    def _build_log(self, root: QVBoxLayout) -> None:
        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setMaximumBlockCount(5000)
        mono = QFont("Consolas", 9)
        mono.setStyleHint(QFont.Monospace)
        self.txt_log.setFont(mono)
        root.addWidget(self.txt_log, 1)

    def _log(self, s: str) -> None:
        self.txt_log.appendPlainText(s)
        m = _PROGRESS_RE.search(s)
        if m:
            v = int(m.group(1))
            if 0 <= v <= 100:
                self.progress.setValue(v)
                self.progress.setFormat(f"{v}%")

    def _refresh_ports(self) -> None:
        self.cbo_port.clear()
        items = list_candidates()
        shown = 0
        for pi in items:
            if pi.is_blacklisted:
                self._log(f"[ports] skip {pi.device}: {pi.display}")
                continue
            self.cbo_port.addItem(pi.display, pi)
            shown += 1
        default = pick_default(items)
        if default is not None:
            for i in range(self.cbo_port.count()):
                if self.cbo_port.itemData(i).device == default.device:
                    self.cbo_port.setCurrentIndex(i)
                    break
        self._log(f"[ports] показано: {shown} (всего {len(items)})")

    def _on_project_changed(self, _index: int = 0) -> None:
        prj: Project | None = self.cbo_project.currentData()
        if prj is None:
            return
        self._release = None
        self.cbo_version.blockSignals(True)
        self.cbo_version.clear()
        self.cbo_version.blockSignals(False)
        self.cbo_version.setEnabled(False)
        self.btn_install.setEnabled(True)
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
        # #RADEX-186 шаг Б: режим обновления есть только у проектов с отдельным
        # файлом приложения в релизе; у ESPHome-прошивок его нет.
        self.chk_update.setVisible(prj.supports_update)
        if not prj.supports_update:
            self.chk_update.setChecked(False)
        if prj.pre_flash_http_reboot:
            self.chk_net_reboot.setChecked(bool(self.txt_ip.text().strip()))
        if not prj.github_repo:
            self.lbl_firmware.setText("-")
            return
        self.lbl_firmware.setText("загрузка...")
        if self._fetch_worker is not None:
            # Отцепляем сигналы: если wait не дождётся, отставший done/error
            # старого воркера не должен перезаписать результаты нового проекта
            self._fetch_worker.done.disconnect()
            self._fetch_worker.error.disconnect()
            if self._fetch_worker.isRunning():
                self._fetch_worker.quit()
                self._fetch_worker.wait(1000)
        self._fetch_worker = FetchWorker(prj.github_repo, prj.factory_asset_name,
                                    prj.sums_asset_name)
        self._fetch_worker.done.connect(self._on_fetch_done)
        self._fetch_worker.error.connect(self._on_fetch_error)
        self._fetch_worker.start()

    def _on_fetch_done(self, releases: object) -> None:
        releases_list: list[FirmwareRelease] = releases  # type: ignore[assignment]
        if not releases_list:
            self._on_fetch_error("пустой список релизов")
            return
        self.cbo_version.blockSignals(True)
        self.cbo_version.clear()
        for i, rel in enumerate(releases_list):
            label = rel.tag + (" (последняя)" if i == 0 else "")
            self.cbo_version.addItem(label, rel)
        self.cbo_version.setCurrentIndex(0)
        self.cbo_version.blockSignals(False)
        self.cbo_version.setEnabled(True)
        self._release = releases_list[0]
        self._refresh_wifi_availability()
        self.lbl_firmware.setText(f"релизов: {len(releases_list)}")
        self.btn_install.setEnabled(True)

    def _on_version_changed(self, _index: int = 0) -> None:
        rel = self.cbo_version.currentData()
        if rel is not None:
            self._release = rel
            self._refresh_wifi_availability()

    def _on_fetch_error(self, msg: str) -> None:
        self._release = None
        self._refresh_wifi_availability()
        self.lbl_firmware.setText("нет соединения")
        self._log(f"[fetch] ошибка: {msg}")
        QMessageBox.critical(
            self, "Нет соединения",
            "Нет соединения с GitHub. Проверьте интернет-подключение.\n"
            "Прошивка недоступна без сети.")
        self.btn_install.setEnabled(False)

    def _on_install(self) -> None:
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
                                     "Всё равно прошить?")
            if r != QMessageBox.Yes:
                self.btn_install.setEnabled(True)
                return
        if self._release is None:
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
            self.btn_install.setEnabled(True)
            QMessageBox.critical(self, "Установка", str(e))
            return
        # erase_flash стирает весь чип, включая разделы данных - только после явного «да».
        erase = self.chk_erase.isChecked()
        warning = prj.erase_warning if erase else prj.factory_warning
        if not want_update and warning:
            title = "Полный сброс" if erase else "Установка полного образа"
            r = QMessageBox.question(self, title, warning,
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                self.btn_install.setEnabled(True)
                return
        self._update_mode = want_update
        self._start_flash(prj, pi.device, assets)

    def _start_flash(self, prj: Project, port: str, assets: tuple) -> None:
        self.cbo_project.setEnabled(False)
        self.cbo_version.setEnabled(False)
        self.cbo_port.setEnabled(False)
        self.chk_erase.setEnabled(False)
        self.chk_update.setEnabled(False)
        self.row_reboot.setEnabled(False)
        self.progress.setValue(0)
        self.progress.setFormat("прошивка…")
        erase = self.chk_erase.isChecked()
        mode = "полный сброс + прошивка" if erase else "прошивка"
        self._log(f"=== {mode.capitalize()} «{prj.title}» на {port} ===")
        import dataclasses as _dc
        self.progress.setFormat("загрузка прошивки...")
        tag = self._release.tag if self._release else "?"
        paths = []
        try:
            for asset in assets:
                self._log(f"=== Загрузка {asset.name} ({tag}) ===")
                paths.append(get_cached_or_download(
                    prj.github_repo,
                    tag,
                    asset,  # type: ignore[arg-type]
                    progress_cb=self._on_download_progress,
                ))
        except Exception as e:
            self._log(f"[download] ошибка: {e}")
            self.progress.setFormat("ошибка загрузки")
            self.btn_install.setEnabled(True)
            self.cbo_project.setEnabled(True)
            self.cbo_version.setEnabled(True)
            self.cbo_port.setEnabled(True)
            self.chk_erase.setEnabled(True)
            self.chk_update.setEnabled(True)
            self.row_reboot.setEnabled(True)
            QMessageBox.critical(self, "Загрузка", f"Не удалось загрузить прошивку:\n{e}")
            return
        # #RADEX-186 шаг Б: в режиме обновления пишутся приложение и дополнительные
        # файлы из update_extra_assets (у Radex - ota_data_initial.bin), разделы
        # данных (nvs, storage) заливка не трогает.
        prj = _dc.replace(prj, segments=build_segments(prj, tuple(paths), getattr(self, "_update_mode", False)))
        prj = self._wifi_nvs_segment(prj)
        self._active_project = prj
        self._maybe_network_reboot(prj, port, erase)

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
        self._reboot_worker.done.connect(
            lambda ok, p=prj, prt=port, er=erase: self._on_reboot_done(ok, p, prt, er))
        self._reboot_worker.start()

    def _on_download_progress(self, done: int, total: int) -> None:
        if total > 0:
            pct = int(done * 100 / total)
            self.progress.setValue(pct)
            self.progress.setFormat(f"загрузка {pct}%")

    def _on_phase(self, kind: str) -> None:
        if kind == "erase":
            self.progress.setRange(0, 0)
            self.progress.setFormat("стирание…")
        elif kind == "write":
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.progress.setFormat("прошивка…")

    def _on_reboot_done(self, ok: bool, prj: Project, port: str, erase: bool) -> None:
        # Best-effort: независимо от ok (плата ответила или нет) прошивку
        # продолжаем — при неудаче лог уже объяснил причину и что дальше
        # будет аппаратный сброс.
        if self._reboot_worker is not None:
            self._reboot_worker.deleteLater()
            self._reboot_worker = None
        self.progress.setRange(0, 100)
        self._launch_flash_worker(prj, port, erase)

    def _launch_flash_worker(self, prj: Project, port: str, erase: bool) -> None:
        self.progress.setValue(0)
        self.progress.setFormat("прошивка...")
        self._worker = FlashWorker(prj, port, erase_first=erase)
        self._worker.log.connect(self._log)
        self._worker.phase.connect(self._on_phase)
        self._worker.done.connect(self._on_done)
        self._worker.start()

    def _on_done(self, ok: bool) -> None:
        self.btn_install.setEnabled(True)
        self.cbo_project.setEnabled(True)
        self.cbo_version.setEnabled(True)
        self.cbo_port.setEnabled(True)
        self.chk_erase.setEnabled(True)
        self.chk_update.setEnabled(True)
        self.row_reboot.setEnabled(True)
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None
        if ok:
            self.progress.setValue(100)
            self.progress.setFormat("готово")
            self._log("=== Готово. Плата прошита. ===")
            steps = (self._active_project.next_steps or "").strip()
            if steps:
                self._log("")
                for line in steps.splitlines():
                    self._log(line)
            body = "Плата прошита.\n\n" + (steps if steps else "")
            QMessageBox.information(self, "Установка", body.rstrip())
        else:
            self.progress.setFormat("ошибка")
            self._log("=== Ошибка при прошивке. См. лог. ===")
            QMessageBox.critical(self, "Установка",
                                 "Ошибка при прошивке. См. лог.")

    def closeEvent(self, e: QCloseEvent) -> None:
        if self._reboot_worker is not None and self._reboot_worker.isRunning():
            self._reboot_worker.wait(5000)
        if self._worker is not None and self._worker.isRunning():
            r = QMessageBox.question(
                self, "Выход",
                "Прошивка ещё идёт.\n"
                "Прервать сейчас — плата может остаться с битой прошивкой.\n"
                "Всё равно выйти?")
            if r != QMessageBox.Yes:
                e.ignore()
                return
            self._worker.wait(5000)
        if self._fetch_worker is not None:
            self._fetch_worker.done.disconnect()
            self._fetch_worker.error.disconnect()
            if self._fetch_worker.isRunning():
                self._fetch_worker.quit()
                self._fetch_worker.wait(2000)
        super().closeEvent(e)

