"""Waveshare and generic Waterfall releases share a repository."""
from dataclasses import replace
from pathlib import Path

import pytest

from flasher.flasher import _build_argv
from flasher.projects import PROJECT_REGISTRY
from flasher.selection import select_assets, SelectionError
from flasher.updater import FirmwareAsset, FirmwareRelease

p = PROJECT_REGISTRY["atomspectra-waveshare-s3-eth"]
generic = PROJECT_REGISTRY["atomspectra-waterfall-esp32"]


def test_waterfall_wifi_nvs_profile():
    assert generic.wifi_nvs_offset == 0x9000
    assert generic.wifi_nvs_size == 0x6000
    assert generic.wifi_nvs_extra_u8 == (("unver", 1),)
    assert generic.title == "AtomSpectra (водопад) — Espressif ESP32-S3-DevKitC-1 N16R8"
    assert generic.pre_flash_http_reboot and generic.flash_size == "detect"
    assert generic.required_flash == 0 and generic.stub
    assert p.wifi_nvs_offset is None and p.required_flash == 16 << 20


def test_board_specific_factory_only():
    assert not p.supports_update and p.pre_flash_http_reboot
    assert p.github_repo == generic.github_repo
    assert p.sums_asset_name == "SHA256SUMS.txt"
    name = "waveshare-s3-eth.factory.bin"
    asset = FirmwareAsset(name, "", 1, "a"*64)
    rel = FirmwareRelease("test", (asset,), "")
    assert select_assets(p, rel, False) == (asset,)
    with pytest.raises(SelectionError):
        select_assets(generic, rel, False)
    for bad in (asset._replace(sha256=""), asset._replace(name=generic.factory_asset_name),
                asset._replace(name="waveshare-s3-eth.ota.bin")):
        with pytest.raises(SelectionError):
            select_assets(p, rel._replace(assets=(bad,)), False)
    argv = _build_argv(replace(p, segments=p.resolve(Path(name))), "COM_TEST", 460800)
    assert argv[-2:] == ["0x0", name]
    assert "--no-stub" in argv
    assert argv[argv.index("--flash_size")+1] == "16MB"
    assert p.chip == "esp32s3" and p.flash_freq == "80m" and p.flash_mode == "dio"
