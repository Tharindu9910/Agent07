"""Deepgram, the speech provider: speech-to-text and text-to-speech.

Voice is optional. Without DEEPGRAM_API_KEY the speech services answer 503 and
everything else works as before. DEEPGRAM_API_BASE points them elsewhere, such as
a test double or Deepgram's EU endpoint (https://api.eu.deepgram.com).
"""
import os
from urllib.parse import urlencode

from .errors import ServiceUnavailable

VOICE_OFF = "Voice is not available right now."

# Speech-to-text settings. The widget sends 16 kHz mono 16-bit PCM.
LISTEN_OPTIONS = {
    "model": "nova-3",
    "language": "en",
    "smart_format": "true",
    "punctuate": "true",
    "encoding": "linear16",
    "sample_rate": "16000",
    "channels": "1",
}
SPEAK_MODEL = "aura-2-thalia-en"


def api_key() -> str:
    key = os.environ.get("DEEPGRAM_API_KEY", "").strip()
    if not key:
        raise ServiceUnavailable(VOICE_OFF)
    return key


def _base() -> str:
    return os.environ.get("DEEPGRAM_API_BASE", "https://api.deepgram.com").rstrip("/")


def listen_url() -> str:
    """The streaming speech-to-text WebSocket URL."""
    base = _base().replace("https://", "wss://", 1).replace("http://", "ws://", 1)
    return f"{base}/v1/listen?{urlencode(LISTEN_OPTIONS)}"


def speak_url() -> str:
    return f"{_base()}/v1/speak?{urlencode({'model': SPEAK_MODEL})}"


def auth_header() -> dict:
    return {"Authorization": f"Token {api_key()}"}
