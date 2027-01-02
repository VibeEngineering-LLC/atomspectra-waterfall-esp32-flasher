"""Offline acceptance check: python -m scripts.check_w38 DIRECTORY

Supply the firmware project's signed W38 factory image and SHA256SUMS.txt.
No network requests, serial ports or firmware writes. Only test Wi-Fi data.
"""
from hashlib import sha256
from pathlib import Path
import sys
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature

from flasher import factory, flasher, projects, selection, ui, updater, w38
from flasher.wifi_flash import wipe_secret_segments


def check_work_key(original: bytes) -> None:
    expected = bytes.fromhex(w38.WORK_KEY)
    if original[0x13e8:0x13e8 + 32] != expected:
        raise ValueError("W38 bootloader key digest")
    sector = original[-4096:]
    if sha256(sector[36:812]).digest() != expected:
        raise ValueError("W38 application key digest")


def check(directory: Path) -> None:
    if not __debug__:
        raise RuntimeError("Run without -O")
    profile = projects.PROJECT_REGISTRY[projects.W38]
    image = directory / profile.factory_asset_name
    original = image.read_bytes()
    sums = directory / profile.sums_asset_name
    assets = tuple(updater.FirmwareAsset(f.name, "https://example.invalid/" + f.name,
                                         f.stat().st_size, "") for f in (image, sums))
    release = updater.FirmwareRelease("W38", assets, "")
    with patch.object(updater, "fetch_text_asset", return_value=sums.read_text(encoding="utf-8-sig")):
        verified = updater._apply_sums(release, image.name, sums.name)
    assert verified is not None
    selected = selection.select_assets(profile, verified, False)
    assert selected[0].sha256 == sha256(original).hexdigest()
    check_work_key(original)
    assert original[0x9000:0xf000] == b"\xff" * 0x6000
    for wifi in (None, (" W38-test ", "synthetic-38")):
        worker = ui.DownloadWorker(profile, verified.tag, selected, False, None, wifi, None)
        ready, errors, log = [], [], []
        worker.ready.connect(ready.append)
        worker.error.connect(errors.append)
        worker.log.connect(log.append)
        with patch.object(ui, "get_cached_or_download", return_value=image):
            worker.run()
        assert not errors and len(ready) == 1, errors
        prepared = ready[0]
        try:
            segment, = prepared.segments
            data = segment.path.read_bytes()
            assert segment.offset == 0 and segment.expected_sha256 == sha256(data).hexdigest()
            assert factory.required_bytes(prepared, data) == 32 << 20
            if wifi is None:
                assert not segment.secret and data == original
            else:
                assert segment.secret and data[:0x9000] == original[:0x9000]
                assert data[0xf000:] == original[0xf000:]
                assert all(value.encode() in data[0x9000:0xf000] for value in wifi)
                assert wifi[1] not in "".join(log)
            with patch.object(flasher, "_flash_capacity", return_value=0) as probe, \
                    patch.object(flasher, "_run_esptool", side_effect=AssertionError("unexpected I/O")):
                assert not flasher._flash_impl(prepared, "TEST", log.append, 460800, True, None)
                probe.assert_called_once()
        finally:
            if wifi and all(s.path.resolve() != image.resolve() for s in prepared.segments):
                assert wipe_secret_segments(prepared.segments)
        assert image.read_bytes() == original
    # Reach the normal signature check with the unchanged reference image.
    worker = ui.DownloadWorker(profile, verified.tag, selected, False, None, None, None)
    rejected, accepted = [], []
    worker.error.connect(rejected.append)
    worker.ready.connect(accepted.append)
    with patch.object(ui, "get_cached_or_download", return_value=image), \
            patch.object(w38.rsa, "RSAPublicNumbers") as numbers:
        verify = numbers.return_value.public_key.return_value.verify
        verify.side_effect = InvalidSignature
        worker.run()
        verify.assert_called_once()
        assert rejected and not accepted
    print("Signature rejection OK")
    print("W38 factory and Wi-Fi OK", sha256(original).hexdigest())


if __name__ == "__main__":
    check(Path(sys.argv[1]))
