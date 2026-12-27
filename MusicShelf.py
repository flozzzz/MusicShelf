"""MusicShelf - Local music manager for Windows, Linux and macOS."""
from __future__ import annotations

import csv
import http.client
import json
import math
import os
import random
import re
import stat
import ssl
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from itertools import product
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
AV_VERSION = "18.1.1" if sys.version_info[:2] == (3, 11) else "19.1.0"
DEPS = (f"av=={AV_VERSION}", "numpy==2.3.5")
APP = "MusicShelf"
VERSION = "1.2"
FORMATS = set(".flac .wav .wave .w64 .aiff .aif .aifc .ape .wv .tta .m4a .mp4 .alac "
              ".mp3 .aac .opus .ogg .oga .wma .mp2 .mpc .mka .tak .dsf .dff .ac3 .ofr".split())
SIDECARS = (".lrc", ".txt")
DEMUX = ("flac,wav,w64,aiff,ape,wv,tta,mov,mp4,m4a,3gp,3g2,mj2,mp3,aac,ogg,asf,"
         "mpc,mpc8,matroska,webm,tak,dsf,iff,ac3,ofr")
LOSSY = set("mp3 mp3float mp3adu mp2 mp2float mp1 mp1float aac aac_fixed aac_latm "
            "opus vorbis wmav1 wmav2 wmapro wmavoice musepack7 musepack8 ac3 eac3 "
            "ac3_fixed pcm_alaw pcm_mulaw atrac3 atrac3p cook speex gsm libopus".split())
LOSSLESS = set("flac alac ape tta tak wmalossless shorten mlp truehd".split())


def launch():
    # Keep dependencies outside the music folder and the system Python.
    if sys.argv[1:] == ["--ready"]:
        try:
            import av, numpy
        except ImportError as exc:
            print(f"Could not load PyAV and NumPy: {exc}", file=sys.stderr)
            return 1
        main()
        return 0
    if not ((3, 11) <= sys.version_info[:2] <= (3, 14)) or sys.maxsize < 2**32:
        print("Install 64-bit Python 3.11-3.14. Python 3.12 is recommended.")
        return 1
    if os.name == "nt":
        base = Path(os.environ["LOCALAPPDATA"])
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        if not base.is_absolute():
            base = Path.home() / ".cache"
    folder = base / APP / f"v1-py{sys.version_info.minor}"
    exe = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not exe.is_file() or not (folder / "pyvenv.cfg").is_file():
        print("First run. Creating a private Python environment...", flush=True)
        subprocess.run([sys.executable, "-I", "-m", "venv", str(folder)], check=True)
    probe = f'import av,numpy; assert av.__version__=="{AV_VERSION}" and numpy.__version__=="2.3.5"'
    if subprocess.run([str(exe), "-I", "-c", probe], stderr=subprocess.DEVNULL).returncode:
        print("Downloading PyAV and NumPy from PyPI. Internet access is required.", flush=True)
        subprocess.run([str(exe), "-I", "-m", "pip", "install", "--disable-pip-version-check",
                        "--only-binary=:all:", *DEPS], check=True)
    args = [str(exe), "-I", "-X", "utf8", str(Path(__file__).resolve()), "--ready"]
    if os.name != "nt":
        os.execv(str(exe), args)
    child = subprocess.Popen(args)
    while True:
        try:
            return child.wait()
        except KeyboardInterrupt:
            # The child receives Ctrl+C in the same console.
            continue


def linked(p):
    try:
        st = p.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def scan(root, recursive=True):
    paths = []
    for folder, dirs, files in os.walk(root, onerror=lambda e: print("Cannot read:", e)):
        base = Path(folder)
        dirs[:] = [d for d in dirs if recursive and not linked(base / d)]
        for name in files:
            p = base / name
            if p.suffix.lower() in FORMATS and not linked(p) and p.is_file():
                paths.append(p)
    return sorted(paths, key=lambda p: str(p).casefold())


def norm(s):
    return "".join(c for c in unicodedata.normalize("NFKC", s or "").casefold() if c.isalnum())


@dataclass(frozen=True)
class Track:
    artist: str
    album_artist: str
    album: str
    title: str
    seconds: float
    codec: str
    rate: int
    number: int = 0


def album_number(value):
    """Accept an integer, optionally followed by the total track count."""
    m = re.fullmatch(r"([0-9]{1,6})(?:\s*(?:/|of)\s*[0-9]{1,6})?", value.strip(), re.I)
    return int(m[1]) if m else 0


@contextmanager
def opened(path):
    import av
    # Open a local file object and restrict input formats.
    with path.open("rb") as fh, av.open(fh, options={"format_whitelist": DEMUX,
                                                     "protocol_whitelist": "file"}) as container:
        if not container.streams.audio:
            raise ValueError("no audio stream")
        # PyAV 17 uses Flag while newer releases use IntFlag. Match enum to enum.
        if any(not (v.disposition & av.stream.Disposition.attached_pic)
               for v in container.streams.video):
            raise ValueError("skipping a file with a video stream")
        stream = container.streams.audio[0]
        data = {}
        for meta in (container.metadata, stream.metadata):
            for k, v in meta.items():
                if v.strip():
                    data[norm(k)] = re.sub(r"[\x00-\x1f]", " ", v).strip()
        seconds = (float(stream.duration * stream.time_base) if stream.duration
                   else float(container.duration or 0) / av.time_base)
        info = Track(data.get("artist", ""), data.get("albumartist", "") or data.get("band", ""),
                     data.get("album", ""), data.get("title", ""), seconds,
                     stream.codec_context.name.lower(), stream.codec_context.sample_rate or 0,
                     album_number(data.get("track", "")) or album_number(data.get("tracknumber", ""))
                     or album_number(data.get("trck", "")))
        if not info.rate:
            raise ValueError("missing audio stream parameters")
        yield info, container, stream


def read_track(p):
    with opened(p) as (info, _, __):
        return info


# Read-only spectrum analysis.
def read_sample(container, stream, offset, count):
    import numpy as np
    if offset:
        container.seek(int(offset / stream.time_base) + (stream.start_time or 0), stream=stream)
    parts = []
    for frame in container.decode(stream):
        a = frame.to_ndarray()
        if not frame.format.is_planar:
            a = a.reshape(-1, len(frame.layout.channels)).T
        a = a[:2, :count]
        if a.dtype.kind in "iu":
            scale = float(1 << (a.dtype.itemsize * 8 - 1))
            a = a.astype(np.float32) / scale - int(a.dtype.kind == "u")
        parts.append(a)
        count -= a.shape[1]
        if count <= 0:
            break
    return np.concatenate(parts, axis=1) if parts else None


def spectrum(audio, rate):
    """Average power in 100 Hz bands without phase cancellation between channels."""
    import numpy as np
    n = 1 << max(11, round(math.log2(rate / 14)))
    if audio is None or audio.shape[1] < 4 * n:
        return None
    frames = audio[:, :audio.shape[1] // n * n].reshape(-1, n)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    frames = frames[(rms > 0.0003) & (rms >= rms.max() * 0.03)]
    if len(frames) < 3:
        return None
    power = np.mean(abs(np.fft.rfft(frames * np.hanning(n), axis=1)) ** 2, axis=0)
    bins = (np.arange(len(power)) * rate // (n * 100)).astype(int)
    bands = np.bincount(bins, weights=power) / np.maximum(1, np.bincount(bins))
    peak = bands[2:100].max()
    if peak <= 0 or not np.isfinite(peak):
        return None
    return 10 * np.log10(np.maximum(bands / peak, 1e-15))


def detect_edge(db):
    """Look for a sustained drop away from the Nyquist frequency."""
    import numpy as np
    from numpy.lib.stride_tricks import sliding_window_view
    idx = np.arange(100, min(206, len(db) - 12))
    if not len(idx):
        return None
    windows = sliding_window_view(db, 4)
    left = np.median(windows[idx - 5], axis=1)
    right = np.median(windows[idx + 1], axis=1)
    tail = np.percentile(sliding_window_view(db, 10)[idx + 2], 80, axis=1)
    drop = left - np.maximum(right, tail)
    ok = (left > -62) & (drop >= 22) & (right <= -35)
    if not ok.any():
        return None
    pos = int(np.argmax(np.where(ok, drop, -np.inf)))
    return int(idx[pos]), float(drop[pos])


BAD = "LOSSY"
CHECK = "SUSPICIOUS"
UNKNOWN = "INCONCLUSIVE"
CLEAN = "NO CLEAR SIGNS"
ERR = "ERROR"


def analyze(t, container, stream):
    import numpy as np
    c = t.codec
    if c in LOSSY or c.startswith("adpcm_"):
        return BAD, "The codec uses lossy compression"
    pcm = c.startswith(("pcm_s", "pcm_f", "pcm_u"))
    if not (pcm or c in LOSSLESS or c == "wavpack"):
        return UNKNOWN, "No reliable test for this codec"
    if t.rate < 40000 or t.rate > 384000 or t.seconds < 2:
        return UNKNOWN, "Track too short or sample rate outside the test range"
    length = min(1.25, t.seconds / 7)
    points = np.linspace(0.06 * t.seconds, 0.94 * t.seconds - length, 7)
    edges, high = [], []
    for sec in points:
        sample = read_sample(container, stream, float(sec), int(t.rate * length))
        db = spectrum(sample, t.rate)
        if db is None:
            continue
        high.append(float(np.percentile(db[100:201], 90)))
        edge = detect_edge(db)
        if edge:
            edges.append(edge)
    if len(high) < 3:
        return UNKNOWN, "Too few segments with a usable signal"
    if edges:
        center = np.median([i for i, _ in edges])
        group = [(i, d) for i, d in edges if abs(i - center) <= 3]
        if len(group) >= max(3, math.ceil(len(high) * 0.6)):
            drop = np.median([d for _, d in group])
            return CHECK, (f"Drop of {drop:.0f} dB near {center / 10:.1f} kHz "
                           f"in {len(group)}/{len(high)} segments. A mastering filter can cause this")
    if c == "wavpack":
        return UNKNOWN, "WavPack can use hybrid mode. No sharp cutoff detected"
    if np.median(high) < -65:
        return UNKNOWN, "Too little high-frequency content"
    return CLEAN, f"No consistent cutoff in {len(high)} segments. Source unverified"


def csv_safe(value):
    s = str(value)
    return "'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s


def quality(root, paths):
    counts = Counter()
    flagged = []
    report = root / f"MusicShelf_{datetime.now():%Y%m%d_%H%M%S_%f}.csv"
    print("Checking codecs and spectra. A cutoff alone cannot prove transcoding.")
    with report.open("x", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["Result", "File", "Codec", "Sample rate (Hz)", "Duration (s)", "Reason"])
        for i, path in enumerate(paths, 1):
            name = path.relative_to(root)
            t = None
            try:
                with opened(path) as (t, container, stream):
                    status, why = analyze(t, container, stream)
            except Exception as exc:
                status, why = ERR, str(exc)
            counts[status] += 1
            if status in (BAD, CHECK):
                flagged.append((status, name))
            codec = t.codec if t else "?"
            writer.writerow([status, csv_safe(name), codec, t.rate if t else "",
                             round(t.seconds) if t else "", csv_safe(why)])
            f.flush()
            print(f"[{i}/{len(paths)}] {status} | {codec} | {name}")
            if status != CLEAN:
                print("    " + why)
    print("  •  ".join(f"{k}: {v}" for k, v in counts.items()))
    if flagged:
        print("Review these files first:")
        for status, name in sorted(flagged, key=lambda x: x[0] != CHECK)[:25]:
            print(f"  {status} | {name}")
        if len(flagged) > 25:
            print(f"See the report for {len(flagged) - 25} more.")
    print("CSV report:", report.name)
    return report


# Library indexing and file moves.
def component(value):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip()
    value = value.encode("utf-16-le")[:200].decode("utf-16-le", "ignore").rstrip(". ")
    if not value:
        raise ValueError("empty folder name")
    if re.fullmatch(r"(?i)(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$)",
                    value.split(".")[0].rstrip()):
        value = "_" + value
    return value


def numbered_stem(t):
    if not t.number or not t.title.strip():
        return None
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", t.title).strip()
    # Leave room for a suffix and extension on filesystems with a 255-byte limit.
    return f"{t.number:02d} - {title}".encode("utf-8")[:230].decode("utf-8", "ignore").rstrip()


def key(p):
    return str(p).casefold()


def stem_key(p):
    return key(p.with_suffix(""))


def check_folder(root, folder):
    local = root
    for name in folder.relative_to(root).parts:
        local /= name
        if linked(local) or (local.exists() and not local.is_dir()):
            raise ValueError(f"unsafe or unavailable path: {local}")


def sidecars(p, cache):
    """Match sidecar extensions regardless of case on Linux."""
    if p.parent not in cache:
        by_stem = {}
        for f in p.parent.iterdir():
            if f.suffix.lower() in (*SIDECARS, ".cue"):
                by_stem.setdefault(stem_key(f), []).append(f)
        cache[p.parent] = by_stem
    seen = set()
    for other in cache[p.parent].get(stem_key(p), ()):
        ext = other.suffix.lower()
        if ext == ".cue":
            raise ValueError("matching CUE file found, check manually")
        if ext in seen:
            raise ValueError("multiple lyric files with the same extension")
        if linked(other):
            raise ValueError(f"lyric file is a link: {other.name}")
        if other.is_file():
            seen.add(ext)
            yield other


def plan_sort(root, paths, rename_only=False):
    plan = []
    reserved = set()
    indexed = set()
    text_cache = {}
    repeats = Counter(stem_key(p) for p in paths)
    for path in paths:
        try:
            t = read_track(path)
            name = numbered_stem(t)
            if rename_only:
                folder = path.parent
                if not name:
                    raise ValueError("missing track number or title")
            else:
                artist = t.album_artist or t.artist
                if not artist:
                    raise ValueError("missing artist tag")
                folder = root / component(artist) / component(t.album or "Unknown Album")
            stem = name or path.stem
            dst = folder / (stem + path.suffix)
            if key(dst) == key(path):
                continue
            check_folder(root, folder)
            extra = list(sidecars(path, text_cache))
            if extra and repeats[stem_key(path)] > 1:
                raise ValueError("several tracks share a lyric file")
            if key(folder) not in indexed:
                if folder.exists():
                    for item in folder.iterdir():
                        if item.suffix.lower() in FORMATS or item.suffix.lower() in SIDECARS:
                            reserved.add(stem_key(item))
                indexed.add(key(folder))
            number = 1
            while stem_key(dst) in reserved and key(dst) != key(path):
                number += 1
                dst = folder / f"{stem} ({number}){path.suffix}"
            if key(dst) == key(path):
                continue
            reserved.add(stem_key(dst))
            batch = [(path, dst)] + [(f, dst.with_suffix(f.suffix.lower())) for f in extra]
            plan.append(batch)
            print(f"  {path.relative_to(root)}  ->  {dst.relative_to(root)}",
                  " ".join("+" + x.suffix for x in extra),
                  "" if name else "(keeping filename, missing track number or title)")
        except Exception as exc:
            print(f"Skipped: {path.relative_to(root)} | {exc}")
    return plan


def unix_rename_new(src, dest):
    """Move without replacement, including on volumes without hard links."""
    import ctypes
    import errno
    libc = ctypes.CDLL(None, use_errno=True)
    old, new = os.fsencode(src), os.fsencode(dest)
    if sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        # AT_FDCWD, RENAME_NOREPLACE
        rc = libc.renameat2(-100, old, -100, new, 1)
    elif sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        rc = libc.renamex_np(old, new, 4)  # RENAME_EXCL
    else:
        return False
    if rc == 0:
        return True
    code = ctypes.get_errno()
    if code in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP):
        return False
    raise OSError(code, os.strerror(code), str(dest))


def move_new(src, dest):
    """Move a file without overwriting an existing destination."""
    if linked(src) or not src.is_file():
        raise ValueError(f"source unavailable: {src}")
    if os.name == "nt":
        src.rename(dest)
    elif not unix_rename_new(src, dest):
        # Fallback for filesystems without an atomic no-replace rename.
        os.link(src, dest)
        try:
            src.unlink()
        except OSError:
            dest.unlink()
            raise


def move_batch(root, batch):
    folder = batch[0][1].parent
    check_folder(root, folder)
    folder.mkdir(parents=True, exist_ok=True)
    check_folder(root, folder)
    done = []
    try:
        for src, dst in batch:
            move_new(src, dst)
            done.append((src, dst))
    except (Exception, KeyboardInterrupt):
        for src, dst in reversed(done):
            try:
                move_new(dst, src)
            except Exception as exc:
                print(f"Could not restore {dst} to {src}: {exc}")
        raise


def organize(root, paths, rename_only=False):
    plan = plan_sort(root, paths, rename_only=rename_only)
    print(f"Tracks to change: {len(plan)} of {len(paths)}.")
    if not plan:
        return
    if input("Apply these changes? [y/N] ").lower().strip() not in ("y", "yes"):
        print("Changes cancelled.")
        return
    moved = 0
    for batch in plan:
        try:
            move_batch(root, batch)
            moved += 1
        except Exception as exc:
            print(f"Could not process {batch[0][0]}: {exc}")
    print(f"Tracks changed: {moved} of {len(plan)}.")


# LRCLIB lyric lookups.
REQUEST_TIMEOUTS = (25, 40)
MAX_RETRY_WAIT = 90
LRCLIB_MIN_INTERVAL = 1.5
_lrclib_retry_after = 0.0


class LrcRequestError(OSError):
    def __init__(self, endpoint, reason, retryable=True, pause=False):
        super().__init__(f"/{endpoint}: {reason}")
        self.retryable = retryable
        self.pause = pause


def retry_after_seconds(value):
    """Handle both forms of the HTTP Retry-After header."""
    value = (value or "").strip()
    if value.isdigit():
        try:
            return float(int(value))
        except (OverflowError, ValueError):
            return math.inf
    if value:
        try:
            return max(0., parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    return None


class LrcClient:
    def __init__(self):
        self.next_at = 0.0
        self.responses = 0
        self.pause_reason = ""
        self.lookup_warning = None
        self.user_agent = f"MusicShelf/{VERSION} (personal music organizer)"
        contact = os.environ.get("MUSICSHELF_CONTACT", "").strip()
        if contact and contact.isascii() and contact.isprintable():
            self.user_agent += f" ({contact})"

    def request(self, endpoint, **params):
        global _lrclib_retry_after
        if self.pause_reason:
            raise LrcRequestError(endpoint, self.pause_reason, pause=True)
        req = Request("https://lrclib.net/api/" + endpoint + "?" + urlencode(params),
                      headers={"Accept": "application/json", "User-Agent": self.user_agent})
        for attempt, timeout in enumerate(REQUEST_TIMEOUTS, 1):
            wait = max(self.next_at, _lrclib_retry_after) - time.monotonic()
            if wait > MAX_RETRY_WAIT:
                remaining = f"{math.ceil(wait)} seconds" if math.isfinite(wait) else "the server's retry window"
                self.pause_reason = f"Server requested a long cooldown. Wait {remaining}."
                raise LrcRequestError(endpoint, self.pause_reason, pause=True)
            if wait > 0:
                time.sleep(wait)
            try:
                with urlopen(req, timeout=timeout) as response:
                    if response.headers.get_content_type() != "application/json":
                        raise ValueError("expected JSON from LRCLIB")
                    body = response.read(8 * 1024 * 1024 + 1)
                    if len(body) > 8 * 1024 * 1024:
                        raise ValueError("response exceeded 8 MiB")
                    result = json.loads(body)
                    if not isinstance(result, list if endpoint == "search" else dict):
                        raise ValueError("unexpected response format")
                self.responses += 1
                return result
            except HTTPError as exc:
                code = exc.code
                header_wait = retry_after_seconds(exc.headers.get("Retry-After") if exc.headers else None)
                exc.close()
                if code == 404:
                    self.responses += 1
                    return None
                retryable = code in (408, 425, 429) or 500 <= code <= 599
                reason = f"HTTP {code} {exc.reason}"
                delay = 3.0 * attempt
                if header_wait is not None and retryable:
                    delay = max(delay, header_wait) + random.uniform(0.1, 0.8)
                    _lrclib_retry_after = max(_lrclib_retry_after, time.monotonic() + delay)
                elif code == 429:
                    delay = 15.0 * attempt + random.uniform(0.1, 0.8)
                    _lrclib_retry_after = max(_lrclib_retry_after, time.monotonic() + delay)
                pause = code in (401, 403) or (retryable and delay > MAX_RETRY_WAIT)
                if code == 429 and attempt == len(REQUEST_TIMEOUTS):
                    pause = True
                if pause:
                    self.pause_reason = reason
                    if code == 429 or header_wait is not None:
                        remaining = f"{math.ceil(delay)} seconds" if math.isfinite(delay) else "the server's retry window"
                        self.pause_reason += f"; retry after {remaining}"
                    raise LrcRequestError(endpoint, self.pause_reason, retryable=retryable, pause=True) from exc
                if not retryable:
                    raise LrcRequestError(endpoint, reason, retryable=False) from exc
                problem = LrcRequestError(endpoint, reason)
            except (URLError, TimeoutError, ConnectionError, OSError,
                    http.client.HTTPException, ValueError) as exc:
                # URLError may wrap socket, DNS or TLS failures.
                cause = exc.reason if isinstance(exc, URLError) else exc
                if isinstance(cause, ssl.SSLCertVerificationError):
                    self.pause_reason = f"TLS certificate verification failed: {cause}"
                    raise LrcRequestError(endpoint, self.pause_reason,
                                          retryable=False, pause=True) from exc
                reason = (f"Timed out after {timeout}s ({cause})"
                          if isinstance(cause, TimeoutError) else f"{type(cause).__name__}: {cause}")
                delay = 2.0 * attempt + random.uniform(0.1, 0.8)
                problem = LrcRequestError(endpoint, reason)
            finally:
                self.next_at = time.monotonic() + LRCLIB_MIN_INTERVAL

            if attempt == len(REQUEST_TIMEOUTS):
                raise problem
            wait_for = max(delay, LRCLIB_MIN_INTERVAL)
            self.next_at = max(self.next_at, time.monotonic() + wait_for)
            print(f"\n    {problem}. Retrying in {math.ceil(wait_for)}s "
                  f"(attempt {attempt + 1}/{len(REQUEST_TIMEOUTS)}, timeout "
                  f"{REQUEST_TIMEOUTS[attempt]}s)...", flush=True)


TIMESTAMP = re.compile(r"(?m)^[ \t]*\[(\d{1,3}):([0-5]\d)(?:[.:](\d{1,3}))?\][ \t]*(.*)$")


def valid_lrc(text, duration):
    # Empty timestamped lines at the end of a song are valid.
    times = [int(m) * 60 + int(s) + float("0." + (f or "0"))
             for m, s, f, line in TIMESTAMP.findall(text) if line.strip()]
    untimed = [line for line in text.splitlines() if line.strip() and not TIMESTAMP.match(line)
               and not re.fullmatch(r"\s*\[[a-zA-Z]+:.*\]\s*", line)]
    return (not untimed and bool(times) and times == sorted(times) and times[-1] <= duration + 3
            and (len(times) == 1 or len(set(times)) > 1))


def song_info(t, path):
    stem = re.sub(r"^\s*\d{1,3}(?:[.)_-]|\s+-)?\s+", "", path.stem)
    parts = re.split(r"\s+[-–—]\s+", stem, maxsplit=1)
    artist = t.artist or (parts[0] if len(parts) == 2 else t.album_artist)
    title = t.title or parts[-1]
    if not t.title and len(parts) == 1 and artist and norm(title) == norm(artist):
        title = ""
    return artist.strip(), title.strip()


def without_feat(s):
    return re.split(r"(?i)\s+[(\[]?(?:feat(?:uring)?|ft)\.?\s+", s, maxsplit=1)[0].strip()


def lookup(client, t, artist, title):
    plain = None
    instrumental = False
    queries = []
    if t.album and 1 <= round(t.seconds) <= 3600:
        queries.append(("get", dict(artist_name=artist, track_name=title,
                                    album_name=t.album, duration=round(t.seconds))))
    queries.append(("search", dict(artist_name=artist, track_name=title)))
    short = (without_feat(artist), without_feat(title))
    if short != (artist, title):
        queries.append(("search", dict(artist_name=short[0], track_name=short[1])))
    best_plain = (-1, -999)
    problems = []
    for endpoint, params in queries:
        try:
            result = client.request(endpoint, **params)
        except LrcRequestError as exc:
            problems.append(exc)
            print(f"\n    Lookup failed: {exc}", flush=True)
            if exc.pause:
                break
            # A failed exact lookup must not block the independent keyword search.
            continue
        records = result if isinstance(result, list) else [result]
        synced = []
        for rec in records:
            if not isinstance(rec, dict):
                continue
            name = rec.get("trackName") or rec.get("name") or ""
            who = rec.get("artistName") or ""
            if norm(without_feat(who)) != norm(short[0]) or norm(without_feat(name)) != norm(short[1]):
                continue
            try:
                diff = abs(float(rec["duration"]) - t.seconds)
            except (KeyError, TypeError, ValueError):
                continue
            if not diff <= 2.0:
                continue
            same_album = bool(t.album) and norm(rec.get("albumName")) == norm(t.album)
            score = (int(same_album), -diff)
            if rec.get("instrumental"):
                instrumental = True
                if endpoint == "get" and same_album:
                    return "", "Instrumental"
                continue
            lrc = (rec.get("syncedLyrics") or "").strip().lstrip("\ufeff")
            txt = (rec.get("plainLyrics") or "").strip()
            if lrc and valid_lrc(lrc, t.seconds):
                synced.append((score, lrc))
            if txt and score > best_plain:
                best_plain, plain = score, txt
        if synced:
            return ".lrc", max(synced, key=lambda pair: pair[0])[1]
    if plain:
        if problems:
            client.lookup_warning = problems[-1]
        return ".txt", plain
    if instrumental:
        return "", "Instrumental"
    if problems:
        # A partial search cannot establish that a matching record is absent.
        raise next((p for p in reversed(problems) if p.pause),
                   next((p for p in reversed(problems) if p.retryable), problems[-1]))
    return "", "No matching version"


def save_text(dest, text):
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False, suffix=".part",
                                     encoding="utf-8", mode="w", newline="\r\n") as out:
        temp = Path(out.name)
        try:
            out.write(text.replace("\r\n", "\n").replace("\r", "\n").strip() + "\n")
            out.close()
            move_new(temp, dest)
        finally:
            out.close()
            temp.unlink(missing_ok=True)


def existing_lyric(path, extension):
    """Find a sidecar with the given extension, including uppercase variants."""
    suffixes = (extension,)
    if os.name != "nt":
        suffixes = tuple("." + "".join(chars)
                         for chars in product(*[(c, c.upper()) for c in extension[1:]]))
    for suffix in suffixes:
        dest = path.with_suffix(suffix)
        if linked(dest) or dest.exists():
            return dest
    return None


def lyric_present(path, extension):
    try:
        file = existing_lyric(path, extension)
        return file is not None and not linked(file) and file.is_file() and file.stat().st_size > 0
    except OSError:
        return False


def fetch_one(client, p):
    client.lookup_warning = None
    if lyric_present(p, ".lrc"):
        return "Already have LRC"
    if existing_lyric(p, ".lrc") is not None:
        return "Existing LRC is empty or unavailable"
    t = read_track(p)
    artist, title = song_info(t, p)
    if not norm(artist) or not norm(title) or t.seconds <= 0:
        return "Missing metadata"
    ext, text = lookup(client, t, artist, title)
    if not ext:
        return text
    if lyric_present(p, ext):
        return "Already have " + ext[1:].upper()
    if existing_lyric(p, ext) is not None:
        return "Existing " + ext[1:].upper() + " is empty or unavailable"
    save_text(p.with_suffix(ext), text)
    return "Saved " + ext[1:].upper()


@dataclass
class LyricOutcome:
    status: str
    detail: str = ""
    retryable: bool = False


def print_lyrics_summary(root, paths, outcomes):
    """Inventory every track, including those not reached before an outage or Ctrl+C."""
    groups = {"LRC": [], "TXT": [], "Instrumental": [], "Missing": []}
    for p in paths:
        result = outcomes.get(p, LyricOutcome("Not checked (interrupted)"))
        if lyric_present(p, ".lrc"):
            group = "LRC"
        elif lyric_present(p, ".txt"):
            group = "TXT"
        elif result.status == "Instrumental":
            group = "Instrumental"
        else:
            group = "Missing"
        groups[group].append((p, result))

    print("\n" + "=" * 66 + "\nLYRICS SUMMARY")
    for label, group in (("Synced LRC", "LRC"), ("Plain TXT only", "TXT"),
                         ("Instrumental", "Instrumental"), ("No lyrics file", "Missing")):
        print(f"  {label:<18} {len(groups[group]):>5}")
    print(f"  {'Total tracks':<18} {len(paths):>5}")

    for heading, name in (
        ("MISSING LYRICS (no LRC or TXT)", "Missing"),
        ("PLAIN TEXT ONLY (no synced LRC)", "TXT"),
        ("INSTRUMENTAL TRACKS (no lyrics expected)", "Instrumental"),
    ):
        items = groups[name]
        print(f"\n{heading}: {len(items)}")
        if not items:
            print("  None")
        for p, result in items:
            reason = result.status + (f": {result.detail}" if result.detail else "")
            print(f"  {p.relative_to(root)} | {reason}")
    print("=" * 66)
    return groups


def lyrics(root, paths):
    print("MusicShelf sends artist, title, album and duration to LRCLIB. Audio stays on your device.")
    print("Looking for synced LRC first, then plain TXT. Press Ctrl+C to return to the menu.")
    client = LrcClient()
    outcomes = {}
    repeats = Counter(stem_key(p) for p in paths)
    failures = 0
    pause_reason = ""
    saved = Counter()

    def process(p, progress):
        nonlocal failures, pause_reason
        print(f"{progress} {p.relative_to(root)} | ", end="", flush=True)
        before = client.responses
        client.lookup_warning = None
        if lyric_present(p, ".lrc"):
            result = LyricOutcome("Already have LRC")
        elif repeats[stem_key(p)] > 1:
            result = LyricOutcome("Skipped tracks with the same base name")
        elif pause_reason:
            result = LyricOutcome("Not queried (network paused)", pause_reason)
        else:
            try:
                status = fetch_one(client, p)
                warning = client.lookup_warning
                result = LyricOutcome(status, f"Synced lookup incomplete: {warning}" if warning else "",
                                      bool(warning and warning.retryable))
            except LrcRequestError as exc:
                status = "Network/API error" if exc.retryable or exc.pause else "API error"
                result = LyricOutcome(status, str(exc), exc.retryable)
            except Exception as exc:
                result = LyricOutcome("Error", str(exc))

            # Cached lyrics must not reset the counter for actual failed network lookups.
            if result.status == "Network/API error":
                failures += 1
            elif client.responses > before:
                failures = 0
            if client.pause_reason:
                pause_reason = client.pause_reason
            elif failures >= 3:
                pause_reason = "Three consecutive failed LRCLIB lookups; run option 3 later."
            if pause_reason:
                print(f"\n    Network requests paused: {pause_reason}", flush=True)

        outcomes[p] = result
        if result.status in ("Saved LRC", "Saved TXT"):
            saved[result.status] += 1
        print(result.status + (f" | {result.detail}" if result.detail else ""), flush=True)

    try:
        for i, p in enumerate(paths, 1):
            process(p, f"[{i}/{len(paths)}]")
        retry = [p for p in paths if outcomes[p].retryable and not lyric_present(p, ".lrc")]
        if retry and not pause_reason:
            # Retry only transient failures once, after other tracks have been handled.
            print(f"\nRetrying {len(retry)} track(s) with temporary download problems...")
            for i, p in enumerate(retry, 1):
                if pause_reason:
                    break
                process(p, f"[Retry {i}/{len(retry)}]")
    except KeyboardInterrupt:
        print("\nDownload interrupted. Existing files have been preserved.")
    finally:
        print(f"\nNew files saved: {saved['Saved LRC']} LRC, {saved['Saved TXT']} TXT")
        print_lyrics_summary(root, paths, outcomes)
    if pause_reason:
        print("Run option 3 again when LRCLIB is reachable. Existing LRC files will be skipped.")


def settings_file():
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        if not base.is_absolute():
            base = Path.home() / ".config"
    return base / APP / "settings.json"


def last_folder():
    file = settings_file()
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        value = data.get("music_folder") if isinstance(data, dict) else None
        if isinstance(value, str) and Path(value).is_absolute():
            return Path(value)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        print(f"Cannot read settings: {exc}")
    return None


def remember_folder(path):
    file = settings_file()
    temp = None
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=file.parent,
                                         prefix="settings-", delete=False) as out:
            temp = Path(out.name)
            json.dump({"music_folder": str(path)}, out, indent=2)
            out.write("\n")
        os.replace(temp, file)
        temp = None
    except OSError as exc:
        print(f"Using the folder for this session only. Cannot save settings: {exc}")
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass


def browse_folder(start):
    """The console remains usable on desktops without Tk and in SSH sessions."""
    import shutil
    if sys.platform.startswith("linux"):
        for command in (["kdialog", "--getexistingdirectory", str(start)],
                        ["zenity", "--file-selection", "--directory",
                         "--title=Choose music folder", "--filename=" + str(start) + "/"]):
            tool = shutil.which(command[0])
            if not tool or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
                continue
            try:
                result = subprocess.run([tool, *command[1:]], stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True)
                if result.returncode == 0:
                    return result.stdout.rstrip("\r\n")
                if result.returncode == 1:
                    return ""
            except (OSError, ValueError):
                continue
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError:
        print("Folder dialog unavailable. Paste a folder path instead.")
        return ""
    try:
        window = tk.Tk()
        try:
            window.withdraw()
            return filedialog.askdirectory(parent=window, initialdir=str(start), mustexist=True,
                                           title="Choose music folder")
        finally:
            window.destroy()
    except tk.TclError:
        print("Folder dialog unavailable. Paste a folder path instead.")
        return ""


def available(path):
    if path is None:
        return False
    try:
        with os.scandir(path):
            return True
    except (OSError, ValueError):
        return False


def choose_folder(current=None):
    default = current or ROOT
    print("\nChoose a music folder. Paste the path or type B to browse.")
    print(f"  Enter   {default}")
    print(f"  ..      {ROOT.parent}  (parent of the app folder)")
    print("  0       " + ("Cancel" if current else "Exit"))
    while True:
        raw = input("Music folder > ").strip()
        if raw == "0":
            return current
        if raw.lower() == "b":
            raw = browse_folder(default)
            if not raw:
                continue
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
            raw = raw[1:-1]
        try:
            path = Path(raw).expanduser() if raw else default
            if not path.is_absolute():
                path = ROOT / path
            selected = path.resolve(strict=True)
            if not available(selected):
                print("That path is not a readable directory. Choose another folder.")
                continue
        except (OSError, ValueError, RuntimeError) as exc:
            print(f"Cannot open folder: {exc}")
            continue
        remember_folder(selected)
        return selected


def main():
    for f in (sys.stdout, sys.stderr):
        if hasattr(f, "reconfigure"):
            f.reconfigure(errors="replace")
    root = last_folder()
    while True:
        try:
            if not available(root):
                if root is not None:
                    print(f"Music folder unavailable: {root}")
                root = choose_folder()
                if root is None:
                    return
            print(f"\n  MusicShelf {VERSION}  |  {root}\n"
                  "\n  1   Check audio quality and save a CSV report"
                  "\n  2   Organize by artist and album, then rename"
                  "\n  3   Download lyrics from LRCLIB (LRC / TXT)"
                  "\n  4   Rename in place (01 - Title)"
                  "\n  5   Change music folder"
                  "\n  0   Exit\n")
            choice = input("Choice > ").strip()
            if choice == "0":
                return
            if choice == "5":
                root = choose_folder(root)
                continue
            if choice not in ("1", "2", "3", "4"):
                print("Choose 1, 2, 3, 4, 5 or 0.")
                continue
            recursive = True
            if choice in ("2", "4"):
                scope = input("Enter = this folder only, 2 = include subfolders, 0 = back > ").strip()
                if scope not in ("", "2"):
                    continue
                recursive = scope == "2"
            paths = scan(root, recursive)
            if not paths:
                print("No supported audio files found in this location.")
                continue
            print(f"Tracks found: {len(paths)}")
            if choice in ("2", "4"):
                organize(root, paths, rename_only=(choice == "4"))
            else:
                {"1": quality, "3": lyrics}[choice](root, paths)
        except KeyboardInterrupt:
            if not available(root):
                return
            print("\nStopped. Changes already applied are still in place.")
        except EOFError:
            return
        except Exception as exc:
            print(f"Error: {exc}")


if __name__ == "__main__":
    try:
        sys.exit(launch())
    except subprocess.CalledProcessError as exc:
        print("Setup failed. Check your internet connection and Python installation.")
        if sys.platform.startswith("linux"):
            print("On Debian or Ubuntu, install python3-venv for your Python version.")
        sys.exit(exc.returncode)
    except KeyboardInterrupt:
        sys.exit(0)
