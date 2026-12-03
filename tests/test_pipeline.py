"""Doğrulama, şablon üretimi, PDF oluşturma ve e-posta oluşturma testleri."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from src.config import CANONICAL_CATEGORIES, Settings
from src.mailer import build_email_message
from src.models import RawEventItem
from src.pdf_generator import generate_pdf
from src.renderer import write_outputs
from src.sample_data import build_sample_events
from src.validator import build_bulletin_context, validate_and_deduplicate


def test_validator_filters_past_invalid_and_duplicates() -> None:
    start = date(2026, 12, 3)
    end = start + timedelta(days=21)

    raw = [
        # Geçerli etkinlik
        RawEventItem(
            title="Fenerbahçe Beko Basketbol Maçı",
            date="2026-12-06",
            time="20:30",
            city="İstanbul Anadolu Yakası",
            venue="Ülker Spor ve Etkinlik Salonu, Ataşehir",
            category="Spor",
            summary="Ev sahibi lig karşılaşması.",
            source_name="Fenerbahçe SK",
            source_url="https://www.fenerbahce.org/fikstur",
        ),
        # Mükerrer etkinlik (aynı tarih/saat/şehir/başlık)
        RawEventItem(
            title="Fenerbahçe Beko Basketbol Maçı",
            date="2026-12-06",
            time="20:30",
            city="İstanbul Anadolu Yakası",
            venue="Ülker Spor ve Etkinlik Salonu",
            category="Spor",
            summary="Tekrar eden kayıt.",
            source_name="Passo",
            source_url="https://www.passo.com.tr/",
        ),
        # Geçmiş tarihli -> elenmeli
        RawEventItem(
            title="Geçmiş Etkinlik",
            date="2026-12-01",
            time="19:00",
            city="Kocaeli",
            venue="SDKM, İzmit",
            category="Tiyatro",
            summary="Geçmiş tarih.",
            source_name="Biletinial",
            source_url="https://biletinial.com/",
        ),
        # 3 haftadan uzak -> elenmeli
        RawEventItem(
            title="Çok Uzak Etkinlik",
            date="2027-01-15",
            time="19:00",
            city="Bursa",
            venue="Merinos AKKM",
            category="Konser",
            summary="Aralık dışı.",
            source_name="Biletix",
            source_url="https://www.biletix.com/",
        ),
        # Geçersiz saat -> elenmeli
        RawEventItem(
            title="Saati Belirsiz Panel",
            date="2026-12-10",
            time="Belirsiz",
            city="Sakarya",
            venue="Sakarya Üniversitesi",
            category="Akademik / İş Hukuku",
            summary="Saat eksik.",
            source_name="SAÜ",
            source_url="https://www.sakarya.edu.tr/",
        ),
        # Placeholder URL -> elenmeli
        RawEventItem(
            title="Sahte Linkli Etkinlik",
            date="2026-12-10",
            time="14:00",
            city="Kocaeli",
            venue="İzmit",
            category="Sinema",
            summary="Geçersiz URL.",
            source_name="Örnek",
            source_url="https://example.com/etkinlik",
        ),
    ]

    valid = validate_and_deduplicate(raw, start_date=start, end_date=end)
    assert len(valid) == 1
    assert valid[0].title == "Fenerbahçe Beko Basketbol Maçı"
    assert valid[0].time == "20:30"


def test_full_html_pdf_and_email_generation(tmp_path: Path) -> None:
    start = date(2026, 12, 3)
    end = start + timedelta(days=21)

    raw = build_sample_events(start)
    events = validate_and_deduplicate(raw, start_date=start, end_date=end)
    assert len(events) >= 12

    ctx = build_bulletin_context(
        events,
        start_date=start,
        end_date=end,
        is_sample=True,
        model_used="sample-data",
    )

    # 1. Bölüm: tarihe göre artan sıralı
    iso_dates = [g.iso_date for g in ctx.by_date]
    assert iso_dates == sorted(iso_dates)

    # 2. Bölüm: 7 kanonik kategori eksiksiz
    assert [c.category for c in ctx.by_category] == list(CANONICAL_CATEGORIES)

    # HTML ve JSON çıktısı
    html_path, pdf_html, json_path = write_outputs(ctx, tmp_path)
    assert html_path.is_file()
    assert json_path.is_file()

    html_text = html_path.read_text(encoding="utf-8")
    assert "Tarihe Göre Sıralama" in html_text
    assert "Etkinlik Dalına Göre Sıralama" in html_text
    assert "İstanbul Anadolu Yakası" in html_text
    assert "Teknoloji / 3D Baskı / Drone" in html_text
    assert "Akademik / İş Hukuku" in html_text
    assert "(Cmt)" in html_text
    assert "(Cum)" in html_text

    # PDF çıktısı
    pdf_path = tmp_path / "bulten.pdf"
    generate_pdf(pdf_html, pdf_path, date_range_text=ctx.date_range_text)
    assert pdf_path.is_file()
    pdf_bytes = pdf_path.read_bytes()
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 5_000

    # E-posta mesajı: HTML gövde + bulten.pdf + bulten.html ekleri
    msg = build_email_message(
        sender="gonderici@gmail.com",
        recipients=("alici@gmail.com",),
        context=ctx,
        html_body=html_text,
        html_path=html_path,
        pdf_path=pdf_path,
    )
    attachments = [part.get_filename() for part in msg.iter_attachments()]
    assert "bulten.pdf" in attachments
    assert "bulten.html" in attachments
    assert msg.get_body(preferencelist=("html",)) is not None


def test_settings_supports_smtp_and_mail_to_secrets(monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("SMTP_SERVER", "smtp.gmail.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USERNAME", "sender@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "abcd efgh ijkl mnop")
    monkeypatch.setenv("MAIL_TO", "dest1@gmail.com, dest2@gmail.com")

    settings = Settings.from_env()
    assert settings.smtp_server == "smtp.gmail.com"
    assert settings.smtp_port == 587
    assert settings.smtp_username == "sender@gmail.com"
    assert settings.smtp_password == "abcd efgh ijkl mnop"
    assert settings.recipient_emails == ("dest1@gmail.com", "dest2@gmail.com")
