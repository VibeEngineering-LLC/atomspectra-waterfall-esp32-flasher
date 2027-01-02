"""Address panel scoped to the last successful installation."""
from time import monotonic

from PySide6.QtCore import QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QGridLayout, QLabel, QPushButton, QWidget

from .discovery import Search


class AddressPanel(QWidget):
    log = Signal(str)

    def __init__(self):
        super().__init__()
        self.hide()
        self.search = self.target = None
        self.values = {}
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setColumnStretch(1, 1)
        self.rows = {}
        for row, (iface, title) in enumerate((("WIFI", "IP Wi-Fi"), ("LAN", "IP LAN"))):
            value = QLabel()
            copy = QPushButton("Копировать")
            browse = QPushButton("Открыть")
            copy.setAccessibleName(f"Копировать {title}")
            browse.setAccessibleName(f"Открыть {title} в браузере")
            copy.clicked.connect(lambda _, key=iface: self.use(key, False))
            browse.clicked.connect(lambda _, key=iface: self.use(key, True))
            self.rows[iface] = value, copy, browse
            for col, widget in enumerate((QLabel(title), value, copy, browse)):
                layout.addWidget(widget, row, col)
        self.status = QLabel()
        self.retry = QPushButton("Повторить поиск IP")
        self.retry.clicked.connect(self.start)
        layout.addWidget(self.status, 2, 0, 1, 2)
        layout.addWidget(self.retry, 2, 2, 1, 2)

    def use(self, iface, browse):
        ip, _ = self.values.get(iface, (None, None))
        if ip:
            if browse:
                if not QDesktopServices.openUrl(QUrl(f"http://{ip}/")):
                    self.log.emit("Не удалось открыть браузер. Скопируйте IP.")
            else:
                QApplication.clipboard().setText(ip)

    def reset(self):
        self.target = None
        self.hide()
        return self.stop()

    def stop(self):
        self.timer.stop()
        if self.search and not self.search.stop():
            return False
        self.search = None
        return True

    def start(self):
        if not self.target:
            return
        self.show()
        if not self.stop():
            self.status.setText("Порт освобождается. Повторите поиск позже.")
            return
        self.values.clear()
        for value, copy, browse in self.rows.values():
            value.setText("—")
            copy.setEnabled(False)
            browse.setEnabled(False)
        try:
            self.search = Search(*self.target)
        except RuntimeError:
            self.status.setText("Не удалось запустить поиск IP.")
            self.log.emit(self.status.text())
            return
        self.status.setText("Поиск IP до 60 с…")
        self.log.emit(self.status.text())
        self.timer.start(150)

    def poll(self):
        if not self.search:
            return
        left = self.search.deadline - monotonic()
        values, offline = self.search.snapshot()
        for iface in self.values.keys() - values.keys():
            del self.values[iface]
            value, copy, browse = self.rows[iface]
            value.setText("—")
            copy.setEnabled(False)
            browse.setEnabled(False)
            self.log.emit(f"{iface} — нет однозначного ответа mDNS")
        for iface, (ip, source) in values.items():
            if self.values.get(iface) != (ip, source):
                self.values[iface] = ip, source
                value, copy, browse = self.rows[iface]
                value.setText(f"{ip or 'Нет подключения'} ({source})")
                copy.setEnabled(bool(ip))
                browse.setEnabled(bool(ip))
                self.log.emit(f"{iface} {ip or 'DOWN'} ({source})")
        if left > 0:
            hint = "COM недоступен. " if offline else ""
            self.status.setText(f"{hint}Поиск IP… Осталось {int(left) + 1} с")
        else:
            found = any(ip for ip, _ in values.values())
            self.status.setText("Поиск завершён." if found else "IP не найден. Проверьте подключение.")
            self.log.emit(self.status.text())
            self.stop()
