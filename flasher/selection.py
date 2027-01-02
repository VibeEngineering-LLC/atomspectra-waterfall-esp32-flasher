"""Выбор файлов релиза и сегментов записи по проекту и режиму (без Qt)."""

from __future__ import annotations

from pathlib import Path

from .projects import FlashSegment, Project, W38
from .updater import FirmwareAsset, FirmwareRelease


class SelectionError(Exception):
    """Из релиза нельзя прошить выбранный режим."""


def wanted_names(project: Project, update: bool) -> tuple[str, ...]:
    if update:
        extras = tuple(name for _offset, name in project.update_extra_assets)
        return (project.app_asset_name, *extras)
    return (project.factory_asset_name,)


def select_assets(project: Project, release: FirmwareRelease, update: bool) -> tuple[FirmwareAsset, ...]:
    if project.key == W38 and update:
        raise SelectionError("W38 требует полного сброса.")
    names = wanted_names(project, update)
    found: list[FirmwareAsset] = []
    for name in names:
        asset = next((a for a in release.assets if a.name == name), None)
        if asset is None:
            msg = f"В релизе {release.tag} нет файла '{name}'."
            if update:
                msg += " Обновление с сохранением настроек из этого релиза невозможно."
            raise SelectionError(msg)
        if type(asset.size) is not int or asset.size <= 0:
            raise SelectionError(f"В выпуске указан неверный размер файла '{name}'.")
        if project.sums_asset_name and not asset.sha256:
            raise SelectionError(
                f"В релизе {release.tag} нет контрольной суммы для '{name}' в {project.sums_asset_name}."
            )
        found.append(asset)
    return tuple(found)


def build_segments(project: Project, paths: tuple[Path, ...], update: bool) -> tuple[FlashSegment, ...]:
    if update:
        return project.resolve_app(paths[0], tuple(paths[1:]))
    return project.resolve(paths[0])
