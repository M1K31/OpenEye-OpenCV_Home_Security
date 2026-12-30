# Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
# This file is part of OpenEye-OpenCV_Home_Security
"""Email is delivered to a real mail server, and only over an encrypted connection."""
import asyncio
import base64
import datetime
import ipaddress
import socket
import ssl
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from backend.services import notification_service


@pytest.fixture
def certificate(tmp_path, monkeypatch):
    """A certificate for this machine, trusted for the length of one test."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    path = tmp_path / "server.pem"
    path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                          serialization.NoEncryption())
        + cert.public_bytes(serialization.Encoding.PEM))
    monkeypatch.setenv("SSL_CERT_FILE", str(path))
    return path


class MailServer(threading.Thread):
    """Just enough SMTP for one message. Records commands and whether each was encrypted."""

    def __init__(self, certificate, implicit_tls=False, offers_tls=True):
        super().__init__(daemon=True)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(certificate)
        self.implicit_tls, self.offers_tls = implicit_tls, offers_tls
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.listener.settimeout(10)
        self.port = self.listener.getsockname()[1]
        self.commands, self.message = [], ""

    def run(self):
        connection, _ = self.listener.accept()
        connection.settimeout(10)
        try:
            self._serve(connection)
        except (OSError, ValueError):
            pass  # the client hung up
        finally:
            self.listener.close()

    def _serve(self, connection):
        encrypted = self.implicit_tls
        if encrypted:
            connection = self.context.wrap_socket(connection, server_side=True)
        lines = connection.makefile("rb")
        connection.sendall(b"220 ready\r\n")
        while line := lines.readline().decode().strip():
            verb = line.split()[0].upper()
            self.commands.append((verb, encrypted))
            if verb == "EHLO":
                tls = b"250-STARTTLS\r\n" if self.offers_tls and not encrypted else b""
                connection.sendall(b"250-here\r\n" + tls + b"250 AUTH PLAIN\r\n")
            elif verb == "STARTTLS" and self.offers_tls:
                connection.sendall(b"220 go\r\n")
                connection = self.context.wrap_socket(connection, server_side=True)
                lines, encrypted = connection.makefile("rb"), True
            elif verb == "AUTH":
                connection.sendall(b"235 ok\r\n")
            elif verb == "DATA":
                connection.sendall(b"354 go\r\n")
                while (part := lines.readline()) != b".\r\n":
                    if not part:
                        raise ConnectionError("the client left before the message ended")
                    self.message += part.decode()
                connection.sendall(b"250 ok\r\n")
            elif verb == "QUIT":
                connection.sendall(b"221 bye\r\n")
                return
            else:
                connection.sendall(b"250 ok\r\n" if verb in ("MAIL", "RCPT") else b"502 no\r\n")


def _send(server):
    server.start()
    service = notification_service.NotificationService()
    result = asyncio.run(asyncio.wait_for(service.send_email(
        "ann@example.com", "Motion", "Someone is there",
        smtp={"smtp_host": "127.0.0.1", "smtp_port": server.port,
              "username": "cam@example.com", "password": "secret"}), 10))
    server.join(10)
    return result


@pytest.mark.parametrize("implicit_tls", [False, True], ids=["starttls", "port 465"])
def test_email_arrives_over_an_encrypted_connection(certificate, monkeypatch, implicit_tls):
    server = MailServer(certificate, implicit_tls=implicit_tls)
    if implicit_tls:
        monkeypatch.setattr(notification_service, "IMPLICIT_TLS_PORT", server.port)
    assert _send(server) == (True, None)
    assert "Subject: Motion" in server.message
    assert base64.b64encode(b"Someone is there").decode() in server.message \
        or "Someone is there" in server.message
    assert ("AUTH", True) in server.commands


def test_the_password_is_not_sent_without_encryption(certificate):
    server = MailServer(certificate, offers_tls=False)
    sent, error = _send(server)
    assert sent is False and error
    assert "AUTH" not in [verb for verb, _ in server.commands]
