"""Proje yapılandırması, sabitler ve Türkçe tarih yardımcıları."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = PROJECT_ROOT / "templates"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
ISTANBUL_TZ = ZoneInfo("Europe/Istanbul")

# Hedef bölgeler (kanonik isimler)
TARGET_CITIES: tuple[str, ...] = (
    "Kocaeli",
    "Bursa",
    "İstanbul Anadolu Yakası",
    "Sakarya",
)

# Takip edilen kulüplerin deplasman maçları için izin verilen ek etiket
AWAY_CITY_LABEL = "Deplasman"
ALLOWED_CITIES: tuple[str, ...] = TARGET_CITIES + (AWAY_CITY_LABEL,)

# Kanonik etkinlik dalları (2. Bölüm sıralaması)
CANONICAL_CATEGORIES: tuple[str, ...] = (
    "Spor",
    "Tiyatro",
    "Konser",
    "Sinema",
    "Akademik / İş Hukuku",
    "Teknoloji / 3D Baskı / Drone",
    "Bilim / Kültür-Sanat / Kahve",
)

# Kategori görsel meta verileri (HTML & PDF rozetleri için)
CATEGORY_META: dict[str, dict[str, str]] = {
    "Spor": {
        "color": "#0F4C81",
        "bg": "#E8F1FA",
        "border": "#B9D4EE",
        "icon": "⚽",
        "short": "Spor",
    },
    "Tiyatro": {
        "color": "#7B2CBF",
        "bg": "#F3E8FD",
        "border": "#D9BAF7",
        "icon": "🎭",
        "short": "Tiyatro",
    },
    "Konser": {
        "color": "#B5174E",
        "bg": "#FCE8EF",
        "border": "#F5B8CD",
        "icon": "🎵",
        "short": "Konser",
    },
    "Sinema": {
        "color": "#9A3412",
        "bg": "#FFF0E6",
        "border": "#F7C5A8",
        "icon": "🎬",
        "short": "Sinema",
    },
    "Akademik / İş Hukuku": {
        "color": "#1E3A5F",
        "bg": "#EAF0F6",
        "border": "#BDCFE2",
        "icon": "⚖️",
        "short": "Akademik / İş Hukuku",
    },
    "Teknoloji / 3D Baskı / Drone": {
        "color": "#0F766E",
        "bg": "#E6F7F5",
        "border": "#AEE3DC",
        "icon": "🤖",
        "short": "Teknoloji / 3D / Drone",
    },
    "Bilim / Kültür-Sanat / Kahve": {
        "color": "#6B4423",
        "bg": "#F7EFE8",
        "border": "#E3CBB5",
        "icon": "☕",
        "short": "Bilim / Kültür / Kahve",
    },
}

TURKISH_MONTHS: dict[int, str] = {
    1: "Ocak",
    2: "Şubat",
    3: "Mart",
    4: "Nisan",
    5: "Mayıs",
    6: "Haziran",
    7: "Temmuz",
    8: "Ağustos",
    9: "Eylül",
    10: "Ekim",
    11: "Kasım",
    12: "Aralık",
}

TURKISH_WEEKDAYS: dict[int, str] = {
    0: "Pazartesi",
    1: "Salı",
    2: "Çarşamba",
    3: "Perşembe",
    4: "Cuma",
    5: "Cumartesi",
    6: "Pazar",
}


TURKISH_WEEKDAYS_SHORT: dict[int, str] = {
    0: "Pzt",
    1: "Sal",
    2: "Çar",
    3: "Per",
    4: "Cum",
    5: "Cmt",
    6: "Paz",
}


def now_istanbul() -> datetime:
    """İstanbul saat diliminde güncel tarih/saat bilgisini döndürür."""
    return datetime.now(ISTANBUL_TZ)


def format_turkish_date(d: date, include_weekday: bool = True) -> str:
    """Tarihi OS locale bağımlılığı olmadan Türkçe biçimlendirir."""
    month_name = TURKISH_MONTHS[d.month]
    if include_weekday:
        weekday_name = TURKISH_WEEKDAYS[d.weekday()]
        return f"{d.day:02d} {month_name} {d.year}, {weekday_name}"
    return f"{d.day:02d} {month_name} {d.year}"


def format_turkish_date_short(d: date) -> str:
    """Kısa Türkçe tarih (ör. 05 Ara 2026 (Cmt))."""
    month_short = TURKISH_MONTHS[d.month][:3]
    weekday_short = TURKISH_WEEKDAYS_SHORT[d.weekday()]
    return f"{d.day:02d} {month_short} {d.year} ({weekday_short})"


@dataclass(frozen=True)
class Settings:
    """Çalışma zamanı yapılandırması."""

    gemini_api_key: str
    gemini_model: str
    smtp_server: str
    smtp_port: int
    smtp_username: str
    smtp_password: str
    recipient_emails: tuple[str, ...]
    horizon_days: int
    output_dir: Path

    # Geriye dönük uyumluluk için özellik takma adları
    @property
    def gmail_address(self) -> str:
        return self.smtp_username

    @property
    def gmail_app_password(self) -> str:
        return self.smtp_password

    @classmethod
    def from_env(
        cls,
        *,
        horizon_days_override: int | None = None,
        model_override: str | None = None,
        output_dir_override: Path | None = None,
    ) -> Settings:
        """Ortam değişkenlerinden ve .env dosyasından ayarları yükler."""
        load_dotenv(PROJECT_ROOT / ".env", override=False)

        gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
        gemini_model = (
            model_override or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        ).strip()

        smtp_server = (os.getenv("SMTP_SERVER", "").strip() or "smtp.gmail.com")
        raw_port = os.getenv("SMTP_PORT", "").strip()
        try:
            smtp_port = int(raw_port) if raw_port else 465
        except ValueError:
            smtp_port = 465

        smtp_username = (
            os.getenv("SMTP_USERNAME", "").strip()
            or os.getenv("GMAIL_ADDRESS", "").strip()
        )
        smtp_password = (
            os.getenv("SMTP_PASSWORD", "").strip()
            or os.getenv("GMAIL_APP_PASSWORD", "").strip()
        )

        raw_recipients = (
            os.getenv("MAIL_TO", "").strip()
            or os.getenv("RECIPIENT_EMAIL", "").strip()
        )
        if raw_recipients:
            recipients = tuple(
                addr.strip() for addr in raw_recipients.split(",") if addr.strip()
            )
        elif smtp_username:
            recipients = (smtp_username,)
        else:
            recipients = ()

        if horizon_days_override is not None:
            horizon_days = horizon_days_override
        else:
            try:
                horizon_days = int(os.getenv("EVENT_HORIZON_DAYS", "21"))
            except ValueError:
                horizon_days = 21

        horizon_days = max(7, min(horizon_days, 31))
        output_dir = output_dir_override or DEFAULT_OUTPUT_DIR

        return cls(
            gemini_api_key=gemini_api_key,
            gemini_model=gemini_model,
            smtp_server=smtp_server,
            smtp_port=smtp_port,
            smtp_username=smtp_username,
            smtp_password=smtp_password,
            recipient_emails=recipients,
            horizon_days=horizon_days,
            output_dir=output_dir,
        )

    def date_window(self, start: date | None = None) -> tuple[date, date]:
        """Tarama başlangıç ve bitiş tarihlerini döndürür."""
        start_date = start or now_istanbul().date()
        end_date = start_date + timedelta(days=self.horizon_days)
        return start_date, end_date
