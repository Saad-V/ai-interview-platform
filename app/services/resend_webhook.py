import base64
import hmac
from collections.abc import Mapping
from datetime import datetime


def valid_resend_signature(raw: bytes, headers: Mapping[str, str], secret: str, now: datetime) -> bool:
    message_id = headers.get("svix-id", "")
    timestamp = headers.get("svix-timestamp", "")
    encoded_key = secret.removeprefix("whsec_")
    try:
        if not message_id or not secret.startswith("whsec_") or abs(now.timestamp() - int(timestamp)) > 300:
            return False
        key = base64.b64decode(encoded_key + "=" * (-len(encoded_key) % 4), validate=True)
    except (ValueError, OverflowError):
        return False
    if not key:
        return False
    signed = f"{message_id}.{timestamp}.".encode() + raw
    signature = base64.b64encode(hmac.digest(key, signed, "sha256"))
    return any(
        hmac.compare_digest(signature, value[3:].encode())
        for value in headers.get("svix-signature", "").split() if value.startswith("v1,")
    )
