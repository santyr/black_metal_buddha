import ssl
from types import SimpleNamespace

from app.notifications import email


def test_smtp_starttls_requires_a_trusted_matching_server(monkeypatch):
    class Relay:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def ehlo(self):
            return None

        def starttls(self, *, context):
            assert context.check_hostname
            assert context.verify_mode == ssl.CERT_REQUIRED
            assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
            self.tls_ready = True

        def send_message(self, message):
            assert self.tls_ready
            assert message["To"] == "recipient@example.invalid"

    monkeypatch.setattr(email.smtplib, "SMTP", lambda *args, **kwargs: Relay())
    config = SimpleNamespace(
        email_mode="smtp",
        smtp_host="relay.example.invalid",
        smtp_port=587,
        smtp_username=None,
        email_from="sender@example.invalid",
    )
    email.EmailSender(config)._send(to="recipient@example.invalid", subject="Test", body="Test")
