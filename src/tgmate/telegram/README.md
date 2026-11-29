# telegram

The Telegram bot (aiogram 3): who may use it ([access.py](access.py)), what
it does for them ([tools.py](tools.py), with files in [files.py](files.py)
and YouTube in [youtube.py](youtube.py)),
startup ([setup.py](setup.py)) and wiring ([app.py](app.py)). Run with `python -m tgmate.telegram`; settings
come from [config.py](../config.py).

The bot works in private chats only. Added to a group or channel, it leaves
right away; messages from groups are ignored.

## Access ([access.py](access.py))
The owner (`OWNER_USER_ID`) can always use the bot. Everyone else needs the
owner's approval; `require_access` guards every tool handler and button.

| Who writes | What happens |
| --- | --- |
| Someone new | Stored as `pending`; the owner gets a DM with Approve / Reject; the user hears that access was requested, with the link to the bot's source code. |
| `pending` user | The owner is asked again at most once a day (`APPROVAL_REQUEST_INTERVAL_SECONDS`); otherwise the user hears they're waiting, at most once an hour (`ACCESS_NOTICE_INTERVAL_SECONDS`). |
| `rejected` user | "This bot is private.", at most once an hour; the owner isn't asked again. Only the owner can approve them, from `/users`. |
| `revoked` user | Back to `pending`, and the owner is asked again. |
| `approved` user | The message reaches the tools. |

- Every message refreshes the user's stored name and username.
- Tool buttons pressed by someone who isn't approved only get an alert
  (waiting, private, or "send me a message" for unknown and revoked users).
  Nothing is stored or changed and the owner isn't asked; only a message does
  that.
- Owner actions: Approve (the user gets a DM saying so), Reject, Revoke
  (neither tells the user). Pressed in the request DM or in `/users`, which
  lists pending, approved and rejected users with the matching buttons.
  Revoked users aren't listed: they ask again by writing.
- The owner must `/start` the bot once so it can DM them; startup logs a
  warning while it can't.

## Tools ([tools.py](tools.py))
Send something, then pick what to do with it:

| Message | Buttons |
| --- | --- |
| Text or a caption with a link | One per link tool (`LINK_ACTIONS`): QR code |
| …whose link is to a YouTube video | Also MP3 and MP4 (`YOUTUBE_ACTIONS`) |
| A photo, or a document with an `image/*` type | One per image tool (`FILE_ACTIONS`): PDF |
| A document with the `application/pdf` type | One per PDF tool: JPG images, DOCX |
| A Word, ODT or RTF document (`DOCUMENT_TYPES`) | One per document tool: PDF |
| An album of photos or images | PDF, of the whole album |
| Anything else | None; a pointer to `/help` |

A photo or album with a link in its caption gets both kinds of buttons.

- The link is the message's first `url` or `text_link` entity, as Telegram
  marked it up. Buttons carry only the tool name: the handler reads the link
  or file back from the user's message, which the button's message replies
  to. If that message is gone, the user is asked to send it again.
- **Albums** arrive as one message per file. The first one waits until none
  has arrived for `ALBUM_WAIT_SECONDS`, then replies once for the whole
  album, in the order it was sent. The prompt can reply to only one message,
  so the album's files are kept in memory (`Albums`) under a random token
  that its buttons carry, for `ALBUM_TTL_SECONDS` and only for that chat.
  After a restart the user is asked to send the album again. An album with
  anything but images is refused: other files go one at a time.
- **Sizes** (`Limits`, from the settings): files over `DOWNLOAD_LIMIT_MB`
  (default 20 MB, the most the hosted Bot API lets bots download) are refused
  before any button is offered, and again when one is pressed. Results with a
  file over the upload limit (per file: 50 MB on the hosted Bot API, 2000 MB
  on the bot's own server) are refused instead of sent.
- **Bot API server** ([app.py](app.py)): Telegram's hosted one, or the bot's
  own in local mode when `TELEGRAM_API_URL` is set. In local mode `getFile`
  returns a path on the server's volume, which the bot reads directly (the
  same path is mounted into its container), and requests get 10 minutes, for
  large files on their way. Moving to it starts with
  `python -m tgmate.telegram.logout` ([logout.py](logout.py)), see
  [deployment](../../../docs/deployment.md#own-bot-api-server).
- **Results** reply to the user's message, with Telegram showing "sending a
  file…" meanwhile:
  - QR codes as photos captioned with the encoded address (cut to Telegram's
    1024-character limit);
  - images → one PDF on A4 pages, named after the first image's file (photos
    have none: `images.pdf`);
  - PDF → its pages as JPEG files at the tool's default resolution, named
    like the CLI's (`report-1.jpg`, …, zero-padded from 10 pages:
    `report-01.jpg`): one file, an album of up to
    `ALBUM_LIMIT` (10), or a ZIP (`report.zip`) for more. Names keep only the
    sent file's base name, so a crafted name can't put folders into the ZIP.
  - PDF → an editable Word document (`report.docx`);
  - a Word, ODT or RTF document → its PDF, named after the document;
  - a YouTube link → its MP3 as audio (title, uploader, duration), or its
    MP4 as a streamable video (frame size, duration, the title as caption),
    each with the video's subtitles inside when YouTube has them (as lyrics
    or a subtitle track; Telegram's player shows neither),
    up to the upload limit. "Downloading…" shows meanwhile and is deleted
    after. Replies go out even if the user deleted their message meanwhile;
    a file Telegram won't take gets `SEND_FAILED` (and a log line). The files
    live in a per-job directory under `JOBS_DIR`, removed once sent; the bot
    empties `JOBS_DIR` at startup, since a shutdown can't stop a download's
    thread and may leave one, and makes it again if it goes missing. It
    refuses (at startup, or with `UNAVAILABLE` to a download) a `JOBS_DIR`
    that isn't a directory only it can use, such as another user's or a
    symlink in a shared `/tmp`. Sending gets 30 minutes
    (`SEND_TIMEOUT_SECONDS`): a local server answers once Telegram has the
    whole file. `Downloads` allows one download
    per user at a time (another press gets `BUSY`) and `DOWNLOAD_SLOTS` (2)
    at once in all, since each runs yt-dlp, Deno and ffmpeg; others wait.
  - A tool's refusal (`ToolError`) is sent as the reply instead.
- Tools run in a worker thread so the bot keeps answering meanwhile; the PDF
  tools' work itself happens in a sandboxed process with a timeout
  ([tools](../tools/README.md#sandbox)).

| Command | Who | Does |
| --- | --- | --- |
| `/start`, `/help` | everyone approved | What the bot can do (the owner also sees `/users`), and the link to its source code (`SOURCE_URL`), which the AGPL requires offering |
| `/qr <link>` | everyone approved | QR code for the link |
| `/users` | owner | Lists users with Approve / Reject / Revoke buttons. Approved users get "You are not authorized to use this command."; anyone not approved only goes through the access flow above, so outsiders learn nothing about the commands |

Command menus are set at startup ([setup.py](setup.py)): the owner's includes
`/users`.
