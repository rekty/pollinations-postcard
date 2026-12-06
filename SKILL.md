---
name: pollinations-postcard
description: >
  Turns a one-line brief into a four-panel illustrated postcard with a
  narrated line, using the Pollinations image, text and speech models. Use when
  someone wants a visual keepsake from a place, a memory, a mood or a trip, or
  asks for a postcard, a small zine, a mood board with captions, or images with
  a spoken voice-over. Output is one self-contained HTML card plus the PNG and
  MP3 files it embeds.
license: MIT
---

# Pollinations Postcard

One brief in, one postcard out: four captioned panels and a spoken line,
rendered as a single HTML file you can open, send or screenshot.

## When to use

- "Make me a postcard from Lisbon", "turn this memory into four images",
  "a small zine about the night market", "images with a voice-over".
- Any request where a few images plus one short line of narration is a better
  answer than a paragraph of text.

## Run it

```bash
python3 scripts/postcard.py "a rainy night in Jakarta" --out out/jakarta
```

Options:

| Flag | Meaning |
|---|---|
| `--login` | Sign in with Pollinations in the browser (device code), then exit. |
| `--logout` | Forget the token saved by `--login`. |
| `--out DIR` | Output directory, created if missing. Default `out/postcard`. |
| `--panels N` | Number of panels. Default 4. |
| `--voice NAME` | Speech voice, default `nova`. |
| `--seed N` | First image seed; later panels use `N+1`, `N+2`, … |
| `--no-audio` | Skip narration even when signed in. |

## What it produces

```
out/jakarta/
  postcard.html      self-contained card: images and audio are inlined
  panel-1.jpg …      the panels as files
  narration.mp3      only when a key was available
  manifest.json      brief, prompts, captions, models, seeds
```

## Requirements

- Python 3.9+, standard library only. No install step.
- **Sign-in is required and never asks for a key.** Run
  `python3 scripts/postcard.py --login` once: the script prints a short code,
  opens `enter.pollinations.ai/device`, you approve it there, and the token is
  stored in `~/.config/pollinations-postcard/token.json` (mode 600). A key
  already saved by `polli auth login` is reused as-is, and
  `POLLINATIONS_API_KEY` still works for CI. Nothing is pasted into the skill.
- Images, text and speech all go through `gen.pollinations.ai` with that same
  key, so one account pays for one card and the script never falls back to a
  keyless host. Without a key the script stops and asks for `--login`: the image
  endpoint answers `401` unsiged in.

Signed in, the skill plans the four panels with the text model, draws them with
the image endpoint and speaks the line. If the planning call fails it falls back
to local style prompts and says so in the output; it never pretends a model call
happened.

Sign-in scopes are `generate profile`: enough to plan, narrate and read the
account name, and nothing that can create or rotate API keys.

## How it works

1. **Plan.** A text model (`openai/gpt-5.4-nano` by default) turns the brief
   into `{"panels":[{"prompt","caption"}],"narration"}`, JSON only. Any parse
   failure falls back to the local plan instead of failing the run.
2. **Draw.** Each panel prompt goes to `https://gen.pollinations.ai/image/{prompt}`
   with a fixed seed and the signed-in key, so a rerun with the same seed
   reproduces the same card and the panels bill the same account as the text.
3. **Speak.** The narration line goes to `/v1/audio/speech` as MP3.
4. **Assemble.** `postcard.html` inlines every image and the audio as base64,
   so the card survives being moved into an email, a chat or a folder.

## Notes

- Image models: the endpoint serves `tongyi-mai/z-image-turbo` by default. Pass
  `POSTCARD_IMAGE_MODEL` to pick any image model from `/image/models`.
- Text and speech models are overridable with `POSTCARD_TEXT_MODEL` and
  `POSTCARD_SPEECH_MODEL`.
- Billing: images and speech spend the account's pollen, like any other call.
  A four-panel card is a handful of calls, so run it in a loop deliberately.
