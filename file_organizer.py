#!/usr/bin/env python3
"""Organize Downloads and report duplicates (Python 3.10+, Linux).

    python3 file_organizer.py                 # Preview; changes nothing
    python3 file_organizer.py --apply         # Organize loose files
    python3 file_organizer.py --undo          # Revert the most recent run
    python3 file_organizer.py --duplicates    # Read-only file/folder report
    python3 file_organizer.py --folder /path  # Preview another folder

Existing folders remain intact. Duplicate scans include subfolders but never
delete or move anything. No extra packages are required. Moves use hard links
followed by unlinking the original name, preventing overwrites without making
an extra copy on a full disk. Categories must support hard links on the same
filesystem as the source. Unsupported moves fail and retain the original.
"""

from __future__ import annotations

import argparse
import csv
import errno
import fcntl
import fnmatch
import hashlib
import io
import json
import os
import re
import stat
import sys
import time
import uuid
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path


__version__ = "2.0.0"

CATEGORIES: dict[str, tuple[str, ...]] = {
    "Documents": (
        ".pdf", ".doc", ".docx", ".odt", ".txt", ".md", ".rtf",
        ".xls", ".xlsx", ".ods", ".csv", ".tsv", ".ppt", ".pptx", ".odp",
    ),
    "Ebooks": (
        ".epub", ".mobi", ".azw3", ".djvu", ".cbz", ".cbr",
    ),
    "Images": (
        ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".bmp",
        ".tif", ".tiff", ".avif", ".heic", ".ico",
    ),
    "Videos": (
        ".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".mpeg",
        ".mpg", ".wmv",
    ),
    "Music": (
        ".mp3", ".wav", ".flac", ".ogg", ".opus", ".aac", ".m4a",
        ".wma", ".aiff",
    ),
    "Archives": (
        ".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".zip",
        ".rar", ".7z", ".tar", ".tgz", ".tbz2", ".txz", ".gz",
        ".bz2", ".xz", ".zst",
    ),
    "Packages": (
        ".deb", ".rpm", ".appimage", ".flatpak", ".flatpakref", ".snap",
        ".iso", ".img", ".dmg", ".exe", ".msi", ".apk",
    ),
    "Code": (
        ".py", ".js", ".ts", ".jsx", ".tsx", ".json", ".yaml", ".yml",
        ".toml", ".xml", ".sql", ".sh", ".html", ".css", ".ipynb", ".parquet",
    ),
    "Fonts": (
        ".ttf", ".otf", ".woff", ".woff2",
    ),
    "Subtitles": (
        ".srt", ".vtt", ".ass",
    ),
    "Torrents": (
        ".torrent",
    ),
}

UNFINISHED: tuple[str, ...] = (
    ".part", ".partial", ".crdownload", ".download", ".tmp", ".temp",
    ".swp", ".swx", ".aria2", ".opdownload", ".!qb", ".!ut",
    ".filepart", ".lock", "~",
)

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
PARTIAL_CHUNK = 64 * 1024
PARTIAL_THRESHOLD = 2 * PARTIAL_CHUNK
HASH_CHUNK = 1024 * 1024
PROGRESS_INTERVAL = 1.0

_DIR_FD_CACHE_LIMIT = 32
_MAX_SIZE_BYTES = (1 << 63) - 1

_SIZE_RE = re.compile(r"^[ \t]*(\d+(?:\.\d+)?)[ \t]*([a-zA-Z]*)[ \t]*\Z")
_SIZE_UNITS: dict[str, int] = {
    "": 1,
    "b": 1,
    "k": 1024,
    "kib": 1024,
    "kb": 1000,
    "m": 1024 ** 2,
    "mib": 1024 ** 2,
    "mb": 1000 ** 2,
    "g": 1024 ** 3,
    "gib": 1024 ** 3,
    "gb": 1000 ** 3,
    "t": 1024 ** 4,
    "tib": 1024 ** 4,
    "tb": 1000 ** 4,
}
_CONFIG_KEYS = frozenset({
    "categories",
    "extend_categories",
    "unfinished_suffixes",
    "exclude",
    "default_folder",
    "min_size",
    "by_date",
})


def _build_extensions(categories: dict[str, tuple[str, ...]]) -> list[tuple[str, str]]:
    return sorted(
        ((ext, category) for category, exts in categories.items() for ext in exts),
        key=lambda pair: len(pair[0]),
        reverse=True,
    )


EXTENSIONS = _build_extensions(CATEGORIES)


def _capture_script_stat() -> os.stat_result | None:
    try:
        return Path(__file__).resolve().lstat()
    except OSError:
        return None


SCRIPT_STAT = _capture_script_stat()


@dataclass
class Config:
    categories: dict[str, tuple[str, ...]] = field(
        default_factory=lambda: dict(CATEGORIES))
    extensions: list[tuple[str, str]] = field(
        default_factory=lambda: list(EXTENSIONS))
    unfinished_suffixes: tuple[str, ...] = UNFINISHED
    exclude: tuple[str, ...] = ()
    default_folder: Path | None = None
    min_size: int | None = None
    by_date: bool = False


@dataclass
class Move:
    source: Path
    dest_dir_parts: tuple[str, ...]
    dest_name: str
    original: os.stat_result

    @property
    def destination_rel(self) -> str:
        return "/".join((*self.dest_dir_parts, self.dest_name))


@dataclass
class _FileEntry:
    path: Path
    rel_dir_parts: tuple[str, ...]
    name: str
    rel_posix: str
    size: int
    inode: tuple[int, int]
    info: os.stat_result


@dataclass
class _FolderNode:
    path: Path
    rel_posix: str
    file_count: int
    size: int
    struct_sig: str
    children: list[tuple[str, str, _FileEntry | _FolderNode]]


@dataclass
class _FileGroup:
    size: int
    count: int
    reclaimable_bytes: int
    digest: str
    paths: list[str]


@dataclass
class _FolderGroup:
    file_count: int
    size_per_folder: int
    count: int
    reclaimable_bytes: int
    digest: str
    paths: list[str]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def label(path: Path, root: Path) -> str:
    """Quote paths to display spaces and control characters unambiguously."""
    return repr(str(path.relative_to(root)))


def human_size(size: int | float) -> str:
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TiB"


def parse_size(raw: int | str) -> int:
    """Parse a non-negative byte count or human size string (e.g. '1M', '512KiB')."""
    if isinstance(raw, bool):
        raise ValueError(f"invalid size value: {raw!r}")
    if isinstance(raw, int):
        if raw < 0:
            raise ValueError(f"size must be non-negative: {raw}")
        if raw > _MAX_SIZE_BYTES:
            raise ValueError(f"size overflows supported range: {raw}")
        return raw
    if not isinstance(raw, str):
        raise ValueError(f"invalid size value: {raw!r}")
    match = _SIZE_RE.match(raw)
    if not match:
        raise ValueError(f"invalid size string: {raw!r}")
    amount_str, unit = match.groups()
    multiplier = _SIZE_UNITS.get(unit.lower())
    if multiplier is None:
        raise ValueError(f"unknown size unit {unit!r} in {raw!r}")
    int_part = amount_str.split(".", 1)[0].lstrip("0")
    if len(int_part) > 20:
        raise ValueError(f"size overflows supported range: {raw!r}")
    try:
        if "." not in amount_str:
            value = int(amount_str) * multiplier
        else:
            with localcontext() as ctx:
                ctx.prec = max(28, len(amount_str) + 20)
                exact = Decimal(amount_str) * Decimal(multiplier)
            if exact != exact.to_integral_value():
                raise ValueError(f"size must be a whole number of bytes: {raw!r}")
            value = int(exact)
    except (InvalidOperation, OverflowError, ValueError) as error:
        if isinstance(error, ValueError) and "whole number of bytes" in str(error):
            raise
        raise ValueError(f"invalid size string: {raw!r}") from error
    if value > _MAX_SIZE_BYTES:
        raise ValueError(f"size overflows supported range: {raw!r}")
    return value


def content_signature(info: os.stat_result) -> tuple[int, int, int, int, int]:
    # A move using hard links changes ctime/link count, but not these fields.
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns)


def signature(info: os.stat_result) -> tuple[int, int, int, int, int, int]:
    return content_signature(info) + (info.st_ctime_ns,)


def _xdg_dir(env_name: str, fallback: Path) -> Path:
    value = os.environ.get(env_name)
    if value and os.path.isabs(value):
        return Path(value)
    return fallback


def default_config_path() -> Path:
    return _xdg_dir("XDG_CONFIG_HOME", Path.home() / ".config") / "file-organizer" / "config.json"


def default_history_path() -> Path:
    return (_xdg_dir("XDG_STATE_HOME", Path.home() / ".local" / "state")
            / "file-organizer" / "history.jsonl")


def resolve_default_downloads() -> Path:
    """Resolve the user's Downloads folder without executing shell code."""
    env_dir = os.environ.get("XDG_DOWNLOAD_DIR")
    if env_dir:
        expanded = os.path.expanduser(env_dir)
        if os.path.isabs(expanded):
            return Path(expanded)
    user_dirs = _xdg_dir("XDG_CONFIG_HOME", Path.home() / ".config") / "user-dirs.dirs"
    try:
        text = user_dirs.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return Path.home() / "Downloads"
    home = str(Path.home())
    chosen: Path | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or not line.startswith("XDG_DOWNLOAD_DIR="):
            continue
        value = line.split("=", 1)[1].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = value.replace('\\"', '"').replace("\\\\", "\\")
        if value == "$HOME":
            value = home
        elif value.startswith("$HOME/"):
            value = home + value[len("$HOME"):]
        elif value == "${HOME}":
            value = home
        elif value.startswith("${HOME}/"):
            value = home + value[len("${HOME}"):]
        if value:
            expanded = os.path.expanduser(value)
            if os.path.isabs(expanded):
                chosen = Path(expanded)
    return chosen if chosen is not None else Path.home() / "Downloads"


def _open_regular_read(path: Path, description: str, *, errors: str = "strict") -> io.TextIOWrapper:
    """Open an existing regular file for reading without following symlinks or blocking."""
    fd = os.open(path, FILE_FLAGS)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, f"{description} is not a regular file: {str(path)!r}")
        return os.fdopen(fd, "r", encoding="utf-8", errors=errors)
    except BaseException:
        os.close(fd)
        raise


def _validate_category_name(name: object) -> str:
    if not isinstance(name, str):
        raise ValueError(f"category name must be a string: {name!r}")
    if (not name or not name.strip() or name in (".", "..") or name.startswith(".")
            or "/" in name or "\0" in name
            or any(ord(c) < 32 or ord(c) == 127 for c in name)):
        raise ValueError(f"unsafe category name: {name!r}")
    return name


def _validate_extensions(exts: object, category: str) -> list[str]:
    if not isinstance(exts, list):
        raise ValueError(f"extensions for category {category!r} must be a list")
    result: list[str] = []
    for ext in exts:
        if not isinstance(ext, str):
            raise ValueError(f"extension in {category!r} must be a string: {ext!r}")
        normalized = ext.lower()
        if (not normalized.startswith(".") or len(normalized) <= 1 or normalized == ".."
                or "/" in normalized or "\0" in normalized):
            raise ValueError(f"invalid extension {ext!r} in category {category!r}")
        result.append(normalized)
    return result


def load_config(path: Path | None, explicit: bool) -> Config:
    """Load optional JSON configuration file with strict validation."""
    cfg_path = path if path is not None else default_config_path()
    try:
        with _open_regular_read(cfg_path, "config file") as stream:
            text = stream.read()
    except FileNotFoundError:
        if explicit:
            raise FileNotFoundError(f"config file not found: {str(cfg_path)!r}")
        return Config()
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid JSON in config {str(cfg_path)!r}: {error}") from error
    if not isinstance(raw, dict):
        raise ValueError(f"config {str(cfg_path)!r} must be a JSON object")
    unknown = set(raw.keys()) - _CONFIG_KEYS
    if unknown:
        names = ", ".join(sorted(repr(k) for k in unknown))
        raise ValueError(f"unknown config key(s) in {str(cfg_path)!r}: {names}")

    extend = raw.get("extend_categories", True)
    if not isinstance(extend, bool):
        raise ValueError("'extend_categories' must be a boolean")

    if "categories" in raw:
        raw_categories = raw["categories"]
        if not isinstance(raw_categories, dict):
            raise ValueError("'categories' must be a JSON object")
        merged: dict[str, list[str]] = (
            {cat: list(exts) for cat, exts in CATEGORIES.items()} if extend else {}
        )
        for raw_cat, raw_exts in raw_categories.items():
            cat = _validate_category_name(raw_cat)
            exts = _validate_extensions(raw_exts, cat)
            ext_set = set(exts)
            # Remove reassigned extensions from any other category to prevent ambiguity.
            for other_cat in list(merged.keys()):
                if other_cat != cat:
                    merged[other_cat] = [e for e in merged[other_cat] if e not in ext_set]
            target = merged.setdefault(cat, [])
            existing = set(target)
            for ext in exts:
                if ext not in existing:
                    target.append(ext)
                    existing.add(ext)
        categories = {cat: tuple(exts) for cat, exts in merged.items()}
    else:
        categories = dict(CATEGORIES) if extend else {}

    unfinished = UNFINISHED
    if "unfinished_suffixes" in raw:
        raw_unfinished = raw["unfinished_suffixes"]
        if not isinstance(raw_unfinished, list):
            raise ValueError("'unfinished_suffixes' must be a list of strings")
        parsed_unfinished: list[str] = []
        for item in raw_unfinished:
            if not isinstance(item, str) or not item:
                raise ValueError(f"invalid unfinished suffix: {item!r}")
            parsed_unfinished.append(item.lower())
        unfinished = tuple(parsed_unfinished)

    exclude: tuple[str, ...] = ()
    if "exclude" in raw:
        raw_exclude = raw["exclude"]
        if not isinstance(raw_exclude, list):
            raise ValueError("'exclude' must be a list of glob pattern strings")
        parsed_exclude: list[str] = []
        for item in raw_exclude:
            if not isinstance(item, str) or not item:
                raise ValueError(f"invalid exclude pattern: {item!r}")
            parsed_exclude.append(item)
        exclude = tuple(parsed_exclude)

    default_folder: Path | None = None
    if "default_folder" in raw:
        raw_folder = raw["default_folder"]
        if not isinstance(raw_folder, str) or not raw_folder:
            raise ValueError("'default_folder' must be a non-empty string path")
        default_folder = Path(raw_folder).expanduser()

    min_size: int | None = None
    if "min_size" in raw:
        min_size = parse_size(raw["min_size"])

    by_date = raw.get("by_date", False)
    if not isinstance(by_date, bool):
        raise ValueError("'by_date' must be a boolean")

    return Config(
        categories=categories,
        extensions=_build_extensions(categories),
        unfinished_suffixes=unfinished,
        exclude=exclude,
        default_folder=default_folder,
        min_size=min_size,
        by_date=by_date,
    )


def _matches_exclude(name: str, rel_posix: str, patterns: tuple[str, ...]) -> bool:
    for pattern in patterns:
        if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(rel_posix, pattern):
            return True
    return False


def skip_reason(
    name: str,
    rel_posix: str,
    info: os.stat_result | None,
    *,
    unfinished_suffixes: tuple[str, ...] = UNFINISHED,
    exclude: tuple[str, ...] = (),
    include_hidden: bool = False,
) -> str | None:
    if info is not None and stat.S_ISLNK(info.st_mode):
        return "symbolic link"
    if not include_hidden and name.startswith("."):
        return "hidden entry"
    if unfinished_suffixes and name.lower().endswith(unfinished_suffixes):
        return "unfinished/temporary entry"
    if exclude and _matches_exclude(name, rel_posix, exclude):
        return "excluded by pattern"
    if SCRIPT_STAT is not None and info is not None and os.path.samestat(info, SCRIPT_STAT):
        return "organizer script"
    return None


def category_for(filename: str, extensions: list[tuple[str, str]] = EXTENSIONS) -> str:
    lower = filename.lower()
    return next((category for extension, category in extensions
                 if lower.endswith(extension)), "Others")


def split_extension(filename: str, extensions: list[tuple[str, str]] = EXTENSIONS) -> tuple[str, str]:
    lower = filename.lower()
    suffix = next((ext for ext, _ in extensions if lower.endswith(ext)), Path(filename).suffix)
    if not suffix:
        return filename, ""
    actual_suffix = filename[-len(suffix):]
    stem = filename[:-len(suffix)]
    if not stem:
        return filename, ""
    return stem, actual_suffix


def fs_name_max(root: Path | int) -> int:
    try:
        value = os.statvfs(root).f_namemax
        return value if value > 0 else 255
    except (OSError, AttributeError):
        return 255


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8", errors="surrogateescape"))


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """Truncate text to at most max_bytes in UTF-8 without splitting characters."""
    if max_bytes <= 0:
        return ""
    result: list[str] = []
    used = 0
    for ch in text:
        size = _utf8_len(ch)
        if used + size > max_bytes:
            break
        result.append(ch)
        used += size
    return "".join(result)


def _fit_filename(stem: str, suffix: str, number: int | None, name_max: int) -> str:
    """Build 'stem.suffix' or 'stem (N).suffix' within name_max UTF-8 bytes."""
    tag = "" if number is None else f" ({number})"
    suffix_bytes = _utf8_len(suffix)
    tag_bytes = _utf8_len(tag)
    budget = name_max - suffix_bytes - tag_bytes
    if budget < 0 or (number is None and budget == 0):
        raise OSError(
            errno.ENAMETOOLONG,
            f"filename extension exceeds filesystem limit ({name_max} bytes)",
        )
    truncated_stem = _truncate_utf8(stem, budget)
    return f"{truncated_stem}{tag}{suffix}"


def unused_destination(
    path: Path,
    reserved: set[Path] | set[str],
    *,
    extensions: list[tuple[str, str]] = EXTENSIONS,
    name_max: int = 255,
    dir_fd: int | None = None,
    tried: set[str] | None = None,
) -> Path:
    """Return an unused destination Path within name_max UTF-8 bytes.

    When dir_fd is None, only `reserved` (and `tried`) are checked; pass an open
    directory fd to also check existing entries on disk.
    """
    reserved_names = {
        item.name if isinstance(item, Path) else item
        for item in reserved
        if not isinstance(item, Path) or item.parent == path.parent
    }
    name = _unused_filename(
        path.name,
        extensions,
        reserved_names,
        name_max,
        dir_fd=dir_fd,
        tried=tried,
    )
    return path.with_name(name)


def _exists_at(name: str, dir_fd: int) -> bool:
    try:
        os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False


def _unused_filename(
    filename: str,
    extensions: list[tuple[str, str]],
    reserved: set[str],
    name_max: int,
    *,
    dir_fd: int | None = None,
    tried: set[str] | None = None,
) -> str:
    """Keep both files using 'name (2).ext' within name_max bytes."""
    if tried is None:
        tried = set()
    stem, suffix = split_extension(filename, extensions)
    number = 1
    while True:
        candidate = _fit_filename(stem, suffix, None if number == 1 else number, name_max)
        number += 1
        if candidate in tried or candidate in reserved:
            continue
        tried.add(candidate)
        if dir_fd is not None and _exists_at(candidate, dir_fd):
            continue
        return candidate


def _open_existing_subdir_chain(root_fd: int, parts: tuple[str, ...] | list[str]) -> int | None:
    """Walk existing directory segments with O_NOFOLLOW; return fd or None if absent."""
    current_fd = os.dup(root_fd)
    try:
        for part in parts:
            try:
                next_fd = os.open(part, DIR_FLAGS, dir_fd=current_fd)
            except FileNotFoundError:
                return None
            except OSError as error:
                raise OSError(
                    error.errno,
                    f"directory {'/'.join(parts)!r} is not a real directory: {error.strerror}",
                ) from error
            os.close(current_fd)
            current_fd = next_fd
        result = current_fd
        current_fd = None
        return result
    finally:
        if current_fd is not None:
            os.close(current_fd)


def _open_or_create_subdir_chain(
    root_fd: int,
    parts: tuple[str, ...],
) -> tuple[int, list[str]]:
    """Open or create nested directories step-by-step using dir_fd and O_NOFOLLOW."""
    current_fd = os.dup(root_fd)
    created: list[str] = []
    rel_parts: list[str] = []
    try:
        for part in parts:
            rel_parts.append(part)
            was_created = False
            try:
                os.mkdir(part, dir_fd=current_fd)
                was_created = True
            except FileExistsError:
                pass
            next_fd = os.open(part, DIR_FLAGS, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = next_fd
            if was_created:
                created.append("/".join(rel_parts))
        result = current_fd
        current_fd = None
        return result, created
    except BaseException:
        if created:
            _cleanup_empty_dirs(root_fd, created)
        raise
    finally:
        if current_fd is not None:
            os.close(current_fd)


def _cleanup_empty_dirs(root_fd: int, rel_dirs: list[str]) -> None:
    """Attempt os.rmdir() on empty directories deepest-first using dir_fd."""
    unique = sorted(set(rel_dirs), key=lambda p: (-p.count("/"), p))
    for rel in unique:
        if not _is_safe_rel_path(rel):
            continue
        parts = rel.split("/")
        parent_fd: int | None = None
        try:
            parent_fd = _open_existing_subdir_chain(root_fd, parts[:-1])
            if parent_fd is None:
                continue
            os.rmdir(parts[-1], dir_fd=parent_fd)
        except OSError:
            pass
        finally:
            if parent_fd is not None:
                os.close(parent_fd)


def _is_safe_rel_path(rel: object) -> bool:
    if not isinstance(rel, str) or not rel or rel.startswith("/") or "\0" in rel:
        return False
    parts = rel.split("/")
    return all(part and part not in (".", "..") for part in parts)


def plan_moves(
    root: Path,
    config: Config,
    *,
    by_date: bool = False,
    exclude: tuple[str, ...] = (),
    root_fd: int | None = None,
) -> tuple[list[Move], list[str], list[str]]:
    moves: list[Move] = []
    skipped: list[str] = []
    errors: list[str] = []
    reserved: dict[tuple[str, ...], set[str]] = defaultdict(set)
    dir_fds: OrderedDict[tuple[str, ...], int] = OrderedDict()
    missing_dirs: set[tuple[str, ...]] = set()

    own_root_fd = root_fd is None
    active_root_fd = os.open(root, DIR_FLAGS) if own_root_fd else root_fd
    assert active_root_fd is not None
    name_max = fs_name_max(active_root_fd)
    try:
        # CPython's os.scandir(int_fd) takes ownership of and closes the passed fd.
        with os.scandir(os.dup(active_root_fd)) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            source = root / entry.name
            try:
                info = entry.stat(follow_symlinks=False)
                reason = skip_reason(
                    entry.name,
                    entry.name,
                    info,
                    unfinished_suffixes=config.unfinished_suffixes,
                    exclude=exclude,
                    include_hidden=False,
                )
                if reason:
                    skipped.append(f"{label(source, root)}: {reason}")
                    continue
                if stat.S_ISDIR(info.st_mode):
                    continue  # Do not split up existing project or category folders.
                if not stat.S_ISREG(info.st_mode):
                    skipped.append(f"{label(source, root)}: not a regular file")
                    continue
                category = category_for(entry.name, config.extensions)
                if by_date:
                    try:
                        dt = datetime.fromtimestamp(info.st_mtime)
                    except (OSError, OverflowError, ValueError) as error:
                        raise OSError(f"invalid modification time for date bucketing: {error}") from error
                    dest_parts: tuple[str, ...] = (category, f"{dt.year:04d}", f"{dt.month:02d}")
                else:
                    dest_parts = (category,)
                dest_fd: int | None
                if dest_parts in missing_dirs:
                    dest_fd = None
                elif dest_parts in dir_fds:
                    dir_fds.move_to_end(dest_parts)
                    dest_fd = dir_fds[dest_parts]
                else:
                    dest_fd = _open_existing_subdir_chain(active_root_fd, dest_parts)
                    if dest_fd is None:
                        missing_dirs.add(dest_parts)
                    else:
                        if len(dir_fds) >= _DIR_FD_CACHE_LIMIT:
                            _, evicted_fd = dir_fds.popitem(last=False)
                            try:
                                os.close(evicted_fd)
                            except OSError:
                                pass
                        dir_fds[dest_parts] = dest_fd
                dest_name = _unused_filename(
                    entry.name,
                    config.extensions,
                    reserved[dest_parts],
                    name_max,
                    dir_fd=dest_fd,
                )
                reserved[dest_parts].add(dest_name)
                moves.append(Move(source, dest_parts, dest_name, info))
            except OSError as error:
                errors.append(f"{label(source, root)}: {error}")
    finally:
        for fd in dir_fds.values():
            try:
                os.close(fd)
            except OSError:
                pass
        if own_root_fd:
            os.close(active_root_fd)
    return moves, skipped, errors


def move_without_overwriting(
    move: Move,
    config: Config,
    name_max: int,
    *,
    root_fd: int | None = None,
) -> tuple[str, list[str]]:
    """Move on Linux without overwriting a destination or copying file data."""
    own_root_fd = root_fd is None
    active_root_fd = os.open(move.source.parent, DIR_FLAGS) if own_root_fd else root_fd
    assert active_root_fd is not None
    target_fd: int | None = None
    created_dirs: list[str] = []
    linked = False
    try:
        target_fd, created_dirs = _open_or_create_subdir_chain(active_root_fd, move.dest_dir_parts)
        current = os.stat(move.source.name, dir_fd=active_root_fd, follow_symlinks=False)
        expected = content_signature(move.original)
        if content_signature(current) != expected:
            raise OSError("source changed since the preview; run the preview again")
        dest_name = move.dest_name
        tried: set[str] = set()
        while True:
            tried.add(dest_name)
            try:
                os.link(
                    move.source.name,
                    dest_name,
                    src_dir_fd=active_root_fd,
                    dst_dir_fd=target_fd,
                    follow_symlinks=False,
                )
                linked = True
                break
            except FileExistsError:
                dest_name = _unused_filename(
                    move.source.name,
                    config.extensions,
                    set(),
                    name_max,
                    dir_fd=target_fd,
                    tried=tried,
                )
            except OSError as error:
                if error.errno == errno.ENAMETOOLONG:
                    raise OSError(
                        errno.ENAMETOOLONG,
                        f"destination name exceeds filesystem limit ({name_max} bytes)",
                    ) from error
                raise
        dest_rel = "/".join((*move.dest_dir_parts, dest_name))
        linked_stat = os.stat(dest_name, dir_fd=target_fd, follow_symlinks=False)
        current = os.stat(move.source.name, dir_fd=active_root_fd, follow_symlinks=False)
        if content_signature(linked_stat) != expected or content_signature(current) != expected:
            raise OSError(
                "source changed during the move; original retained; "
                f"inspect possible extra link {dest_rel!r}"
            )
        try:
            os.unlink(move.source.name, dir_fd=active_root_fd)
        except OSError as error:
            raise OSError(
                error.errno,
                f"linked destination {dest_rel!r} created, but failed to remove "
                f"original {move.source.name!r} (extra hard link remains): {error.strerror}",
            ) from error
        return dest_rel, created_dirs
    except BaseException:
        if not linked and created_dirs:
            _cleanup_empty_dirs(active_root_fd, created_dirs)
        raise
    finally:
        if target_fd is not None:
            os.close(target_fd)
        if own_root_fd:
            os.close(active_root_fd)


def _ensure_private_dir(path: Path) -> None:
    """Create directories step-by-step via dir_fd without following symlinks."""
    if path.is_absolute():
        current_fd = os.open(os.sep, DIR_FLAGS)
        parts = [part for part in path.parts if part and part != os.sep]
    else:
        current_fd = os.open(".", DIR_FLAGS)
        parts = [part for part in path.parts if part and part != "."]
    try:
        for part in parts:
            was_created = False
            try:
                os.mkdir(part, 0o700, dir_fd=current_fd)
                was_created = True
            except FileExistsError:
                pass
            next_fd = os.open(part, DIR_FLAGS, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = next_fd
            if was_created:
                os.fchmod(current_fd, 0o700)
    finally:
        os.close(current_fd)


def _append_history(history_path: Path, record: dict[str, object]) -> None:
    _ensure_private_dir(history_path.parent)
    line = (json.dumps(record, ensure_ascii=True, separators=(",", ":")) + "\n").encode("utf-8")
    fd = os.open(
        history_path,
        os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK,
        0o600,
    )
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, f"history file is not a regular file: {str(history_path)!r}")
        if (info.st_mode & 0o777) != 0o600:
            os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            view = memoryview(line)
            written = 0
            while written < len(view):
                written += os.write(fd, view[written:])
            os.fsync(fd)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _load_history_runs(
    history_path: Path,
) -> tuple[list[dict[str, object]], set[str], dict[str, set[str]]]:
    """Return (run_records, undone_run_ids, partial_reverted_destinations)."""
    try:
        stream = _open_regular_read(history_path, "history file", errors="replace")
    except FileNotFoundError:
        return [], set(), {}
    runs: list[dict[str, object]] = []
    undone: set[str] = set()
    partial: dict[str, set[str]] = defaultdict(set)
    with stream:
        for line_no, raw_line in enumerate(stream, start=1):
            line = raw_line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                print(
                    f"WARNING: skipping corrupt history line {line_no} in "
                    f"{str(history_path)!r}: {error}",
                    file=sys.stderr,
                )
                continue
            if not isinstance(record, dict):
                continue
            rec_type = record.get("type")
            run_id = record.get("run_id")
            if not isinstance(run_id, str) or not run_id:
                continue
            if rec_type == "run":
                runs.append(record)
            elif rec_type == "undo":
                undone.add(run_id)
            elif rec_type == "undo_partial":
                reverted = record.get("reverted")
                if isinstance(reverted, list):
                    partial[run_id].update(d for d in reverted if isinstance(d, str))
    return runs, undone, partial


def _validate_history_move(entry: object) -> tuple[str, str, tuple[int, int, int, int, int], list[str]]:
    if not isinstance(entry, dict):
        raise ValueError("invalid move record in history")
    src = entry.get("source")
    dst = entry.get("destination")
    sig = entry.get("signature")
    created_dirs = entry.get("created_dirs", [])
    if not _is_safe_rel_path(src) or not _is_safe_rel_path(dst):
        raise ValueError(f"unsafe relative path in history entry: {entry!r}")
    if (not isinstance(sig, list) or len(sig) != 5
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in sig)):
        raise ValueError(f"invalid signature in history entry: {entry!r}")
    if not isinstance(created_dirs, list) or not all(_is_safe_rel_path(d) for d in created_dirs):
        raise ValueError(f"invalid created_dirs in history entry: {entry!r}")
    return src, dst, (sig[0], sig[1], sig[2], sig[3], sig[4]), list(created_dirs)


def _revert_single_move(
    root_fd: int,
    src_rel: str,
    dst_rel: str,
    expected: tuple[int, int, int, int, int],
    *,
    dry_run: bool,
) -> None:
    src_parts = src_rel.split("/")
    dst_parts = dst_rel.split("/")
    src_dir_fd: int | None = None
    dst_dir_fd: int | None = None
    try:
        dst_dir_fd = _open_existing_subdir_chain(root_fd, dst_parts[:-1])
        if dst_dir_fd is None:
            raise OSError(errno.ENOENT, f"destination folder missing for {dst_rel!r}")
        src_dir_fd = _open_existing_subdir_chain(root_fd, src_parts[:-1])
        if src_dir_fd is None:
            raise OSError(errno.ENOENT, f"source folder missing for {src_rel!r}")
        dst_name = dst_parts[-1]
        src_name = src_parts[-1]
        current_dst = os.stat(dst_name, dir_fd=dst_dir_fd, follow_symlinks=False)
        if content_signature(current_dst) != expected:
            raise OSError("destination file changed since it was moved; refusing to revert")
        if _exists_at(src_name, src_dir_fd):
            raise OSError(errno.EEXIST, f"original path {src_rel!r} already exists; refusing to overwrite")
        if dry_run:
            return
        os.link(
            dst_name,
            src_name,
            src_dir_fd=dst_dir_fd,
            dst_dir_fd=src_dir_fd,
            follow_symlinks=False,
        )
        linked = os.stat(src_name, dir_fd=src_dir_fd, follow_symlinks=False)
        current_dst = os.stat(dst_name, dir_fd=dst_dir_fd, follow_symlinks=False)
        if content_signature(linked) != expected or content_signature(current_dst) != expected:
            raise OSError(
                "file changed during undo; destination retained; "
                f"inspect possible extra link {src_rel!r}"
            )
        try:
            os.unlink(dst_name, dir_fd=dst_dir_fd)
        except OSError as error:
            raise OSError(
                error.errno,
                f"restored link created at {src_rel!r}, but failed to remove "
                f"destination {dst_rel!r} (extra hard link remains): {error.strerror}",
            ) from error
    finally:
        if dst_dir_fd is not None:
            os.close(dst_dir_fd)
        if src_dir_fd is not None:
            os.close(src_dir_fd)


def undo_last_run(
    history_path: Path,
    *,
    folder_filter: Path | None,
    dry_run: bool,
) -> int:
    runs, undone, partial = _load_history_runs(history_path)
    target_run: dict[str, object] | None = None
    filter_str = str(folder_filter) if folder_filter is not None else None
    for record in reversed(runs):
        run_id = record["run_id"]
        if run_id in undone:
            continue
        if filter_str is not None and record.get("root") != filter_str:
            continue
        target_run = record
        break

    if target_run is None:
        if folder_filter is not None:
            print(f"ERROR: No undoable run found for {str(folder_filter)!r}.", file=sys.stderr)
        else:
            print("ERROR: No undoable run found in history.", file=sys.stderr)
        return 1

    run_id = str(target_run["run_id"])
    raw_root = target_run.get("root")
    raw_moves = target_run.get("moves")
    if not isinstance(raw_root, str) or "\0" in raw_root or not os.path.isabs(raw_root):
        print(f"ERROR: Invalid root path in history run {run_id!r}.", file=sys.stderr)
        return 1
    if not isinstance(raw_moves, list):
        print(f"ERROR: Invalid moves list in history run {run_id!r}.", file=sys.stderr)
        return 1

    root = Path(raw_root)
    print(f"Folder: {str(root)!r}")
    print(
        f"UNDO {'DRY RUN' if dry_run else 'PLAN'} — run {run_id} "
        f"({target_run.get('timestamp', 'unknown time')})"
    )
    try:
        root_fd = os.open(root, DIR_FLAGS)
    except OSError as error:
        print(
            f"ERROR: recorded root directory is not accessible: {str(root)!r}: {error}",
            file=sys.stderr,
        )
        return 1

    already_reverted = partial.get(run_id, set())
    pending = [
        entry for entry in reversed(raw_moves)
        if not (
            isinstance(entry, dict)
            and isinstance(entry.get("destination"), str)
            and entry["destination"] in already_reverted
        )
    ]

    errors: list[str] = []
    reverted_dests: list[str] = []
    try:
        for raw_entry in pending:
            try:
                src_rel, dst_rel, expected, _ = _validate_history_move(raw_entry)
            except ValueError as error:
                errors.append(str(error))
                continue
            try:
                _revert_single_move(root_fd, src_rel, dst_rel, expected, dry_run=dry_run)
                if dry_run:
                    print(f"  WOULD REVERT: {dst_rel!r} -> {src_rel!r}")
                else:
                    print(f"REVERTED: {dst_rel!r} -> {src_rel!r}")
                reverted_dests.append(dst_rel)
            except OSError as error:
                errors.append(f"{dst_rel!r} -> {src_rel!r}: {error}")
        if not dry_run:
            reverted_set = already_reverted | set(reverted_dests)
            dirs_to_cleanup: list[str] = []
            for raw_entry in raw_moves:
                if not isinstance(raw_entry, dict):
                    continue
                dst = raw_entry.get("destination")
                if not isinstance(dst, str) or dst not in reverted_set:
                    continue
                created_dirs = raw_entry.get("created_dirs", [])
                if isinstance(created_dirs, list):
                    dirs_to_cleanup.extend(d for d in created_dirs if _is_safe_rel_path(d))
            if dirs_to_cleanup:
                _cleanup_empty_dirs(root_fd, dirs_to_cleanup)
    finally:
        os.close(root_fd)

    if dry_run:
        print(f"\nDry run: {len(reverted_dests)}/{len(pending)} moves can be reverted. Nothing changed.")
    else:
        if not errors:
            _append_history(history_path, {
                "type": "undo",
                "run_id": run_id,
                "timestamp": _utc_now_iso(),
            })
            print(f"\nReverted {len(reverted_dests)}/{len(pending)} moves. Run marked undone.")
        else:
            if reverted_dests:
                _append_history(history_path, {
                    "type": "undo_partial",
                    "run_id": run_id,
                    "timestamp": _utc_now_iso(),
                    "reverted": reverted_dests,
                })
            print(
                f"\nReverted {len(reverted_dests)}/{len(pending)} moves "
                f"({len(errors)} failed; run remains active for retry)."
            )
    for message in errors:
        print(f"ERROR: {message}", file=sys.stderr)
    return 1 if errors else 0


def show_notes(skipped: list[str], errors: list[str]) -> None:
    if skipped:
        print(f"\nSkipped {len(skipped)} entries:")
        for message in skipped[:20]:
            print(f"  {message}")
        if len(skipped) > 20:
            print(f"  ... and {len(skipped) - 20} more")
    for message in errors:
        print(f"ERROR: {message}", file=sys.stderr)


def organize(
    root: Path,
    config: Config,
    *,
    apply: bool,
    dry_run: bool,
    by_date: bool,
    summary_only: bool,
    exclude: tuple[str, ...],
    history_path: Path,
) -> int:
    effective_apply = apply and not dry_run
    root_fd = os.open(root, DIR_FLAGS)
    try:
        moves, skipped, errors = plan_moves(
            root, config, by_date=by_date, exclude=exclude, root_fd=root_fd
        )
        if effective_apply:
            print("MOVE PLAN")
        elif apply and dry_run:
            print("DRY RUN — nothing will be changed")
        else:
            print("PREVIEW — nothing will be changed")

        if not summary_only:
            for move in moves:
                print(f"  {label(move.source, root)} -> {move.destination_rel!r}")
        total = sum(move.original.st_size for move in moves)
        print(f"\n{len(moves)} loose files to organize ({human_size(total)}).")

        if effective_apply:
            name_max = fs_name_max(root_fd)
            moved = 0
            journal_moves: list[dict[str, object]] = []
            interrupted = False
            try:
                for move in moves:
                    try:
                        dest_rel, created_dirs = move_without_overwriting(
                            move, config, name_max, root_fd=root_fd
                        )
                        if not summary_only:
                            print(f"MOVED: {label(move.source, root)} -> {dest_rel!r}")
                        journal_moves.append({
                            "source": move.source.name,
                            "destination": dest_rel,
                            "signature": list(content_signature(move.original)),
                            "created_dirs": created_dirs,
                        })
                        moved += 1
                    except OSError as error:
                        errors.append(f"{label(move.source, root)}: {error}")
            except BaseException:
                interrupted = True
                raise
            finally:
                if journal_moves:
                    try:
                        _append_history(history_path, {
                            "type": "run",
                            "run_id": str(uuid.uuid4()),
                            "timestamp": _utc_now_iso(),
                            "root": str(root),
                            "moves": journal_moves,
                        })
                    except OSError as error:
                        message = f"failed to write history {str(history_path)!r}: {error}"
                        errors.append(message)
                        if interrupted:
                            print(f"ERROR: {message}", file=sys.stderr)
            print(f"\nMoved {moved}/{len(moves)} files. Existing folders kept intact.")
        else:
            if not (apply and dry_run):
                print("Run with --apply to perform these moves.")
        print("Organizing does not free disk space. Use --duplicates for a read-only report.")
        if summary_only:
            if skipped:
                print(f"Skipped {len(skipped)} entries.")
            for message in errors:
                print(f"ERROR: {message}", file=sys.stderr)
        else:
            show_notes(skipped, errors)
        return 1 if errors else 0
    finally:
        os.close(root_fd)


class _ProgressReporter:
    """Rate-limited stderr progress reporter (at most once per second)."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self.start = time.monotonic()
        self.last = self.start

    def maybe_report(self, message: str, *, force: bool = False) -> None:
        if not self.enabled:
            return
        now = time.monotonic()
        if force or now - self.last >= PROGRESS_INTERVAL:
            elapsed = now - self.start
            print(f"[{elapsed:.1f}s] {message}", file=sys.stderr, flush=True)
            self.last = now


def _open_file_read_at(parent_fd: int, name: str) -> io.BufferedReader:
    descriptor = os.open(name, FILE_FLAGS, dir_fd=parent_fd)
    try:
        return os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise


def _hash_partial_file(
    parent_fd: int,
    name: str,
    partial_cache: dict[tuple[int, int, int, int, int, int], str],
) -> tuple[str, os.stat_result, bool]:
    """Hash first 64 KiB + last 64 KiB of a stable regular file."""
    was_read = False
    with _open_file_read_at(parent_fd, name) as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise OSError("not a regular file")
        key = signature(before)
        if key not in partial_cache:
            digest = hashlib.sha256()
            head = stream.read(PARTIAL_CHUNK)
            digest.update(head)
            if before.st_size > PARTIAL_CHUNK:
                tail_pos = max(PARTIAL_CHUNK, before.st_size - PARTIAL_CHUNK)
                stream.seek(tail_pos)
                tail = stream.read(PARTIAL_CHUNK)
                digest.update(tail)
            if signature(os.fstat(stream.fileno())) != key:
                raise OSError("file changed while being read")
            partial_cache[key] = digest.hexdigest()
            was_read = True
        if signature(os.stat(name, dir_fd=parent_fd, follow_symlinks=False)) != key:
            raise OSError("file changed while being read")
        return partial_cache[key], before, was_read


def _hash_full_file(
    parent_fd: int,
    name: str,
    full_cache: dict[tuple[int, int, int, int, int, int], str],
    progress: _ProgressReporter | None = None,
    bytes_counter: list[int] | None = None,
    files_counter: list[int] | None = None,
) -> tuple[str, os.stat_result, bool]:
    """Full SHA-256 of a stable regular file; never follows symlinks or blocks on FIFOs."""
    was_read = False
    with _open_file_read_at(parent_fd, name) as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise OSError("not a regular file")
        key = signature(before)
        if key not in full_cache:
            digest = hashlib.sha256()
            while True:
                chunk = stream.read(HASH_CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
                if bytes_counter is not None:
                    bytes_counter[0] += len(chunk)
                if progress is not None and bytes_counter is not None and files_counter is not None:
                    progress.maybe_report(
                        f"Hashing: {files_counter[0]} files hashed, "
                        f"{human_size(bytes_counter[0])} read..."
                    )
            if signature(os.fstat(stream.fileno())) != key:
                raise OSError("file changed while being read")
            full_cache[key] = digest.hexdigest()
            was_read = True
        if signature(os.stat(name, dir_fd=parent_fd, follow_symlinks=False)) != key:
            raise OSError("file changed while being read")
        return full_cache[key], before, was_read


def _safe_csv_text(text: str) -> str:
    """Keep valid UTF-8 unchanged; escape lone surrogates so CSV output never crashes."""
    try:
        text.encode("utf-8", errors="strict")
        return text
    except UnicodeEncodeError:
        return text.encode("utf-8", errors="backslashreplace").decode("ascii")


def _emit_duplicate_csv(
    file_groups: list[_FileGroup],
    folder_groups: list[_FolderGroup],
) -> None:
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow([
        "kind", "group", "count", "item_size_bytes",
        "reclaimable_bytes", "file_count", "digest", "path",
    ])
    for idx, group in enumerate(file_groups, start=1):
        for path in group.paths:
            writer.writerow([
                "file", idx, group.count, group.size,
                group.reclaimable_bytes, 1, group.digest, _safe_csv_text(path),
            ])
    for idx, group in enumerate(folder_groups, start=1):
        for path in group.paths:
            writer.writerow([
                "folder", idx, group.count, group.size_per_folder,
                group.reclaimable_bytes, group.file_count, group.digest, _safe_csv_text(path),
            ])


def _emit_duplicate_json(
    root: Path,
    *,
    scanned_files: int,
    hashed_files: int,
    min_size: int,
    excluded_small: int,
    aliases_ignored: int,
    reclaimable_file_bytes: int,
    file_groups: list[_FileGroup],
    folder_groups: list[_FolderGroup],
    skipped: list[str],
    errors: list[str],
) -> None:
    payload = {
        "root": str(root),
        "version": __version__,
        "scanned_files": scanned_files,
        "hashed_files": hashed_files,
        "min_size": min_size,
        "excluded_small": excluded_small,
        "aliases_ignored": aliases_ignored,
        "reclaimable_file_bytes": reclaimable_file_bytes,
        "file_groups": [
            {
                "size": g.size,
                "count": g.count,
                "reclaimable_bytes": g.reclaimable_bytes,
                "sha256": g.digest,
                "paths": g.paths,
            }
            for g in file_groups
        ],
        "folder_groups": [
            {
                "file_count": g.file_count,
                "size_per_folder": g.size_per_folder,
                "count": g.count,
                "reclaimable_bytes": g.reclaimable_bytes,
                "digest": g.digest,
                "paths": g.paths,
            }
            for g in folder_groups
        ],
        "skipped": skipped,
        "errors": errors,
    }
    print(json.dumps(payload, indent=2, ensure_ascii=True))


def _collect_folder_inodes(node: _FolderNode, out: dict[tuple[int, int], int]) -> None:
    for kind, _, child in node.children:
        if kind == "directory":
            assert isinstance(child, _FolderNode)
            _collect_folder_inodes(child, out)
        else:
            assert isinstance(child, _FileEntry)
            out[child.inode] = child.size


def duplicate_report(
    root: Path,
    config: Config,
    *,
    min_size: int,
    output_format: str,
    exclude: tuple[str, ...],
    include_hidden: bool,
) -> int:
    skipped: list[str] = []
    errors: list[str] = []
    all_files: list[_FileEntry] = []
    folders_by_struct: dict[str, list[_FolderNode]] = defaultdict(list)
    scanned_files = 0
    excluded_small = 0
    progress = _ProgressReporter(enabled=True)

    if output_format == "text":
        print("DUPLICATE REPORT — read only; scanning file contents...", flush=True)

    # Pass 1: metadata-only recursive walk pinned with dir_fd and O_NOFOLLOW.
    def scan(
        dir_fd: int,
        directory: Path,
        rel_parts: tuple[str, ...],
        before: os.stat_result,
    ) -> _FolderNode | None:
        nonlocal scanned_files, excluded_small
        rel_dir = "/".join(rel_parts)
        struct_items: list[tuple[str, str, int | str]] = []
        children_nodes: list[tuple[str, str, _FileEntry | _FolderNode]] = []
        complete = True
        file_count = 0
        total_size = 0
        start_idx = len(all_files)
        try:
            with os.scandir(os.dup(dir_fd)) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as error:
            errors.append(f"{label(directory, root)}: {error}")
            return None

        for entry in entries:
            child = directory / entry.name
            rel_posix = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
            try:
                info = entry.stat(follow_symlinks=False)
                reason = skip_reason(
                    entry.name,
                    rel_posix,
                    info,
                    unfinished_suffixes=config.unfinished_suffixes,
                    exclude=exclude,
                    include_hidden=include_hidden,
                )
                if reason:
                    skipped.append(f"{label(child, root)}: {reason}")
                    complete = False
                    continue
                if stat.S_ISDIR(info.st_mode):
                    child_fd = os.open(entry.name, DIR_FLAGS, dir_fd=dir_fd)
                    try:
                        child_before = os.fstat(child_fd)
                        if signature(child_before) != signature(info):
                            raise OSError("directory changed during scan")
                        node = scan(child_fd, child, (*rel_parts, entry.name), child_before)
                    finally:
                        os.close(child_fd)
                    if node is None:
                        complete = False
                    else:
                        struct_items.append(("directory", entry.name, node.struct_sig))
                        children_nodes.append(("directory", entry.name, node))
                        file_count += node.file_count
                        total_size += node.size
                elif stat.S_ISREG(info.st_mode):
                    file_entry = _FileEntry(
                        path=child,
                        rel_dir_parts=rel_parts,
                        name=entry.name,
                        rel_posix=rel_posix,
                        size=info.st_size,
                        inode=(info.st_dev, info.st_ino),
                        info=info,
                    )
                    # Always include in folder structure (even 0-byte/small files).
                    struct_items.append(("file", entry.name, info.st_size))
                    children_nodes.append(("file", entry.name, file_entry))
                    file_count += 1
                    total_size += info.st_size
                    scanned_files += 1
                    if info.st_size < min_size:
                        excluded_small += 1
                    else:
                        all_files.append(file_entry)
                    progress.maybe_report(f"Scanning metadata: {scanned_files} files seen...")
                else:
                    skipped.append(f"{label(child, root)}: not a regular file/directory")
                    complete = False
            except OSError as error:
                errors.append(f"{label(child, root)}: {error}")
                complete = False

        try:
            if signature(os.fstat(dir_fd)) != signature(before):
                errors.append(f"{label(directory, root)}: directory changed during scan")
                del all_files[start_idx:]
                complete = False
        except OSError as error:
            errors.append(f"{label(directory, root)}: {error}")
            del all_files[start_idx:]
            complete = False

        if not complete:
            return None

        struct_sig = hashlib.sha256(
            json.dumps(struct_items, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        node = _FolderNode(
            path=directory,
            rel_posix=rel_dir,
            file_count=file_count,
            size=total_size,
            struct_sig=struct_sig,
            children=children_nodes,
        )
        # Empty directories contribute to a parent's structure but are not
        # listed separately as duplicates worth clearing for storage space.
        if rel_parts and file_count > 0:
            folders_by_struct[struct_sig].append(node)
        return node

    root_fd: int | None = None
    try:
        root_fd = os.open(root, DIR_FLAGS)
        root_before = os.fstat(root_fd)
        scan(root_fd, root, (), root_before)

        # Pass 2: hash only size-matched file candidates and structurally matched folders.
        partial_cache: dict[tuple[int, int, int, int, int, int], str] = {}
        full_cache: dict[tuple[int, int, int, int, int, int], str] = {}
        failed_files: set[str] = set()
        seen_inodes_hashed: set[tuple[int, int]] = set()
        bytes_counter = [0]
        hashed_counter = [0]

        def _record_hashed(inode: tuple[int, int]) -> None:
            if inode not in seen_inodes_hashed:
                seen_inodes_hashed.add(inode)
                hashed_counter[0] = len(seen_inodes_hashed)

        def _verify_unchanged(entry: _FileEntry, actual: os.stat_result) -> None:
            if content_signature(actual) != content_signature(entry.info):
                raise OSError("file changed since initial metadata scan")

        def _hash_entry_partial(entry: _FileEntry) -> tuple[str, os.stat_result, bool]:
            assert root_fd is not None
            parent_fd = _open_existing_subdir_chain(root_fd, entry.rel_dir_parts)
            if parent_fd is None:
                raise FileNotFoundError(
                    errno.ENOENT,
                    f"parent directory disappeared for {entry.rel_posix!r}",
                )
            try:
                return _hash_partial_file(parent_fd, entry.name, partial_cache)
            finally:
                os.close(parent_fd)

        def _hash_entry_full(entry: _FileEntry) -> tuple[str, os.stat_result, bool]:
            assert root_fd is not None
            parent_fd = _open_existing_subdir_chain(root_fd, entry.rel_dir_parts)
            if parent_fd is None:
                raise FileNotFoundError(
                    errno.ENOENT,
                    f"parent directory disappeared for {entry.rel_posix!r}",
                )
            try:
                return _hash_full_file(
                    parent_fd, entry.name, full_cache, progress, bytes_counter, hashed_counter
                )
            finally:
                os.close(parent_fd)

        by_size: dict[int, list[_FileEntry]] = defaultdict(list)
        for entry in all_files:
            by_size[entry.size].append(entry)

        file_groups_raw: dict[tuple[int, str], dict[tuple[int, int], _FileEntry]] = defaultdict(dict)
        aliases_by_group: dict[tuple[int, str], int] = defaultdict(int)

        for size, entries in by_size.items():
            distinct_inodes = {e.inode for e in entries}
            if len(distinct_inodes) < 2:
                continue

            if size > PARTIAL_THRESHOLD:
                partial_buckets: dict[str, list[_FileEntry]] = defaultdict(list)
                for entry in entries:
                    try:
                        p_digest, info, _ = _hash_entry_partial(entry)
                        _verify_unchanged(entry, info)
                        _record_hashed(entry.inode)
                        partial_buckets[p_digest].append(entry)
                        progress.maybe_report(
                            f"Hashing candidates: {hashed_counter[0]} files hashed..."
                        )
                    except OSError as error:
                        if entry.rel_posix not in failed_files:
                            failed_files.add(entry.rel_posix)
                            errors.append(f"{label(entry.path, root)}: {error}")
                candidate_buckets = [
                    bucket for bucket in partial_buckets.values()
                    if len({e.inode for e in bucket}) >= 2
                ]
            else:
                candidate_buckets = [entries]

            for bucket in candidate_buckets:
                for entry in bucket:
                    try:
                        digest, info, _ = _hash_entry_full(entry)
                        _verify_unchanged(entry, info)
                        _record_hashed(entry.inode)
                        group_key = (size, digest)
                        group_distinct = file_groups_raw[group_key]
                        if entry.inode in group_distinct:
                            aliases_by_group[group_key] += 1
                        else:
                            group_distinct[entry.inode] = entry
                    except OSError as error:
                        if entry.rel_posix not in failed_files:
                            failed_files.add(entry.rel_posix)
                            errors.append(f"{label(entry.path, root)}: {error}")

        file_groups: list[_FileGroup] = []
        aliases_ignored = 0
        for (size, digest), distinct in file_groups_raw.items():
            if len(distinct) < 2:
                continue
            aliases_ignored += aliases_by_group.get((size, digest), 0)
            paths = sorted(e.rel_posix for e in distinct.values())
            count = len(paths)
            file_groups.append(_FileGroup(
                size=size,
                count=count,
                reclaimable_bytes=size * (count - 1),
                digest=digest,
                paths=paths,
            ))
        file_groups.sort(key=lambda g: (-g.reclaimable_bytes, g.paths[0]))
        reclaimable_file_bytes = sum(g.reclaimable_bytes for g in file_groups)

        # Folder content digesting for structurally matching nonempty folders only.
        folder_digest_cache: dict[str, str | None] = {}

        def compute_folder_digest(node: _FolderNode) -> str | None:
            if node.rel_posix in folder_digest_cache:
                return folder_digest_cache[node.rel_posix]
            records: list[tuple[str, str, int | str]] = []
            for kind, name, child in node.children:
                if kind == "directory":
                    assert isinstance(child, _FolderNode)
                    child_digest = compute_folder_digest(child)
                    if child_digest is None:
                        folder_digest_cache[node.rel_posix] = None
                        return None
                    records.append(("directory", name, child_digest))
                else:
                    assert isinstance(child, _FileEntry)
                    if child.rel_posix in failed_files:
                        folder_digest_cache[node.rel_posix] = None
                        return None
                    try:
                        digest, info, _ = _hash_entry_full(child)
                        _verify_unchanged(child, info)
                        _record_hashed(child.inode)
                        records.append(("file", name, info.st_size, digest))
                    except OSError as error:
                        failed_files.add(child.rel_posix)
                        errors.append(f"{label(child.path, root)}: {error}")
                        folder_digest_cache[node.rel_posix] = None
                        return None
            folder_digest = hashlib.sha256(
                json.dumps(records, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            folder_digest_cache[node.rel_posix] = folder_digest
            return folder_digest

        folders_by_digest: dict[str, list[_FolderNode]] = defaultdict(list)
        for nodes in folders_by_struct.values():
            if len(nodes) < 2:
                continue
            for node in nodes:
                digest = compute_folder_digest(node)
                if digest is not None:
                    folders_by_digest[digest].append(node)

        folder_groups: list[_FolderGroup] = []
        for digest, nodes in folders_by_digest.items():
            if len(nodes) < 2:
                continue
            paths = sorted(n.rel_posix for n in nodes)
            count = len(paths)
            sample = nodes[0]
            unique_inodes: dict[tuple[int, int], int] = {}
            for node in nodes:
                _collect_folder_inodes(node, unique_inodes)
            total_unique_inode_bytes = sum(unique_inodes.values())
            folder_groups.append(_FolderGroup(
                file_count=sample.file_count,
                size_per_folder=sample.size,
                count=count,
                reclaimable_bytes=max(0, total_unique_inode_bytes - sample.size),
                digest=digest,
                paths=paths,
            ))
        folder_groups.sort(key=lambda g: (-g.reclaimable_bytes, g.paths[0]))
        hashed_files = hashed_counter[0]
    except OSError as error:
        errors.append(f"{label(root, root)}: {error}")
        file_groups = []
        folder_groups = []
        reclaimable_file_bytes = 0
        aliases_ignored = 0
        hashed_files = 0
    finally:
        if root_fd is not None:
            os.close(root_fd)

    if output_format == "json":
        _emit_duplicate_json(
            root,
            scanned_files=scanned_files,
            hashed_files=hashed_files,
            min_size=min_size,
            excluded_small=excluded_small,
            aliases_ignored=aliases_ignored,
            reclaimable_file_bytes=reclaimable_file_bytes,
            file_groups=file_groups,
            folder_groups=folder_groups,
            skipped=skipped,
            errors=errors,
        )
        return 1 if errors else 0

    if output_format == "csv":
        _emit_duplicate_csv(file_groups, folder_groups)
        if skipped:
            print(f"Skipped {len(skipped)} entries.", file=sys.stderr)
        for message in errors:
            print(f"ERROR: {message}", file=sys.stderr)
        return 1 if errors else 0

    print("\nMatching files (SHA-256 contents, regardless of filename):")
    for idx, group in enumerate(file_groups, start=1):
        print(
            f"  Group {idx}: {group.count} files, {human_size(group.size)} each "
            f"({human_size(group.reclaimable_bytes)} reclaimable)"
        )
        for rel in group.paths:
            print(f"    {rel!r}")
    if not file_groups:
        print("  None found among successfully scanned files.")

    print("\nMatching folders (relative names, structure, and file contents):")
    for idx, group in enumerate(folder_groups, start=1):
        print(
            f"  Group {idx}: {group.file_count} files, "
            f"{human_size(group.size_per_folder)} per folder"
        )
        for rel in group.paths:
            print(f"    {rel!r}")
    if not folder_groups:
        print("  None found among completely scanned nonempty folders.")

    print(
        f"\nScanned {scanned_files} files ({hashed_files} hashed). "
        f"Found {len(file_groups)} file groups and {len(folder_groups)} folder groups."
    )
    print(f"Total non-overlapping file-level reclaimable space: {human_size(reclaimable_file_bytes)}.")
    if excluded_small:
        print(
            f"Excluded {excluded_small} files smaller than {human_size(min_size)} "
            "(use --min-size 0 to include)."
        )
    if aliases_ignored:
        print(
            f"Ignored {aliases_ignored} additional hard-link names in file groups; "
            "they already share storage."
        )
    print("No files or folders were changed. Folder matches ignore permissions and dates.")
    print("Folders with skipped/unreadable entries are excluded from folder matching.")
    print("Folder groups can overlap with each other and with file groups.")
    show_notes(skipped, errors)
    return 1 if errors else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Preview Downloads organization, apply it, undo runs, or report duplicates.",
        epilog="Default: preview only. Duplicate reports never delete anything.",
    )
    parser.add_argument(
        "--folder",
        type=Path,
        default=None,
        help="folder to organize/scan (default: config default_folder or XDG Downloads)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="path to JSON config file (default: $XDG_CONFIG_HOME/file-organizer/config.json)",
    )
    parser.add_argument(
        "--history-file",
        type=Path,
        default=None,
        help="path to undo journal JSONL (default: $XDG_STATE_HOME/file-organizer/history.jsonl)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="perform the previewed file moves")
    mode.add_argument("--undo", action="store_true", help="revert the most recent recorded run")
    mode.add_argument(
        "--duplicates",
        action="store_true",
        help="read-only recursive duplicate report",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="simulate --apply or --undo without making any changes",
    )
    parser.add_argument(
        "--by-date",
        action="store_true",
        help="bucket moved files into <Category>/<YYYY>/<MM>/ based on mtime",
    )
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="print counts and totals without listing individual file moves",
    )
    parser.add_argument(
        "--min-size",
        type=str,
        default=None,
        help="minimum file size for duplicate file matching (e.g. 0, 1024, 1M; default: 1)",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json", "csv"),
        default="text",
        help="output format for --duplicates (default: text)",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="glob pattern matching entry name or relative path to skip (repeatable)",
    )
    parser.add_argument(
        "--include-hidden",
        action="store_true",
        help="include dotfiles and hidden folders during --duplicates",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"file-organizer {__version__}",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = load_config(
            args.config.expanduser() if args.config is not None else None,
            explicit=args.config is not None,
        )
        history_path = (
            args.history_file.expanduser()
            if args.history_file is not None
            else default_history_path()
        )
        combined_exclude = (*config.exclude, *args.exclude)
        effective_by_date = args.by_date or config.by_date

        if args.min_size is not None:
            min_size = parse_size(args.min_size)
        elif config.min_size is not None:
            min_size = config.min_size
        else:
            min_size = 1

        if args.undo:
            folder_filter: Path | None = None
            if args.folder is not None:
                folder_filter = args.folder.expanduser().resolve(strict=True)
                if not folder_filter.is_dir():
                    parser.error("--folder must be an existing directory")
            return undo_last_run(
                history_path,
                folder_filter=folder_filter,
                dry_run=args.dry_run,
            )

        if args.folder is not None:
            target_folder = args.folder
        elif config.default_folder is not None:
            target_folder = config.default_folder
        else:
            target_folder = resolve_default_downloads()

        root = target_folder.expanduser().resolve(strict=True)
        if not root.is_dir():
            parser.error("--folder must be an existing directory")

        if args.duplicates:
            if args.format == "text":
                print(f"Folder: {str(root)!r}")
            return duplicate_report(
                root,
                config,
                min_size=min_size,
                output_format=args.format,
                exclude=combined_exclude,
                include_hidden=args.include_hidden,
            )

        print(f"Folder: {str(root)!r}")
        return organize(
            root,
            config,
            apply=args.apply,
            dry_run=args.dry_run,
            by_date=effective_by_date,
            summary_only=args.summary_only,
            exclude=combined_exclude,
            history_path=history_path,
        )
    except (OSError, RuntimeError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped. Review the output for any moves already completed.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
