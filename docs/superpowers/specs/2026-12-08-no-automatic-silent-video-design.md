# No automatic silent video when the sound was too large — design

Small change, not a Spec Kit feature (operator's choice, 2026-12-08). It amends the 003
choice-policy and telegram-bot contracts.

## Intent

A long ordinary YouTube video (`js6zXgxk0cQ`, 10,784 s) arrived as a silent 240p video with
no card buttons. Every stream with sound was over the 50,000,000-byte cap (smallest audio:
format 139, 65,758,212 bytes), so the only kept choice was `silent` (format 133, 38 MB), and
one kept choice is sent automatically. The rules worked as written, but nobody sends a link
to get a silent video by surprise.

## Goal

When the only kept choice is `Video (no sound)` **because** the choices with sound were too
large, show the card with its one button and let the person decide. Nothing is sent until they
tap.

## Non-goals

- Getting the audio of long videos. That needs splitting or a local Bot API server, a
  separate feature decision.
- Any change to ranking, size limits, the card text, music, pictures, or the other
  automatic cases.

## Anti-goals

- A source that genuinely has no sound must keep arriving automatically (003 case "Silent
  source": only `silent`, `automatic=true`).

## Design

1. **Rule** (`choices._result`): `automatic` is true when exactly one choice is kept, **except**
   when that choice is `silent` and `missing` names `video` or `audio` as `too_large`. Then
   `automatic` is false.
2. **Card**: the existing non-automatic path: title, duration, `Too large to send: Video,
   Audio only.`, and one `Video (no sound)` button. Tap, expiry and
   stale handling are the existing ones (900 s selection expiry).
3. No change in `coordinator`, `bot` or `presentation` is expected; they already key on
   `ChoiceSet.automatic`. A test proves a one-button card works end to end.

## Approaches considered

1. **One-button card (chosen).** The person still can get the silent video, deliberately.
2. Refuse with `too_large` and no button. Rejected: the silent video can still be useful
   (e.g. a lecture's slides), and it takes the choice away.
3. Keep automatic but change the status text. Rejected: the surprise is the delivery, not
   the wording.

## Records to update

- 003 `contracts/choice-policy.md`: new test-case row ("only `silent` fits, sound too large →
  `automatic=false`") and a guarantee line.
- 003 `contracts/telegram-bot.md`, "Automatic delivery": the one-choice bullet gets the
  exception.
- 003 `data-model.md` (ChoiceSet `automatic`), `spec.md` (Q4 clarification, FR-002a,
  SC-002), `research.md` R8: amendment lines.
- 003 `validation.md`: the live check.

## Calls I made (please check)

- The trigger is `too_large` only. A lone silent choice with both `video` and `audio`
  `not_offered` stays automatic: the source lists no audio stream at all (the 003 "Silent
  source" case), so there is nothing better to wait for.
- Tests: unit (`tests/unit/test_choices.py`) for the rule and the silent-source case staying
  automatic; one integration test for the one-button card and tap. Live check: this link
  through the dev bot shows the card with one button.
