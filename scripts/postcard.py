#!/usr/bin/env python3
"""Turn a one-line brief into a four-panel postcard with a narrated line."""

import argparse
import base64
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

IMAGE_HOST = "https://gen.pollinations.ai/image"
API_HOST = "https://gen.pollinations.ai"
ENTER_HOST = os.environ.get("POLLINATIONS_ENTER_URL", "https://enter.pollinations.ai")
LOGIN_SCOPE = "generate profile"
TOKEN_FILE = Path(
    os.environ.get(
        "POSTCARD_TOKEN_FILE",
        Path.home() / ".config" / "pollinations-postcard" / "token.json",
    )
)
POLLI_CREDENTIALS = Path.home() / ".pollinations" / "credentials.json"
DEFAULT_TEXT_MODEL = os.environ.get("POSTCARD_TEXT_MODEL", "openai/gpt-5.4-nano")
DEFAULT_SPEECH_MODEL = os.environ.get("POSTCARD_SPEECH_MODEL", "openai/tts-1")
# Both are paid_only:false on GET /v1/models, so a signed-in visitor can use either.
SPEECH_FALLBACKS = ["microsoft/mai-voice-2.1"]
IMAGE_MODEL = os.environ.get("POSTCARD_IMAGE_MODEL", "").strip()

# Used when no key is set, or when the model's plan cannot be parsed.
STYLES = [
    ("wide establishing shot, morning light", "the way in"),
    ("close-up detail, shallow depth of field", "what you noticed"),
    ("shot from the street, people passing", "the noise of it"),
    ("last light of the day, long shadows", "the way out"),
]


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json_file(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a missing or malformed file means "no key"
        return {}


def stored_token():
    return str(read_json_file(TOKEN_FILE).get("access_token") or "").strip()


def polli_key():
    """A key already stored by `polli auth login` (same device sign-in)."""
    return str(read_json_file(POLLI_CREDENTIALS).get("apiKey") or "").strip()


def api_key():
    """Sign-in first, environment second, so nobody has to paste an sk_ key."""
    return (
        stored_token()
        or polli_key()
        or os.environ.get("POLLINATIONS_API_KEY", "").strip()
    )


def key_source():
    if stored_token():
        return "signed in (postcard token)"
    if polli_key():
        return "signed in (polli)"
    if os.environ.get("POLLINATIONS_API_KEY", "").strip():
        return "POLLINATIONS_API_KEY"
    return "anonymous"


def post_json(url, payload, timeout=60):
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")
        try:
            return error.code, json.loads(detail or "{}")
        except json.JSONDecodeError:
            return error.code, {"error": detail[:200]}


def store_token(token):
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    if TOKEN_FILE.parent.name == "pollinations-postcard":
        try:
            os.chmod(TOKEN_FILE.parent, 0o700)
        except OSError:
            pass
    TOKEN_FILE.write_text(
        json.dumps({"access_token": token, "saved_at": now_iso()}, indent=2),
        encoding="utf-8",
    )
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass


def login():
    """Pollinations device sign-in: the browser approves, no key is pasted here."""
    status, device = post_json(f"{ENTER_HOST}/api/device/code", {"scope": LOGIN_SCOPE})
    if status != 200 or "device_code" not in device:
        raise SystemExit(f"could not start sign-in: HTTP {status} {device}")
    url = device.get("verification_uri_complete") or device.get("verification_uri")
    interval = int(device.get("interval") or 5)
    expires_in = int(device.get("expires_in") or 1800)
    print(f"Your code: {device.get('user_code')}")
    print(f"Approve it at: {url}")
    webbrowser.open(url)
    print("waiting for approval...")
    deadline = time.time() + expires_in
    while time.time() < deadline:
        time.sleep(interval)
        status, token = post_json(
            f"{ENTER_HOST}/api/device/token",
            {
                "device_code": device["device_code"],
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            },
        )
        if token.get("access_token"):
            store_token(token["access_token"])
            print(f"signed in: {TOKEN_FILE}")
            return 0
        error = token.get("error")
        if error in (None, "authorization_pending", "slow_down"):
            continue
        raise SystemExit(
            f"sign-in failed: {token.get('error_description') or error}"
        )
    raise SystemExit("sign-in timed out; run the script again")


def retry_hint(detail):
    match = re.search(r"[Rr]etry after (\d+)s", detail)
    return int(match.group(1)) + 3 if match else None


def fetch(url, key="", timeout=180, retries=7):
    """GET bytes, honouring the rate limit's own retry hint."""
    last = None
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    for attempt in range(retries + 1):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")
            last = f"HTTP {error.code}: {detail[:200]}"
            wait = retry_hint(detail)
            if attempt < retries and (wait is not None or error.code >= 500):
                pause = wait if wait is not None else 5 * (attempt + 1)
                if wait is not None:
                    print(f"  provider busy, waiting {pause}s")
                time.sleep(pause)
                continue
            raise SystemExit(f"request failed: {url}\n  {last}")
        except (urllib.error.URLError, TimeoutError) as error:
            last = error
            if attempt < retries:
                time.sleep(5 * (attempt + 1))
                continue
    raise SystemExit(f"request failed: {url}\n  {last}")


def fetch_json(url, payload, key, timeout=120):
    body = json.dumps(payload).encode()
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def image_url(prompt, seed, model=""):
    query = {"width": 1024, "height": 576, "seed": seed}
    if model:
        query["model"] = model
    return f"{IMAGE_HOST}/{urllib.parse.quote(prompt)}?{urllib.parse.urlencode(query)}"


def draw(prompt, seed, model, key):
    """Draw one panel through gen.pollinations.ai, billed to the signed-in account."""
    return fetch(image_url(prompt, seed, model), key=key)


def plan_locally(brief, panels):
    chosen = STYLES[:panels] + STYLES[: max(0, panels - len(STYLES))]
    return {
        "panels": [
            {"prompt": f"{brief}, {style}", "caption": caption}
            for style, caption in chosen
        ],
        "narration": f"A postcard from {brief}.",
    }


def plan_with_model(brief, panels, key):
    system = (
        "You plan a postcard. Reply with JSON only, no prose and no code fences: "
        '{"panels":[{"prompt":"<image prompt>","caption":"<five words max>"}],'
        '"narration":"<one spoken sentence>"}. '
        f"Return exactly {panels} panels. Each prompt is a self-contained visual "
        "scene: subject, setting, light, lens. Captions are lowercase and short. "
        "The narration is one sentence, under 200 characters, present tense."
    )
    raw = fetch_json(
        f"{API_HOST}/v1/chat/completions",
        {
            "model": DEFAULT_TEXT_MODEL,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": brief},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.8,
        },
        key,
    )
    content = json.loads(raw)["choices"][0]["message"]["content"].strip()
    if content.startswith("```"):
        content = content.strip("`")
        content = content[content.find("{") :]
    plan = json.loads(content)
    planned = [
        {"prompt": str(p["prompt"]), "caption": str(p["caption"]).lower()}
        for p in plan["panels"][:panels]
        if p.get("prompt")
    ]
    if len(planned) < panels:
        raise ValueError(f"only {len(planned)} usable panels")
    return {"panels": planned, "narration": str(plan["narration"])}


def narrate(text, voice, key):
    """Speak the line, falling back to another free speech model if needed."""
    last = None
    for model in [DEFAULT_SPEECH_MODEL, *SPEECH_FALLBACKS]:
        try:
            audio = fetch_json(
                f"{API_HOST}/v1/audio/speech",
                {
                    "model": model,
                    "input": text,
                    "voice": voice,
                    "response_format": "mp3",
                },
                key,
                timeout=180,
            )
        except Exception as error:  # noqa: BLE001 - try the next free model
            last = error
            print(f"  speech: {model} failed ({error})")
            continue
        return model, audio
    raise SystemExit(f"narration failed: {last}")


def data_uri(path, mime):
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"


def render(brief, plan, image_paths, audio_path):
    # Everything the model writes is text, never markup. The card opens from disk,
    # where an injected <script> would run with local-file privileges, so the brief,
    # every caption (attribute and body) and the narration are escaped.
    def text(value):
        return html.escape(str(value), quote=True)

    figures = []
    for index, (panel, path) in enumerate(zip(plan["panels"], image_paths), start=1):
        caption = text(panel["caption"])
        figures.append(
            '<figure class="panel">'
            f'<img src="{data_uri(path, "image/jpeg")}" alt="{caption}">'
            f'<figcaption><span>{index:02d}</span>{caption}</figcaption>'
            "</figure>"
        )
    audio = ""
    if audio_path:
        audio = (
            '<audio controls preload="metadata" '
            f'src="{data_uri(audio_path, "audio/mpeg")}"></audio>'
        )
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return (
        TEMPLATE.replace("__CSP__", CARD_CSP)
        .replace("__BRIEF__", text(brief))
        .replace("__PANELS__", "\n".join(figures))
        .replace("__AUDIO__", audio)
        .replace("__NARRATION__", text(plan["narration"]))
        .replace("__STAMP__", stamp)
    )


# The card is a document someone opens from disk: no scripts, no network, no forms.
# Inline <style> and the inlined data: images/audio are the only things it may load.
CARD_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
    "media-src data:; connect-src 'none'; form-action 'none'"
)


TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="__CSP__">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Postcard — __BRIEF__</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 48px 24px; background: #14110f; color: #f3ece3;
    font-family: "Iowan Old Style", "Palatino Linotype", Georgia, serif;
  }
  .card { max-width: 980px; margin: 0 auto; }
  header { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; }
  h1 { margin: 0; font-size: clamp(1.6rem, 4vw, 2.6rem); font-weight: 500; letter-spacing: -0.02em; }
  header span { color: #a89a89; font-size: 0.8rem; letter-spacing: 0.18em; text-transform: uppercase; }
  .rule { height: 1px; background: linear-gradient(90deg, #b4703f, transparent); margin: 20px 0 28px; }
  .grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 16px; }
  @media (max-width: 640px) { .grid { grid-template-columns: 1fr; } }
  .panel { margin: 0; background: #1d1916; border-radius: 10px; overflow: hidden; }
  .panel img { display: block; width: 100%; aspect-ratio: 16 / 9; object-fit: cover; }
  figcaption { display: flex; gap: 12px; padding: 12px 14px; font-size: 0.95rem; color: #e6dccd; }
  figcaption span { color: #b4703f; font-variant-numeric: tabular-nums; }
  .voice { display: flex; align-items: center; gap: 18px; margin-top: 28px; flex-wrap: wrap; }
  .voice p { margin: 0; flex: 1; min-width: 260px; font-style: italic; color: #cdbfae; }
  audio { width: 260px; max-width: 100%; }
  footer { margin-top: 28px; color: #7f7264; font-size: 0.8rem; letter-spacing: 0.06em; }
</style>
</head>
<body>
<div class="card">
  <header><h1>__BRIEF__</h1><span>postcard</span></header>
  <div class="rule"></div>
  <div class="grid">
__PANELS__
  </div>
  <div class="voice">
    __AUDIO__
    <p>__NARRATION__</p>
  </div>
  <footer>made with pollinations.ai · __STAMP__</footer>
</div>
</body>
</html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brief", nargs="?")
    parser.add_argument(
        "--login",
        action="store_true",
        help="sign in with Pollinations in the browser, then exit",
    )
    parser.add_argument(
        "--logout",
        action="store_true",
        help="forget the token saved by --login, then exit",
    )
    parser.add_argument("--out", default="out/postcard")
    parser.add_argument("--panels", type=int, default=4)
    parser.add_argument("--voice", default="nova")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--no-audio", action="store_true")
    parser.add_argument(
        "--force",
        action="store_true",
        help="redraw panels that already exist in the output directory",
    )
    args = parser.parse_args()

    if args.logout:
        TOKEN_FILE.unlink(missing_ok=True)
        print(f"signed out: removed {TOKEN_FILE}")
        return 0
    if args.login:
        return login()
    if not args.brief:
        parser.error("a brief is required unless you pass --login or --logout")

    if not 1 <= args.panels <= 8:
        raise SystemExit("--panels must be 1..8")

    key = api_key()
    if not key:
        # gen.pollinations.ai needs a key even for images (it answers 401 without
        # one), so a signed-out run cannot draw anything: say so instead of
        # writing a card with no panels.
        raise SystemExit(
            "sign in first: python3 scripts/postcard.py --login\n"
            "  The image endpoint on gen.pollinations.ai needs your key, so every "
            "panel is billed to your own account."
        )
    print(f"auth: {key_source()}")
    print(f"images: {IMAGE_HOST} (your key)")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    try:
        plan = plan_with_model(args.brief, args.panels, key)
        planned_by = DEFAULT_TEXT_MODEL
        print(f"plan: {DEFAULT_TEXT_MODEL}")
    except Exception as error:  # noqa: BLE001 - any plan failure uses the fallback
        print(f"plan: falling back to local panels ({error})")
        plan = plan_locally(args.brief, args.panels)
        planned_by = "local"

    image_paths = []
    for index, panel in enumerate(plan["panels"]):
        seed = args.seed + index
        target = out / f"panel-{index + 1}.jpg"
        if target.exists() and not args.force:
            print(f"panel {index + 1}: reusing {target.name}")
        else:
            target.write_bytes(draw(panel["prompt"], seed, IMAGE_MODEL, key))
            print(f"panel {index + 1}: seed {seed}")
        image_paths.append(target)

    audio_path = None
    narration_model = None
    if not args.no_audio:
        narration_model, audio = narrate(plan["narration"], args.voice, key)
        audio_path = out / "narration.mp3"
        audio_path.write_bytes(audio)
        print(f"narration: {narration_model} / {args.voice}")

    (out / "postcard.html").write_text(
        render(args.brief, plan, image_paths, audio_path), encoding="utf-8"
    )
    (out / "manifest.json").write_text(
        json.dumps(
            {
                "brief": args.brief,
                "planned_by": planned_by,
                "speech_model": narration_model,
                "image_model": IMAGE_MODEL or "endpoint default",
                "image_endpoint": IMAGE_HOST,
                "image_auth": key_source(),
                "seed": args.seed,
                **plan,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"card: {out / 'postcard.html'}")


if __name__ == "__main__":
    sys.exit(main())
