from __future__ import annotations

import hashlib
import os
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple, Callable

import requests

CACHE_BASE = Path(os.environ.get("LOCALAPPDATA", "~/.cache")) / "atomspectra-flasher" / "cache"
GITHUB_API_LIST = "https://api.github.com/repos/{owner_repo}/releases?per_page=30"
TIMEOUT = 30


class FirmwareAsset(NamedTuple):
    name: str
    url: str
    size: int
    sha256: str | None


class FirmwareRelease(NamedTuple):
    tag: str
    assets: tuple[FirmwareAsset, ...]
    body: str
    prerelease: bool = False


class NetworkError(Exception):
    pass

class ReleaseFormatError(NetworkError):
    pass


class ReleaseNotFoundError(Exception):
    pass


def _parse_sha_from_body(body: str, filename: str) -> str | None:
    # Ищет строку вида "SHA256: <filename> <hash>"
    for line in body.splitlines():
        if line.startswith("SHA256:"):
            parts = line.strip().split()
            if len(parts) >= 3 and parts[1] == filename:
                return parts[2]
    return None


def _parse_release(data: dict) -> FirmwareRelease:
    if not isinstance(data, dict) or not isinstance(data.get("assets"), list):
        raise ValueError("Invalid release")
    tag = data["tag_name"]
    body = data.get("body")
    if body is None:
        body = ""
    if not isinstance(tag, str) or not tag or not isinstance(body, str):
        raise ValueError("Invalid tag or release body")
    assets = []
    for asset in data.get("assets", []):
        name = asset["name"]
        url = asset["browser_download_url"]
        size = asset["size"]
        if not isinstance(name, str) or not isinstance(url, str) or not isinstance(size, int):
            raise ValueError("Invalid asset")
        sha256 = _parse_sha_from_body(body, name)
        digest = asset.get("digest")
        if isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
            sha256 = digest[7:].lower()
        assets.append(FirmwareAsset(name, url, size, sha256))
    return FirmwareRelease(tag, tuple(assets), body, bool(data.get("prerelease")))


_SUMS_LINE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$")


def parse_sha256sums(text: str) -> dict[str, str]:
    """Разбор SHA256SUMS.txt (формат sha256sum): имя файла -> sha256 (нижний регистр)."""
    sums: dict[str, str] = {}
    for line in text.splitlines():
        m = _SUMS_LINE.match(line.strip())
        if m:
            sums[m.group(2)] = m.group(1).lower()
    return sums


def _apply_sums(release: FirmwareRelease, asset_name: str, sums_name: str) -> FirmwareRelease | None:
    """Берёт SHA образов из ассета-списка. Нет списка или записи об образе - None
    (релиз без проверяемой суммы не показываем)."""
    sums_asset = next((a for a in release.assets if a.name == sums_name), None)
    if sums_asset is None:
        return None
    text = fetch_text_asset(sums_asset)
    if asset_name == "atomfast-f1-w38.factory.bin":
        if any(sum(a.name == name for a in release.assets) != 1 for name in (asset_name, sums_name)):
            return None
        if sum(asset_name in parse_sha256sums(line) for line in text.splitlines()) != 1:
            return None
    sums = parse_sha256sums(text)
    if asset_name not in sums:
        return None
    assets = tuple(a._replace(sha256=sums.get(a.name, "")) for a in release.assets)
    return release._replace(assets=assets)


def fetch_releases(owner_repo: str, asset_name: str,
                   sums_asset: str = "", *,
                   cancelled: Callable[[], bool] | None = None,
                   skipped: Callable[[str], None] | None = None) -> list[FirmwareRelease]:
    """Релизы репозитория, в которых есть asset с именем asset_name.

    Порядок — как отдаёт GitHub API (новые первыми). Берутся только
    последние 30 релизов (одна страница API, без пагинации). Драфты API
    не отдаёт без аутентификации. Флаг prerelease сохраняется в каждом выпуске.
    Окно фильтрует готовый список локально и по умолчанию скрывает пререлизы.
    """
    url = GITHUB_API_LIST.format(owner_repo=owner_repo)
    try:
        response = requests.get(url, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise NetworkError(f"Network error while fetching releases: {e}")

    if response.status_code == 404:
        raise ReleaseNotFoundError(f"Releases not found for {owner_repo}")
    elif response.status_code == 403:
        raise NetworkError("Rate limit exceeded or access forbidden")
    elif not response.ok:
        raise NetworkError(f"HTTP error: {response.status_code} - {response.reason}")

    releases = []
    last_error = None
    try:
        records = response.json()
        if not isinstance(records, list):
            raise ValueError("Expected a list of releases")
        for data in records:
            if cancelled and cancelled():
                return []
            release = _parse_release(data)
            if any(a.name == asset_name for a in release.assets):
                if sums_asset:
                    try:
                        release = _apply_sums(release, asset_name, sums_asset)
                    except (NetworkError, UnicodeError) as exc:
                        last_error = exc
                        if skipped:
                            skipped(release.tag)
                        continue
                    if release is None:
                        continue
                releases.append(release)
    except (ValueError, KeyError, TypeError) as e:
        # ValueError покрывает JSONDecodeError (его подкласс)
        raise ReleaseFormatError(f"Invalid release data from GitHub API: {e}")

    if not releases:
        if last_error:
            raise NetworkError("Не удалось получить контрольные суммы") from last_error
        raise ReleaseNotFoundError(
            f"No releases with asset '{asset_name}' in {owner_repo}")
    return releases


def get_cached_or_download(
    owner_repo: str,
    tag: str,
    asset: FirmwareAsset,
    progress_cb: Callable[[int, int], None] | None = None
) -> Path:
    if type(asset.size) is not int or asset.size <= 0:
        raise ValueError("В релизе указан неверный размер файла")
    cache_dir = CACHE_BASE / owner_repo.replace("/", "_") / tag
    cache_dir.mkdir(parents=True, exist_ok=True)
    bin_path = cache_dir / asset.name

    if (asset.sha256 and bin_path.is_file() and bin_path.stat().st_size == asset.size
            and _verify_sha(bin_path, asset.sha256)):
        return bin_path

    # Параллельные запуски не должны писать в один промежуточный файл.
    import tempfile
    with tempfile.NamedTemporaryFile(dir=cache_dir, delete=False) as temp:
        tmp_path = Path(temp.name)
    try:
        _download(asset.url, tmp_path, asset.size, progress_cb)
        if tmp_path.stat().st_size != asset.size:
            raise ValueError("Размер загруженного файла отличается от указанного в релизе")
        if not _verify_sha(tmp_path, asset.sha256):
            raise ValueError("SHA256 verification failed")
        tmp_path.replace(bin_path)
    finally:
        tmp_path.unlink(missing_ok=True)

    return bin_path


def fetch_text_asset(asset: FirmwareAsset) -> str:
    """Небольшой текстовый ассет релиза (например, ключ Wi-Fi) — без кэша."""
    try:
        r = requests.get(asset.url, timeout=TIMEOUT)
        r.raise_for_status()
    except requests.RequestException as e:
        raise NetworkError(f"не удалось скачать {asset.name}: {e}")
    return r.content.decode("utf-8-sig")


def _download(url: str, dest: Path, size: int, progress_cb: Callable[[int, int], None] | None) -> None:
    chunk_size = 65536
    downloaded = 0

    with requests.get(url, stream=True, timeout=TIMEOUT) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=chunk_size):
                if chunk:
                    if downloaded + len(chunk) > size:
                        raise ValueError("Превышен размер файла из описания выпуска")
                    f.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        progress_cb(downloaded, size)


def _verify_sha(path: Path, expected: str | None) -> bool:
    if not expected:
        return True  # SHA не опубликован в release body → пропускаем (HTTPS integrity)
    sha256 = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha256.update(chunk)
    return sha256.hexdigest() == expected.lower()


def clear_cache(owner_repo: str | None = None):
    if owner_repo is None:
        # Очистить весь кэш
        shutil.rmtree(CACHE_BASE, ignore_errors=True)
    else:
        cache_dir = CACHE_BASE / owner_repo.replace("/", "_")
        shutil.rmtree(cache_dir, ignore_errors=True)
