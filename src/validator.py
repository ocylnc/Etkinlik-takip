"""Etkinlik doğrulama, tekilleştirme, sıralama ve bülten bağlamı oluşturma."""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import date, datetime
from urllib.parse import urlparse

import httpx

from src.academic_feeds import is_relevant_academic_event
from src.config import (
    ALLOWED_CITIES,
    CANONICAL_CATEGORIES,
    CATEGORY_META,
    TARGET_CITIES,
    format_turkish_date,
    now_istanbul,
)
from src.models import (
    BulletinContext,
    CategoryGroup,
    CityGroup,
    DateGroup,
    RawEventItem,
    ValidatedEvent,
)

logger = logging.getLogger(__name__)

_TIME_RANGE_RE = re.compile(
    r"^([01]?\d|2[0-3])[:.]([0-5]\d)(?:\s*[-–—]\s*([01]?\d|2[0-3])[:.]([0-5]\d))?$"
)
_FULL_DAY_KEYWORDS = (
    "gün boyu",
    "tüm gün",
    "all day",
    "hafta boyu",
)
_TICKET_PAGE_TIME_KEYWORDS = (
    "bilet sayfasında",
    "programda",
    "etkinlik sayfasında",
)
_FENERBAHCE_KEYWORDS = (
    "fenerbahçe",
    "fenerbahce",
)
_PLACEHOLDER_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "localhost",
    "127.0.0.1",
    "test.com",
    "invalid",
}

_CITY_ALIASES: dict[str, str] = {
    "kocaeli": "Kocaeli",
    "izmit": "Kocaeli",
    "gebze": "Kocaeli",
    "çayırova": "Kocaeli",
    "darıca": "Kocaeli",
    "gölcük": "Kocaeli",
    "körfez": "Kocaeli",
    "bursa": "Bursa",
    "nilüfer": "Bursa",
    "osmangazi": "Bursa",
    "yıldırım": "Bursa",
    "mudanya": "Bursa",
    "inegöl": "Bursa",
    "sakarya": "Sakarya",
    "adapazarı": "Sakarya",
    "serdivan": "Sakarya",
    "erenler": "Sakarya",
    "istanbul anadolu yakası": "İstanbul Anadolu Yakası",
    "istanbul anadolu": "İstanbul Anadolu Yakası",
    "anadolu yakası": "İstanbul Anadolu Yakası",
    "kadıköy": "İstanbul Anadolu Yakası",
    "ataşehir": "İstanbul Anadolu Yakası",
    "üsküdar": "İstanbul Anadolu Yakası",
    "maltepe": "İstanbul Anadolu Yakası",
    "kartal": "İstanbul Anadolu Yakası",
    "pendik": "İstanbul Anadolu Yakası",
    "ümraniye": "İstanbul Anadolu Yakası",
    "beykoz": "İstanbul Anadolu Yakası",
    "tuzla": "İstanbul Anadolu Yakası",
    "bostancı": "İstanbul Anadolu Yakası",
    "çekmeköy": "İstanbul Anadolu Yakası",
    "sancaktepe": "İstanbul Anadolu Yakası",
}

_CATEGORY_ALIASES: dict[str, str] = {
    "spor": "Spor",
    "tiyatro": "Tiyatro",
    "konser": "Konser",
    "sinema": "Sinema",
    "akademik / iş hukuku": "Akademik / İş Hukuku",
    "akademik/iş hukuku": "Akademik / İş Hukuku",
    "akademik": "Akademik / İş Hukuku",
    "iş hukuku": "Akademik / İş Hukuku",
    "teknoloji / 3d baskı / drone": "Teknoloji / 3D Baskı / Drone",
    "teknoloji/3d baskı/drone": "Teknoloji / 3D Baskı / Drone",
    "teknoloji": "Teknoloji / 3D Baskı / Drone",
    "bilim / kültür-sanat / kahve": "Bilim / Kültür-Sanat / Kahve",
    "bilim/kültür-sanat/kahve": "Bilim / Kültür-Sanat / Kahve",
    "bilim": "Bilim / Kültür-Sanat / Kahve",
    "kültür-sanat": "Bilim / Kültür-Sanat / Kahve",
    "kahve": "Bilim / Kültür-Sanat / Kahve",
}


def _turkish_lower(text: str) -> str:
    """Türkçe İ/I harflerini koruyarak küçük harfe çevirir."""
    return text.replace("İ", "i").replace("I", "ı").lower().strip()


def normalize_city(raw_city: str, venue: str = "") -> str | None:
    """Şehir bilgisini 4 hedef bölgeden birine eşler."""
    key = _turkish_lower(raw_city)
    if key in _CITY_ALIASES:
        return _CITY_ALIASES[key]
    for alias, canonical in _CITY_ALIASES.items():
        if alias in key:
            return canonical
    venue_key = _turkish_lower(venue)
    for alias, canonical in _CITY_ALIASES.items():
        if alias in venue_key:
            return canonical
    return None


def normalize_category(raw_category: str) -> str | None:
    """Kategori bilgisini 7 kanonik etkinlik dalından birine eşler."""
    key = _turkish_lower(raw_category)
    if key in _CATEGORY_ALIASES:
        return _CATEGORY_ALIASES[key]
    for canonical in CANONICAL_CATEGORIES:
        if _turkish_lower(canonical) == key:
            return canonical
    return None


def parse_event_date(raw_date: str) -> date | None:
    """YYYY-MM-DD biçimindeki tarihi ayrıştırır."""
    cleaned = raw_date.strip()
    try:
        return date.fromisoformat(cleaned[:10])
    except ValueError:
        return None


def parse_event_time(raw_time: str) -> str | None:
    """SS:DD, saat aralığı (19:00–22:00), 'Gün boyu' veya 'Bilet sayfasında' saatini doğrular."""
    cleaned = " ".join(raw_time.strip().split())
    if not cleaned:
        return None
    lowered = _turkish_lower(cleaned)
    for kw in _FULL_DAY_KEYWORDS:
        if kw in lowered:
            return "Gün boyu"
    for kw in _TICKET_PAGE_TIME_KEYWORDS:
        if kw in lowered:
            return "Bilet sayfasında"

    match = _TIME_RANGE_RE.match(cleaned)
    if match:
        h1, m1 = int(match.group(1)), int(match.group(2))
        if match.group(3) is not None and match.group(4) is not None:
            h2, m2 = int(match.group(3)), int(match.group(4))
            return f"{h1:02d}:{m1:02d}–{h2:02d}:{m2:02d}"
        return f"{h1:02d}:{m1:02d}"

    # Metin içinde saat geçiyorsa (ör. 'Saat 20:00') ilk SS:DD değerini ayıkla
    embedded = re.search(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\b", cleaned)
    if embedded:
        return f"{int(embedded.group(1)):02d}:{int(embedded.group(2)):02d}"

    return None


def _time_sort_key(time_str: str) -> str:
    """Sıralama için 'Gün boyu' başa, saatli kayıtlar sırayla, 'Bilet sayfasında' sona konur."""
    if time_str == "Gün boyu":
        return "00:00"
    if time_str == "Bilet sayfasında":
        return "23:59"
    return time_str[:5]


def is_valid_source_url(raw_url: str) -> bool:
    """Doğrudan ve geçerli bir HTTP/HTTPS bağlantısı olup olmadığını denetler."""
    url = raw_url.strip()
    if not url or " " in url:
        return False
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if not host or "." not in host:
        return False
    if host in _PLACEHOLDER_DOMAINS or any(
        host.endswith(f".{d}") for d in _PLACEHOLDER_DOMAINS
    ):
        return False
    return True


def _check_url_not_dead(url: str, client: httpx.Client) -> bool:
    """İsteğe bağlı HTTP kontrolü: yalnızca kesin 404/410/DNS hatasında eler.

    Not: Biletix, Passo vb. bilet siteleri bot koruması nedeniyle 403/429
    döndürebilir; bu nedenle yalnızca kesin ölü (404, 410) veya çözümlenemeyen
    adresler elenir.
    """
    try:
        resp = client.head(url, follow_redirects=True)
        if resp.status_code in (404, 410):
            return False
        if resp.status_code == 405:
            resp = client.get(url, follow_redirects=True)
            if resp.status_code in (404, 410):
                return False
        return True
    except httpx.ConnectError:
        logger.debug("Bağlantı çözümlenemedi, elendi: %s", url)
        return False
    except httpx.HTTPError:
        # Zaman aşımı veya SSL/bot koruması durumunda geçerli linki kaybetme
        return True


def _dedup_key(ev: ValidatedEvent) -> tuple[str, str, str]:
    """Aynı etkinliğin farklı kaynaklardan (biri saatli, biri saatsiz) iki kez gelmesini önler."""
    norm_title = re.sub(r"[^a-zçğıöşü0-9]+", "", _turkish_lower(ev.title))
    return (ev.iso_date, ev.city, norm_title[:44])


def _event_richness_score(ev: ValidatedEvent) -> tuple[int, int, int]:
    """Aynı etkinlik iki kaynakta varsa saatli ve daha spesifik URL'li olanı tercih eder."""
    has_exact_time = 1 if ev.time not in ("Bilet sayfasında", "Gün boyu") else 0
    url_depth = len([p for p in urlparse(ev.source_url).path.split("/") if p])
    return (has_exact_time, url_depth, len(ev.summary))


def validate_and_deduplicate(
    raw_events: list[RawEventItem],
    *,
    start_date: date,
    end_date: date,
    verify_urls: bool = False,
) -> list[ValidatedEvent]:
    """Ham etkinlikleri doğruluk kurallarına göre filtreler, temizler ve tekilleştirir."""
    validated_by_key: dict[tuple[str, str, str], ValidatedEvent] = {}
    dropped = defaultdict(int)

    http_client: httpx.Client | None = None
    if verify_urls:
        http_client = httpx.Client(
            timeout=6.0,
            headers={"User-Agent": "Mozilla/5.0 (compatible; MarmaraBultenBot/1.0)"},
        )

    try:
        for item in raw_events:
            title = " ".join(item.title.split())
            venue = " ".join(item.venue.split())
            summary = " ".join(item.summary.split())
            source_name = " ".join(item.source_name.split())
            source_url = item.source_url.strip()

            if len(title) < 3 or len(venue) < 2:
                dropped["eksik_baslik_veya_mekan"] += 1
                continue

            ev_date = parse_event_date(item.date)
            if ev_date is None:
                dropped["gecersiz_tarih"] += 1
                continue

            if ev_date < start_date or ev_date > end_date:
                dropped["tarih_araligi_disi"] += 1
                continue

            ev_time = parse_event_time(item.time)
            if ev_time is None:
                dropped["gecersiz_saat"] += 1
                continue

            city = normalize_city(item.city, venue)
            if city is None or city not in ALLOWED_CITIES:
                dropped["hedef_bolge_disi"] += 1
                continue

            category = normalize_category(item.category)
            if category is None:
                dropped["gecersiz_kategori"] += 1
                continue

            # Bölge / gün kuralları (kesin deterministik filtre):
            # - Fenerbahçe (tüm branşlar): 4 bölgede (Kocaeli, İstanbul Anadolu, Sakarya, Bursa) 7 gün sınırsız
            # - Kocaeli ve Sakarya: 7 gün, tüm kategoriler sınırsız
            # - İstanbul Anadolu Yakası: Spor 7 gün sınırsız; Spor dışı yalnızca Cuma (4), Cumartesi (5), Pazar (6)
            # - Bursa: Fenerbahçe maçları 7 gün sınırsız; diğer tüm etkinlikler yalnızca Cumartesi (5) ve Pazar (6)
            combined_lower = _turkish_lower(f"{title} {summary} {venue}")
            is_fenerbahce = any(kw in combined_lower for kw in _FENERBAHCE_KEYWORDS)

            if city == "Bursa" and not is_fenerbahce and ev_date.weekday() not in (5, 6):
                dropped["bursa_hafta_ici"] += 1
                continue
            if (
                city == "İstanbul Anadolu Yakası"
                and category != "Spor"
                and not is_fenerbahce
                and ev_date.weekday() not in (4, 5, 6)
            ):
                dropped["istanbul_hafta_ici_spor_disi"] += 1
                continue

            # Akademik / İş Hukuku konu filtresi:
            # - Barolardaki meslek içi hukuk eğitimleri kalır (kutlama/balo/idari duyuru hariç)
            # - Üniversite ve diğer akademik etkinliklerde yalnızca İş Hukuku, İnsan Hakları,
            #   Çalışma Ekonomisi, Çalışma Yaşamı, SGK, İSG, İnsan Kaynakları ve Arabuluculuk kalır.
            if category == "Akademik / İş Hukuku" and not is_relevant_academic_event(
                title=title,
                summary=summary,
                source_name=source_name,
                source_url=source_url,
                venue=venue,
            ):
                dropped["akademik_konu_disi"] += 1
                continue

            if not is_valid_source_url(source_url):
                dropped["gecersiz_url"] += 1
                continue

            if verify_urls and http_client is not None:
                if not _check_url_not_dead(source_url, http_client):
                    dropped["olu_url"] += 1
                    continue

            ev = ValidatedEvent(
                title=title,
                event_date=ev_date,
                time=ev_time,
                city=city,
                venue=venue,
                category=category,
                summary=summary or f"{city} — {venue} konumunda gerçekleşecek etkinlik.",
                source_name=source_name or urlparse(source_url).netloc.removeprefix("www."),
                source_url=source_url,
            )

            key = _dedup_key(ev)
            existing = validated_by_key.get(key)
            if existing is not None:
                if _event_richness_score(ev) > _event_richness_score(existing):
                    validated_by_key[key] = ev
                dropped["mukerrer"] += 1
                continue

            validated_by_key[key] = ev
    finally:
        if http_client is not None:
            http_client.close()

    if dropped:
        logger.info("Filtrelenen ham kayıt özeti: %s", dict(dropped))

    validated = list(validated_by_key.values())
    validated.sort(
        key=lambda e: (e.event_date, _time_sort_key(e.time), e.city, _turkish_lower(e.title))
    )
    return validated


def build_bulletin_context(
    events: list[ValidatedEvent],
    *,
    start_date: date,
    end_date: date,
    generated_at: datetime | None = None,
    is_sample: bool = False,
    model_used: str = "gemini-3.5-flash-lite",
) -> BulletinContext:
    """Doğrulanmış etkinliklerden 1. ve 2. bölümleri oluşturur."""
    now = generated_at or now_istanbul()

    # 1. Bölüm: Tarihe göre gruplama
    events_by_date: dict[date, list[ValidatedEvent]] = defaultdict(list)
    for ev in events:
        events_by_date[ev.event_date].append(ev)

    by_date: list[DateGroup] = []
    for d in sorted(events_by_date.keys()):
        day_events = sorted(
            events_by_date[d],
            key=lambda e: (_time_sort_key(e.time), e.city, _turkish_lower(e.title)),
        )
        by_date.append(
            DateGroup(
                iso_date=d.isoformat(),
                heading=format_turkish_date(d, include_weekday=True),
                events=day_events,
            )
        )

    # 2. Bölüm: Etkinlik dalına göre gruplama (tüm 7 kategori sabit sırada)
    events_by_cat: dict[str, list[ValidatedEvent]] = defaultdict(list)
    for ev in events:
        events_by_cat[ev.category].append(ev)

    by_category: list[CategoryGroup] = []
    category_counts: dict[str, int] = {}
    for cat_name in CANONICAL_CATEGORIES:
        cat_events = sorted(
            events_by_cat.get(cat_name, []),
            key=lambda e: (e.event_date, _time_sort_key(e.time), e.city, _turkish_lower(e.title)),
        )
        meta = CATEGORY_META[cat_name]
        by_category.append(
            CategoryGroup(
                category=cat_name,
                icon=meta["icon"],
                color=meta["color"],
                bg=meta["bg"],
                border=meta["border"],
                events=cat_events,
            )
        )
        category_counts[cat_name] = len(cat_events)

    city_order: tuple[str, ...] = (
        "Kocaeli",
        "İstanbul Anadolu Yakası",
        "Sakarya",
        "Bursa",
    )
    city_slugs_map: dict[str, str] = {
        "Kocaeli": "sehir-kocaeli",
        "İstanbul Anadolu Yakası": "sehir-istanbul-anadolu",
        "Sakarya": "sehir-sakarya",
        "Bursa": "sehir-bursa",
    }
    city_subtitles: dict[str, str] = {
        "Kocaeli": "Haftanın 7 günü • Tüm dallar",
        "İstanbul Anadolu Yakası": "Spor: 7 gün • Diğer dallar: Cuma–Pazar",
        "Sakarya": "Haftanın 7 günü • Tüm dallar",
        "Bursa": "Cumartesi–Pazar (Fenerbahçe maçları: 7 gün)",
    }

    city_counts: dict[str, int] = {
        "Kocaeli": 0,
        "İstanbul Anadolu Yakası": 0,
        "Sakarya": 0,
        "Bursa": 0,
    }
    events_by_city: dict[str, list[ValidatedEvent]] = defaultdict(list)
    for ev in events:
        events_by_city[ev.city].append(ev)
        if ev.city in city_counts:
            city_counts[ev.city] += 1

    # 2. Bölüm: Şehir -> Etkinlik Dalı gruplaması
    by_city: list[CityGroup] = []
    for city_name in city_order:
        city_events = events_by_city.get(city_name, [])

        cat_map: dict[str, list[ValidatedEvent]] = defaultdict(list)
        for ev in city_events:
            cat_map[ev.category].append(ev)

        city_categories: list[CategoryGroup] = []
        for cat_name in CANONICAL_CATEGORIES:
            cevs = sorted(
                cat_map.get(cat_name, []),
                key=lambda e: (e.event_date, _time_sort_key(e.time), _turkish_lower(e.title)),
            )
            if not cevs:
                continue
            meta = CATEGORY_META[cat_name]
            city_categories.append(
                CategoryGroup(
                    category=cat_name,
                    icon=meta["icon"],
                    color=meta["color"],
                    bg=meta["bg"],
                    border=meta["border"],
                    events=cevs,
                )
            )

        by_city.append(
            CityGroup(
                city=city_name,
                slug=city_slugs_map[city_name],
                subtitle=city_subtitles[city_name],
                total_events=len(city_events),
                categories=city_categories,
            )
        )

    date_range_text = (
        f"{format_turkish_date(start_date, include_weekday=False)} – "
        f"{format_turkish_date(end_date, include_weekday=False)}"
    )
    generated_at_text = (
        f"{format_turkish_date(now.date(), include_weekday=False)} {now.strftime('%H:%M')}"
    )

    return BulletinContext(
        generated_at_text=generated_at_text,
        date_range_text=date_range_text,
        start_date_iso=start_date.isoformat(),
        end_date_iso=end_date.isoformat(),
        total_events=len(events),
        city_counts=city_counts,
        city_slugs={k: city_slugs_map[k] for k in city_counts},
        category_counts=category_counts,
        by_date=by_date,
        by_category=by_category,
        by_city=by_city,
        is_sample=is_sample,
        model_used=model_used,
    )
