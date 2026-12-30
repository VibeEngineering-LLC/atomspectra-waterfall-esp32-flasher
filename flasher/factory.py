"""Проверка объединённого образа ESP-IDF/ESPHome до подготовки настроек и записи."""
import hashlib
import io
import struct

from .projects import Project


def verify_image(project: Project, data: bytes) -> None:
    from esptool.bin_image import ESP32FirmwareImage, ESP32S3FirmwareImage

    image_type = {"esp32": ESP32FirmwareImage, "esp32s3": ESP32S3FirmwareImage}[project.chip]

    image = image_type(io.BytesIO(data))
    if (image.chip_id != image.ROM_LOADER.IMAGE_CHIP_ID or not image.segments
            or image.checksum != image.calculate_checksum()
            or (image.append_digest and image.stored_digest != image.calc_digest)):
        raise ValueError("invalid ESP image")


def verify_update(project: Project) -> None:
    expected = (project.app_offset, *(offset for offset, _ in project.update_extra_assets))
    if not project.supports_update or tuple(s.offset for s in project.segments) != expected:
        raise ValueError("unexpected update segments")
    verify_image(project, project.segments[0].path.read_bytes())
    for metadata in project.segments[1:]:
        # Radex выбирает ota_0 сбросом обеих страниц otadata в стёртое состояние.
        if metadata.path.read_bytes() != bytes([255]) * project.otadata_capacity:
            raise ValueError("invalid initial OTA data")


def required_bytes(project: Project, data: bytes) -> int:
    boot = 0x1000 if project.chip == "esp32" else 0
    verify_image(project, data[boot:0x8000])
    table = data[0x8000:0x9000]
    if len(table) != 4096:
        raise ValueError("missing partition table")
    partitions = []
    for pos in range(0, 4096, 32):
        row = table[pos:pos + 32]
        if row == bytes([255]) * 32:
            break
        if row[:2] == b"\xeb\xeb":
            if hashlib.md5(table[:pos], usedforsecurity=False).digest() != row[16:]:
                raise ValueError("partition checksum")
            break
        magic, kind, sub, offset, size = struct.unpack_from("<HBBII", row)
        if magic != 0x50AA or not size or offset % 4096 or size % 4096:
            raise ValueError("invalid partition")
        partitions.append((offset, size, kind, sub))
    else:
        raise ValueError("unterminated partition table")
    end = 0x9000
    apps = []
    for offset, size, kind, sub in sorted(partitions):
        if offset < end:
            raise ValueError("partition overlap")
        end = offset + size
        if kind == 0 and sub in (0, 16):
            apps.append((offset, size))
    if not apps:
        raise ValueError("missing application")
    start, length = apps[0]
    if start % 65536 or (project.app_capacity and
                         (start, length) != (project.app_offset, project.app_capacity)):
        raise ValueError("application layout")
    verify_image(project, data[start:start + length])
    nvs = project.wifi_nvs_offset
    if project.supports_esphome_wifi or project.supports_esphome_mac:
        nvs = project.esphome_nvs_offset
    if nvs is not None:
        size = project.wifi_nvs_size if project.wifi_nvs_offset is not None else project.esphome_nvs_size
        if (nvs, size, 1, 2) not in partitions:
            raise ValueError("settings layout")
    for address, _ in project.update_extra_assets:
        if (address, project.otadata_capacity, 1, 0) not in partitions:
            raise ValueError("OTA layout")
    return end
