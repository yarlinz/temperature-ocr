"""Run a private-network HTTPS instance with separate mobile test data."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import secrets
import sqlite3
import ssl
from tempfile import TemporaryDirectory

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from werkzeug.security import generate_password_hash

BASE = Path(__file__).resolve().parent
PILOT_DIR = BASE / ".mobile-pilot"
PILOT_USER = "Мобильный Тест"
LOCAL_NETWORKS = tuple(IPv4Network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))


def local_address(value):
    try:
        address = IPv4Address(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Укажите IPv4-адрес компьютера.") from error
    if not any(address in network for network in LOCAL_NETWORKS):
        raise argparse.ArgumentTypeError("Разрешён только локальный или частный IPv4-адрес.")
    return address


def certificate_name(common_name):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def certificate_builder(subject, issuer, key, now, days):
    return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=days))
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False))


def issue_certificates(address, directory):
    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = certificate_name(f"Temperature OCR Mobile Test {address}")
    ca_usage = x509.KeyUsage(
        digital_signature=False, content_commitment=False, key_encipherment=False,
        data_encipherment=False, key_agreement=False, key_cert_sign=True,
        crl_sign=True, encipher_only=False, decipher_only=False,
    )
    ca = (certificate_builder(ca_name, ca_name, ca_key, now, 10)
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(ca_usage, critical=True)
          .sign(ca_key, hashes.SHA256()))

    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server_usage = x509.KeyUsage(
        digital_signature=True, content_commitment=False, key_encipherment=True,
        data_encipherment=False, key_agreement=False, key_cert_sign=False,
        crl_sign=False, encipher_only=False, decipher_only=False,
    )
    server = (certificate_builder(certificate_name(str(address)), ca_name, server_key, now, 7)
              .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
              .add_extension(x509.SubjectAlternativeName([x509.IPAddress(address)]), critical=False)
              .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
              .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
              .add_extension(server_usage, critical=True)
              .sign(ca_key, hashes.SHA256()))

    # Only the public CA certificate and the single-IP server key are persisted.
    # The CA signing key exists for the duration of this function.
    files = {
        "temperature-pilot-ca.cer": ca.public_bytes(serialization.Encoding.DER),
        "ca.pem": ca.public_bytes(serialization.Encoding.PEM),
        "server.pem": server.public_bytes(serialization.Encoding.PEM),
        "server.key": server_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()),
    }
    with TemporaryDirectory(dir=directory) as staged:
        for name, contents in files.items():
            (Path(staged) / name).write_bytes(contents)
        for name in files:
            (Path(staged) / name).replace(directory / name)


def tls_context(address, directory):
    directory.mkdir(parents=True, exist_ok=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        ca = x509.load_der_x509_certificate((directory / "temperature-pilot-ca.cer").read_bytes())
        server = x509.load_pem_x509_certificate((directory / "server.pem").read_bytes())
        server.verify_directly_issued_by(ca)
        now = datetime.now(timezone.utc)
        identities = server.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if not (server.not_valid_before_utc <= now < server.not_valid_after_utc
                and ca.not_valid_before_utc <= now < ca.not_valid_after_utc
                and address in identities.get_values_for_type(x509.IPAddress)):
            raise ValueError("Срок действия сертификата истёк или изменился адрес.")
        context.load_cert_chain(directory / "server.pem", directory / "server.key")
    except (OSError, ValueError, InvalidSignature, x509.ExtensionNotFound):
        issue_certificates(address, directory)
        context.load_cert_chain(directory / "server.pem", directory / "server.key")
    return context


def pilot_app(directory):
    directory.mkdir(parents=True, exist_ok=True)
    db_path = directory / "temperature.db"
    if not db_path.exists():
        with TemporaryDirectory(dir=directory) as staged:
            candidate = Path(staged) / "temperature.db"
            with closing(sqlite3.connect(candidate)) as db:
                db.executescript((BASE / "database" / "init.sql").read_text(encoding="utf-8-sig"))
            candidate.replace(db_path)

    session_key = directory / "session.key"
    credentials = directory / "login.txt"
    if not session_key.exists():
        session_key.write_text(secrets.token_urlsafe(48), encoding="ascii")

    os.environ.update({
        "SECRET_KEY": session_key.read_text(encoding="ascii").strip(),
        "COOKIE_SECURE": "1",
        "TEMPERATURE_DB": str(db_path),
        "TEMPERATURE_UPLOADS": str(directory / "uploads"),
    })
    from app import app

    with closing(sqlite3.connect(db_path)) as db, db:
        if not db.execute("SELECT id FROM Сотрудники WHERE фио = ?", (PILOT_USER,)).fetchone():
            lines = credentials.read_text(encoding="utf-8").splitlines() if credentials.exists() else []
            if len(lines) == 2 and lines[0] == PILOT_USER and lines[1].strip():
                password = lines[1]
            else:
                password = secrets.token_urlsafe(18)
                credentials.write_text(f"{PILOT_USER}\n{password}\n", encoding="utf-8")
            db.execute("""
                INSERT INTO Сотрудники (фио, должность, роль, пароль_хеш)
                VALUES (?, 'Кладовщик', 'storekeeper', ?)
            """, (PILOT_USER, generate_password_hash(password)))
    return app


def main():
    parser = argparse.ArgumentParser(description="Локальный HTTPS-стенд для проверки камеры на телефоне.")
    parser.add_argument("--host", type=local_address, required=True, help="IPv4-адрес компьютера в Wi-Fi")
    parser.add_argument("--port", type=int, default=5443)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Укажите порт от 1024 до 65535.")
    tls_dir = PILOT_DIR / "tls" / str(args.host)
    context = tls_context(args.host, tls_dir)
    app = pilot_app(PILOT_DIR)
    print(f"HTTPS на телефоне: https://{args.host}:{args.port}/", flush=True)
    print(f"Публичный сертификат: {tls_dir / 'temperature-pilot-ca.cer'}", flush=True)
    print(f"Тестовый вход: {PILOT_DIR / 'login.txt'}", flush=True)
    app.run(host=str(args.host), port=args.port, ssl_context=context, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
