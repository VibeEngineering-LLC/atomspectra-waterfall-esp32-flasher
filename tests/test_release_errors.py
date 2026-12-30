from pathlib import Path
from unittest.mock import MagicMock

import pytest
import hashlib
import json
from dataclasses import replace

from flasher import board_reboot, esphome_wifi, updater, worker
from flasher import flasher, projects, wifi_flash


@pytest.mark.parametrize("cached", [True, False])
@pytest.mark.parametrize("bad,digest", [(b"", None), (b"abc", None), (b"fail", "1"*64)])
def test_reject_incomplete_image(tmp_path, monkeypatch, cached, bad, digest):
    monkeypatch.setattr(updater, "CACHE_BASE", tmp_path)
    folder = tmp_path / "repo" / "v1"
    folder.mkdir(parents=True)
    asset = updater.FirmwareAsset("test.bin", "", 4, digest)
    if cached:
        (folder / asset.name).write_bytes(bad)
    download = MagicMock(side_effect=lambda url, path, size, cb: path.write_bytes(bad))
    monkeypatch.setattr(updater, "_download", download)
    with pytest.raises(ValueError):
        updater.get_cached_or_download("repo", "v1", asset)
    assert download.call_count == 1
    assert len(list(folder.iterdir())) == int(cached)


def test_replace_truncated_cache_and_reuse(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "CACHE_BASE", tmp_path)
    folder = tmp_path / "repo" / "v1"
    folder.mkdir(parents=True)
    (folder / "test.bin").write_bytes(b"old")
    asset = updater.FirmwareAsset("test.bin", "", 4, hashlib.sha256(b"test").hexdigest())
    download = MagicMock(side_effect=lambda url, path, size, cb: path.write_bytes(b"test"))
    monkeypatch.setattr(updater, "_download", download)
    for _ in range(2):
        assert updater.get_cached_or_download("repo", "v1", asset).read_bytes() == b"test"
    assert download.call_count == 1


@pytest.mark.parametrize("data", [b"", b"x", b"fake"])
def test_no_erase_on_bad_segment(tmp_path, monkeypatch, data):
    image = tmp_path / "test.bin"
    image.write_bytes(data)
    seg = projects.FlashSegment(0, image, False, 4, hashlib.sha256(b"test").hexdigest())
    run = MagicMock()
    monkeypatch.setattr(flasher, "_run_esptool", run)
    prj = replace(projects.all_projects()[0], segments=(seg,))
    assert not flasher.flash(prj, "COM_TEST", lambda msg: None, erase_first=True)
    run.assert_not_called()


def test_cleanup_warning_preserves_flash_result(tmp_path, monkeypatch):
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *args: 16 << 20)
    monkeypatch.setattr("flasher.factory.required_bytes", lambda *a: 4)
    image = tmp_path / "test.bin"
    image.write_bytes(b"test")
    seg = projects.FlashSegment(0, image, True)
    monkeypatch.setattr(flasher, "_run_esptool", lambda *args: True)
    monkeypatch.setattr(wifi_flash, "wipe_file", lambda path: False)
    lines = []
    prj = replace(projects.all_projects()[0], segments=(seg,))
    assert flasher.flash(prj, "COM_TEST", lines.append)
    assert lines[-1].startswith("[cleanup]") and "test.bin" not in lines[-1]


def test_conflicting_preferences():
    with pytest.raises(esphome_wifi.WifiNvsError, match="ключи"):
        esphome_wifi.esphome_nvs_entries(("example", ""), 10, "A0:00:00:00:00:01", 10)


@pytest.mark.parametrize("data", [[], None, {}])
def test_invalid_board_reply(monkeypatch, data):
    check_rejected_response(monkeypatch, data)


@pytest.mark.parametrize("value", [5, None, "", " ", "\r", "\n", "bad\nvalue"])
def test_invalid_header_value(monkeypatch, value):
    check_rejected_response(monkeypatch, {"token": value})


def check_rejected_response(monkeypatch, data):
    request = MagicMock()
    request.return_value.__enter__.return_value.read.return_value = json.dumps(data).encode("utf-8")
    monkeypatch.setattr(board_reboot.urllib.request, "urlopen", request)
    results = []
    job = worker.RebootWorker("example.invalid")
    job.done.connect(results.append)
    job.run()
    assert results == [False] and request.call_count == 1


def test_reboot_exception_emits_once(monkeypatch):
    monkeypatch.setattr(worker, "reboot_before_flash", MagicMock(side_effect=RuntimeError()))
    results = []
    job = worker.RebootWorker("example.invalid")
    job.done.connect(results.append)
    job.run()
    assert results == [False]


def test_missing_description_and_required_sums(monkeypatch):
    data = dict(tag_name="v1", body=None, assets=[
        dict(name=name, size=1, browser_download_url="https://example.invalid")
        for name in ("factory", "app", "sums")])
    assert updater._parse_release(data).body == ""
    data["body"] = "SHA256: app " + "1"*64
    monkeypatch.setattr(updater, "fetch_text_asset", lambda a: "0"*64 + "  factory")
    release = updater._apply_sums(updater._parse_release(data), "factory", "sums")
    assert release.assets[0].sha256 and not release.assets[1].sha256
    with pytest.raises(ValueError):
        updater._parse_release(dict(data, body=42))


@pytest.mark.parametrize("failure", [SystemExit(1), RuntimeError(), None])
def test_partial_image_cleanup(tmp_path, monkeypatch, failure):
    monkeypatch.setattr(esphome_wifi.tempfile, "mkdtemp", lambda **kw: str(tmp_path))

    def partial(args):
        Path(args.output).write_bytes(b"partial")
        if failure:
            raise failure

    monkeypatch.setattr(esphome_wifi, "generate", partial)
    with pytest.raises(esphome_wifi.WifiNvsError):
        esphome_wifi.build_esphome_nvs({1: b"test"})
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("size,offset,ok", [
    (0x390000, 0x390000, True),
    (0x390001, 0x390000, False),
    (1, 2, False),  # разные байты в одном стираемом секторе
])
def test_segment_boundary_before_erase(tmp_path, monkeypatch, size, offset, ok):
    image, settings = tmp_path / "image.bin", tmp_path / "settings.bin"
    image.write_bytes(bytes(size))
    settings.write_bytes(b"settings")
    prj = replace(projects.all_projects()[0], segments=(
        projects.FlashSegment(offset, settings), projects.FlashSegment(0, image)))
    run = MagicMock(return_value=True)
    monkeypatch.setattr(flasher, "_run_esptool", run)
    monkeypatch.setattr("flasher.factory.required_bytes", lambda *args: 4)
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *args: 16 << 20)
    assert flasher.flash(prj, "COM_TEST", lambda line: None, erase_first=True) is ok
    assert run.call_count == (2 if ok else 0)


def test_reboot_without_save_confirmation(monkeypatch):
    request = MagicMock()
    request.return_value.__enter__.return_value.read.side_effect = [
        json.dumps({"token": "example"}).encode(), b""]
    monkeypatch.setattr(board_reboot.urllib.request, "urlopen", request)
    monkeypatch.setattr(board_reboot.time, "sleep", lambda seconds: None)
    lines = []
    assert board_reboot.reboot_before_flash("example.invalid", lines.append)
    assert "не подтверждено" in lines[-1]


def test_same_size_unsigned_cache_is_not_reused(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "CACHE_BASE", tmp_path)
    folder = tmp_path / "repo" / "v1"
    folder.mkdir(parents=True)
    (folder / "test.bin").write_bytes(b"past")
    asset = updater.FirmwareAsset("test.bin", "", 4, None)
    monkeypatch.setattr(updater, "_download", lambda url, path, size, cb: path.write_bytes(b"next"))
    assert updater.get_cached_or_download("repo", "v1", asset).read_bytes() == b"next"


@pytest.mark.parametrize("key,offset,limit", [
    ("radex-usb", 0x20000, 0x300000), ("radex-gateway", 0x20000, 0x300000),
    ("radex-usb", 0xf000, 0x2000), ("radex-gateway", 0xf000, 0x2000),
    ("atomfast-gateway-idf", 0x20000, 0x200000),
])
@pytest.mark.parametrize("extra", [0, 1])
def test_update_capacity(key, offset, limit, extra, tmp_path, monkeypatch):
    # Размер раздела проверяется отдельно от синтаксиса приложения.
    monkeypatch.setattr("flasher.factory.verify_update", lambda project: None)
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *args: 16 << 20)
    image = tmp_path / "image.bin"
    image.write_bytes(bytes(limit + extra))
    prj = replace(projects.PROJECT_REGISTRY[key], segments=(projects.FlashSegment(offset, image),))
    run = MagicMock(return_value=True)
    monkeypatch.setattr(flasher, "_run_esptool", run)
    assert flasher.flash(prj, "COM_TEST", lambda line: None) == (extra == 0)
    assert run.call_count == (1 - extra)


def test_release_asset_digest():
    digest = hashlib.sha256(b"data").hexdigest()
    item = dict(name="image.bin", size=4, browser_download_url="https://example.invalid",
                digest="sha256:" + digest)
    assert updater._parse_release(dict(tag_name="v1", assets=[item])).assets[0].sha256 == digest


@pytest.mark.parametrize("size,detected,commands", [
    (16 << 20, "16MB", ["flash_id", "erase_flash", "write_flash"]),
    ((16 << 20) + 1, "16MB", []),
    (1024, "8MB", ["flash_id"]),
    (1024, "Unknown", ["flash_id"]),
])
def test_full_reset_capacity(tmp_path, monkeypatch, size, detected, commands):
    image = tmp_path / "app.bin"
    image.write_bytes(bytes(size))
    project = projects.PROJECT_REGISTRY["atomspectra-waveshare-s3-eth"]
    prj = replace(project, segments=project.resolve(image))
    monkeypatch.setattr("flasher.factory.required_bytes", lambda *args: 4)
    seen = []

    def simulate(argv):
        cmd = next(x for x in argv if x in ("flash_id", "erase_flash", "write_flash"))
        seen.append(cmd)
        assert ("--no-stub" in argv) == (cmd == "write_flash")
        if cmd == "flash_id":
            print("Detected flash size:", detected)
        return 0

    monkeypatch.setattr(flasher.esptool, "main", simulate)
    result = flasher.flash(prj, "COM_TEST", lambda line: None, erase_first=True)
    assert seen == commands and result == ("write_flash" in commands)


def test_cleanup_stat_denied_after_write(tmp_path, monkeypatch):
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *args: 16 << 20)
    monkeypatch.setattr("flasher.factory.required_bytes", lambda *a: 4)
    image = tmp_path / "temporary.bin"
    image.write_bytes(b"test")
    project = replace(projects.all_projects()[0], segments=(projects.FlashSegment(0, image, True),))
    monkeypatch.setattr(flasher, "_run_esptool", lambda *args: True)
    monkeypatch.setattr(Path, "exists", MagicMock(side_effect=PermissionError()))
    lines = []
    assert flasher.flash(project, "COM_TEST", lines.append)
    assert lines[-1].startswith("[cleanup]")


def test_excess_download_stops_before_next_chunk(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "CACHE_BASE", tmp_path)
    folder = tmp_path / "repo" / "tag"
    folder.mkdir(parents=True)
    old = folder / "test.bin"
    old.write_bytes(b"past")

    def blocks(**kwargs):
        yield b"data"
        yield b"x"
        pytest.fail("read beyond excessive chunk")

    request = MagicMock()
    request.return_value.__enter__.return_value.iter_content.side_effect = blocks
    monkeypatch.setattr(updater.requests, "get", request)
    asset = updater.FirmwareAsset(old.name, "", 4, None)
    with pytest.raises(ValueError):
        updater.get_cached_or_download("repo", "tag", asset)
    assert list(folder.iterdir()) == [old] and old.read_bytes() == b"past"
