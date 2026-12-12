import base64
import re
from datetime import timezone

from app.services.billing import aware
from app.services.program_rounds import zone


def calendar_attachment(occurrence, invitation, organization):
    def escape(value):
        return re.sub(r"\r\n?|\n", r"\\n", value.replace("\\", "\\\\")).replace(";", "\\;").replace(",", "\\,")

    def fold(line):
        parts = [""]
        for character in line:
            if len((parts[-1] + character).encode()) > 75:
                parts.append(" ")
            parts[-1] += character
        return "\r\n".join(parts)

    settings = occurrence.settings
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//AiiN//Interview Round//EN", "METHOD:PUBLISH", "BEGIN:VEVENT",
        f"UID:{invitation.id}@aiin",
        f"DTSTAMP:{aware(invitation.created_at).astimezone(timezone.utc):%Y%m%dT%H%M%SZ}",
        f"DTSTART:{aware(occurrence.opens_at).astimezone(timezone.utc):%Y%m%dT%H%M%SZ}",
        f"DTEND:{aware(occurrence.closes_at).astimezone(timezone.utc):%Y%m%dT%H%M%SZ}",
        "SUMMARY:" + escape(f"{settings['name']} · Round {occurrence.number}"),
        "DESCRIPTION:" + escape(f"{organization.name}. Open the secure interview link in your email."),
        "END:VEVENT", "END:VCALENDAR", "",
    ]
    raw = "\r\n".join(fold(line) for line in lines).encode()
    return {"filename": "interview.ics", "content": base64.b64encode(raw).decode()}


def round_email(occurrence, invitation, record, organization, *, subject, origin, token, sender, delivery_id):
    settings = occurrence.settings
    round_title = f"Round {occurrence.number}" + (f" · {settings['title']}" if settings.get("title") else "")
    timezone = zone(occurrence.timezone)
    opens = aware(occurrence.opens_at).astimezone(timezone)
    closes = aware(occurrence.closes_at).astimezone(timezone)
    time_label = "Appointment" if occurrence.fixed else "Available"
    preparation = settings.get("preparation") or settings["criteria"] or "Review the job role and test your microphone."
    message = {
        "from": sender, "to": record.email,
        "subject": f"{subject} | {organization.name} | {round_title}".replace("\n", " ").replace("\r", " "),
        "text": (
            f"{organization.name} invited you to {settings['name']} — {round_title}.\n"
            f"Company: {settings['company'] or organization.name}\nRole: {settings['role']}\n"
            f"{time_label}: {opens:%d %B %Y %H:%M %Z} to {closes:%d %B %Y %H:%M %Z} ({occurrence.timezone})\n"
            f"Expected duration: {settings['duration_minutes']} minutes\n\n"
            f"Open your secure interview link: {origin}/round-invite#{token}\n"
            "Verify your email, then review the resume on file or upload an alternative before starting.\n\n"
            f"Preparation: {preparation}"
        ),
        "tags": [{"name": "aiin_delivery", "value": str(delivery_id)}],
    }
    if occurrence.fixed:
        message["attachments"] = [calendar_attachment(occurrence, invitation, organization)]
    return message
