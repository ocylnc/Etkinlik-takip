"""Gmail SMTP SSL (smtp.gmail.com:465) üzerinden HTML + PDF bülten gönderimi."""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from src.models import BulletinContext

logger = logging.getLogger(__name__)

GMAIL_SMTP_HOST = "smtp.gmail.com"
GMAIL_SMTP_PORT = 465


def build_email_message(
    *,
    sender: str,
    recipients: tuple[str, ...],
    context: BulletinContext,
    html_body: str,
    html_path: Path,
    pdf_path: Path,
) -> EmailMessage:
    """HTML gövdeli, düz metin yedekli ve PDF + HTML ekli e-posta mesajı oluşturur."""
    msg = EmailMessage()
    msg["Subject"] = (
        f"Marmara Etkinlik Bülteni ({context.date_range_text}) — "
        f"{context.total_events} Etkinlik"
    )
    msg["From"] = f"Marmara Etkinlik Bülteni <{sender}>"
    msg["To"] = ", ".join(recipients)

    plain_lines = [
        "Marmara Etkinlik Bülteni",
        f"Tarih Aralığı: {context.date_range_text}",
        f"Toplam Doğrulanmış Etkinlik: {context.total_events}",
        "",
        "Bölgelere göre dağılım:",
    ]
    for city, count in context.city_counts.items():
        plain_lines.append(f"- {city}: {count}")
    plain_lines.extend(
        [
            "",
            "Detaylı bülten bu e-postanın HTML gövdesinde ve ekte yer alan "
            "bulten.pdf ile bulten.html dosyalarında sunulmaktadır.",
        ]
    )

    msg.set_content("\n".join(plain_lines), charset="utf-8")
    msg.add_alternative(html_body, subtype="html", charset="utf-8")

    if pdf_path.is_file():
        msg.add_attachment(
            pdf_path.read_bytes(),
            maintype="application",
            subtype="pdf",
            filename="bulten.pdf",
        )
    else:
        raise FileNotFoundError(f"PDF eki bulunamadı: {pdf_path}")

    if html_path.is_file():
        msg.add_attachment(
            html_path.read_bytes(),
            maintype="text",
            subtype="html",
            filename="bulten.html",
        )
    else:
        raise FileNotFoundError(f"HTML eki bulunamadı: {html_path}")

    return msg


def send_bulletin_email(
    *,
    smtp_username: str,
    smtp_password: str,
    recipients: tuple[str, ...],
    context: BulletinContext,
    html_path: Path,
    pdf_path: Path,
    smtp_server: str = GMAIL_SMTP_HOST,
    smtp_port: int = GMAIL_SMTP_PORT,
) -> None:
    """Bülteni SMTP üzerinden (465 SSL veya 587 STARTTLS) gönderir."""
    if not smtp_username or not smtp_password:
        raise ValueError(
            "E-posta gönderimi için SMTP_USERNAME/SMTP_PASSWORD (veya GMAIL_ADDRESS/GMAIL_APP_PASSWORD) "
            "tanımlı olmalıdır. E-posta göndermeden test etmek için --dry-run parametresini kullanın."
        )
    if not recipients:
        recipients = (smtp_username,)

    html_body = html_path.read_text(encoding="utf-8")
    msg = build_email_message(
        sender=smtp_username,
        recipients=recipients,
        context=context,
        html_body=html_body,
        html_path=html_path,
        pdf_path=pdf_path,
    )

    # Gmail Uygulama Şifresinde boşluk varsa temizle
    cleaned_password = smtp_password.replace(" ", "")

    ssl_context = ssl.create_default_context()
    logger.info(
        "SMTP (%s:%d) bağlantısı kuruluyor; alıcı(lar): %s",
        smtp_server,
        smtp_port,
        ", ".join(recipients),
    )

    if smtp_port == 465:
        with smtplib.SMTP_SSL(
            smtp_server, smtp_port, context=ssl_context, timeout=30
        ) as smtp:
            smtp.login(smtp_username, cleaned_password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(smtp_server, smtp_port, timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls(context=ssl_context)
            smtp.ehlo()
            smtp.login(smtp_username, cleaned_password)
            smtp.send_message(msg)

    logger.info("E-posta başarıyla gönderildi (%d alıcı).", len(recipients))
