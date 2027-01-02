"""esptool обёртка. Запуск в отдельном потоке, лог через callback."""
from __future__ import annotations

import io
import re
import sys
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Callable

try:
    import esptool
except ImportError:
    esptool = None

from .projects import Project, W38
from .wifi_flash import wipe_secret_segments
from .wifi_nvs import CLEANUP_WARNING

LogCB = Callable[[str], None]


class _LineWriter(io.TextIOBase):
    def __init__(self, cb: LogCB) -> None:
        super().__init__()
        self._cb = cb
        self._tail = ""

    def write(self, s: str) -> int:
        if not s:
            return 0
        parts = (self._tail + s).splitlines(keepends=True)
        if parts and parts[-1][-1:] not in ("\r", "\n"):
            self._tail = parts.pop()
        else:
            self._tail = ""
        for p in parts:
            line = p.rstrip("\r\n")
            if line:
                self._cb(line)
        return len(s)

    def flush(self) -> None:
        if self._tail.strip():
            self._cb(self._tail.strip())
        self._tail = ""


def _build_argv(project: Project, port: str, baud: int) -> list[str]:
    argv = ["--chip", project.chip, "--port", port, "--baud", str(baud),
            "--before", project.before, "--after", project.after]
    if not project.stub:
        argv.append("--no-stub")
    argv += ["write_flash", "--flash_mode", project.flash_mode,
             "--flash_freq", project.flash_freq,
             "--flash_size", project.flash_size]
    for seg in project.segments:
        argv += [hex(seg.offset), str(seg.path)]
    return argv


def _run_esptool(argv: list[str], log: LogCB) -> bool:
    if esptool is None:
        log("[ОШИБКА] esptool не установлен")
        return False
    writer = _LineWriter(log)
    try:
        with redirect_stdout(writer), redirect_stderr(writer):
            rc = esptool.main(argv)
    except SystemExit as e:
        writer.flush()
        code = int(e.code or 0)
        log(f"[esptool] exit={code}")
        return code == 0
    except Exception as e:
        writer.flush()
        log(f"[ОШИБКА esptool] {type(e).__name__}: {e}")
        return False
    writer.flush()
    if isinstance(rc, int):
        log(f"[esptool] rc={rc}")
        return rc == 0
    return True


def _erase_argv(project: Project, port: str, baud: int) -> list[str]:
    return ["--chip", project.chip, "--port", port, "--baud", str(baud),
            "--before", project.before, "--after", "no_reset", "erase_flash"]


def _flash_capacity(project: Project, port: str, baud: int, log: LogCB) -> int:
    # esptool 4.12.0 cmds.detect_flash_id. Не доверять запасному размеру
    # write_flash, если идентификатор микросхемы не распознан.
    sizes = []

    def capture(line: str) -> None:
        log(line)
        match = re.fullmatch(r"Detected flash size: ([0-9]+)(MB|KB)", line.strip())
        if match:
            sizes.append(int(match[1]) * (1 << (20 if match[2] == "MB" else 10)))

    argv = _erase_argv(project, port, baud)[:-1] + ["flash_id"]
    log(f"[esptool] {' '.join(argv)}")
    if not _run_esptool(argv, capture) or len(sizes) != 1:
        return 0
    return sizes[0]


def erase(project: Project, port: str, log: LogCB, baud: int = 460800) -> bool:
    argv = _erase_argv(project, port, baud)
    log(f"[esptool] {' '.join(argv)}")
    return _run_esptool(argv, log)


def flash(project: Project, port: str, log: LogCB, baud: int = 921600,
          erase_first: bool = False,
          phase: LogCB | None = None) -> bool:
    """Запись образов. Временные файлы с паролем Wi-Fi (seg.secret) затираются и
    удаляются при ЛЮБОМ исходе: успех, ошибка esptool, ранний отказ."""
    try:
        return _flash_impl(project, port, log, baud, erase_first, phase)
    finally:
        if not wipe_secret_segments(project.segments):
            log(CLEANUP_WARNING)


def _hold_windows_image(stack: ExitStack, path: Path) -> None:
    """Разрешаем esptool читать файл, запрещаем запись и замену до конца попытки."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    GENERIC_READ = 0x80000000
    FILE_SHARE_READ = 1
    OPEN_EXISTING = 3
    handle = create(str(path), GENERIC_READ, FILE_SHARE_READ, None, OPEN_EXISTING, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    stack.callback(close, handle)


def _flash_impl(project: Project, port: str, log: LogCB, baud: int,
                erase_first: bool, phase: LogCB | None) -> bool:
    with ExitStack() as stack:
        if sys.platform == "win32":
            try:
                for segment in project.segments:
                    _hold_windows_image(stack, segment.path)
            except OSError as exc:
                log(f"[ОШИБКА] Не удалось открыть образ для защищённого чтения: {exc}. "
                    "Стирание и запись не начинались.")
                return False
        return _flash_locked(project, port, log, baud, erase_first, phase)


def _flash_locked(project: Project, port: str, log: LogCB, baud: int,
                  erase_first: bool, phase: LogCB | None) -> bool:
    from .updater import _verify_sha
    if project.key == W38 and (
        not erase_first or len(project.segments) != 1 or project.segments[0].offset != 0
        or not project.segments[0].expected_sha256 or not project.segments[0].expected_size
    ):
        log("[ОШИБКА] W38 требует проверенный полный образ и подтверждённое стирание.")
        return False
    if not project.segments:
        log("[ОШИБКА] Нет данных для записи")
        return False
    # esptool проверяет пересечения по секторам уже при разборе write_flash.
    # Отдельная команда erase_flash не должна опередить эту проверку.
    sector_size = 4096
    end = 0
    for seg in sorted(project.segments, key=lambda item: item.offset):
        if seg.offset < end:
            log("[ОШИБКА] Несовместимые адреса образов или общий сектор. Запись отменена.")
            return False
        if not seg.path.is_file():
            log(f"[ОШИБКА] нет файла: {seg.path}")
            return False
        size = seg.path.stat().st_size
        if project.app_capacity and seg.offset != 0:
            capacity = (project.app_capacity if seg.offset == project.app_offset else
                        project.otadata_capacity if any(seg.offset == addr for addr, _ in
                                                        project.update_extra_assets) else None)
            if capacity is not None and size > capacity:
                log(f"[ОШИБКА] Образ больше раздела по адресу {seg.offset:#x}. Запись отменена.")
                return False
        if (size == 0 or (seg.expected_size is not None and size != seg.expected_size)
                or not _verify_sha(seg.path, seg.expected_sha256)):
            log("[ОШИБКА] Размер или контрольная сумма образа не совпадает. Запись отменена.")
            return False
        end = ((seg.offset + size + sector_size - 1) // sector_size) * sector_size
    fixed = 0 if project.flash_size == "detect" else int(project.flash_size.removesuffix("MB")) << 20
    fixed = project.required_flash or fixed
    if not erase_first and project.storage_start and end > project.storage_start:
        log("[ОШИБКА] Образ затрагивает хранилище данных. Запись отменена.")
        return False
    if fixed and end > fixed:
        log("[ОШИБКА] Образ выходит за пределы памяти выбранной платы. Запись отменена.")
        return False
    if erase_first or any(s.offset == 0 for s in project.segments):
        from .factory import required_bytes
        try:
            factory, = (s for s in project.segments if s.offset == 0)
            layout_end = required_bytes(project, factory.path.read_bytes())
        except Exception as exc:
            log(f"[ОШИБКА] Заводской образ повреждён или несовместим ({type(exc).__name__}). "
                "Запись отменена.")
            return False
        end = max(end, layout_end)
        if fixed and end > fixed:
            log("[ОШИБКА] Разметка выходит за пределы памяти платы.")
            return False
    else:
        from .factory import verify_update
        try:
            verify_update(project)
        except Exception:
            log("[ОШИБКА] Непригодное приложение или неверные данные OTA. Запись отменена.")
            return False
    capacity = _flash_capacity(project, port, min(baud, 460800), log)
    if not capacity or end > capacity or (fixed and fixed != capacity):
        log("[ОШИБКА] Не удалось подтвердить подходящую ёмкость памяти. "
            "Стирание и запись не начинались.")
        return False
    if erase_first:
        if phase is not None:
            phase("erase")
        log("[flasher] полный сброс: стираю всю flash-память (~30-60с)…")
        if not erase(project, port, log, baud=min(baud, 460800)):
            return False
        if phase is not None:
            phase("erased")
        log("[flasher] Полный сброс завершён.")
    if phase is not None:
        phase("write")
    argv = _build_argv(project, port, baud)
    log(f"[esptool] {' '.join(argv)}")
    return _run_esptool(argv, log)
