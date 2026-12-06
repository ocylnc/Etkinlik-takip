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

    # 2. Bölüm: Şehir -> Etkinlik Dalı sıralaması (Kocaeli -> İstanbul Anadolu -> Sakarya -> Bursa)
    assert [c.category for c in ctx.by_category] == list(CANONICAL_CATEGORIES)
    assert [cg.city for cg in ctx.by_city] == [
        "Kocaeli",
        "İstanbul Anadolu Yakası",
        "Sakarya",
        "Bursa",
    ]
    assert all(len(cg.categories) > 0 for cg in ctx.by_city)

    # HTML ve JSON çıktısı
    html_path, pdf_html, json_path = write_outputs(ctx, tmp_path)
    assert html_path.is_file()
    assert json_path.is_file()

    html_text = html_path.read_text(encoding="utf-8")
    assert "Tarihe Göre Sıralama" in html_text
    assert "Şehre Göre Sıralama" in html_text
    assert 'href="#sehir-kocaeli"' in html_text
    assert 'id="sehir-istanbul-anadolu"' in html_text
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


def test_validator_supports_time_ranges_full_day_and_bursa_fenerbahce_exception() -> None:
    start = date(2026, 12, 3)
    end = start + timedelta(days=21)

    raw = [
        RawEventItem(
            title="Sinema Quiz Night – Quizco",
            date="2026-12-18",  # Cuma
            time="19:00-22:00",
            city="İstanbul Anadolu Yakası",
            venue="Gergedan Konektiva, Kadıköy",
            category="Sinema",
            summary="Sinema bilgi yarışması.",
            source_name="Biletino",
            source_url="https://www.biletino.com/tr/e-test",
        ),
        RawEventItem(
            title="3. Ulusal Çocuk İhmali Sempozyumu",
            date="2026-12-12",  # Cumartesi
            time="Gün boyu",
            city="İstanbul Anadolu Yakası",
            venue="Marmara Üniversitesi, Maltepe",
            category="Akademik / İş Hukuku",
            summary="Ücretsiz tam günlük akademik sempozyum.",
            source_name="Marmara Üniversitesi",
            source_url="https://www.marmara.edu.tr/",
        ),
        # Bursa'da hafta içi (Çarşamba) Fenerbahçe maçı -> İSTİSNA, KALMALI!
        RawEventItem(
            title="Tofaş – Fenerbahçe Tarfin (Erkek Basketbol)",
            date="2026-12-09",  # Çarşamba
            time="20:00",
            city="Bursa",
            venue="Tofaş Spor Salonu, Bursa",
            category="Spor",
            summary="Fenerbahçe'nin Bursa'daki hafta içi BSL maçı.",
            source_name="TBF",
            source_url="https://www.tbf.org.tr/",
        ),
    ]

    valid = validate_and_deduplicate(raw, start_date=start, end_date=end)
    assert len(valid) == 3
    times = {ev.title: ev.time for ev in valid}
    assert times["Sinema Quiz Night – Quizco"] == "19:00–22:00"
    assert times["3. Ulusal Çocuk İhmali Sempozyumu"] == "Gün boyu"
    assert times["Tofaş – Fenerbahçe Tarfin (Erkek Basketbol)"] == "20:00"


def test_region_and_weekday_filtering_rules() -> None:
    start = date(2026, 12, 3)
    end = start + timedelta(days=21)

    raw = [
        # Kocaeli hafta içi -> KALMALI
        RawEventItem(
            title="Kocaeli Çarşamba Tiyatrosu",
            date="2026-12-09",  # Çarşamba
            time="20:00",
            city="Kocaeli",
            venue="SDKM, İzmit",
            category="Tiyatro",
            summary="Kocaeli Şehir Tiyatroları.",
            source_name="Biletinial",
            source_url="https://biletinial.com/tr-tr/tiyatro/test-kocaeli",
        ),
        # Sakarya hafta içi -> KALMALI
        RawEventItem(
            title="Sakarya Salı Konseri",
            date="2026-12-08",  # Salı
            time="20:00",
            city="Sakarya",
            venue="Kale Sahne",
            category="Konser",
            summary="Sakarya konseri.",
            source_name="Biletinial",
            source_url="https://biletinial.com/tr-tr/muzik/test-sakarya",
        ),
        # İstanbul Anadolu Spor hafta içi -> KALMALI
        RawEventItem(
            title="Fenerbahçe Tarfin EuroLeague Maçı",
            date="2026-12-09",  # Çarşamba
            time="20:45",
            city="İstanbul Anadolu Yakası",
            venue="Ülker Spor ve Etkinlik Salonu, Ataşehir",
            category="Spor",
            summary="Hafta içi EuroLeague.",
            source_name="Fenerbahçe SK",
            source_url="https://www.fenerbahce.org/fikstur",
        ),
        # İstanbul Anadolu Spor dışı hafta içi (Çarşamba) -> ELENMELİ
        RawEventItem(
            title="Kadıköy Çarşamba Tiyatrosu",
            date="2026-12-09",  # Çarşamba
            time="20:30",
            city="İstanbul Anadolu Yakası",
            venue="DasDas, Ataşehir",
            category="Tiyatro",
            summary="Hafta içi tiyatro.",
            source_name="DasDas",
            source_url="https://www.dasdas.com.tr/",
        ),
        # İstanbul Anadolu Spor dışı Cuma -> KALMALI
        RawEventItem(
            title="Kadıköy Cuma Tiyatrosu",
            date="2026-12-11",  # Cuma
            time="20:30",
            city="İstanbul Anadolu Yakası",
            venue="DasDas, Ataşehir",
            category="Tiyatro",
            summary="Cuma tiyatrosu.",
            source_name="DasDas",
            source_url="https://www.dasdas.com.tr/cuma",
        ),
        # Bursa Cuma (Spor dahil hafta içi/Cuma) -> ELENMELİ
        RawEventItem(
            title="Bursa Cuma Basketbol Maçı",
            date="2026-12-11",  # Cuma
            time="20:00",
            city="Bursa",
            venue="Tofaş Spor Salonu",
            category="Spor",
            summary="Cuma maçı.",
            source_name="TBF",
            source_url="https://www.tbf.org.tr/",
        ),
        # Bursa Cumartesi -> KALMALI
        RawEventItem(
            title="Bursa Cumartesi Konseri",
            date="2026-12-12",  # Cumartesi
            time="20:00",
            city="Bursa",
            venue="Merinos AKKM",
            category="Konser",
            summary="Cumartesi konseri.",
            source_name="Biletinial",
            source_url="https://biletinial.com/tr-tr/muzik/test-bursa-cmt",
        ),
        # Bursa Pazar -> KALMALI
        RawEventItem(
            title="Bursa Pazar Tiyatrosu",
            date="2026-12-13",  # Pazar
            time="18:00",
            city="Bursa",
            venue="BAOB Sahne",
            category="Tiyatro",
            summary="Pazar tiyatrosu.",
            source_name="Biletinial",
            source_url="https://biletinial.com/tr-tr/tiyatro/test-bursa-paz",
        ),
    ]

    valid = validate_and_deduplicate(raw, start_date=start, end_date=end)
    kept_titles = {ev.title for ev in valid}
    assert "Kocaeli Çarşamba Tiyatrosu" in kept_titles
    assert "Sakarya Salı Konseri" in kept_titles
    assert "Fenerbahçe Tarfin EuroLeague Maçı" in kept_titles
    assert "Kadıköy Cuma Tiyatrosu" in kept_titles
    assert "Bursa Cumartesi Konseri" in kept_titles
    assert "Bursa Pazar Tiyatrosu" in kept_titles
    assert "Kadıköy Çarşamba Tiyatrosu" not in kept_titles
    assert "Bursa Cuma Basketbol Maçı" not in kept_titles


def test_clean_text_preserves_single_and_two_digit_fixture_days() -> None:
    from bs4 import BeautifulSoup
    from src.web_collector import _extract_clean_text

    html = "<div><span>06</span><span>Aralık</span><span>Pazar</span><span>2026</span><span>9</span><span>Ocak</span></div>"
    text = _extract_clean_text(BeautifulSoup(html, "html.parser"))
    assert "06\nAralık\nPazar\n2026" in text
    assert "\n9\nOcak" in text


def test_sports_feeds_helpers() -> None:
    from src.sports_feeds import (
        _classify_venue_city,
        _euroleague_season_code,
        _parse_turkish_date_text,
    )

    assert _euroleague_season_code(date(2026, 12, 7)) == "E2026"
    assert _euroleague_season_code(date(2027, 2, 1)) == "E2026"
    assert _euroleague_season_code(date(2027, 10, 5)) == "E2027"
    assert _parse_turkish_date_text("8 Aralık 2026, Salı") == date(2026, 12, 8)
    assert _classify_venue_city("Ülker Spor ve Etkinlik Salonu", home_team="Fenerbahçe") == "İstanbul Anadolu Yakası"
    assert _classify_venue_city("TVF Burhan Felek Vestel Voleybol Salonu", home_team="Fenerbahçe Medicana") == "İstanbul Anadolu Yakası"
    assert _classify_venue_city("Tofaş Spor Salonu", home_team="Tofaş") == "Bursa"
    assert _classify_venue_city("Raiffeisen Arena (Linz)", home_team="LASK Linz") is None
    assert _classify_venue_city("BMW PARK", home_team="Fenerbahçe Tarfin Istanbul") is None


def test_web_collector_helpers_and_json_ld() -> None:
    from bs4 import BeautifulSoup
    from src.web_collector import (
        WebDocument,
        _extract_json_ld_events,
        build_month_year_phrase,
        format_web_documents_for_llm,
    )

    assert build_month_year_phrase(date(2026, 12, 3), date(2026, 12, 24)) == "Aralık 2026"
    assert build_month_year_phrase(date(2026, 12, 20), date(2027, 1, 10)) == "Aralık 2026 Ocak 2027"

    sample_html = """
    <html><head>
    <script type="application/ld+json">
    {
      "@context": "https://schema.org",
      "@type": "Event",
      "name": "Fazıl Say Konseri",
      "startDate": "2026-12-20T20:00:00+03:00",
      "location": {"@type": "Place", "name": "Kocaeli Kongre Merkezi", "address": {"addressLocality": "İzmit"}},
      "url": "https://www.biletix.com/etkinlik/test"
    }
    </script></head><body>Merhaba</body></html>
    """
    soup = BeautifulSoup(sample_html, "html.parser")
    ld_events = _extract_json_ld_events(soup)
    assert len(ld_events) == 1
    assert ld_events[0]["name"] == "Fazıl Say Konseri"
    assert "Kocaeli Kongre Merkezi" in ld_events[0]["location"]

    docs = [
        WebDocument(
            title="Biletix Kocaeli",
            url="https://www.biletix.com/etkinlik/test",
            snippet="Fazıl Say 20 Aralık 20:00",
            json_ld_events=ld_events,
        )
    ]
    formatted = format_web_documents_for_llm(docs)
    assert "KAYNAK [1]: Biletix Kocaeli" in formatted
    assert "Fazıl Say Konseri" in formatted


def test_event_card_extraction_and_smart_dedup() -> None:
    from bs4 import BeautifulSoup
    from src.web_collector import _extract_event_cards

    html = """
    <html><body>
      <ul>
        <li><a href="/tr-tr/Weblogin/MyProfile">Bilgilerim</a></li>
        <li>
          <a href="/tr-tr/muzik/yeni-turku-konseri">
            Müzik | Yeni Türkü Konseri | Kocaeli Kongre Merkezi | 19 Aralık
          </a>
        </li>
      </ul>
    </body></html>
    """
    soup = BeautifulSoup(html, "html.parser")
    cards = _extract_event_cards(soup, "https://biletinial.com/tr-tr/muzik/kocaeli")
    assert len(cards) == 1
    assert "https://biletinial.com/tr-tr/muzik/yeni-turku-konseri" in cards[0]
    assert "Yeni Türkü Konseri" in cards[0]

    # Aynı etkinlik biri saatsiz/genel URL, biri saatli/tekil URL ile gelirse zengin olan seçilmeli
    start = date(2026, 12, 3)
    end = start + timedelta(days=21)
    raw = [
        RawEventItem(
            title="Yeni Türkü Konseri",
            date="2026-12-19",
            time="Bilet sayfasında",
            city="Kocaeli",
            venue="Kocaeli Kongre Merkezi",
            category="Konser",
            summary="Konser.",
            source_name="Biletinial",
            source_url="https://biletinial.com/tr-tr/muzik/kocaeli",
        ),
        RawEventItem(
            title="Yeni Türkü Konseri",
            date="2026-12-19",
            time="20:30",
            city="Kocaeli",
            venue="Kocaeli Kongre Merkezi, İzmit",
            category="Konser",
            summary="Yeni Türkü Kocaeli konseri, biletler Biletinial üzerinden satışta.",
            source_name="Biletinial",
            source_url="https://biletinial.com/tr-tr/muzik/yeni-turku-konseri",
        ),
    ]
    valid = validate_and_deduplicate(raw, start_date=start, end_date=end)
    assert len(valid) == 1
    assert valid[0].time == "20:30"
    assert valid[0].source_url == "https://biletinial.com/tr-tr/muzik/yeni-turku-konseri"


def test_academic_feeds_helpers_and_bursa_baro_weekend_rule() -> None:
    from src.academic_feeds import _extract_kou_venue, _is_baro_event_title, _parse_tr_date
    from src.collector import SEARCH_CLUSTERS

    # Baro eğitim/seminer başlıkları geçmeli, idari duyurular elenmeli
    assert _is_baro_event_title("ATÖLYE ÇALIŞMASI - 2026/4") is True
    assert _is_baro_event_title("İŞÇİLİK ALACAĞI BİLİRKİŞİ RAPORLARINDA EN SIK YAPILAN 5 HATA KONULU EĞİTİM SEMİNERİ") is True
    assert _is_baro_event_title('KONFERANS "YAPAY ZEKA ÇAĞINDA AVUKAT OLMAK"') is True
    assert _is_baro_event_title("CMK HAKKINDA") is False
    assert _is_baro_event_title("TAZMİNAT KOMİSYONU KARARLARINA İLİŞKİN ÖDEMELER HAKKINDA DUYURU") is False
    assert _is_baro_event_title("E-İMZA BAŞVURU İŞLEMLERİ İLE İLGİLİ BİLGİLENDİRMELER") is False
    assert _is_baro_event_title("*** ERTELENMİŞTİR *** KONFERANS VERGİ DENETİMLERİ") is False

    # KOÜ salon/mekân çıkarımı
    assert _extract_kou_venue(
        None,
        "Söz konusu etkinlik, Karamürsel Belediyesi Toplantı Salonu’nda 7 Aralık 2026 günü yapılacaktır.",
    ) == "Karamürsel Belediyesi Toplantı Salonu"
    assert _extract_kou_venue("Baki Komsuoğlu Kongre Merkezi", "açıklama") == "Baki Komsuoğlu Kongre Merkezi"
    assert _extract_kou_venue(None, "genel duyuru") == "Kocaeli Üniversitesi"

    # Türkçe tarih ayrıştırma
    assert _parse_tr_date("7.12.2026 19:00") == date(2026, 12, 7)
    assert _parse_tr_date("14.12.2026") == date(2026, 12, 14)
    assert _parse_tr_date("tarihsiz") is None

    # 8. küme (Akademik / İş Hukuku) baro+SAÜ zenginleştirme bayrağı açık olmalı
    academic_clusters = [c for c in SEARCH_CLUSTERS if "Akademik" in c.name]
    assert len(academic_clusters) == 1
    assert academic_clusters[0].include_academic_baro_docs is True

    # Bursa Barosu hafta içi etkinliği elenmeli, hafta sonu (Cmt/Paz) kalmalı
    start = date(2026, 12, 7)
    end = start + timedelta(days=21)
    raw = [
        RawEventItem(
            title="Bursa Barosu Perşembe Konferansı",
            date="2026-12-10",  # Perşembe
            time="18:00",
            city="Bursa",
            venue="BAOB Oditoryum",
            category="Akademik / İş Hukuku",
            summary="Hafta içi baro konferansı.",
            source_name="Bursa Barosu",
            source_url="https://bursabarosu.org.tr/tr/test-persembe",
        ),
        RawEventItem(
            title="Bursa Barosu Cumartesi İş Hukuku Semineri",
            date="2026-12-12",  # Cumartesi
            time="10:30",
            city="Bursa",
            venue="BAOB Oditoryum",
            category="Akademik / İş Hukuku",
            summary="Hafta sonu baro semineri.",
            source_name="Bursa Barosu",
            source_url="https://bursabarosu.org.tr/tr/test-cumartesi",
        ),
    ]
    valid = validate_and_deduplicate(raw, start_date=start, end_date=end)
    kept = {ev.title for ev in valid}
    assert "Bursa Barosu Cumartesi İş Hukuku Semineri" in kept
    assert "Bursa Barosu Perşembe Konferansı" not in kept


def test_academic_topic_filter_keeps_baro_trainings_and_filters_offtopic_university() -> None:
    start = date(2026, 12, 7)
    end = start + timedelta(days=21)

    raw = [
        # KOÜ tıp/sağlık farkındalığı -> ELENMELİ
        RawEventItem(
            title="Daha Çok Hatıra İçin Kalbine Bak",
            date="2026-12-07",
            time="11:00-17:00",
            city="Kocaeli",
            venue="Karamürsel Belediyesi Toplantı Salonu",
            category="Akademik / İş Hukuku",
            summary="Kardiyoloji farkındalık etkinliği.",
            source_name="Kocaeli Üniversitesi",
            source_url="https://www.kocaeli.edu.tr/etkinlikler",
        ),
        # KOÜ nefes etkinliği -> ELENMELİ
        RawEventItem(
            title="Gücün Nefesinde Saklı",
            date="2026-12-08",
            time="10:30-17:00",
            city="Kocaeli",
            venue="Kartepe Güzel Sanatlar Lisesi Konferans Salonu",
            category="Akademik / İş Hukuku",
            summary="Bilim Kafe farkındalık etkinliği.",
            source_name="Kocaeli Üniversitesi",
            source_url="https://www.kocaeli.edu.tr/etkinlikler",
        ),
        # SAÜ İnsan Hakları Paneli -> KALMALI
        RawEventItem(
            title="10 Aralık Dünya İnsan Hakları Paneli",
            date="2026-12-14",
            time="11:00",
            city="Sakarya",
            venue="SAU Hukuk Fakültesi Sabahattin Zaim Konferans Salonu",
            category="Akademik / İş Hukuku",
            summary="SAU Hukuk Fakültesi insan hakları paneli.",
            source_name="Sakarya Üniversitesi",
            source_url="https://etkinlik.sakarya.edu.tr/10-aralk-dnya-nsan-haklar-paneli",
        ),
        # KOÜ Çalışma Ekonomisi & İSG -> KALMALI
        RawEventItem(
            title="Çalışma Yaşamı ve İş Sağlığı Güvenliği Sempozyumu",
            date="2026-12-15",
            time="10:00",
            city="Kocaeli",
            venue="Kocaeli Üniversitesi Baki Komsuoğlu Kongre Merkezi",
            category="Akademik / İş Hukuku",
            summary="Çalışma ekonomisi, SGK ve İSG oturumları.",
            source_name="Kocaeli Üniversitesi",
            source_url="https://www.kocaeli.edu.tr/etkinlikler",
        ),
        # Sakarya Barosu meslek içi eğitim -> KALMALI (genel hukuk eğitimi)
        RawEventItem(
            title="SİGORTA TAHKİM EĞİTİMİ",
            date="2026-12-12",
            time="10:30",
            city="Sakarya",
            venue="Sakarya Barosu Konferans Salonu",
            category="Akademik / İş Hukuku",
            summary="Sakarya Barosu meslek içi eğitimi.",
            source_name="Sakarya Barosu",
            source_url="https://www.sakaryabarosu.org.tr/etkinlik/210/sigorta-tahkim-egitimi.html",
        ),
        # Sakarya Barosu kutlama -> ELENMELİ
        RawEventItem(
            title="Sakarya Barosu 72. Kuruluş Yıl Dönümü Kutlaması",
            date="2026-12-07",
            time="19:00",
            city="Sakarya",
            venue="Valentin Davet",
            category="Akademik / İş Hukuku",
            summary="Sakarya Barosu kutlama gecesi.",
            source_name="Sakarya Barosu",
            source_url="https://www.sakaryabarosu.org.tr/etkinlik/209/sakarya-barosu-72-kurulus-yil-donumu-kutlamasi.html",
        ),
    ]

    valid = validate_and_deduplicate(raw, start_date=start, end_date=end)
    kept = {ev.title for ev in valid}
    assert "10 Aralık Dünya İnsan Hakları Paneli" in kept
    assert "Çalışma Yaşamı ve İş Sağlığı Güvenliği Sempozyumu" in kept
    assert "SİGORTA TAHKİM EĞİTİMİ" in kept
    assert "Daha Çok Hatıra İçin Kalbine Bak" not in kept
    assert "Gücün Nefesinde Saklı" not in kept
    assert "Sakarya Barosu 72. Kuruluş Yıl Dönümü Kutlaması" not in kept
