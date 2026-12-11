"""The invented mail as a real MIME message, built in memory (never written to the repo)."""

from email.message import EmailMessage
from email.utils import format_datetime, formataddr

from zyrox.synthetic.emails import SyntheticEmail


def to_mime(email: SyntheticEmail, to_addr: str) -> bytes:
    msg = EmailMessage()
    msg["Message-ID"] = email.message_id
    msg["X-Synthetic"] = "1"
    msg["Date"] = format_datetime(email.date)
    msg["From"] = formataddr((email.from_name, email.from_addr))
    msg["To"] = to_addr
    msg["Subject"] = email.subject
    msg.set_content(email.body, charset="utf-8")
    for attachment in email.attachments:
        msg.add_attachment(
            attachment.data,
            maintype="application",
            subtype="pdf",
            filename=attachment.filename,
        )
    return msg.as_bytes()
