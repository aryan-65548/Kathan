"""The only file that calls Sarvam AI."""

import base64
import hashlib
import io
import json
import math
import threading
import time
import uuid
import wave

import httpx
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from app.config import Settings
from app.db import connect, create_tables

STT_MODEL = "saaras:v4"
TTS_MODEL = "bulbul:v4-flash"

# Slightly slower than normal, which is easier for elders to follow.
SPEECH_PACE = 0.9

MAX_AUDIO_SECONDS = 30
MAX_SPEECH_CHARACTERS = 2500
# The most characters each translation model accepts in one request.
TRANSLATE_LIMITS = {"mayura:v1": 1000, "sarvam-translate:v1": 2000}
# Room for the model's reasoning as well as the story itself.
STORY_MAX_TOKENS = 4096
MAX_RETRIES = 2
MAX_RETRY_WAIT = 5.0
TIMEOUT_SECONDS = {"stt": 30, "chat": 20, "tts": 30, "translate": 30, "story": 120}

# Pay-as-you-go prices in rupees before GST, checked 25 December 2026.
# One credit is treated as one rupee. The chat price is introductory and is
# listed until the end of 2026.
# https://docs.sarvam.ai/api/getting-started/pricing
STT_PER_SECOND = 0.49 / 60
TTS_PER_CHARACTER = 2.00 / 1000
TRANSLATE_PER_CHARACTER = 2.00 / 1000
CHAT_PER_INPUT_TOKEN = 10 / 1_000_000
CHAT_PER_OUTPUT_TOKEN = 25 / 1_000_000


class SarvamError(Exception):
    """A Sarvam step failed. The message never contains family content."""


class SpendLimitReached(SarvamError):
    """The next call could take the estimated cost over SPEND_LIMIT."""


class SarvamClient:
    """Share one instance, so parallel calls respect the same spending limit."""

    def __init__(self, settings: Settings, sdk: SarvamAI | None = None, use_cache: bool = True):
        self.settings = settings
        self._sdk = sdk
        if sdk is None and settings.sarvam_api_key:
            self._sdk = SarvamAI(api_subscription_key=settings.sarvam_api_key)
        self._use_cache = use_cache
        self._cache_dir = settings.data_dir / "cache"
        create_tables(settings.data_dir)
        self._lock = threading.Lock()
        self._reserved = 0.0

    def transcribe(self, wav: bytes, language_code: str = "hi-IN") -> str:
        """Turn a WAV of up to 30 seconds into text. Empty means no speech."""
        seconds = _wav_seconds(wav)
        if not 0 < seconds <= MAX_AUDIO_SECONDS:
            raise ValueError(f"Audio must be 0 to {MAX_AUDIO_SECONDS} seconds long")

        key = _cache_key("stt", STT_MODEL, language_code, hashlib.sha256(wav).hexdigest())
        cached = self._read_cache(key)
        if cached is not None:
            return cached.decode("utf-8")

        units = math.ceil(seconds)
        response = self._call(
            "stt",
            units,
            units * STT_PER_SECOND,
            lambda sdk, options: sdk.speech_to_text.transcribe(
                file=("audio.wav", wav, "audio/wav"),
                model=STT_MODEL,
                mode="transcribe",
                language_code=language_code,
                request_options=options,
            ),
        )
        text = response.transcript.strip()
        self._write_cache(key, text.encode("utf-8"))
        return text

    def next_question(
        self, messages: list[dict[str, str]], temperature: float = 0.6, max_tokens: int = 120
    ) -> str:
        """Write the interviewer's next reply from the conversation so far."""
        model = self.settings.chat_model
        content = json.dumps(messages, ensure_ascii=False, sort_keys=True)
        key = _cache_key("chat", model, temperature, max_tokens, content)
        cached = self._read_cache(key)
        if cached is not None:
            return cached.decode("utf-8")

        text = self._chat(
            "chat", messages, model=model, temperature=temperature, max_tokens=max_tokens
        )
        self._write_cache(key, text.encode("utf-8"))
        return text

    def write_story(self, messages: list[dict[str, str]]) -> str:
        """Return the story writer's reply, which should be JSON.

        This is never cached, so trying again can give a better reply.
        """
        return self._chat(
            "story",
            messages,
            model=self.settings.story_model,
            temperature=0.2,
            max_tokens=STORY_MAX_TOKENS,
            reasoning_effort="low",
            response_format={"type": "json_object"},
        )

    def speak(self, text: str, language_code: str = "hi-IN", pace: float = SPEECH_PACE) -> bytes:
        """Turn text into WAV audio."""
        text = text.strip()
        if not 0 < len(text) <= MAX_SPEECH_CHARACTERS:
            raise ValueError(f"Text must be 1 to {MAX_SPEECH_CHARACTERS} characters long")
        speaker = self.settings.tts_speaker
        if not speaker:
            raise SarvamError("TTS_SPEAKER is not set")

        key = _cache_key("tts", TTS_MODEL, speaker, language_code, pace, text)
        cached = self._read_cache(key)
        if cached is not None:
            return cached

        response = self._call(
            "tts",
            len(text),
            len(text) * TTS_PER_CHARACTER,
            lambda sdk, options: sdk.text_to_speech.convert(
                text=text,
                language_code=language_code,
                speaker=speaker,
                pace=pace,
                model=TTS_MODEL,
                output_audio_codec="wav",
                request_options=options,
            ),
        )
        try:
            audio = base64.b64decode(response.audios[0], validate=True)
        except (IndexError, ValueError):
            audio = b""
        if not audio:
            raise SarvamError("Sarvam returned no audio")
        self._write_cache(key, audio)
        return audio

    @property
    def translate_limit(self) -> int:
        """The most characters translate() accepts at once."""
        model = self.settings.translate_model
        if model not in TRANSLATE_LIMITS:
            raise SarvamError(f"TRANSLATE_MODEL is not supported: {model}")
        return TRANSLATE_LIMITS[model]

    def translate(self, text: str, source: str, target: str, formal: bool = False) -> str:
        """Translate text between two languages, such as hi-IN and en-IN.

        formal is for polite words, such as a question for an elder. Mayura also
        accepts "auto" as the source, and then finds the language itself.
        """
        text = text.strip()
        if not 0 < len(text) <= self.translate_limit:
            raise ValueError(f"Text must be 1 to {self.translate_limit} characters long")
        model = self.settings.translate_model
        # Mayura can sound like someone talking. Sarvam-Translate is always formal.
        mode = "modern-colloquial" if model == "mayura:v1" and not formal else "formal"
        if source == "auto" and model != "mayura:v1":
            source = "en-IN"

        key = _cache_key("translate", model, mode, source, target, text)
        cached = self._read_cache(key)
        if cached is not None:
            return cached.decode("utf-8")

        response = self._call(
            "translate",
            len(text),
            len(text) * TRANSLATE_PER_CHARACTER,
            lambda sdk, options: sdk.text.translate(
                input=text,
                source_language_code=source,
                target_language_code=target,
                model=model,
                mode=mode,
                request_options=options,
            ),
        )
        translated = response.translated_text.strip()
        if not translated:
            raise SarvamError("Sarvam returned an empty translation")
        self._write_cache(key, translated.encode("utf-8"))
        return translated

    def estimated_spend(self) -> float:
        """Total estimated cost of every recorded call, in rupees."""
        with connect(self.settings.data_dir) as db:
            return db.execute("SELECT total(estimated_cost) FROM api_usage").fetchone()[0]

    def _chat(self, product, messages, *, max_tokens, **parameters) -> str:
        """Send chat messages and return the whole reply."""
        # Bytes are a safe upper guess for tokens. The real count replaces it.
        most_input = len(json.dumps(messages, ensure_ascii=False).encode("utf-8"))
        response = self._call(
            product,
            most_input + max_tokens,
            _chat_cost(most_input, max_tokens),
            lambda sdk, options: sdk.chat.completions_v2(
                messages=messages, max_tokens=max_tokens, request_options=options, **parameters
            ),
            measure=_measure_chat,
        )
        choice = response.choices[0] if response.choices else None
        text = ((choice and choice.message.content) or "").strip()
        if not text:
            raise SarvamError("Sarvam returned an empty reply")
        if choice.finish_reason == "length":
            raise SarvamError("Sarvam's reply was cut off")
        return text

    def _call(self, product, units, most_cost, send, measure=None):
        """Call Sarvam within the spending limit, retry, and record the cost."""
        if self._sdk is None:
            raise SarvamError("SARVAM_API_KEY is not set")
        with self._lock:
            if self.estimated_spend() + self._reserved + most_cost > self.settings.spend_limit:
                raise SpendLimitReached("The Sarvam spending limit has been reached")
            self._reserved += most_cost

        charged = False
        cost = most_cost
        # Retries are handled here, so the SDK must not add its own.
        options = {"timeout_in_seconds": TIMEOUT_SECONDS[product], "max_retries": 0}
        try:
            for attempt in range(MAX_RETRIES + 1):
                try:
                    response = send(self._sdk, options)
                    charged = True
                    if measure:
                        units, cost = measure(response, units, most_cost)
                    return response
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    problem = "Could not connect to Sarvam"
                    wait = 0.5 * 2**attempt
                except ApiError as error:
                    # A success status here means the reply was unreadable.
                    charged = (error.status_code or 0) < 400
                    code = _error_code(error)
                    problem = f"Sarvam {product} failed: status {error.status_code} {code}".strip()
                    if not _can_retry(error.status_code, code):
                        raise SarvamError(problem) from None
                    wait = _retry_after(error) or 0.5 * 2**attempt
                except Exception as error:
                    # Sarvam may have done the work, so count the cost and do
                    # not risk paying twice.
                    charged = True
                    raise SarvamError(
                        f"Sarvam {product} gave no usable reply: {type(error).__name__}"
                    ) from None
                if attempt < MAX_RETRIES:
                    time.sleep(min(wait, MAX_RETRY_WAIT))
            raise SarvamError(problem)
        finally:
            with self._lock:
                self._reserved -= most_cost
                if charged:
                    self._record(product, units, cost)

    def _record(self, product, units, cost):
        with connect(self.settings.data_dir) as db:
            db.execute(
                "INSERT INTO api_usage (product, units, estimated_cost) VALUES (?, ?, ?)",
                (product, units, round(cost, 6)),
            )

    def _read_cache(self, key: str) -> bytes | None:
        path = self._cache_dir / key
        return path.read_bytes() if self._use_cache and path.is_file() else None

    def _write_cache(self, key: str, value: bytes) -> None:
        if not self._use_cache:
            return
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        # Rename a finished file, so a crash cannot leave half a result.
        temporary = self._cache_dir / f"{uuid.uuid4().hex}.tmp"
        temporary.write_bytes(value)
        temporary.replace(self._cache_dir / key)


def _cache_key(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()


def _wav_seconds(wav: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav)) as audio:
            return audio.getnframes() / audio.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError):
        raise ValueError("Audio is not a valid WAV file") from None


def _chat_cost(input_tokens: int, output_tokens: int) -> float:
    return input_tokens * CHAT_PER_INPUT_TOKEN + output_tokens * CHAT_PER_OUTPUT_TOKEN


def _measure_chat(response, units, cost):
    usage = response.usage
    if usage is None:
        return units, cost
    return usage.total_tokens, _chat_cost(usage.prompt_tokens, usage.completion_tokens)


def _error_code(error: ApiError) -> str:
    body = error.body if isinstance(error.body, dict) else {}
    details = body.get("error")
    code = details.get("code") if isinstance(details, dict) else None
    return code if isinstance(code, str) else ""


def _can_retry(status: int | None, code: str) -> bool:
    return status in (429, 500, 502, 503) and code != "seat_budget_exhausted_error"


def _retry_after(error: ApiError) -> float | None:
    headers = {name.lower(): value for name, value in (error.headers or {}).items()}
    try:
        return max(0.0, float(headers["retry-after"]))
    except (KeyError, ValueError):
        return None
