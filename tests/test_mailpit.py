import base64

from app.api.v1.integrations import email_origin
from app.core.config import settings
from app.services.email_templates import action_email
from app.services.mailpit import send_mailpit


def test_mailpit_requires_local_frontend_and_works_without_resend(monkeypatch):
    monkeypatch.setattr(settings, "email_backend", "mailpit")
    monkeypatch.setattr(settings, "resend_api_key", None)
    monkeypatch.setattr(settings, "resend_from_email", None)
    monkeypatch.setattr(settings, "public_app_url", "http://localhost:5173")
    assert email_origin() == "http://localhost:5173"
    assert settings.email_from_address == "interviews@aiin.test"
    monkeypatch.setattr(settings, "public_app_url", "https://aiin.example.com")
    assert email_origin() is None


def test_mailpit_preserves_recipient_private_link_and_calendar_attachment(monkeypatch):
    received = []

    class Inbox:
        def __init__(self, host, port, *, timeout):
            assert (host, port) == ("127.0.0.1", settings.mailpit_smtp_port)

        def send_message(self, message):
            received.append(message)

        def close(self):
            pass

    monkeypatch.setattr("app.services.mailpit.smtplib.SMTP", Inbox)
    content = b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"
    url = "http://localhost:5173/round-invite#opaque-token"
    payload = {
        "from": "interviews@aiin.test", "to": "student@college.example", "subject": "Interview invitation",
        **action_email(
            title="Interview invitation", intro="R&D <Academy> invited you.",
            label="Open interview invitation", url=url,
        ),
        "attachments": [{"filename": "interview.ics", "content": base64.b64encode(content).decode()}],
    }
    status, message_id = send_mailpit(payload, idempotency_key="round-invitation")
    assert (status, message_id) == send_mailpit(payload, idempotency_key="round-invitation")
    assert status == "sent"
    assert received[0]["To"] == payload["to"]
    assert received[0]["Message-ID"] == received[1]["Message-ID"] == f"<{message_id}>"
    assert payload["text"] in received[0].get_body(preferencelist=("plain",)).get_content()
    assert f"\n{url}\n" in payload["text"]
    html = received[0].get_body(preferencelist=("html",)).get_content()
    assert f'href="{url}"' in html
    assert "R&amp;D &lt;Academy&gt; invited you." in html
    assert "<Academy>" not in html
    attachment, = received[0].iter_attachments()
    assert attachment.get_filename() == "interview.ics"
    assert attachment.get_content_type() == "text/calendar"
    assert attachment.get_payload(decode=True) == content
