"""Один журнал на попытку установки. Ошибка журнала не прерывает запись платы."""
from datetime import datetime
import os
from pathlib import Path
from typing import TextIO
from uuid import uuid4


class Journal:
    def __init__(self) -> None:
        self.path: Path | None = None
        self._file: TextIO | None = None
        self.failed = False

    def begin(self, *, prefix: str = "flash") -> None:
        self.close()
        self.path = None
        self.failed = False
        try:
            base = os.environ.get("LOCALAPPDATA")
            root = Path(base) if base else Path.home() / ".local" / "state"
            folder = root / "atomspectra-flasher" / "logs"
            folder.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            path = folder / f"{prefix}_{stamp}_{uuid4().hex[:8]}.log"
            self._file = path.open("x", encoding="utf-8", errors="replace")
            self.path = path
        except (OSError, RuntimeError):
            self.failed = True

    def append(self, line: str) -> None:
        if self._file is not None:
            try:
                self._file.write(line + "\n")
                self._file.flush()
            except OSError:
                self.failed = True
                self.close()

    def append_result(self, line: str) -> None:
        """Append a later discovery event to this completed attempt only."""
        if self.path is not None and not self.failed:
            try:
                with self.path.open("r+", encoding="utf-8") as output:
                    output.seek(0, os.SEEK_END)
                    output.write(line + "\n")
            except OSError:
                self.failed = True

    def close(self) -> None:
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                self.failed = True
            self._file = None
