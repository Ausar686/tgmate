"""A YouTube video's own subtitles, added to its download: as an MP4 subtitle track or as MP3 lyrics."""

import dataclasses
import os
import pathlib
import re
import typing as t

MB = 1024 * 1024
# Subtitles for 3 hours of nonstop speech are well under 1 MB.
MAX_BYTES = 2 * MB
# YouTube's key for its speech recognition in the language spoken, beside machine translations of it.
RECOGNISED = "-orig"
TIMING = re.compile(r"\s*(\d+):([0-5]\d):([0-5]\d)[,.](\d{3})\s*-->\s*(\d+):([0-5]\d):([0-5]\d)[,.](\d{3})")
BLANK_LINE = re.compile(r"\n[ \t]*\n")
# Without `<` inside, so a run of `<` with no `>` is one linear pass, not a quadratic one.
TAGS = re.compile(r"<[^<>]*>")
CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


@dataclasses.dataclass(frozen=True)
class Track:
    """Subtitles YouTube offers in SRT, in `language` as YouTube names it (`en`, `en-US`, `es-419`)."""

    language: str
    url: str


@dataclasses.dataclass(frozen=True)
class Cue:
    start_ms: int
    end_ms: int
    text: str


def add(downloader: t.Any, info: dict, path: pathlib.Path, *, video: bool, max_bytes: int) -> None:
    """Best effort: add YouTube's subtitles for the video `info` describes to the file at `path`.

    MP4 gets a subtitle track; MP3 gets them as lyrics. Any failure (none offered, a request YouTube refuses, text that
    doesn't parse) leaves the file without them, so subtitles never cost the user the download.
    """
    track = choose(info)
    if track is None:
        return None
    try:
        data = fetch(downloader, track, info.get("http_headers"))
        cues = parse_srt(data.decode("utf-8-sig"))
        # Never past what the front end can send. Lyrics grow an MP3 by less than twice the SRT (its two frames each
        # hold the text, with less overhead per cue than SRT's numbers and timings); an MP4 is checked exactly.
        if not cues or path.stat().st_size + 2 * len(data) > max_bytes:
            return None
        if video:
            embed_track(downloader, path, cues, track.language, max_bytes)
        else:
            embed_lyrics(path, cues, track.language)
    # Whatever goes wrong, the download itself stands.
    except Exception:
        return None
    return None


def choose(info: dict) -> Track | None:
    """The video's subtitles in the language it's in: written ones first, then YouTube's speech recognition; never a
    machine translation."""
    written, automatic = info.get("subtitles"), info.get("automatic_captions")
    written = written if isinstance(written, dict) else {}
    automatic = automatic if isinstance(automatic, dict) else {}
    recognised = next((key for key in automatic if isinstance(key, str) and key.endswith(RECOGNISED)), None)
    language = info.get("language")
    if not isinstance(language, str) or not language:
        language = recognised.removesuffix(RECOGNISED) if recognised else None
    candidates: list[tuple[str, object]] = []
    if language is not None:
        primary = primary_subtag(language)
        matching = [key for key in written if isinstance(key, str) and primary_subtag(key) == primary]
        # The exact language first, then its regional variants.
        candidates += [(key, written[key]) for key in sorted(matching, key=lambda key: key != language)]
    if recognised is not None:
        candidates.append((recognised.removesuffix(RECOGNISED), automatic[recognised]))
    for key, formats in candidates:
        for entry in formats if isinstance(formats, list) else []:
            if isinstance(entry, dict) and entry.get("ext") == "srt" and isinstance(entry.get("url"), str):
                return Track(key, entry["url"])
    return None


def fetch(downloader: t.Any, track: Track, headers: object) -> bytes:
    """The track's SRT, through yt-dlp's own networking; refused with `ValueError` over `MAX_BYTES`."""
    from yt_dlp.networking import Request

    request = Request(track.url, headers=headers if isinstance(headers, dict) else None)
    with downloader.urlopen(request) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(f"subtitles over {MAX_BYTES // MB} MB")
    return data


def parse_srt(text: str) -> list[Cue]:
    """The cues of an SRT file in order of their start, skipping blocks without a timing or text."""
    cues = []
    for block in BLANK_LINE.split(text.replace("\r\n", "\n").replace("\r", "\n")):
        lines = block.strip("\n").split("\n")
        # The timing is the first line, or the second after the cue's number.
        found = next(((index, timing) for index, line in enumerate(lines[:2]) if (timing := TIMING.match(line))), None)
        if found is None:
            continue
        index, timing = found
        numbers = [int(part) for part in timing.groups()]
        start_ms, end_ms = _milliseconds(*numbers[:4]), _milliseconds(*numbers[4:])
        body = [cleaned for line in lines[index + 1 :] if (cleaned := CONTROL_CHARACTERS.sub("", line).strip())]
        if body and end_ms > start_ms:
            cues.append(Cue(start_ms, end_ms, "\n".join(body)))
    return sorted(cues, key=lambda cue: cue.start_ms)


def format_srt(cues: list[Cue]) -> str:
    return "".join(
        f"{number}\n{_srt_time(cue.start_ms)} --> {_srt_time(cue.end_ms)}\n{cue.text}\n\n"
        for number, cue in enumerate(cues, 1)
    )


def format_lrc(cues: list[Cue]) -> str:
    """LRC lines (`[mm:ss.xx]text`), which music players show in time with the song."""
    return "\n".join(f"[{_lrc_time(start_ms)}]{line}" for start_ms, line in lyric_lines(cues))


def lyric_lines(cues: list[Cue]) -> list[tuple[int, str]]:
    """Each cue's start and its text on one line, without formatting tags; cues with no text left are dropped."""
    lines = ((cue.start_ms, " ".join(TAGS.sub("", cue.text).split())) for cue in cues)
    return [(start_ms, line) for start_ms, line in lines if line]


def language_code(language: str) -> str | None:
    """The ISO 639-2 code that MP4 and ID3 tags take, from YouTube's (`en-US` → `eng`); None when unknown."""
    from yt_dlp.utils import ISO639Utils

    primary = primary_subtag(language)
    if len(primary) == 3 and primary.isascii() and primary.isalpha():
        return primary
    # Only for two letters: it maps any longer code by its first two.
    return ISO639Utils.short2long(primary) if len(primary) == 2 else None


def primary_subtag(language: str) -> str:
    return language.split("-")[0].lower()


def embed_track(downloader: t.Any, path: pathlib.Path, cues: list[Cue], language: str, max_bytes: int) -> None:
    """Add `cues` to the MP4 at `path` as a subtitle track, copying its streams; the file is replaced only once done,
    and refused with `ValueError` if it would be over `max_bytes`."""
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor

    subtitles, temporary = path.with_suffix(".srt"), path.with_suffix(".subtitled.mp4")
    options = [*FFmpegPostProcessor.stream_copy_opts(ext="mp4"), "-map", "1:0"]
    if code := language_code(language):
        options += ["-metadata:s:s:0", f"language={code}"]
    try:
        subtitles.write_text(format_srt(cues), encoding="utf-8")
        FFmpegPostProcessor(downloader).run_ffmpeg_multiple_files([str(path), str(subtitles)], str(temporary), options)
        if temporary.stat().st_size > max_bytes:
            raise ValueError(f"over {max_bytes} bytes with subtitles")
        os.replace(temporary, path)
    finally:
        subtitles.unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)
    return None


def embed_lyrics(path: pathlib.Path, cues: list[Cue], language: str) -> None:
    """Add `cues` to the MP3 at `path` as lyrics, in both ID3 frames players read: USLT, with the LRC text, which many
    players show in time with the song, and SYLT, the standard frame for lyrics in time."""
    from mutagen.id3 import ID3, SYLT, USLT, Encoding, ID3NoHeaderError

    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    code = language_code(language) or "XXX"
    tags.setall("USLT", [USLT(encoding=Encoding.UTF8, lang=code, desc="", text=format_lrc(cues))])
    # Format 2 is milliseconds; type 1 is lyrics.
    synced = [(line, start_ms) for start_ms, line in lyric_lines(cues)]
    tags.setall("SYLT", [SYLT(encoding=Encoding.UTF8, lang=code, format=2, type=1, desc="", text=synced)])
    # No padding: mutagen's default adds 0.1% of the file, which could take it over the front end's limit.
    tags.save(path, padding=lambda info: 0)
    return None


def _milliseconds(hours: int, minutes: int, seconds: int, milliseconds: int) -> int:
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + milliseconds


def _srt_time(ms: int) -> str:
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{ms:03d}"


def _lrc_time(ms: int) -> str:
    minutes, ms = divmod(ms, 60_000)
    return f"{minutes:02d}:{ms // 1000:02d}.{ms % 1000 // 10:02d}"
