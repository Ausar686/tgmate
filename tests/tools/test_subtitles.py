import io
import os
import pathlib
import shutil
import subprocess
import time

import mutagen.id3
import pytest
import yt_dlp

from tgmate.tools import subtitles
from tgmate.tools.subtitles import Cue, Track

SRT = (
    "1\r\n00:00:00,320 --> 00:00:14,580\r\n[Music]\r\n\r\n"
    "2\r\n00:00:18,800 --> 00:00:25,960\r\nWe're no strangers to\r\n\r\n"
    "3\r\n00:00:21,800 --> 00:00:29,119\r\n<i>love.</i> You know the rules\r\nand so do I\r\n"
)
CUES = [
    Cue(320, 14580, "[Music]"),
    Cue(18800, 25960, "We're no strangers to"),
    Cue(21800, 29119, "<i>love.</i> You know the rules\nand so do I"),
]

# ffmpeg is a system package: these tests skip without it, except in CI, which installs it so they can't hide.
requires_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None and "CI" not in os.environ, reason="ffmpeg isn't installed"
)


def formats(url: str) -> list[dict]:
    return [{"ext": ext, "url": f"{url}&fmt={ext}"} for ext in ("json3", "srv3", "srt", "vtt")]


class FakeDownloader(yt_dlp.YoutubeDL):
    """yt-dlp with its networking faked (YouTube is the network): answers every request with `data`, or `error`."""

    def __init__(
        self, data: bytes = SRT.encode(), error: Exception | None = None, ffmpeg: str = "/nonexistent"
    ) -> None:
        super().__init__({"ffmpeg_location": ffmpeg, "quiet": True, "no_warnings": True})
        self.data, self.error = data, error
        self.requests: list[yt_dlp.networking.Request] = []

    def urlopen(self, request: yt_dlp.networking.Request) -> io.BytesIO:  # type: ignore[override]
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return io.BytesIO(self.data)


# --- choosing a track ---


def test_written_subtitles_in_the_videos_language_come_first() -> None:
    info = {
        "language": "en",
        "subtitles": {"de": formats("de"), "en-GB": formats("en-GB"), "en": formats("en")},
        "automatic_captions": {"en-orig": formats("asr"), "en": formats("asr-en")},
    }

    assert subtitles.choose(info) == Track("en", "en&fmt=srt")


def test_a_regional_variant_counts_as_the_videos_language() -> None:
    info = {"language": "es", "subtitles": {"es-419": formats("es-419")}}

    assert subtitles.choose(info) == Track("es-419", "es-419&fmt=srt")


def test_without_written_subtitles_youtubes_speech_recognition_is_used() -> None:
    info = {
        "language": "en",
        "subtitles": {"de": formats("de")},
        "automatic_captions": {"de": formats("asr-de"), "en-orig": formats("asr"), "en": formats("asr-en")},
    }

    assert subtitles.choose(info) == Track("en", "asr&fmt=srt")


def test_speech_recognition_names_the_language_when_youtube_doesnt() -> None:
    info = {"subtitles": {"ru": formats("ru"), "en": formats("en")}, "automatic_captions": {"ru-orig": formats("asr")}}

    assert subtitles.choose(info) == Track("ru", "ru&fmt=srt")


@pytest.mark.parametrize(
    "info",
    [
        {},
        # Only translations, or a language nothing is in.
        {"language": "en", "subtitles": {"de": formats("de")}, "automatic_captions": {"fr": formats("fr")}},
        # No language known and no speech recognition, so no way to tell which is the original.
        {"subtitles": {"de": formats("de"), "en": formats("en")}},
        # Live chat replays are listed as subtitles.
        {"language": "en", "subtitles": {"live_chat": [{"ext": "json", "url": "chat"}]}},
        {"language": "en", "subtitles": {"en": [{"ext": "vtt", "url": "en"}, {"ext": "srt"}]}},
        # What a malformed page might give.
        {"language": 5, "subtitles": [], "automatic_captions": "en-orig"},
        {"language": "en", "subtitles": {"en": "srt", 5: formats("5")}, "automatic_captions": {"en-orig": [None]}},
    ],
    ids=["nothing", "translations", "unknown-language", "live-chat", "no-srt", "wrong-types", "wrong-entries"],
)
def test_no_track_without_the_videos_own_srt(info: dict) -> None:
    assert subtitles.choose(info) is None


# --- text ---


def test_srt_parses_into_cues_in_order() -> None:
    shuffled = SRT.replace("\r\n", "\n").split("\n\n")
    assert subtitles.parse_srt("\n\n".join(reversed(shuffled))) == CUES


def test_srt_without_numbers_and_with_dots_parses() -> None:
    assert subtitles.parse_srt("01:02:03.004 --> 01:02:04.500\nHello\x00 \x1b[31mworld\n") == [
        Cue(3_723_004, 3_724_500, "Hello [31mworld")
    ]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "1\nnot a timing\nHello\n",
        "1\n00:00:01,000 --> 00:00:02,000\n\n",
        "1\n00:00:02,000 --> 00:00:01,000\nBackwards\n",
        "1\n00:00:01,000 --> 00:00:01,000\nNo length\n",
        "1\n00:61:01,000 --> 00:62:01,000\nNo such minute\n",
        "1\n2\n00:00:01,000 --> 00:00:02,000\nTiming too late\n",
    ],
    ids=["empty", "no-timing", "no-text", "backwards", "no-length", "bad-minute", "timing-too-late"],
)
def test_blocks_without_a_timing_or_text_are_skipped(text: str) -> None:
    assert subtitles.parse_srt(text) == []


def test_cues_round_trip_through_srt() -> None:
    assert subtitles.parse_srt(subtitles.format_srt(CUES)) == CUES
    assert subtitles.format_srt(CUES[:1]) == "1\n00:00:00,320 --> 00:00:14,580\n[Music]\n\n"


def test_lyrics_are_lrc_lines_without_formatting() -> None:
    cues = [*CUES, Cue(3_723_456, 3_724_000, "<b>An hour</b> in"), Cue(3_725_000, 3_726_000, "<i></i>")]

    assert subtitles.format_lrc(cues) == (
        "[00:00.32][Music]\n"
        "[00:18.80]We're no strangers to\n"
        "[00:21.80]love. You know the rules and so do I\n"
        "[62:03.45]An hour in"
    )


def test_only_whole_tags_are_dropped_from_lyrics_and_quickly() -> None:
    assert subtitles.lyric_lines([Cue(0, 1, "<<b>3 hearts</b> > 2")]) == [(0, "<3 hearts > 2")]
    start = time.perf_counter()
    subtitles.lyric_lines([Cue(0, 1, "<" * 200_000)])
    # A pattern that let tags contain `<` took about 10 seconds here, growing with the square of the length.
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize(
    ("language", "code"),
    [("en", "eng"), ("en-US", "eng"), ("es-419", "spa"), ("pt-BR", "por"), ("fil", "fil"), ("zz", None), ("x", None)],
)
def test_languages_become_iso_639_2_codes(language: str, code: str | None) -> None:
    assert subtitles.language_code(language) == code


# --- MP3 lyrics ---


def test_lyrics_go_into_both_id3_lyrics_frames(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "song.mp3"
    path.write_bytes(b"\xff\xfb" + b"\0" * 998)
    tags = mutagen.id3.ID3()
    tags.add(mutagen.id3.TIT2(encoding=mutagen.id3.Encoding.UTF8, text="Never Gonna Give You Up"))
    tags.save(path)

    subtitles.embed_lyrics(path, CUES, "en-US")

    tags = mutagen.id3.ID3(path)
    assert str(tags["TIT2"]) == "Never Gonna Give You Up"
    [lyrics] = tags.getall("USLT")
    assert (lyrics.lang, lyrics.desc, lyrics.text) == ("eng", "", subtitles.format_lrc(CUES))
    [synced] = tags.getall("SYLT")
    assert (synced.lang, synced.format, synced.type) == ("eng", 2, 1)
    assert synced.text == [
        ("[Music]", 320),
        ("We're no strangers to", 18800),
        ("love. You know the rules and so do I", 21800),
    ]
    assert path.read_bytes().endswith(b"\xff\xfb" + b"\0" * 998)


def test_lyrics_grow_a_large_mp3_by_no_more_than_twice_the_srt(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "song.mp3"
    path.write_bytes(b"\xff\xfb" + b"\0" * 20_000_000)
    tags = mutagen.id3.ID3()
    tags.add(mutagen.id3.TIT2(encoding=mutagen.id3.Encoding.UTF8, text="Song"))
    # As ffmpeg leaves it: hardly any padding, so the lyrics need room of their own.
    tags.save(path, padding=lambda info: 16)
    size = path.stat().st_size

    subtitles.add(FakeDownloader(), INFO, path, video=False, max_bytes=size + 2 * len(SRT.encode()))

    assert mutagen.id3.ID3(path).getall("USLT")
    assert size < path.stat().st_size <= size + 2 * len(SRT.encode())


def test_lyrics_replace_earlier_ones_and_need_no_tag(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "song.mp3"
    path.write_bytes(b"\0" * 1000)

    subtitles.embed_lyrics(path, CUES, "zz")
    subtitles.embed_lyrics(path, CUES[:1], "zz")

    tags = mutagen.id3.ID3(path)
    assert [(frame.lang, frame.text) for frame in tags.getall("USLT")] == [("XXX", "[00:00.32][Music]")]
    assert [frame.text for frame in tags.getall("SYLT")] == [[("[Music]", 320)]]


# --- adding them to a download ---

INFO = {"language": "en", "subtitles": {"en": formats("https://www.youtube.com/api/timedtext?v=x")}}


def test_lyrics_are_fetched_and_added_to_an_mp3(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "x.mp3"
    path.write_bytes(b"\0" * 1000)
    downloader = FakeDownloader()

    subtitles.add(downloader, INFO | {"http_headers": {"User-Agent": "yt"}}, path, video=False, max_bytes=10**6)

    [request] = downloader.requests
    assert request.url == "https://www.youtube.com/api/timedtext?v=x&fmt=srt"
    assert request.headers["User-Agent"] == "yt"
    assert mutagen.id3.ID3(path).getall("USLT")[0].text == subtitles.format_lrc(CUES)


@pytest.mark.parametrize(
    ("info", "downloader", "max_bytes"),
    [
        ({"language": "en"}, FakeDownloader(), 10**6),
        (INFO, FakeDownloader(error=yt_dlp.networking.exceptions.RequestError("HTTP Error 429")), 10**6),
        (INFO, FakeDownloader(error=OSError("connection reset")), 10**6),
        (INFO, FakeDownloader(SRT.encode() * (subtitles.MAX_BYTES // len(SRT) + 1)), 10**9),
        (INFO, FakeDownloader(b"\xff\xfe not UTF-8"), 10**6),
        (INFO, FakeDownloader(b"WEBVTT\n\nnot SRT"), 10**6),
        # Room for the media, but not for the media with its subtitles.
        (INFO, FakeDownloader(), 1000 + 2 * len(SRT) - 1),
    ],
    ids=["no-track", "refused", "network", "too-big", "not-utf-8", "not-srt", "no-room"],
)
def test_without_usable_subtitles_the_file_is_left_alone(
    tmp_path: pathlib.Path, info: dict, downloader: FakeDownloader, max_bytes: int
) -> None:
    path = tmp_path / "x.mp3"
    path.write_bytes(b"\0" * 1000)

    subtitles.add(downloader, info, path, video=False, max_bytes=max_bytes)

    assert path.read_bytes() == b"\0" * 1000


def test_a_video_is_left_alone_without_ffmpeg(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "x.mp4"
    path.write_bytes(b"\0" * 1000)

    # The fake points yt-dlp at an ffmpeg that isn't there.
    subtitles.add(FakeDownloader(), INFO, path, video=True, max_bytes=10**6)

    assert path.read_bytes() == b"\0" * 1000
    assert sorted(tmp_path.iterdir()) == [path]


# --- with real ffmpeg ---


def ffmpeg(*arguments: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *arguments], check=True, capture_output=True)


def with_ffmpeg() -> FakeDownloader:
    return FakeDownloader(ffmpeg=os.path.dirname(shutil.which("ffmpeg") or "ffmpeg"))


@requires_ffmpeg
def test_subtitles_become_an_mp4_track_with_their_timings(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "x.mp4"
    ffmpeg(
        "-f", "lavfi", "-i", "testsrc=size=64x48:rate=10:duration=30",
        "-f", "lavfi", "-i", "sine=duration=30",
        "-c:v", "mpeg4", "-c:a", "aac", "-movflags", "+faststart", str(path),
    )  # fmt: skip

    with with_ffmpeg() as downloader:
        subtitles.add(downloader, INFO | {"language": "en-US"}, path, video=True, max_bytes=10**9)

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name:stream_tags=language",
         "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout.split()  # fmt: skip
    assert probe == ["mpeg4,video,und", "aac,audio,und", "mov_text,subtitle,eng"]
    back = subtitles.parse_srt(ffmpeg("-i", str(path), "-map", "0:s", "-f", "srt", "-").stdout.decode())
    # Overlapping cues end where the next one starts, as MP4 subtitle tracks show one at a time; italics survive as
    # the track's styling.
    assert back == [
        Cue(320, 14580, "[Music]"),
        Cue(18800, 21800, "We're no strangers to"),
        Cue(21800, 29119, "<i>love.</i> You know the rules\nand so do I"),
    ]
    # Still streamable: the index comes before the media.
    data = path.read_bytes()
    assert data.index(b"moov") < data.index(b"mdat")
    assert sorted(tmp_path.iterdir()) == [path]


@requires_ffmpeg
def test_a_video_ffmpeg_fails_on_is_left_alone(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "x.mp4"
    path.write_bytes(b"\0" * 1000)

    with with_ffmpeg() as downloader:
        subtitles.add(downloader, INFO, path, video=True, max_bytes=10**6)

    assert path.read_bytes() == b"\0" * 1000
    assert sorted(tmp_path.iterdir()) == [path]


@requires_ffmpeg
def test_a_track_that_would_take_a_video_over_the_limit_is_refused(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "x.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=64x48:rate=10:duration=30", "-c:v", "mpeg4", str(path))
    original = path.read_bytes()

    with with_ffmpeg() as downloader, pytest.raises(ValueError, match="over"):
        subtitles.embed_track(downloader, path, CUES, "en", max_bytes=len(original))

    assert path.read_bytes() == original
    assert sorted(tmp_path.iterdir()) == [path]


@requires_ffmpeg
def test_lyrics_leave_an_mp3_playable_with_its_tags(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "x.mp3"
    ffmpeg("-f", "lavfi", "-i", "sine=duration=2", "-c:a", "libmp3lame", "-metadata", "title=Sine", str(path))

    subtitles.embed_lyrics(path, CUES, "en")

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags=title", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    assert '"title": "Sine"' in probe
    assert '"duration": "2.0' in probe
    assert mutagen.id3.ID3(path).getall("USLT")[0].text == subtitles.format_lrc(CUES)
