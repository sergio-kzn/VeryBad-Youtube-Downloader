"""Чтение текста локальных дорожек без запуска внешней программы."""
import html
import json
import re
import stat
from pathlib import Path
from xml.etree import ElementTree


_EXTENSIONS = {".srt", ".vtt", ".ass", ".ttml", ".json3"}
_MAX_BYTES = 16 * 1024 * 1024


def _subtitle_file(value):
    if not value:
        return None
    try:
        path = Path(value)
        if path.suffix.lower() not in _EXTENSIONS:
            return None
        info = path.stat()
        if stat.S_ISREG(info.st_mode) and info.st_size:
            return path
    except (OSError, ValueError, TypeError):
        pass
    return None


def existing_subtitles(saved):
    return [code for code, path in saved.items() if code and _subtitle_file(path)]


def _lines(source, ext):
    if ext == ".json3":
        for event in json.loads(source).get("events", []):
            yield "".join(seg.get("utf8", "") for seg in event.get("segs", []))
    elif ext == ".ass":
        for line in source.splitlines():
            if line.startswith("Dialogue:"):
                text = line.split(",", 9)[-1].replace(r"\N", "\n")
                yield re.sub(r"\{[^}]*\}", "", text)
    elif ext == ".ttml":
        for paragraph in ElementTree.fromstring(source).iter():
            if paragraph.tag.split("}")[-1] == "p":
                for part in paragraph.iter():
                    if part.tag.split("}")[-1] == "br":
                        part.text = "\n"
                yield "".join(paragraph.itertext())
    else:
        # В SRT/VTT идентификатор и время идут до текста каждой реплики.
        for block in re.split(r"\n[ \t]*\n", source):
            lines = iter(block.splitlines())
            for line in lines:
                if "-->" in line:
                    for caption in lines:
                        yield html.unescape(re.sub(r"</?[a-zA-Z0-9][^<>]*>", "", caption))
                    break


def read_subtitle_text(value):
    path = _subtitle_file(value)
    if not path:
        return ""
    try:
        with path.open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES:
            return ""
        source = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        return "\n".join(line.strip() for line in _lines(source, path.suffix.lower())
                         if line.strip())
    except (OSError, ValueError, ElementTree.ParseError, TypeError, AttributeError, RecursionError):
        return ""
