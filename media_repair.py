"""Bounded video-only byte ranges and verified MP4 repair."""
import json
import tempfile
from bisect import bisect_right
from hashlib import sha256
from urllib.parse import parse_qs, urlsplit
import logging
import os
import struct
import subprocess
from pathlib import Path

from yt_dlp.networking import Request

import app_paths
from i18n import tr

logger = logging.getLogger(__name__)


class RepairError(Exception):
    pass


def fetch_range(client, fmt, start, end, charge):
    total = fmt["filesize"]
    if not 0 <= start < end <= total or end - start >= total:
        raise RepairError(tr("Недопустимый диапазон видео"))
    headers = dict(fmt.get("http_headers") or {})
    headers.update({"Range": f"bytes={start}-{end - 1}", "Accept-Encoding": "identity"})
    with client.urlopen(Request(fmt["url"], headers=headers)) as response:
        if (response.status != 206 or response.headers.get("Content-Range")
                != f"bytes {start}-{end - 1}/{total}"):
            raise RepairError(tr("Сервер не подтвердил диапазон видео"))
        data = bytearray()
        while len(data) < end - start:
            block = response.read(min(65536, end - start - len(data)))
            if not block:
                raise RepairError(tr("Неполный фрагмент видео"))
            charge(len(block))
            data.extend(block)
    logger.info("Video range %d-%d/%d", start, end - 1, total)
    return bytes(data)


def require(condition):
    if not condition:
        raise RepairError(tr("Несовместимый индекс или фрагмент MP4"))


def uint(data, pos):
    return struct.unpack_from(">I", data, pos)[0]


def boxes(data, start=0, end=None):
    end = len(data) if end is None else end
    while start < end:
        size = uint(data, start)
        require(8 <= size <= end - start)
        yield data[start+4:start+8], start+8, start+size
        start += size


def box(data, bounds, name):
    matches = [(p, q) for tag, p, q in boxes(data, *bounds) if tag == name]
    require(len(matches) == 1)
    return matches[0]


class VideoIndex:
    """Flat faststart MP4, one constant-rate AV1 track and one audio track."""

    def __init__(self, header, mdat, size):
        self.header, self.mdat, self.size = header, mdat, size
        moov = box(header, (0, mdat), b"moov")
        tracks = {}
        for tag, p, q in boxes(header, *moov):
            if tag != b"trak":
                continue
            mdia = box(header, (p, q), b"mdia")
            h, _ = box(header, mdia, b"hdlr")
            kind = header[h+8:h+12]
            require(kind not in tracks)
            tracks[kind] = mdia
        require(set(tracks) == {b"vide", b"soun"})
        mdia = tracks[b"vide"]
        mdhd, _ = box(header, mdia, b"mdhd")
        require(header[mdhd] == 0)
        self.scale = uint(header, mdhd+12)
        stbl = box(header, box(header, mdia, b"minf"), b"stbl")
        desc, end = box(header, stbl, b"stsd")
        av, limit = box(header, (desc+8, end), b"av01")
        self.height = int.from_bytes(header[av+26:av+28], "big")
        p, q = box(header, (av+78, limit), b"av1C")
        self.config = header[p-8:q]
        ts, _ = box(header, stbl, b"stts")
        require(uint(header, ts+4) == 1)
        self.count, self.step = struct.unpack_from(">II", header, ts+8)
        require(self.count and self.step and self.scale)
        self.duration = self.count * self.step / self.scale
        sz, end = box(header, stbl, b"stsz")
        self.sizes = sz+12
        require(uint(header, sz+4) == 0 and uint(header, sz+8) == self.count
                and end == self.sizes + self.count*4)
        co, end = box(header, stbl, b"stco")
        self.offsets = co+8
        self.chunks = uint(header, co+4)
        require(end == self.offsets + self.chunks*4)
        sc, end = box(header, stbl, b"stsc")
        require(end == sc+8+12*uint(header, sc+4))
        self.runs = list(struct.iter_unpack(">III", header[sc+8:end]))
        require(self.runs and self.runs[0][0] == 1)
        self.run_starts = []
        first = 0
        for j, (chunk, length, desc) in enumerate(self.runs):
            last = self.runs[j+1][0] if j+1 < len(self.runs) else self.chunks+1
            require(chunk < last <= self.chunks+1 and length and desc == 1)
            self.run_starts.append(first)
            first += (last-chunk)*length
        require(first == self.count)
        bad = [i for i, (n,) in enumerate(struct.iter_unpack(
            ">I", header[self.sizes:self.sizes+self.count*4])) if not 0 < n <= 32 << 20]
        self.damage = (bad[0], bad[-1]) if bad else None

    def chunks_for(self, start, stop):
        require(0 <= start < stop <= self.count)
        j = bisect_right(self.run_starts, start)-1
        while start < stop:
            chunk, length, _ = self.runs[j]
            k = (start-self.run_starts[j])//length
            index = self.run_starts[j]+k*length
            yield index, length, self.offsets+4*(chunk+k-1)
            start = index+length
            if j+1 < len(self.runs) and start == self.run_starts[j+1]:
                j += 1

    def packet(self, source, i):
        start, length, pos = next(self.chunks_for(i, i+1))
        offset = uint(self.header, pos)
        for j in range(start, i):
            offset += uint(self.header, self.sizes+j*4)
        n = uint(self.header, self.sizes+i*4)
        require(0 < n <= 32 << 20 and self.mdat+8 <= offset <= self.size-n)
        with source.open("rb") as f:
            f.seek(offset)
            return f.read(n)

    def patch(self, source, output, first, packets, check=lambda: None):
        # Relocate whole affected chunks to the end of mdat. No audio offset changes.
        lo, hi = self.damage
        require(first <= lo <= hi < first+len(packets)-1 <= self.count-1)
        header = bytearray(self.header)
        extra = bytearray()
        for start, length, pos in self.chunks_for(first, first+len(packets)):
            replace = start <= hi and start+length > lo
            if replace:
                require(first <= start and start+length <= first+len(packets))
                struct.pack_into(">I", header, pos, self.size+len(extra))
            for i in range(max(start, first), min(start+length, first+len(packets))):
                packet = packets[i-first]
                if not lo <= i <= hi:
                    require(self.packet(source, i) == packet)
                if replace:
                    struct.pack_into(">I", header, self.sizes+i*4, len(packet))
                    extra.extend(packet)
        require(extra and self.size+len(extra) < 2**32)
        struct.pack_into(">I", header, self.mdat, self.size+len(extra)-self.mdat)
        with source.open("rb") as src, output.open("xb") as dst:
            dst.write(header)
            src.seek(len(header))
            while block := src.read(1024*1024):
                check()
                dst.write(block)
            dst.write(extra)


def video_index(source):
    with source.open("rb") as f:
        size = os.fstat(f.fileno()).st_size
        pos = 0
        while pos < min(size, 64 << 20):
            f.seek(pos)
            n, tag = struct.unpack(">I4s", f.read(8))
            if tag == b"mdat":
                f.seek(0)
                return VideoIndex(f.read(pos+8), pos, size)
            require(n >= 8)
            pos += n
    raise RepairError(tr("Не найден индекс MP4 перед видео"))


def scan(path, kind, *, decode, check=lambda: None, progress=None):
    cmd = [app_paths.ffmpeg_executable(), "-nostdin", "-v", "error", "-xerror",
           "-progress", "pipe:1", "-nostats", "-i", str(path), "-map", f"0:{kind}:0"]
    if not decode:
        cmd += ["-c", "copy"]
    cmd += ["-f", "null", "-"]
    stats = {}
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=errors,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        try:
            for line in proc.stdout:
                check()
                key, _, value = line.decode("ascii", "replace").strip().partition("=")
                stats[key] = value
                if progress and key == "out_time_us" and value.isdigit():
                    progress(int(value)/1e6)
            proc.wait()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        errors.seek(0)
        stderr = errors.read(300)
    if proc.returncode or stderr.strip() or stats.get("progress") != "end":
        logger.warning("Stream %s: %s", kind, stderr[:300])
        raise RepairError(tr("Ошибка проверки видео") if kind == "v" else tr("Ошибка проверки аудио"))
    if not stats.get("out_time_us", "").isdigit():
        raise RepairError(tr("Не определена длительность потока"))
    return int(stats["out_time_us"])/1e6, int(stats.get("frame", 0))


def verify(path, duration, frames=None, check=lambda: None, stage=lambda text: None):
    def decode(kind, label):
        def progress(seconds):
            if duration:
                stage(f"{label} {min(99, int(100*seconds/duration))}%")
        stage(label)
        return scan(path, kind, decode=True, check=check, progress=progress)

    audio, _ = decode("a", tr("Проверка аудио…"))
    video, count = decode("v", tr("Проверка видео…"))
    logger.info("Decoded video %.4fs (%d frames), audio %.4fs", video, count, audio)
    if (not count or min(video, audio) <= 0 or abs(video-audio) > 0.25
            or (duration and abs(audio-duration) > 1.1) or (frames and count != frames)):
        raise RepairError(tr("Длительности или число кадров не совпадают"))



def segments(head, idx, total):
    """Return byte ranges and corresponding frame spans of a flat DASH index."""
    for tag, p, end in boxes(head):
        if tag == b"sidx":
            break
    else:
        raise RepairError(tr("Нет индекса DASH"))
    init = head[:p-8]
    require(idx.config in init and uint(head, p+8) == idx.scale)
    version = head[p]
    require(version in (0, 1))
    width = 4 + 4*version
    pos = p+12
    require(not any(head[pos:pos+2*width]))
    pos += 2*width
    require(end == pos+4+12*uint(head, pos))
    offset, frame = end, 0
    result = []
    for size, ticks, flags in struct.iter_unpack(">III", head[pos+4:end]):
        require(0 < size <= 32 << 20 and ticks and not ticks % idx.step
                and flags & 0x80000000 and offset+size <= total)
        count = ticks // idx.step
        result.append((frame, count, offset, offset+size))
        frame += count
        offset += size
    require(result)
    return init, result


def packets(data, idx, first, count):
    """Read one independently decodable fragment, without transcoding."""
    moof = box(data, (), b"moof")
    traf = box(data, moof, b"traf")
    tfhd, _ = box(data, traf, b"tfhd")
    flags = uint(data, tfhd)
    require(flags in (0x2000a, 0x20038))
    require(uint(data, tfhd+8+4*bool(flags & 2)) == idx.step)
    tfdt, end = box(data, traf, b"tfdt")
    require(int.from_bytes(data[tfdt+4:end], "big") == first*idx.step)
    trun, end = box(data, traf, b"trun")
    flags = uint(data, trun)
    require(flags in (0x601, 0x205) and uint(data, trun+4) == count)
    pos, limit = box(data, (), b"mdat")
    require(pos == moof[0]-8+uint(data, trun+8))
    offset = trun+12+4*bool(flags & 4)
    stride = 8 if flags & 0x400 else 4
    require(offset+count*stride == end)
    result = []
    for j in range(offset, end, stride):
        n = uint(data, j)
        require(n and pos+n <= limit)
        # Google uses a temporal delimiter OBU which FFmpeg removes at mux.
        result.append(data[pos:pos+n].removeprefix(b"\x12\x00"))
        pos += n
    require(pos == limit and all(result))
    return result


def damaged_index(path):
    try:
        return video_index(Path(path)).damage
    except (RepairError, OSError, struct.error, IndexError):
        return None


def local_identity(source):
    stat = source.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def prepare(client, info, source, idx, work, charge, plan, duration, *, cleanup=None, check=lambda: None):
    candidates = [f for f in info["formats"] if f.get("height") == idx.height
                  and f.get("protocol") == "https" and f.get("acodec") == "none"
                  and (f.get("vcodec") or "").startswith("av01")
                  and f.get("ext") == "mp4" and f.get("filesize")]
    if len(candidates) != 1:
        raise RepairError(tr("Нет однозначного источника AV1 MP4"))
    fmt, = candidates
    total = fmt["filesize"]
    head_size = min(65536, total//8)
    plan(head_size, False)
    head = fetch_range(client, fmt, 0, head_size, charge)
    init, spans = segments(head, idx, total)
    frames = spans[-1][0]+spans[-1][1]
    require(duration and abs(frames*idx.step/idx.scale-duration) <= 1.1)
    if not idx.damage:
        return prepare_tail(client, fmt, source, idx, work, charge, plan, init, spans, head,
                            video_id=info["id"], cleanup=cleanup if cleanup is not None else [],
                            check=check)
    lo, hi = idx.damage
    require(idx.count == frames)
    for first, count, start, end in spans:
        if first < lo <= hi < first+count-1:
            break
    else:
        raise RepairError(tr("Повреждение выходит за границы фрагмента"))
    require(start >= head_size or end < total)
    plan(head_size+end-start, False)
    data = fetch_range(client, fmt, start, end, charge)
    samples = packets(data, idx, first, count)
    # A broken next sample header can also destroy the preceding frame's end.
    before = idx.packet(source, lo-1)
    replacement = samples[lo-first-1]
    if before != replacement:
        require(len(before) == len(replacement) and len(before) >= 4096
                and before[:4096] == replacement[:4096])
        idx.damage = lo-1, hi
    return frames, lambda out: idx.patch(source, out, first, samples, check)


def before_merge(info, check):
    paths = info.get("__files_to_merge") or []
    formats = info.get("requested_formats") or []
    if not paths or len(paths) != len(formats):
        raise RepairError(tr("Не найдены файлы для сборки"))
    durations = []
    for filename, fmt in zip(paths, formats):
        check()
        path = Path(filename)
        size = path.stat().st_size
        if not size or (fmt.get("filesize") and size != fmt["filesize"]):
            raise RepairError(tr("Размер потока не совпадает. Сборка отменена"))
        # Demux to null, no frame decoding or temporary media.
        kind = "a" if fmt.get("vcodec") == "none" else "v"
        seconds, _ = scan(path, kind, decode=False, check=check)
        durations.append(seconds)
    expected = info.get("duration")
    if (min(durations) <= 0 or max(durations)-min(durations) > 0.5
            or (expected and min(durations) < expected-1.1)):
        raise RepairError(tr("Поток оборван. Сборка отменена"))
    check()


def prepare_tail(client, fmt, source, idx, work, charge, plan, init, spans, head,
                 *, video_id, cleanup, check):
    """Reuse a verified GOP prefix and fetch only the overlap GOP and tail."""
    frames = spans[-1][0]+spans[-1][1]
    if idx.count >= frames:
        raise RepairError(tr("Не найден восстанавливаемый обрыв видео"))
    # Start at a sync point with enough overlap to identify the encode.
    candidates = [i for i, span in enumerate(spans) if span[0] <= idx.count-2]
    if not candidates or not candidates[-1]:
        raise RepairError(tr("Недостаточно видео для сверки с источником"))
    spans = spans[candidates[-1]:]
    first = spans[0][0]
    require(spans[0][2] > len(head))
    # A partial is ours only for this exact input, encoding, index and revision.
    revision = parse_qs(urlsplit(fmt["url"]).query).get("lmt")
    fingerprint = [video_id, str(source), local_identity(source), fmt["format_id"],
                   fmt["filesize"], revision, first, sha256(head).hexdigest()]
    key = sha256(json.dumps(fingerprint).encode()).hexdigest()
    cache = source.parent / ".verybad-repair"
    if revision:
        cache.mkdir(exist_ok=True)
        require(not cache.is_symlink() and cache.resolve().parent == source.parent.resolve())
    part = cache / f"{key}.mp4.part"
    record = part.with_suffix(".json")
    cached = 0
    digest = sha256()
    if part.exists() != record.exists():
        # No complete first checkpoint. Leave unproven files alone.
        revision = None
        part = work / "tail.mp4"
    elif part.exists():
        require(revision and part.is_file() and record.is_file()
                and not part.is_symlink() and not record.is_symlink())
        saved = json.loads(record.read_text(encoding="utf8"))
        cached = saved["segments"]
        require(saved["key"] == key and 0 < cached <= len(spans))
        length = len(init)+spans[cached-1][3]-spans[0][2]
        complete = cached == len(spans)
        with part.open("rb" if complete else "r+b") as f:
            stat = os.fstat(f.fileno())
            if complete:
                require(stat.st_size == length)
            else:
                require(stat.st_nlink == 1 and stat.st_size >= length)
            while f.tell() < length:
                check()
                block = f.read(min(1024*1024, length-f.tell()))
                require(block)
                digest.update(block)
            require(digest.hexdigest() == saved["digest"])
            if stat.st_size > length:
                f.truncate(length)  # interrupted append after the last verified fragment
    elif not revision:
        part = work / "tail.mp4"
    plan(len(head)+sum(end-start for _, _, start, end in spans[cached:]), bool(cached))
    for j in range(cached, len(spans)):
        check()
        frame, count, start, end = spans[j]
        data = fetch_range(client, fmt, start, end, charge)
        samples = packets(data, idx, frame, count)
        for i in range(frame, min(frame+count, idx.count)):
            require(idx.packet(source, i) == samples[i-frame])
        if not j:
            data = init+data
        with part.open("ab" if j else "xb") as f:
            f.write(data)
        digest.update(data)
        if revision:
            with tempfile.NamedTemporaryFile("w", dir=work, delete=False) as f:
                json.dump(dict(key=key, segments=j+1, digest=digest.hexdigest()), f)
            os.replace(f.name, record)
    if revision:
        cleanup.extend([part, record])

    def assemble(output):
        def run(*args):
            cmd = [app_paths.ffmpeg_executable(), "-nostdin", "-v", "error", "-xerror", *args]
            check()
            result = subprocess.run(cmd, cwd=work, capture_output=True,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode or result.stderr:
                logger.warning("Tail mux: %s", result.stderr[:300])
                raise RepairError(tr("Не удалось соединить видео"))
        run("-i", source, "-map", "0:v:0", "-frames:v", str(first), "-c", "copy", "prefix.mp4")
        # Only generated, fixed relative names are passed to the concat demuxer.
        if part.parent != work:
            try:
                os.link(part, work / "tail.mp4")
            except OSError:
                with part.open("rb") as src, (work / "tail.mp4").open("xb") as dst:
                    while block := src.read(1024*1024):
                        check()
                        dst.write(block)
        (work / "join.txt").write_text("file prefix.mp4\nfile tail.mp4\n", encoding="ascii")
        run("-f", "concat", "-i", "join.txt", "-i", source,
            "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", output)
    return frames, assemble
