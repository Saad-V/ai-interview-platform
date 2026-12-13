"""Published Sarvam rates in micro-INR per million metered units."""

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo


PRICING_URL = "https://docs.sarvam.ai/api/getting-started/pricing"
BILLING_ZONE = ZoneInfo("Asia/Kolkata")
VERIFIED_FROM = datetime(2026, 12, 13, tzinfo=BILLING_ZONE).astimezone(timezone.utc)
INTRO_END = datetime(2027, 1, 1, tzinfo=BILLING_ZONE).astimezone(timezone.utc)
TEXT_RATES = {"input_tokens": 10_000_000, "cached_input_tokens": 250_000, "output_tokens": 25_000_000}
# Speech prices use INR per minute for STT and INR per 1,000 characters for TTS.
SPEECH_RATES = {
    ("saaras:v4", "stt_seconds"): (60, {"payg": "0.49", "pro": "0.45", "growth": "0.41", "business": "0.38"}),
    ("bulbul:v4-flash", "tts_characters"): (1000, {"payg": "2.00", "pro": "1.85", "growth": "1.70", "business": "1.60"}),
    ("bulbul:v3", "tts_characters"): (1000, {"payg": "3.00", "pro": "2.85", "growth": "2.70", "business": "2.60"}),
}


def published_rate(model: str, unit: str, at: datetime, speech_plan: str) -> int | None:
    if at < VERIFIED_FROM:
        return None
    if model in {"sarvam-105b", "sarvam-105b-conversations"} and at < INTRO_END:
        return TEXT_RATES.get(unit)
    speech_rate = SPEECH_RATES.get((model, unit))
    if speech_rate is None:
        return None
    base_units, plans = speech_rate
    return int((Decimal(plans[speech_plan]) * 1_000_000_000_000 / base_units).to_integral_value(rounding=ROUND_HALF_UP))
