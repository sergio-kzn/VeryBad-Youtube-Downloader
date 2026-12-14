"""Disk-cache helpers used by the WebView2 bridge."""
import hashlib
from pathlib import Path


def thumbnail_cache_key(video_id: str, url: str, variant: str = "") -> str:
    """Keep URL-aware keys stable across app updates and cache migrations."""
    suffix = hashlib.md5(url.encode("utf-8")).hexdigest()[:8] if url else ""
    if variant:
        return f"{video_id}:{variant}:{suffix}"
    return f"{video_id}:main:{suffix}" if url else video_id


def cache_filename(key: str, prefix: str = "") -> str:
    return f"{prefix}{hashlib.md5(key.encode('utf-8')).hexdigest()}.jpg"


def directory_size(directory: Path) -> int:
    total = 0
    try:
        for path in directory.iterdir():
            if path.is_file():
                try:
                    total += path.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def clear_cache(directory: Path) -> int:
    removed = 0
    try:
        for path in directory.iterdir():
            if path.is_file():
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed
