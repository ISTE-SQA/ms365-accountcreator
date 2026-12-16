"""Verified TLS transport for signup mail."""

import smtplib
import ssl
from contextlib import suppress
from email.message import EmailMessage

from flask_babel import gettext


class Email:
    def __init__(self, config: dict):
        self.config = config

    def send_email(self, recipient: str, subject: str, body: str):
        if self.config["DEBUG_DONT_SEND_MAIL"]:
            return
        implicit_tls = self.config["MAIL_SERVER_SSL"]
        starttls = self.config["MAIL_SERVER_STARTTLS"]
        if implicit_tls == starttls:
            raise smtplib.SMTPException("Configure exactly one SMTP TLS mode")

        message = EmailMessage()
        message.set_content(body)
        message["Subject"] = subject
        message["From"] = self.config["MAIL_SENDING_ADDRESS"]
        message["To"] = recipient

        host, port = self.config["MAIL_SERVER_HOST"], self.config["MAIL_SERVER_PORT"]
        timeout = self.config["MAIL_SERVER_TIMEOUT"]
        context = ssl.create_default_context(cafile=self.config["MAIL_SERVER_CA_FILE"])
        if implicit_tls:
            smtp = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
        else:
            smtp = smtplib.SMTP(host, port, timeout=timeout)
        try:
            if starttls:
                smtp.starttls(context=context)
                smtp.ehlo()
            if self.config["MAIL_SERVER_LOGIN"]:
                smtp.login(self.config["MAIL_SERVER_USER"], self.config["MAIL_SERVER_PW"])
            smtp.send_message(message)
        finally:
            # A disconnect after the DATA acknowledgement cannot undo successful delivery.
            with suppress(OSError):
                smtp.close()

    def send_verification_code(self, recipient: str, code: str, ttl_seconds: int):
        self.send_email(
            recipient,
            gettext("Your Microsoft 365 signup code"),
            gettext(
                "Your Microsoft 365 signup code is %(code)s. It expires in %(minutes)s minutes.",
                code=code, minutes=(ttl_seconds + 59) // 60,
            ),
        )

    def send_registration_email(self, recipient: str, username: str, password: str):
        self.send_email(
            recipient,
            gettext("registration mail subject"),
            gettext(
                "registration mail body with %(username)s and %(password)s",
                username=username, password=password,
            ),
        )
