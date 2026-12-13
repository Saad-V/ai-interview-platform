import base64
import mimetypes
import smtplib
import uuid
from email.message import EmailMessage

from app.core.config import settings


def send_mailpit(message, *, idempotency_key):
    message_id = f"{uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key)}@aiin.test"
    email = EmailMessage()
    email["From"] = message["from"]
    email["To"] = message["to"]
    email["Subject"] = message["subject"]
    email["Message-ID"] = f"<{message_id}>"
    email.set_content(message["text"])
    if message.get("html"):
        email.add_alternative(message["html"], subtype="html")
    for attachment in message.get("attachments", []):
        filename = attachment["filename"]
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        main_type, subtype = content_type.split("/", 1)
        email.add_attachment(base64.b64decode(attachment["content"]), main_type, subtype, filename=filename)

    try:
        connection = smtplib.SMTP("127.0.0.1", settings.mailpit_smtp_port, timeout=5)
    except OSError:
        return "queued", None
    try:
        connection.send_message(email)
    except smtplib.SMTPRecipientsRefused as exc:
        retryable = any(400 <= code < 500 for code, _ in exc.recipients.values())
        return ("queued" if retryable else "failed"), None
    except smtplib.SMTPResponseException as exc:
        return ("queued" if 400 <= exc.smtp_code < 500 else "failed"), None
    except OSError:
        return "uncertain", None
    finally:
        connection.close()
    return "sent", message_id
