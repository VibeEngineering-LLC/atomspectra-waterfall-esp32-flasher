"""W38: синтетические данные, без подключения к плате и GitHub."""
from dataclasses import replace
from hashlib import sha256

import pytest

from flasher import factory, flasher, projects, selection, updater, wifi_flash


@pytest.fixture
def profile():
    return projects.PROJECT_REGISTRY["atomfast-f1-w38"]


def test_w38_rc4_boot_table_is_checked_before_application(monkeypatch):
    from flasher import w38

    assert w38.BOOT_TABLE == "d90e5bcbef23e2aeb54ccfc34352cbecbcc7533c1255457c5abd061bb2eec255"
    calls = []
    monkeypatch.setattr(w38, "sha256", lambda data: calls.append(len(data)) or sha256(data))
    with pytest.raises(ValueError, match="W38 boot"):
        w38.verify_factory(b"\xff" * 0x42000)
    assert calls == [0x9000]


def test_w38_rc4_key_binding(monkeypatch):
    from flasher import w38
    from scripts.check_w38 import check_work_key

    data = bytearray(0x42000)
    block = bytes(range(256)) * 3 + bytes(8)
    digest = sha256(block).digest()
    monkeypatch.setattr(w38, "WORK_KEY", digest.hex())
    data[0x13e8:0x1408] = digest
    data[-4096 + 36:-4096 + 812] = block
    check_work_key(data)
    for offset, message in [(0x13e8, "bootloader"), (-4096 + 811, "application")]:
        changed = data.copy()
        changed[offset] ^= 1
        with pytest.raises(ValueError, match=message):
            check_work_key(changed)


def test_w38_profile_and_release(profile, monkeypatch):
    assert profile.github_repo == "VibeEngineering-LLC/atomfast-esp32"
    assert profile.factory_asset_name == "atomfast-f1-w38.factory.bin"
    assert profile.sums_asset_name == "SHA256SUMS.txt"
    assert not profile.supports_update and profile.required_flash == 32 << 20
    assert profile.erase_warning and profile.app_offset == 0x40000
    assert (profile.wifi_nvs_offset, profile.wifi_nvs_size, profile.wifi_nvs_extra_u8) == (0x9000, 0x6000, ())
    name = profile.factory_asset_name
    asset = updater.FirmwareAsset(name, "", 4, None)
    sums = updater.FirmwareAsset("SHA256SUMS.txt", "", 96, None)
    release = updater.FirmwareRelease("test", (asset, sums), "")
    with pytest.raises(selection.SelectionError):
        selection.select_assets(profile, release, False)
    monkeypatch.setattr(updater, "fetch_text_asset", lambda _: "a" * 64 + "  " + name)
    checked = updater._apply_sums(release, name, sums.name)
    assert selection.select_assets(profile, checked, False)[0].sha256 == "a" * 64
    monkeypatch.setattr(updater, "fetch_text_asset", lambda _: ("a" * 64 + "  " + name + "\n") * 2)
    assert updater._apply_sums(release, name, sums.name) is None
    with pytest.raises(selection.SelectionError):
        selection.select_assets(profile, checked, True)


@pytest.mark.parametrize("ssid,password", [("", ""), ("a\0b", ""), ("я" * 17, ""),
                                            ("net", "A" * 7), ("net", "Z" * 64),
                                            ("net", "é" * 8), ("net", "a" * 7 + "\t")])
def test_w38_invalid_wifi(ssid, password):
    from flasher.w38 import validate_wifi
    with pytest.raises(ValueError):
        validate_wifi(ssid, password)


@pytest.mark.parametrize("ssid,password", [(" ", ""), ("О" * 16, "A" * 63), (" net ", "a" * 64)])
def test_w38_exact_wifi(profile, tmp_path, monkeypatch, ssid, password):
    data = b"\xff" * 0x42000
    path = tmp_path / "test.bin"
    path.write_bytes(data)
    segment = projects.FlashSegment(0, path, False, len(data), sha256(data).hexdigest())
    monkeypatch.setattr(wifi_flash, "splice_region", lambda src, offset, image: save(image))

    def save(image):
        dest = tmp_path / "prepared.bin"
        dest.write_bytes(data[:0x9000] + image + data[0xf000:])
        return dest

    result, = wifi_flash.prepare_wifi_nvs(replace(profile, segments=(segment,)), ssid, password, print).segments
    prepared = result.path.read_bytes()
    assert result.secret and sha256(prepared).hexdigest() == result.expected_sha256
    assert ssid.encode() + b"\0" in prepared[0x9000:0xf000]
    assert password.encode() + b"\0" in prepared[0x9000:0xf000]
    assert prepared[:0x9000] == data[:0x9000] and prepared[0xf000:] == data[0xf000:]
    assert path.read_bytes() == data


def test_w38_corruption_and_dirty_nvs(profile, monkeypatch, tmp_path):
    from flasher import ui
    image = tmp_path / profile.factory_asset_name
    downloads = []
    monkeypatch.setattr(ui, "get_cached_or_download", lambda *args, **kwargs: downloads.append(args) or image)
    data = b"\xff" * 0x42000
    with pytest.raises(ValueError, match="boot"):
        factory.required_bytes(profile, data)
    monkeypatch.setattr(factory, "required_bytes", lambda *args: pytest.fail("unexpected validation"))
    for payload, digest in [(data, "a" * 64), (data[:0x9000] + b"x" + data[0x9001:], None)]:
        image.write_bytes(payload)
        asset = updater.FirmwareAsset(image.name, "https://example.org/image", len(data),
                                      digest or sha256(payload).hexdigest())
        worker = ui.DownloadWorker(profile, "v1", (asset,), False, None, None, "")
        errors = []
        worker.error.connect(errors.append)
        worker.run()
        assert errors
        assert downloads[-1] == (profile.github_repo, "v1", asset)
    image.write_bytes(data)
    asset = asset._replace(sha256=sha256(data).hexdigest())
    monkeypatch.setattr(factory, "required_bytes", lambda *args: 32 << 20)
    worker = ui.DownloadWorker(profile, "v1", (asset,), False, None, None, "")
    prepared = []
    worker.ready.connect(prepared.append)
    worker.run()
    assert prepared[0].segments[0].path == image
    assert prepared[0].segments[0].expected_sha256 == asset.sha256


@pytest.mark.parametrize("published", [True, False])
def test_w38_github_only(profile, monkeypatch, tmp_path, published):
    from flasher import ui, w38
    from types import SimpleNamespace
    folder = tmp_path / "assets"
    folder.mkdir()
    (folder / profile.factory_asset_name).write_bytes(b"invalid")
    (folder / profile.sums_asset_name).write_bytes(b"invalid")
    monkeypatch.setattr(w38, "ASSETS", folder, raising=False)
    monkeypatch.chdir(tmp_path)
    def release(tag, name):
        return {"tag_name": tag, "assets": [
            {"name": filename, "size": 20, "browser_download_url": "https://example.org/" + filename}
            for filename in (name, profile.sums_asset_name)]}
    records = [release("ordinary", "atomfast_gw.factory.bin")]
    if published:
        records.append(release("v38", profile.factory_asset_name))
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(status_code=200, ok=True, json=lambda: records)
    monkeypatch.setattr(updater.requests, "get", get)
    monkeypatch.setattr(updater, "fetch_text_asset", lambda _: "b" * 64 + "  " + profile.factory_asset_name)
    worker = ui.FetchWorker(profile.github_repo, profile.factory_asset_name, profile.sums_asset_name)
    worker.project_key = profile.key
    errors, releases = [], []
    worker.error.connect(lambda msg, kind: errors.append(kind))
    worker.done.connect(releases.extend)
    worker.run()
    assert calls == [updater.GITHUB_API_LIST.format(owner_repo=profile.github_repo)]
    if published:
        assert not errors and [r.tag for r in releases] == ["v38"]
        assert selection.select_assets(profile, releases[0], False)[0].sha256 == "b" * 64
    else:
        assert errors == ["missing"] and not releases


def test_w38_refuses_without_reset_or_signature(profile, monkeypatch, tmp_path):
    monkeypatch.setattr(flasher, "_flash_capacity", lambda *a: pytest.fail("device access"))
    path = tmp_path / "factory.bin"
    data = b"\xff" * 0x42000
    path.write_bytes(data)
    segment = projects.FlashSegment(0, path, False, len(data), sha256(data).hexdigest())
    project = replace(profile, segments=(segment,))
    assert not flasher.flash(project, "TEST", print, erase_first=True)
    monkeypatch.setattr(factory, "required_bytes", lambda *a: 32 << 20)
    assert not flasher.flash(project, "TEST", print, erase_first=False)
