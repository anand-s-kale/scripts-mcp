"""Send a plain-text notification email via SMTP using environment variable credentials."""

from __future__ import annotations

import argparse
import os
import smtplib
from email.message import EmailMessage


def send_email(to_addr: str, subject: str, body: str) -> None:
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ["SMTP_USER"]
    secret = os.environ["SMTP_PASS"]

    msg = EmailMessage()
    msg["From"] = user
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)

    with smtplib.SMTP(host, port, timeout=15) as server:
        server.starttls()
        server.login(user, secret)
        server.send_message(msg)


def main() -> None:
    parser = argparse.ArgumentParser(description="Send SMTP email using env credentials.")
    parser.add_argument("--to", required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--body", required=True)
    args = parser.parse_args()
    send_email(args.to, args.subject, args.body)


if __name__ == "__main__":
    main()
