"""Папки записей: имена и ограничение общего размера. Удаляются только свои папки."""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

log = logging.getLogger(__name__)

FOLDER_NAME = re.compile(r"\d{8}-\d{6}_[0-9a-f]{6}(_\d{3})?")


def own_folders(root: Path) -> list[Path]:
    """Папки записей моста, от старых к новым. Чужое и ссылки не трогаются."""
    if not root.is_dir():
        return []
    found = [
        p
        for p in root.iterdir()
        if FOLDER_NAME.fullmatch(p.name) and p.is_dir() and not p.is_symlink()
    ]
    return sorted(found, key=lambda p: p.name)


def folder_size(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def prune(root: Path, budget: int, keep: Path | None = None) -> None:
    """Удалять самые старые папки, пока остальные (кроме `keep`) не уложатся в `budget` байт."""
    folders = [p for p in own_folders(root) if p != keep]
    sizes = {p: folder_size(p) for p in folders}
    total = sum(sizes.values())
    for folder in folders:
        if total <= budget:
            return
        try:
            shutil.rmtree(folder)
        except OSError:
            log.warning("старую запись %s не удалить", folder.name, exc_info=True)
            continue
        total -= sizes[folder]
        log.info("запись сигналов: удалена старая папка %s (предел размера)", folder.name)
