"""tests/test_radex_variants.py"""

import hashlib
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from flasher import projects as projects_mod
from flasher import updater
from flasher import selection
from flasher import ui
from flasher.updater import FirmwareAsset, FirmwareRelease
from flasher.ports import PortInfo
from flasher.projects import all_projects

# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

SUMS_V1145 = (
    "090dbf56854b667cd5ceda9efb03331200e3284346fb5f937bbfa09797ff4c50 *bootloader.bin\n"
    "6d7cfc42ee26fe39bfed5c804f7090f4d3a7bc6b0b8a1d51a89fda7966e4dbe0 *firmware.factory.bin\n"
    "7d2c7ac4888bfd75cd5f56e8d61f69595121183afc81556c876732fd3782c62f *ota_data_initial.bin\n"
    "a935cc35187f60f4df7315057f45c977bafd0893cc66832d7d8a8c1a32f0c144 *partition-table.bin\n"
    "9569da3266c6678ffe2bdf4f45e5ae8d0e04031b2bee79f170fe2ff2c8a79821 *radex-gw-idf.bin\n"
)

V1145_FILES = (
    "bootloader.bin",
    "firmware.factory.bin",
    "ota_data_initial.bin",
    "partition-table.bin",
    "radex-gw-idf.bin",
    "sha256sums.txt",
)

USB_FILES = (
    "firmware-usb.factory.bin",
    "radex-gw-idf-usb.bin",
    "ota_data_initial.bin",
    "sha256sums.txt",
)

ALL_FILES = V1145_FILES + ("firmware-usb.factory.bin", "radex-gw-idf-usb.bin")

VARIANTS = (
    ("radex-usb", "firmware-usb.factory.bin", "radex-gw-idf-usb.bin"),
    ("radex-gateway", "firmware.factory.bin", "radex-gw-idf.bin"),
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class FakeResp:
    def __init__(self, status_code=200, json_data=None, content=b""):
        self.status_code = status_code
        self.ok = status_code < 400
        self.reason = "OK" if self.ok else "Not Found"
        self._json = json_data
        self.content = content
        self.text = content.decode("utf-8") if content else ""

    def json(self):
        return self._json

    def raise_for_status(self):
        if not self.ok:
            raise updater.requests.HTTPError(f"HTTP {self.status_code} {self.reason}")


def fetch_as(key):
    """Список релизов так, как его запрашивает окно: по полям проекта."""
    p = projects_mod.PROJECT_REGISTRY[key]
    return updater.fetch_releases(p.github_repo, p.factory_asset_name, p.sums_asset_name)


def api_release(tag, names):
    return {
        "tag_name": tag,
        "body": "",
        "assets": [
            {"name": n, "browser_download_url": f"https://example.test/{tag}/{n}", "size": 100}
            for n in names
        ],
    }


def sums_for(names):
    lines = []
    for n in names:
        if n == "sha256sums.txt":
            continue
        h = hashlib.sha256(n.encode()).hexdigest()
        lines.append(f"{h} *{n}\n")
    return "".join(lines)


def make_release(tag, names, no_sha=()):
    assets = tuple(
        FirmwareAsset(n, f"https://example.test/{tag}/{n}", 100, None if n in no_sha else "c" * 64)
        for n in names
    )
    return FirmwareRelease(tag, assets, "")


def prepare(state, key, release):
    cbo = state.w.cbo_project
    idx = None
    for i in range(cbo.count()):
        if cbo.itemData(i).key == key:
            idx = i
            break
    assert idx is not None, f"Project {key!r} not found in combo box"
    cbo.setCurrentIndex(idx)
    state.w._on_fetch_done([release])
    state.w.chk_wifi.setChecked(False)
    state.w.chk_erase.setChecked(False)
    state.w.chk_update.setChecked(False)


def segments_of(state):
    return [(s.offset, s.path.name) for s in state.launched[0][0].segments]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def github(monkeypatch):
    state = SimpleNamespace(releases=[], sums={})

    def fake_get(url, timeout=None, **kwargs):
        if "api.github.com" in url:
            return FakeResp(200, json_data=state.releases)
        if url in state.sums:
            return FakeResp(200, content=state.sums[url].encode("utf-8"))
        return FakeResp(404)

    monkeypatch.setattr(updater.requests, "get", fake_get)
    return state


@pytest.fixture
def window(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication.instance() or QApplication([])

    state = SimpleNamespace(w=None, dialogs=[], answer=QMessageBox.No, launched=[])

    monkeypatch.setattr(ui.FetchWorker, "start", lambda self: None)
    monkeypatch.setattr(ui.DownloadWorker, "start", ui.DownloadWorker.run)

    monkeypatch.setattr(
        ui, "list_candidates", lambda: [PortInfo("COM_TEST", "CH340", True, False)]
    )

    def fake_download(owner_repo, tag, asset, progress_cb=None):
        p = tmp_path / asset.name
        p.write_bytes(b"x")
        return p

    monkeypatch.setattr(ui, "get_cached_or_download", fake_download)
    monkeypatch.setattr("flasher.factory.required_bytes", lambda *a: 1)

    def _make_msg_cb(verb):
        def cb(parent, title, text, *a, **kw):
            state.dialogs.append((verb, text))
            return QMessageBox.No

        return cb

    monkeypatch.setattr(ui.QMessageBox, "critical", _make_msg_cb("critical"))
    monkeypatch.setattr(ui.QMessageBox, "warning", _make_msg_cb("warning"))
    monkeypatch.setattr(ui.QMessageBox, "information", _make_msg_cb("information"))

    def fake_question(parent, title, text, *a, **kw):
        state.dialogs.append(("question", text))
        return state.answer

    monkeypatch.setattr(ui.QMessageBox, "question", fake_question)

    def fake_launch(self, prj, port, erase):
        state.launched.append((prj, port, erase))

    monkeypatch.setattr(ui.MainWindow, "_launch_flash_worker", fake_launch)

    state.settings = {}
    state.reboots = []

    class Settings:
        def value(self, key, default, **kwargs):
            return state.settings.get(key, default)

        def setValue(self, key, value):
            state.settings[key] = value

    def reboot(job):
        state.reboots.append(job._ip)
        job.done.emit(True)

    monkeypatch.setattr(ui, "QSettings", lambda *args: Settings())
    monkeypatch.setattr(ui.RebootWorker, "start", reboot)
    win = ui.MainWindow()
    state.w = win
    return state


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_radex_entries_are_first_and_usb_first(window):
    projs = all_projects()
    assert [p.key for p in projs[:2]] == ["radex-usb", "radex-gateway"]
    assert "USB-кабель" in projs[0].title
    assert "Bluetooth" in projs[1].title
    cbo = window.w.cbo_project
    assert cbo.itemData(0).key == "radex-usb"
    assert cbo.itemData(1).key == "radex-gateway"


@pytest.mark.parametrize("key,factory,app", VARIANTS)
def test_variant_asset_names(key, factory, app):
    p = next(p for p in all_projects() if p.key == key)
    assert p.factory_asset_name == factory
    assert p.app_asset_name == app
    assert p.sums_asset_name == "sha256sums.txt"


def test_variants_do_not_share_files():
    projs = {p.key: p for p in all_projects()}
    names = []
    for key, _f, _a in VARIANTS:
        p = projs[key]
        names.append(p.factory_asset_name)
        names.append(p.app_asset_name)
    assert len(names) == len(set(names)), f"Names are not pairwise distinct: {names}"


def test_release_with_only_ble_files_hidden_from_usb(github):
    github.releases = [api_release("v1.14.5", V1145_FILES)]
    url = "https://example.test/v1.14.5/sha256sums.txt"
    github.sums[url] = SUMS_V1145

    with pytest.raises(updater.ReleaseNotFoundError):
        fetch_as("radex-usb")

    assert len(fetch_as("radex-gateway")) == 1


def test_release_with_only_usb_files_hidden_from_ble(github):
    github.releases = [api_release("v1.0", USB_FILES)]
    url = "https://example.test/v1.0/sha256sums.txt"
    github.sums[url] = sums_for(USB_FILES)

    assert len(fetch_as("radex-usb")) == 1

    with pytest.raises(updater.ReleaseNotFoundError):
        fetch_as("radex-gateway")


@pytest.mark.parametrize("key,factory,app", VARIANTS)
def test_release_without_checksums_is_hidden(github, key, factory, app):
    files = tuple(f for f in ALL_FILES if f != "sha256sums.txt")
    github.releases = [api_release("v1.0", files)]

    with pytest.raises(updater.ReleaseNotFoundError):
        fetch_as(key)


def test_v1145_sums_cover_all_five_files():
    d = updater.parse_sha256sums(SUMS_V1145)
    assert set(d) == {
        "bootloader.bin",
        "firmware.factory.bin",
        "ota_data_initial.bin",
        "partition-table.bin",
        "radex-gw-idf.bin",
    }
    assert d["firmware.factory.bin"].startswith("6d7cfc42")
    assert d["radex-gw-idf.bin"].startswith("9569da32")
    assert d["ota_data_initial.bin"].startswith("7d2c7ac4")


def test_v1145_update_assets_get_sha(github):
    github.releases = [api_release("v1.14.5", V1145_FILES)]
    url = "https://example.test/v1.14.5/sha256sums.txt"
    github.sums[url] = SUMS_V1145

    rels = updater.fetch_releases("owner/repo", "radex-gw-idf.bin", "sha256sums.txt")
    assert len(rels) == 1
    release = rels[0]

    proj = next(p for p in all_projects() if p.key == "radex-gateway")
    assets = selection.select_assets(proj, release, True)
    assert [a.name for a in assets] == ["radex-gw-idf.bin", "ota_data_initial.bin"]
    assert assets[0].sha256.startswith("9569da32")
    assert assets[1].sha256.startswith("7d2c7ac4")


@pytest.mark.parametrize("key,factory,app", VARIANTS)
@pytest.mark.parametrize("update", [False, True])
def test_asset_without_sha_is_refused(key, factory, app, update):
    if update:
        missing = "ota_data_initial.bin"
    else:
        missing = factory
    release = make_release("v1.0", ALL_FILES, no_sha=(missing,))
    proj = next(p for p in all_projects() if p.key == key)

    with pytest.raises(selection.SelectionError) as exc_info:
        selection.select_assets(proj, release, update)

    assert missing in str(exc_info.value)


@pytest.mark.parametrize("key,factory,app", VARIANTS)
def test_update_writes_app_and_ota_data(window, key, factory, app):
    release = make_release("v1.0", ALL_FILES)
    prepare(window, key, release)
    window.w.chk_update.setChecked(True)
    window.w._on_install()

    assert len(window.launched) == 1
    assert window.launched[0][2] is False
    assert segments_of(window) == [(0x20000, app), (0xF000, "ota_data_initial.bin")]


@pytest.mark.parametrize("key,factory,app", VARIANTS)
def test_full_image_takes_own_factory(window, key, factory, app):
    release = make_release("v1.0", ALL_FILES)
    prepare(window, key, release)
    window.w._on_install()

    assert len(window.launched) == 1
    assert segments_of(window) == [(0x0, factory)]
    assert window.dialogs == []


@pytest.mark.parametrize("key,factory,app", VARIANTS)
def test_update_without_ota_data_is_refused(window, key, factory, app):
    files = tuple(f for f in ALL_FILES if f != "ota_data_initial.bin")
    release = make_release("v1.0", files)
    prepare(window, key, release)
    window.w.chk_update.setChecked(True)
    assert not window.w.btn_install.isEnabled()
    assert "ota_data_initial.bin" in window.w.btn_install.toolTip()
    window.w._on_install()

    assert window.launched == []
    assert any(
        verb == "critical" and "ota_data_initial.bin" in text
        for verb, text in window.dialogs
    )
    assert not window.w.btn_install.isEnabled()
    window.w.chk_update.setChecked(False)
    assert window.w.btn_install.isEnabled()


@pytest.mark.parametrize("key,factory,app", VARIANTS)
def test_full_erase_asks_and_no_cancels(window, key, factory, app):
    from PySide6.QtWidgets import QMessageBox

    release = make_release("v1.0", ALL_FILES)
    prepare(window, key, release)
    window.w.chk_erase.setChecked(True)
    window.answer = QMessageBox.No
    window.w._on_install()

    assert window.launched == []
    questions = [t for v, t in window.dialogs if v == "question"]
    assert len(questions) == 1
    assert "историю измерений" in questions[0]
    assert "журнал" in questions[0]
    assert "снимки" in questions[0]
    assert window.w.btn_install.isEnabled()


@pytest.mark.parametrize("key,factory,app", VARIANTS)
def test_full_erase_yes_flashes_factory(window, key, factory, app):
    from PySide6.QtWidgets import QMessageBox

    release = make_release("v1.0", ALL_FILES)
    prepare(window, key, release)
    window.w.chk_update.setChecked(True)
    window.w.chk_erase.setChecked(True)
    assert not window.w.chk_update.isChecked()
    window.answer = QMessageBox.Yes
    window.w._on_install()

    assert len(window.launched) == 1
    assert window.launched[0][2] is True
    assert segments_of(window) == [(0x0, factory)]


def test_full_erase_requires_warning_for_other_projects(window):
    from PySide6.QtWidgets import QMessageBox

    release = make_release("v0.1.0", ("firmware.factory.bin",))
    prepare(window, "radon-gateway", release)
    window.w.chk_erase.setChecked(True)
    window.answer = QMessageBox.Yes
    window.w._on_install()

    assert len(window.launched) == 1
    assert window.dialogs[0][0] == "question"
    assert "сотрёт" in window.dialogs[0][1]

@pytest.mark.parametrize("erase", [True, False])
@pytest.mark.parametrize("ip", ["", "192.0.2.1"])
def test_waveshare_confirmation(window, erase, ip):
    window.settings["atomspectra/last_ip"] = ip
    window.w = ui.MainWindow()
    from PySide6.QtWidgets import QMessageBox
    key = "atomspectra-waveshare-s3-eth"
    name = "waveshare-s3-eth.factory.bin"
    prepare(window, key, make_release("sd6", [name]))
    window.w.chk_erase.setChecked(erase)
    window.w._on_install()
    assert not window.launched
    warning = window.dialogs[-1][1]
    assert all(word in warning for word in ("Waveshare", "спектрометр", "PoE", "USB-C"))
    assert ("удалит" in warning) == erase
    window.answer = QMessageBox.Yes
    window.w._on_install()
    assert segments_of(window) == [(0, name)]
    assert window.reboots == ([ip] if ip else [])


def test_return_to_factory_requires_confirmation(window):
    release = make_release("v1", ALL_FILES)
    prepare(window, "radex-usb", release)
    window.w.chk_update.setChecked(True)
    prepare(window, "radex-gateway", release)
    prepare(window, "radex-usb", release)
    window.w._on_install()
    assert not window.launched and "настройки" in window.dialogs[-1][1]
