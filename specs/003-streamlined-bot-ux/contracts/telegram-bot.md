# Telegram Bot Contract (003)

Replaces the "Preview and selection" section and parts of "Download and delivery" in
`specs/001-media-download/contracts/telegram-bot.md`. Inputs, audience, callback
validation, and the conflict/failure meaning table from 001 stay in force.

## Progress surface

1. On an accepted link, send one plain message: `Checking link…`. Record it as the request's
   status message.
2. From then on the request has exactly one status surface, edited in place at each stage.
   A new message is sent only when an edit fails for a reason other than "message is not
   modified" (for example, the user deleted it).
3. Busy/admission rejections that happen before step 1 are plain replies, as in 001.

## Video card

Shown when inspection finds a video and the choice set has two or three entries.

| With thumbnail | Without thumbnail (or photo upload failed) |
|---|---|
| New photo message, card as caption, keyboard attached; then delete `Checking link…` (best effort) | Edit `Checking link…` into the card text, keyboard attached |

Card text, in order, plain text only (never parsed as markup):

1. Title, truncated to 200 characters; `Untitled video` when absent.
2. Duration as `m:ss` or `h:mm:ss`; the line is omitted when unknown.
3. At most one "unavailable" line (research R9), built from `missing`:
   `Not available: <labels>.` for kinds the source does not offer and
   `Too large to send: <labels>.` for kinds that exceed the limit. Labels follow kind order,
   joined by `, `. When both apply they share the line, for example
   `Not available: Audio only. Too large to send: Video.` No line when nothing is missing.
   No platform, creator, link, codec,
   container, resolution, bitrate, or size appears anywhere.

Keyboard: one row per kept choice, in order `Video`, `Video (no sound)`, `Audio only`. Button
text is exactly the label. No numbers, no pagination row.

## Automatic delivery

- **One video choice**: show the card without a keyboard, status
  `<Label> — only version available, downloading…`, and start downloading. No tap.
  Exception: a lone `Video (no sound)` whose sound was dropped as too large gets the normal
  card with its one button and waits for a tap (see `docs/superpowers/specs/2026-12-08-no-automatic-silent-video-design.md`).
- **Picture**: no card. The `Checking link…` message becomes `Picture — downloading…`.
- **No video choice**: the status surface shows the 001 failure meaning (`too_large` or
  `no_formats`) and resubmission guidance. No keyboard.

## Callbacks

- Only `s:<32-hex-request-id>:<option_id>` is valid; `option_id` is 0–2. The `p:` page
  payload of 001 is removed and treated as malformed.
- All 001 checks still apply: exact syntax, 64-byte limit, user, chat, preview message ID,
  expiry, state, prompt answer to every callback.
- The card reaches Telegram before the request is recorded as awaiting selection. A tap in
  that gap waits up to 5 seconds (fixed in code) for the record, before the per-user lock, and
  then runs the checks above; only a request still unrecorded after the wait is stale
  (preview.8, T066 finding).
- On acceptance: remove the keyboard, answer the callback with the label, and set the status
  to `<Label> — downloading…`.

## Stage text

| Stage | Status text |
|---|---|
| downloading | `<Label> — downloading…` |
| sending | `<Label> — sending…` |
| completed | `<Label> — sent.` |
| failed | `<Label> — <stage> failed. <next step from 001 table>` |
| upload unconfirmed | `<Label> — could not confirm sending. Check this chat before sending the link again.` |

A timeout reads `<stage> timed out.` and exhausted temporary space reads `<stage> ran out of
temporary space.` in place of `<stage> failed.`. Categories without their own guidance (internal,
timeout, temporary space) then give only `Retry the link later.`, so the stage is named once; a
checking-stage failure with no card reads `The checking stage <outcome>. <next step>` the same way
(preview.8, T066 finding).

On a video card the status is the last line of the caption, below the title and duration.

## Delivery method

| Choice | Telegram method | Notes |
|---|---|---|
| Video, Video (no sound) | `sendVideo`, `supports_streaming=true`, width/height/duration measured from the delivered file (ffprobe), else from the source listing, omitted when neither knows | File is MP4/H.264 (+AAC); see research R7 gate |
| Audio only | `sendAudio` for `.m4a`/`.mp3` and AAC `.mp4` (title = first caption line ≤ 128 chars cut between whole graphemes, performer, duration, optional cover); `sendDocument` otherwise | Native bytes, any adapter-accepted format. Amended 2026-12-10, [design](../../../docs/superpowers/specs/2026-12-10-audio-only-music-player-design.md); AAC `.mp4` and grapheme cut 2026-12-11 |
| Picture | `sendDocument` | Never `sendPhoto`: that recompresses |

The 001 rules on ambiguous uploads, `RetryAfter` retries within the deadline, blocked bots,
and never retrying an ambiguous upload apply to both methods.

## Help text

(amended; feature 009 adds SoundCloud to the platform list here and in the bot profile below)
`/start` and `/help` reply with different texts. Both are plain text (no
`parse_mode`). `/start` is one line that points to `/help`, and `/help` holds the usage steps
and limits. The 50 MB cap and the 15-minute expiry in `/help` must match
`MAX_HOSTED_FILE_BYTES` and `SELECTION_SECONDS`.

**Amendment (2026-12-09, feature 011)**: the limit bullet and the profile description follow the
effective cap, so the strings below are the hosted-mode texts. In local mode (`help_text` and
`description_text` in `src/openmedia/bot.py`) the bullet is
`• Files over 512 MB can't be sent.` (no "Telegram's limit" clause) and the description reads
`… Files up to 512 MB. Tap Start, then paste a link.` The figure is the cap divided by 1,048,576,
rounded down, in local mode and by 1,000,000 in hosted mode; an operator-lowered cap shows its own
figure. See `specs/011-local-bot-api-server/contracts/local-runtime.md` "Texts".

`/start`: "Send me one public YouTube, YouTube Music, SoundCloud, LinkedIn, or Instagram link and I'll send the file back.
Details: /help"

`/help`:

```
Send one public link and I'll send the media back unchanged.

How to use:
1. Paste one link here: a YouTube video, YouTube Music or SoundCloud track, LinkedIn post, or Instagram post.
2. For videos, tap Video, Video (no sound), or Audio only. Pictures and music tracks are sent straight away.
3. Wait for the file. Big videos can take a few minutes.

Good to know:
• Public posts only. Private, login-only, or age-restricted posts won't work.
• Files over 50 MB can't be sent (Telegram's limit).
• Choices expire after 15 minutes. Send the link again if they do.
• One link per message, in this private chat.
```

## Bot profile

(amended) At startup the bot reads its description and short description and writes each one
with `setMyDescription` / `setMyShortDescription` only when Telegram's copy differs. This runs
as a background task. A failure is logged by exception type only and never blocks polling.

Description (≤512 characters, shown in an empty chat before `/start`): "Send one public
YouTube, YouTube Music, SoundCloud, LinkedIn, or Instagram link and get the media file back, unchanged. Files up to
50 MB. Tap Start, then paste a link." (amended by 011: `512 MB` in local mode)

Short description (≤120 characters, shown on the profile and when shared): "Public YouTube,
YouTube Music, SoundCloud, LinkedIn, and Instagram media, sent back unchanged."

## Amendments to 001 artifacts

Applied during implementation, each marked "(amended by 003)":

1. `contracts/telegram-bot.md`: "Preview and selection" and the `p:` payload point here;
   "Download and delivery" names `sendVideo` for video choices.
2. `spec.md`: FR-004, FR-005, and FR-007 (images and single-choice videos) point to 003.
3. `data-model.md`: `options` holds the ≤3 policy-kept options; new request fields per
   003 data model.
4. `specs/002-file-logging/data-model.md`: add `choices` and `automatic` keys.

## YouTube Music extension (amended by 005)

YouTube Music single tracks use automatic native document delivery with no picker, even
when multiple audio versions were ranked. The first status is `Audio only — downloading…`
(rather than the ordinary single-video wording), followed by sending/sent. Existing artwork,
missing-metadata fallbacks and one status surface remain. Collection and no-native-audio
messages follow the [005 Telegram contract](../../005-youtube-music-download/contracts/telegram-bot.md).
All source-byte, anonymous-access, deadline, cap, isolation and diagnostic rules remain.

## Media delivery titles (amended by 006)

Every delivered video, silent video, audio document, YouTube Music document, and picture
document carries a plain caption and title-derived upload filename under the
[006 Telegram delivery contract](../../006-media-delivery-titles/contracts/telegram-bot.md).
Captions and safe filename stems have independent 64-code-point limits; complete
filenames fit 240 UTF-8 bytes including the selected extension. Missing or display-empty
delivery titles use `Untitled media`. Labels preserve native bytes, embedded tags, local
paths, delivery methods, and existing retry/failure behavior.

Preview cards keep the existing 200-character title limit and `Untitled video` fallback,
including music cards. The delivery title rules do not change choices or status text.
