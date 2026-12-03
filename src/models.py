"""Etkinlik veri modelleri ve Gemini yapılandırılmış çıktı şemaları."""

from __future__ import annotations

from datetime import date
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from src.config import (
    CANONICAL_CATEGORIES,
    CATEGORY_META,
    format_turkish_date,
    format_turkish_date_short,
)

CategoryLiteral = Literal[
    "Spor",
    "Tiyatro",
    "Konser",
    "Sinema",
    "Akademik / İş Hukuku",
    "Teknoloji / 3D Baskı / Drone",
    "Bilim / Kültür-Sanat / Kahve",
]

CityLiteral = Literal[
    "Kocaeli",
    "Bursa",
    "İstanbul Anadolu Yakası",
    "Sakarya",
    "Deplasman",
]


class RawEventItem(BaseModel):
    """Gemini yapılandırılmış JSON çıktısındaki ham etkinlik kaydı."""

    title: str = Field(
        description="Etkinliğin tam ve net adı (ör. 'Fenerbahçe Beko - Anadolu Efes Basketbol Maçı')."
    )
    date: str = Field(
        description="Etkinlik tarihi, kesinlikle YYYY-AA-GG (ISO 8601) biçiminde. Çok günlük etkinliklerde başlangıç tarihini yaz."
    )
    time: str = Field(
        description="Başlangıç saati (ör. '20:00', '19:00-22:00', tüm gün için 'Gün boyu' veya özet bilet kartında saat yazmıyorsa 'Bilet sayfasında')."
    )
    city: CityLiteral = Field(
        description="Etkinlik bölgesi: 'Kocaeli', 'Bursa', 'İstanbul Anadolu Yakası', 'Sakarya' veya yalnızca Fenerbahçe/Kocaelispor/Sakaryaspor/Bursaspor deplasman maçları için 'Deplasman'."
    )
    venue: str = Field(
        description="Etkinliğin yapılacağı mekân, salon, stadyum veya üniversite kampüsü (ilçe veya deplasman şehir bilgisiyle)."
    )
    category: CategoryLiteral = Field(
        description="Etkinlik dalı: yalnızca tanımlı 7 kategoriden biri."
    )
    summary: str = Field(
        description="Etkinlik hakkında Türkçe, 1-2 cümlelik kısa ve bilgilendirici detay (branş, kadın/erkek kategorisi, konuşmacı, sanatçı, bilet/ücretsiz giriş veya yayın bilgisi vb.)."
    )
    source_name: str = Field(
        description="Kaynak platform veya kurum adı (ör. 'Biletix', 'Fenerbahçe SK', 'Kocaeli Şehir Tiyatroları')."
    )
    source_url: str = Field(
        description="Verilen doğrulanmış kaynak listesinden seçilen doğrudan https:// bağlantısı."
    )


class EventCollectionResponse(BaseModel):
    """Gemini'den dönen etkinlik listesi zarfı."""

    events: list[RawEventItem] = Field(
        default_factory=list,
        description="Yalnızca tarih, saat, mekân ve geçerli kaynak/bilet bağlantısı doğrulanmış güncel etkinlikler.",
    )


class ValidatedEvent(BaseModel):
    """Doğrulanmış, temizlenmiş ve şablona hazır etkinlik kaydı."""

    title: str
    event_date: date
    time: str
    city: str
    venue: str
    category: str
    summary: str
    source_name: str
    source_url: str

    @property
    def iso_date(self) -> str:
        return self.event_date.isoformat()

    @property
    def turkish_date(self) -> str:
        return format_turkish_date(self.event_date, include_weekday=True)

    @property
    def turkish_date_short(self) -> str:
        return format_turkish_date_short(self.event_date)

    @property
    def source_domain(self) -> str:
        parsed = urlparse(self.source_url)
        host = parsed.netloc.lower()
        return host.removeprefix("www.") or self.source_name

    @property
    def category_meta(self) -> dict[str, str]:
        return CATEGORY_META.get(
            self.category,
            {
                "color": "#334155",
                "bg": "#F1F5F9",
                "border": "#CBD5E1",
                "icon": "•",
                "short": self.category,
            },
        )


class DateGroup(BaseModel):
    """1. Bölüm için tarihe göre gruplanmış etkinlikler."""

    iso_date: str
    heading: str
    events: list[ValidatedEvent]


class CategoryGroup(BaseModel):
    """Etkinlik dalına göre gruplanmış etkinlikler."""

    category: str
    icon: str
    color: str
    bg: str
    border: str
    events: list[ValidatedEvent]


class CityGroup(BaseModel):
    """2. Bölüm için Şehir -> Etkinlik Dalı biçiminde gruplanmış etkinlikler."""

    city: str
    slug: str
    subtitle: str
    total_events: int
    categories: list[CategoryGroup]


class BulletinContext(BaseModel):
    """HTML ve PDF şablonlarına aktarılan bülten bağlamı."""

    generated_at_text: str
    date_range_text: str
    start_date_iso: str
    end_date_iso: str
    total_events: int
    city_counts: dict[str, int]
    city_slugs: dict[str, str] = Field(default_factory=dict)
    category_counts: dict[str, int]
    by_date: list[DateGroup]
    by_category: list[CategoryGroup]
    by_city: list[CityGroup] = Field(default_factory=list)
    is_sample: bool = False
    model_used: str = "gemini-3.5-flash-lite"
    canonical_categories: list[str] = Field(
        default_factory=lambda: list(CANONICAL_CATEGORIES)
    )
