"""Send one plain-text email. Only the approved send tool calls this; no agent holds it directly.

With SMTP_HOST set the message goes to that server (a mail catcher such as Mailpit in the demo).
With it empty the message is written as an .eml file under data/outbox, so the demo works without
any extra program. Blocking calls: run it in a thread from async code.
"""

import smtplib
import uuid
from email.message import EmailMessage

from src.config import settings
from src.paths import OUTBOX_DIR


def send_email(to: str, subject: str, body: str) -> str:
    """Send and return where it went ("smtp" or the .eml file name)."""
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = settings.mail_from, to, subject
    msg.set_content(body)
    if settings.smtp_host:
        with smtplib.SMTP(
            settings.smtp_host, settings.smtp_port, timeout=settings.limits.smtp_timeout_s
        ) as smtp:
            smtp.send_message(msg)
        return "smtp"
    OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTBOX_DIR / f"{uuid.uuid4().hex}.eml"
    path.write_bytes(bytes(msg))
    return path.name
