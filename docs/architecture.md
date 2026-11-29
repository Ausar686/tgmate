# Architecture

Product-level decisions that span modules. Module contracts live in each
module's `README.md`; this file links to them rather than restating them.

## Goal
Everyday file and media tools, usable from a terminal and from a Telegram
bot, with the same behavior in both.

## Tools
| Tool | What it does | Status |
| --- | --- | --- |
| QR code | Web address → PNG or SVG QR code | CLI and Telegram ([tools](../src/tgmate/tools/README.md)) |
| Images → PDF | One or more images → one PDF | CLI and Telegram ([tools](../src/tgmate/tools/README.md)) |
| PDF → JPG | One JPG per page | CLI and Telegram ([tools](../src/tgmate/tools/README.md)) |
| DOC(X) → PDF | Word, ODT or RTF document → PDF | CLI and Telegram ([tools](../src/tgmate/tools/README.md)) |
| PDF → DOCX | PDF → editable Word document | CLI and Telegram ([tools](../src/tgmate/tools/README.md)) |
| YouTube → MP3 / MP4 | Download audio or video, with its subtitles | CLI and Telegram ([tools](../src/tgmate/tools/README.md)) |

## Decisions
- **Tools vs front ends:** each tool is a class in `tgmate.tools` whose
  operations are static or class methods. Front ends (CLI, Telegram, future
  ones) only parse input, call the tool and present the result, so a tool
  behaves the same everywhere. Tools report bad input with `ToolError`, whose
  message is shown to the user as is.
- **CLI:** Typer, one subcommand per tool (`tgmate <tool>`). Command list:
  [cli](../src/tgmate/cli/README.md).
- **Telegram access:** private chats only; the bot leaves any group or
  channel it's added to. Users need the owner's approval (`OWNER_USER_ID`),
  requested by DM the first time they write, like memedexer's chat approval.
  Because only approved users can use it, the risks of the YouTube tools
  (terms of service, blocked server IPs) are accepted. Details:
  [telegram](../src/tgmate/telegram/README.md).
- **Telegram interaction:** the user sends something (a link, a file), the bot
  replies with buttons for the tools that fit it, and the result replies to
  the user's message. Commands (`/qr <link>`) are a shortcut. QR codes are
  sent as photos.
- **Storage:** SQLite via SQLAlchemy async, migrated with Alembic at startup,
  like memedexer; it holds only users and their access status
  ([storage](../src/tgmate/storage/README.md)).
- **Telegram file limits:** by default the bot uses Telegram's hosted Bot API
  (receives up to 20 MB, sends up to 50 MB) and refuses larger files with a
  clear message. Optionally it runs its own Bot API server in local mode
  (receives and sends up to 2000 MB), which YouTube videos need; it's a
  compose profile, since it needs an API ID and hash from my.telegram.org
  ([deployment](deployment.md#own-bot-api-server)). Files users send stay
  capped at `DOWNLOAD_LIMIT_MB` (default 20 MB) either way: they're converted
  in memory.
  - **Image:** aiogram's build of Telegram's server (pinned by digest), run
    as the bot's uid rather than its own: TDLib writes the files it fetches
    readable by their owner only, and the bot reads them from the shared
    volume (mounted read-only). TDLib's storage optimizer deletes old ones.
- **PDF → JPG in Telegram:** up to 10 pages are sent as an album of JPEG
  files (documents, not photos, which Telegram would shrink and recompress);
  more pages are sent as one ZIP.
- **Images → PDF in Telegram:** one image, or one album (up to 10, Telegram's
  album limit), becomes one PDF on A4 pages. Albums are remembered in memory
  only, so their buttons stop working after a day or a restart.
- **Sandboxing:** tool operations that parse untrusted files in Python's
  process (PDFium and Pillow for the PDF tools) run in a separate worker
  process with a timeout, resource limits and no environment, so a crash,
  hang or decompression bomb fails one conversion instead of the bot, and a
  compromised parser can't read the bot's token or make any file grow (it
  runs as the bot's user, so it could still truncate or delete the bot's
  files; see the tools README for what isn't covered). Tools keep
  their synchronous API, so the CLI and the bot get the same protection
  ([tools](../src/tgmate/tools/README.md#sandbox)).
- **Documents → PDF:** LibreOffice (headless Writer, from Debian's
  packages) converts DOCX, DOC, ODT and RTF; it's the only free converter
  with good Word fidelity. It runs inside the sandbox worker with a fresh
  profile per job that blocks linked web and local content, and it roughly
  more than doubles the Docker image (387 → about 920 MB). Outside Docker it must be
  installed separately; the tool says so when it's missing.
- **yt-dlp:** pinned and frozen (Dependabot ignores it); updated to the
  latest release only on request, after a breakage, and checked against the
  failing link with the live test. Its `deno` extra brings Deno, which
  YouTube's challenges now need, from PyPI, so it's locked with the rest.
- **YouTube subtitles:** the video's own subtitles (written ones in its
  language, else YouTube's speech recognition; never machine translations)
  go into the download as an MP4 subtitle track or as MP3 lyrics. They're
  best effort: when YouTube offers none or refuses them, the file comes
  without them. Telegram's player doesn't show embedded subtitles, so they
  appear once the video is saved and opened in another player; burning them
  into the picture would mean re-encoding every video, so it isn't done.
  Lyrics go into both ID3 frames (USLT with LRC timestamps, and SYLT),
  written with mutagen, since ffmpeg 7 writes neither.
- **ffmpeg:** Debian's package, which gets security fixes with each image
  build's upgrade and is visible to Trivy, over a smaller static build; it
  adds about 540 MB, so the image is about 2 GB.
- **Memory:** Deno can't run under an address-space limit below about
  64 GB, so the YouTube worker's is nominal, and docker-compose limits the
  whole container's memory instead (`BOT_MEMORY_LIMIT`, 2 GB by default).
- **License:** AGPL-3.0-or-later, since PDF → DOCX uses PyMuPDF (AGPL).
  As the AGPL requires for network use, the bot offers its source code
  (`SOURCE_URL`, this repository by default) in `/help` and in its first reply
  to anyone who asks for access.
- **PDF → DOCX:** pdf2docx on PyMuPDF 1.27, pinned below 2.x: PyMuPDF 2
  depends on onnxruntime and AI layout packages, which the project doesn't
  want without a need, while 1.27 has no dependencies. pdf2docx brings
  OpenCV (classic image processing, not AI) and numpy, about 240 MB in all
  (the Docker image grows to about 1.3 GB).
  It parses untrusted PDFs in Python, so it runs in the sandbox worker.
