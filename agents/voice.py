"""Agent 3: ElevenLabs narration, one file per scene, named by what produced it."""
from pathlib import Path

import requests

import config
import ledger
import recorder
import retries
from utils import atomic_output, content_key, output_lock, redact

URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=mp3_44100_128"

# One fixed calm line, for the checks that narrate a sample (scripts/preflight.py --tts-sample and
# the opt-in live voice test): the same text every time, so its narration is cached and its pace
# (words per minute) is comparable across models.
SAMPLE_LINE = ("Far above us, the stars keep their slow and quiet watch. Their light set out long ago, "
               "and it is only now, tonight, that it reaches your eyes.")


def voice_settings() -> dict:
    """The VOICE_SETTINGS this model is sent: the ones it takes (Eleven v4 reportedly has no
    speed, D21)."""
    accepted = config.TTS_SETTINGS_ACCEPTED.get(config.TTS_MODEL)
    return {k: v for k, v in config.VOICE_SETTINGS.items() if accepted is None or k in accepted}


def cache_path(text: str, out_dir: Path) -> Path:
    # What is sent, not VOICE_SETTINGS: for a model that takes them all it's the same dict, so
    # narrations already paid for keep their key.
    key = content_key("tts", text, config.ELEVENLABS_VOICE_ID, config.TTS_MODEL, voice_settings(), URL)
    return out_dir / f"{key}.mp3"


def narrate(text: str, out_dir: Path) -> Path:
    out = cache_path(text, out_dir)
    with output_lock(out):
        if out.exists():
            return out  # cached: same text and voice, don't pay twice
        cost = ledger.tts_eur(len(text))
        with ledger.reserve("elevenlabs", cost):
            return _buy(text, out, cost)


def _buy(text: str, out: Path, cost: float) -> Path:

    def post():
        r = requests.post(
            URL.format(voice=config.ELEVENLABS_VOICE_ID),
            headers={"xi-api-key": config.ELEVENLABS_API_KEY,
                     "Content-Type": "application/json"},
            json={"text": text, "model_id": config.TTS_MODEL, "voice_settings": voice_settings()},
            timeout=120,
            **recorder.requests_kwargs("elevenlabs"),  # {} unless RECORD_LIVE=1 (P3-10)
        )
        if r.status_code in retries.TRANSIENT_STATUS:
            # redact() before the cut: a key that straddles it would no longer be whole, and would print
            raise retries.TransientError(f"ElevenLabs {r.status_code}: {redact(r.text)[:200]}",
                                         retries.retry_after_s(r.headers))
        return r

    r = retries.call(post, "ElevenLabs")
    if r.status_code != 200:
        raise RuntimeError(f"ElevenLabs {r.status_code}: {redact(r.text)[:500]}")
    ledger.record("elevenlabs", config.TTS_MODEL, {"characters": len(text)}, cost)
    with atomic_output(out) as tmp:
        tmp.write_bytes(r.content)
    return out
