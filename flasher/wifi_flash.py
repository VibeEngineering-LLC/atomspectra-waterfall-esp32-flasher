from __future__ import annotations

import dataclasses
from hashlib import sha256
import os
import shutil
import tempfile
from pathlib import Path

from .projects import FlashSegment, Project, W38
from .wifi_nvs import CLEANUP_WARNING, SettingsCleanupError, WifiNvsError, build_wifi_nvs_image

SECRET_DIR_PREFIXES = ("wifi_nvs_", "esphome_nvs_")


def splice_region(src: Path, offset: int, data: bytes) -> Path:
    """
    Создаёт временную копию файла src, вставляя данные data по смещению offset.
    Исходный файл не изменяется.
    """
    if offset < 0:
        raise ValueError("offset must be >= 0")
    if not data:
        raise ValueError("data must be non-empty")

    src_size = src.stat().st_size
    if src_size < offset + len(data):
        raise WifiNvsError("файл образа короче раздела NVS")

    d = tempfile.mkdtemp(prefix="wifi_nvs_")
    dst = Path(d) / src.name
    try:
        shutil.copyfile(src, dst)
        with open(dst, "r+b") as f:
            f.seek(offset)
            f.write(data)
            f.flush()
    except Exception:
        if not wipe_file(dst):
            raise SettingsCleanupError(CLEANUP_WARNING) from None
        raise

    return dst


def wipe_file(path: Path) -> bool:
    """
    Заполняет файл нулями и удаляет его.
    Если родительская директория имеет секретный префикс и пуста, удаляет её.
    Никогда не бросает исключений.
    """
    try:
        if path.is_file():
            size = path.stat().st_size
            chunk_size = 1024 * 1024  # 1 MiB
            with open(path, "r+b") as f:
                for i in range(0, size, chunk_size):
                    f.seek(i)
                    f.write(b"\x00" * min(chunk_size, size - i))
                f.flush()
                os.fsync(f.fileno())
            path.unlink()
    except Exception:
        pass

    # Попытка удалить пустую родительскую директорию с секретным префиксом
    try:
        parent = path.parent
        if parent.name.startswith(SECRET_DIR_PREFIXES):
            # Проверяем, что директория пуста
            if not any(parent.iterdir()):
                parent.rmdir()
    except Exception:
        pass

    try:
        return not path.exists()
    except OSError:
        return False


def wipe_secret_segments(segments) -> bool:
    """
    Удаляет все сегменты, помеченные как секретные.
    """
    ok = True
    for seg in segments:
        if seg.secret and not wipe_file(seg.path):
            ok = False
    return ok


def apply_wifi_nvs(segments: tuple[FlashSegment, ...], nvs_offset: int, image: bytes) -> tuple[FlashSegment, ...]:
    """
    Применяет образ NVS к сегментам прошивки.
    Если NVS пересекается с одним сегментом, вставляет данные в него.
    Если не пересекается ни с одним, создаёт новый сегмент.
    """
    nvs_start = nvs_offset
    nvs_end = nvs_offset + len(image)

    intersecting = []
    for seg in segments:
        seg_size = seg.path.stat().st_size
        seg_start = seg.offset
        seg_end = seg.offset + seg_size

        # Проверка пересечения: [seg_start, seg_end) и [nvs_start, nvs_end)
        if seg_start < nvs_end and seg_end > nvs_start:
            intersecting.append(seg)

    if len(intersecting) > 1:
        raise WifiNvsError("раздел NVS пересекается с несколькими образами")

    if len(intersecting) == 1:
        seg = intersecting[0]
        seg_size = seg.path.stat().st_size
        seg_start = seg.offset
        seg_end = seg.offset + seg_size

        # Полностью содержит NVS?
        if seg_start <= nvs_start and seg_end >= nvs_end:
            # Проверяем и преобразуем один снимок исходника. Временная копия
            # сверяется с этим эталоном перед обращением к плате.
            original = bytearray(seg.path.read_bytes())
            if (len(original) != seg_size
                    or (seg.expected_size is not None and seg_size != seg.expected_size)
                    or (seg.expected_sha256 and sha256(original).hexdigest() != seg.expected_sha256.lower())):
                raise WifiNvsError("изменился исходный образ")
            offset = nvs_offset - seg.offset
            original[offset:offset + len(image)] = image
            expected = sha256(original).hexdigest()
            new_path = splice_region(seg.path, offset, image)
            new_seg = FlashSegment(seg.offset, new_path, True, seg_size, expected)
            
            # Создаём новый кортеж с заменой
            new_segments = list(segments)
            for i, s in enumerate(new_segments):
                if s is seg:
                    new_segments[i] = new_seg
                    break
            return tuple(new_segments)
        else:
            raise WifiNvsError("образ перекрывает раздел NVS частично")

    # Ни один сегмент не пересекается с NVS
    d = tempfile.mkdtemp(prefix="wifi_nvs_")
    nvs_path = Path(d) / "wifi_nvs.bin"
    try:
        with open(nvs_path, "wb") as f:
            f.write(image)
    except Exception:
        if not wipe_file(nvs_path):
            raise SettingsCleanupError(CLEANUP_WARNING) from None
        raise

    new_seg = FlashSegment(nvs_offset, nvs_path, True, len(image), sha256(image).hexdigest())
    return segments + (new_seg,)


def prepare_wifi_nvs(prj: Project, ssid: str, password: str, log) -> Project:
    """
    Подготавливает проект для записи Wi-Fi NVS.
    Возвращает новый Project с обновлёнными сегментами или исходный при ошибке.
    """
    if prj.wifi_nvs_offset is None:
        return prj

    if prj.key != W38:
        ssid = ssid.strip()
    if not ssid:
        return prj

    try:
        if prj.key == W38:
            from .w38 import validate_wifi
            validate_wifi(ssid, password)
            source, = prj.segments
            original = source.path.read_bytes()
            if (source.offset or sha256(original).hexdigest() != source.expected_sha256
                    or original[0x9000:0xf000] != b"\xff" * 0x6000):
                raise WifiNvsError("W38 factory")
            image = build_wifi_nvs_image(ssid, password, preserve_ssid=True)
            expected = sha256(original[:0x9000] + image + original[0xf000:]).hexdigest()
        else:
            image = build_wifi_nvs_image(ssid, password, prj.wifi_nvs_size, prj.wifi_nvs_extra_u8)
        segs = apply_wifi_nvs(prj.segments, prj.wifi_nvs_offset, image)
        if prj.key == W38:
            segs = (dataclasses.replace(segs[0], expected_sha256=expected),)
    except SettingsCleanupError:
        log(CLEANUP_WARNING)
        return prj
    except (WifiNvsError, OSError, ValueError) as e:
        log(f"[wifi] не записываю сеть ({type(e).__name__}). Проверьте параметры Wi-Fi и доступ к временной папке.")
        return prj

    log("[wifi] настройки сети будут записаны в плату")
    return dataclasses.replace(prj, segments=segs)
