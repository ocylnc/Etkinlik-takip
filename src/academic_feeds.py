"""Resmi akademik ve baro etkinlik toplayıcısı (Kocaeli Üni., Sakarya Üni. ve Marmara Baroları).

İki tamamlayıcı katman sunar:
1. `collect_official_academic_feeds(start_date, end_date)` -> Doğrudan yapılandırılmış
   (JSON/HTML kart) kaynaklardan kesin etkinlikleri (`RawEventItem`) üretir:
   - Kocaeli Üniversitesi (`api.kocaeli.edu.tr`, kurum kodu `1000`)
   - Sakarya Barosu (`sakaryabarosu.org.tr/etkinlikler`)
2. `fetch_academic_baro_documents(start_date, end_date)` -> Etkinlik tarihi duyuru
   metni içinde geçen veya detay sayfası gerektiren kaynakları temiz `WebDocument`
   olarak 8. kümeye (Akademik / İş Hukuku) besler:
   - Kocaeli Barosu (`kocaelibarosu.org.tr/DuyuruArsivi` + eğitim/atölye `/Detay/...` sayfaları)
   - Bursa Barosu (`bursabarosu.org.tr/tr/duyurular` + konferans/eğitim detay sayfaları;
     hafta sonu filtresi `validator.py` tarafından otomatik uygulanır)
   - Sakarya Üniversitesi (`etkinlik.sakarya.edu.tr` tarih penceresindeki kartlar)
"""

from __future__ import annotations

import logging
import re
import ssl
from datetime import date, datetime, timedelta
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from src.models import RawEventItem
from src.web_collector import WebDocument

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8",
}

_KOU_API_BASE = "https://api.kocaeli.edu.tr/api/Event"
_KOU_EVENTS_PAGE = "https://www.kocaeli.edu.tr/etkinlikler"
_KOU_ISP_CODE = "1000"

_SAKARYA_BAROSU_URL = "https://www.sakaryabarosu.org.tr/etkinlikler"
_KOCAELI_BAROSU_ARCHIVE_URL = "https://www.kocaelibarosu.org.tr/DuyuruArsivi"
_KOCAELI_BAROSU_EVENTS_URL = "https://www.kocaelibarosu.org.tr/Etkinlikler"
_BURSA_BAROSU_URL = "https://bursabarosu.org.tr/tr/duyurular"
_SAU_EVENTS_URL = "https://etkinlik.sakarya.edu.tr/"

# Baro duyurularında gerçek eğitim/seminer/etkinlik sinyalleri
_BARO_EVENT_KEYWORDS: tuple[str, ...] = (
    "atölye",
    "atolye",
    "seminer",
    "eğitim",
    "egitim",
    "sempozyum",
    "panel",
    "konferans",
    "kongre",
    "çalıştay",
    "calistay",
    "söyleşi",
    "soylesi",
    "zirve",
    "webinar",
    "şura",
    "sura",
    "meslek içi",
    "meslekici",
    "sertifika",
    "kurs",
)

# İdari duyuru / sosyal kutlama / gürültü eleme anahtar kelimeleri
_BARO_NOISE_KEYWORDS: tuple[str, ...] = (
    "cmk",
    "tazminat komisyonu",
    "tazminat ödem",
    "tazminat odem",
    "alımı",
    "alimi",
    "genelge",
    "aramıza yeni katılan",
    "aramiza yeni katilan",
    "ruhsat",
    "ziyaret",
    "vefat",
    "başsağlığı",
    "genel kurul",
    "aidat",
    "e-imza",
    "abonelik",
    "anket",
    "adli tatil",
    "sonuç raporu",
    "sonuc raporu",
    "aktivasyon",
    "ilke kararı",
    "ilke karari",
    "bilimsel araştırmaya katılım",
    "ertelenmiştir",
    "ertelenmistir",
    "ertelendi",
    "sunumları",
    "sunumlari",
    "yürüyüşü yapıldı",
    "duyurusu 2026/",
    "nolu duyurusu",
    "kuruluş yıl dönümü",
    "kurulus yil donumu",
    "kuruluş yıldönümü",
    "kurulus yildonumu",
    "kutlaması",
    "kutlamasi",
    "balo",
    "resepsiyon",
    "kahvaltı",
    "kahvalti",
    "kimyasal değerlendirme",
    "kimyasal degerlendirme",
)

# Üniversite / genel akademik etkinlikler için izinli konu listesi (Whitelist):
# İş Hukuku, İnsan Hakları, Çalışma Ekonomisi, Çalışma Yaşamı, SGK, İSG, İK, Arabuluculuk
_ACADEMIC_TOPIC_KEYWORDS: tuple[str, ...] = (
    # İş Hukuku & İş Yargılaması
    "iş hukuku",
    "is hukuku",
    "işçi",
    "isci",
    "işçilik",
    "iscilik",
    "işveren",
    "isveren",
    "işe iade",
    "ise iade",
    "kıdem",
    "kidem",
    "ihbar tazminat",
    "fazla mesai",
    "mobbing",
    "sendika",
    "toplu iş",
    "toplu is",
    "grev",
    "iş mahkem",
    "iş uyuşmazl",
    "iş sözleşme",
    "hizmet sözleşme",
    "arabuluculuk",
    # Çalışma Ekonomisi, Çalışma Yaşamı, Sosyal Güvenlik, İSG & İnsan Kaynakları
    "çalışma ekonomisi",
    "calisma ekonomisi",
    "çalışma yaşamı",
    "calisma yasami",
    "çalışma hayatı",
    "calisma hayati",
    "endüstri ilişkileri",
    "endustri iliskileri",
    "sosyal güvenlik",
    "sosyal guvenlik",
    "sgk",
    "istihdam",
    "emek",
    "sosyal politika",
    "iş sağlığı",
    "is sagligi",
    "iş güvenliği",
    "is guvenligi",
    "isg",
    "iş kazası",
    "is kazasi",
    "meslek hastalığı",
    "meslek hastaligi",
    "insan kaynakları",
    "insan kaynaklari",
    "asgari ücret",
    "ücret adaleti",
    "emeklilik",
    # İnsan Hakları & Temel Haklar
    "insan hakları",
    "insan haklari",
    "insan haklar",
    "temel hak",
    "anayasa mahkemesi",
    "bireysel başvuru",
    "bireysel basvuru",
    "aihm",
    "kadın hakları",
    "kadin haklari",
    "çocuk hakları",
    "cocuk haklari",
    "çocuk ihmali",
    "cocuk ihmali",
    "çocuk işçiliği",
    "cocuk isciligi",
    "kadına karşı şiddet",
    "ayrımcılık",
    "ayrimcilik",
    "eşitlik",
    "esitlik",
    "hukuk devleti",
    "özgürlük",
    "ozgurluk",
)

# Üniversite/akademik taramada kesin elenecek konu dışı başlık/içerik sinyalleri
_ACADEMIC_EXCLUDE_KEYWORDS: tuple[str, ...] = (
    "kalbine bak",
    "kalp sağlığı",
    "kardiyoloji",
    "gücün nefesinde",
    "nefes",
    "bariatrik",
    "cerrahi",
    "sağlık yöneticileri",
    "saglik yoneticileri",
    "kuruluş yıl dönümü",
    "kuruluş yıldönümü",
    "kutlaması",
    "balo",
    "resepsiyon",
    "kalandar",
    "türk halk müziği",
    "eserleri konseri",
    "piyano resitali",
    "halk oyunları",
    "buz pisti",
    "kış sporları",
    "tübitak 3005",
    "kimyasal değerlendirme",
)

# SAÜ URL slug'ları Türkçe harfleri (İ/ı/ş/ç/ğ/ü/ö) sildiği için ek eşleştirme ipuçları
_SAU_SLUG_TOPIC_HINTS: tuple[str, ...] = (
    "nsan haklar",
    "hukuk",
    "alma ekonom",
    "alma yaam",
    "alma hayat",
    "endstri iliki",
    "sosyal gvenlik",
    "sgk",
    "isg",
    "sendika",
    "emek",
    "istihdam",
    "arabuluculuk",
    "nsan kaynak",
    "kadn hak",
    "ocuk hak",
    "ocuk ihmal",
    "mobbing",
)

_SAU_EXCLUDE_ORGS: tuple[str, ...] = (
    "konservatuvar",
    "kış sporları",
    "sağlık yönetimi",
    "fen fakültesi",
    "tıp fakültesi",
    "diş hekimliği",
    "ardek",
    "spor bilimleri",
)

# Hedef 4 bölge dışındaki şehir/ilçe adları (SAÜ takvimindeki şehir dışı etkinlikleri elemek için)
_OUT_OF_REGION_TOKENS: tuple[str, ...] = (
    "balıkesir",
    "balikesir",
    "ankara",
    "izmir",
    "antalya",
    "konya",
    "adana",
    "trabzon",
    "samsun",
    "eskişehir",
    "eskisehir",
    "kayseri",
    "gaziantep",
    "çanakkale",
    "canakkale",
    "edirne",
    "tekirdağ",
    "tekirdag",
    "bolu",
    "düzce",
    "duzce",
)


def _tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def _make_kou_ssl_context() -> ssl.SSLContext:
    """Kocaeli Üniversitesi sunucusunun eski TLS renegotiation + eksik ara sertifika
    yapılandırmasıyla yalnızca `api.kocaeli.edu.tr` bağlantısı için uyumlu SSL bağlamı."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
    return ctx


def _strip_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "lxml")
    return " ".join(soup.get_text(" ", strip=True).split())


def _extract_kou_venue(place_name: str | None, plain_description: str) -> str:
    """KOÜ JSON alanından veya açıklama metninden salon/mekân adını çıkarır."""
    if place_name and place_name.strip():
        return place_name.strip()

    if plain_description:
        # 1. Öncelik: gerçek mekân / salon adları (konuşmacının fakültesiyle karışmasın)
        for pattern in (
            r"([A-ZÇĞİÖŞÜ][A-Za-zÇĞİÖŞÜçğıöşü0-9.\- ]{2,65}?"
            r"(?:Toplantı Salonu|Konferans Salonu|Kongre Merkezi|Kültür Merkezi|"
            r"Spor Salonu|Oditoryumu|Amfisi|Salonu))",
            r"([A-ZÇĞİÖŞÜ][A-Za-zÇĞİÖŞÜçğıöşü0-9.\- ]{2,65}?"
            r"(?:Yerleşkesi|Kampüsü|Merkezi|Fakültesi))",
        ):
            match = re.search(pattern, plain_description)
            if match:
                candidate = " ".join(match.group(1).split()).strip(" ,.-")
                if 5 <= len(candidate) <= 90:
                    return candidate

    return "Kocaeli Üniversitesi"


def _is_baro_event_title(title: str) -> bool:
    """Baro duyuru başlığının eğitim/seminer/etkinlik olup olmadığını kontrol eder."""
    low = _tr_lower(title)
    if any(noise in low for noise in _BARO_NOISE_KEYWORDS):
        return False
    return any(kw in low for kw in _BARO_EVENT_KEYWORDS)


def is_relevant_academic_event(
    *,
    title: str,
    summary: str = "",
    source_name: str = "",
    source_url: str = "",
    venue: str = "",
) -> bool:
    """`Akademik / İş Hukuku` etkinliğinin kapsam kurallarına uyup uymadığını denetler.

    Kurallar:
    - Baro kaynakları (`barosu.org.tr` / `baro`): Meslek içi hukuk eğitimleri,
      seminerler, atölyeler, konferanslar ve sempozyumlar kabul edilir; kuruluş
      yıl dönümü kutlaması, balo, resepsiyon ve idari duyurular elenir.
    - Üniversite ve diğer akademik kaynaklar: Yalnızca İş Hukuku, İnsan Hakları,
      Çalışma Ekonomisi, Çalışma Yaşamı, Sosyal Güvenlik (SGK), İSG, İnsan Kaynakları
      ve Arabuluculuk konularındaki etkinlikler kabul edilir.
    """
    src_low = _tr_lower(f"{source_name} {source_url}")
    is_baro_source = any(
        tok in src_low for tok in ("barosu.org.tr", "baro.org.tr", "barobirlik.org.tr", "barosu")
    )

    title_low = _tr_lower(title)
    combined_low = _tr_lower(f"{title} {summary} {venue}")

    if is_baro_source:
        if any(noise in title_low for noise in _BARO_NOISE_KEYWORDS):
            return False
        if any(noise in combined_low for noise in ("kimya mühendisleri", "kimyasal değerlendirme")):
            return False
        return (
            any(kw in title_low for kw in _BARO_EVENT_KEYWORDS)
            or any(kw in combined_low for kw in _ACADEMIC_TOPIC_KEYWORDS)
        )

    if any(excl in combined_low for excl in _ACADEMIC_EXCLUDE_KEYWORDS):
        return False
    return any(kw in combined_low for kw in _ACADEMIC_TOPIC_KEYWORDS)


def _is_relevant_sau_card(raw_title: str, slug_hint: str, org: str, venue: str) -> bool:
    """SAÜ etkinlik kartının hedef akademik konulara uyup uymadığını kontrol eder."""
    org_low = _tr_lower(org)
    if any(excl_org in org_low for excl_org in _SAU_EXCLUDE_ORGS):
        return False

    combined = _tr_lower(f"{raw_title} {slug_hint} {org} {venue}")
    if any(excl in combined for excl in _ACADEMIC_EXCLUDE_KEYWORDS):
        return False

    if any(kw in combined for kw in _ACADEMIC_TOPIC_KEYWORDS):
        return True
    return any(hint in _tr_lower(slug_hint) for hint in _SAU_SLUG_TOPIC_HINTS)


def _parse_tr_date(date_str: str) -> date | None:
    """`DD.MM.YYYY` veya `D.MM.YYYY` biçimli Türkçe tarihi çözer."""
    match = re.search(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b", date_str)
    if not match:
        return None
    try:
        return date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
    except ValueError:
        return None


def _collect_kou_events(start_date: date, end_date: date) -> list[RawEventItem]:
    """Kocaeli Üniversitesi resmi etkinlik API'sinden (code: 1000) etkinlikleri toplar."""
    events: list[RawEventItem] = []
    headers = {**_HEADERS, "accept": "*/*", "code": _KOU_ISP_CODE}

    try:
        with httpx.Client(
            timeout=15.0,
            verify=_make_kou_ssl_context(),
            headers=headers,
        ) as client:
            resp = client.get(
                f"{_KOU_API_BASE}/GetEventDaysByBetweenDate",
                params={
                    "TranslationCode": "0",
                    "BeginDate": start_date.isoformat(),
                    "EndDate": end_date.isoformat(),
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            raw_days = (payload.get("data") or {}).get("eventDays") or []

            seen_keys: set[tuple[str, str]] = set()
            for raw_day in raw_days:
                day_str = str(raw_day)[:10]
                try:
                    day_dt = date.fromisoformat(day_str)
                except ValueError:
                    continue
                if not (start_date <= day_dt <= end_date):
                    continue

                day_resp = client.get(
                    f"{_KOU_API_BASE}/GetEventByDate",
                    params={"TranslationCode": "0", "EventDate": day_str},
                )
                if day_resp.status_code != 200:
                    continue

                for entry in day_resp.json().get("data") or []:
                    ev = entry.get("event") if isinstance(entry, dict) else None
                    if not isinstance(ev, dict):
                        continue

                    raw_title = (ev.get("topics") or ev.get("shortDescription") or "").strip()
                    title = raw_title.strip("“”\"' ")
                    if not title:
                        continue

                    ev_start = str(ev.get("startDate") or day_str)
                    ev_end = str(ev.get("endDate") or "")
                    ev_date = ev_start[:10]
                    try:
                        parsed_ev_date = date.fromisoformat(ev_date)
                    except ValueError:
                        parsed_ev_date = day_dt
                        ev_date = day_str
                    if not (start_date <= parsed_ev_date <= end_date):
                        continue

                    dedup_key = (ev_date, _tr_lower(title))
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)

                    start_hm = ev_start[11:16] if len(ev_start) >= 16 else ""
                    end_hm = ev_end[11:16] if len(ev_end) >= 16 else ""
                    if start_hm and start_hm != "00:00":
                        if end_hm and end_hm != "00:00" and end_hm != start_hm and ev_end[:10] == ev_date:
                            time_text = f"{start_hm}-{end_hm}"
                        else:
                            time_text = start_hm
                    else:
                        time_text = "Saat duyuruda"

                    plain_desc = _strip_html(str(ev.get("description") or ""))
                    short_desc = str(ev.get("shortDescription") or "").strip()
                    venue = _extract_kou_venue(ev.get("eventPlaceName"), plain_desc)

                    summary_parts = []
                    if short_desc and _tr_lower(short_desc) not in _tr_lower(title):
                        summary_parts.append(short_desc)
                    if plain_desc:
                        summary_parts.append(plain_desc)
                    summary = " — ".join(summary_parts) if summary_parts else "Kocaeli Üniversitesi etkinliği."
                    if len(summary) > 260:
                        summary = summary[:257].rstrip() + "..."

                    source_url = _KOU_EVENTS_PAGE
                    for link_obj in entry.get("websiteLinks") or []:
                        candidate_url = ""
                        if isinstance(link_obj, str):
                            candidate_url = link_obj.strip()
                        elif isinstance(link_obj, dict):
                            candidate_url = str(link_obj.get("url") or link_obj.get("link") or "").strip()
                        if candidate_url.startswith(("http://", "https://")):
                            source_url = candidate_url
                            break

                    if not is_relevant_academic_event(
                        title=title,
                        summary=f"{short_desc} {plain_desc}",
                        source_name="Kocaeli Üniversitesi",
                        source_url=source_url,
                        venue=venue,
                    ):
                        continue

                    events.append(
                        RawEventItem(
                            title=title,
                            date=ev_date,
                            time=time_text,
                            city="Kocaeli",
                            venue=venue,
                            category="Akademik / İş Hukuku",
                            summary=summary,
                            source_url=source_url,
                            source_name="Kocaeli Üniversitesi",
                        )
                    )
    except Exception as exc:
        logger.warning("Kocaeli Üniversitesi etkinlik API taraması başarısız: %s", exc)

    logger.info("Kocaeli Üniversitesi resmi API -> %d etkinlik", len(events))
    return events


def _collect_sakarya_barosu_events(start_date: date, end_date: date) -> list[RawEventItem]:
    """Sakarya Barosu `/etkinlikler` sayfasından güncel etkinlikleri doğrudan ayrıştırır."""
    events: list[RawEventItem] = []

    try:
        with httpx.Client(headers=_HEADERS, timeout=15.0, follow_redirects=True) as client:
            resp = client.get(_SAKARYA_BAROSU_URL)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")

        seen_urls: set[str] = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if "etkinlik/" not in href:
                continue
            full_url = urljoin(_SAKARYA_BAROSU_URL, href)
            if full_url in seen_urls:
                continue

            card = a.find_parent(["div", "article", "li"]) or a
            card_text = " ".join(card.get_text(" ", strip=True).split())
            if len(card_text) < 20 and card.parent:
                card_text = " ".join(card.parent.get_text(" ", strip=True).split())

            date_match = re.search(r"\b(\d{1,2}\.\d{1,2}\.20\d{2})\b", card_text)
            if not date_match:
                continue
            parsed_date = _parse_tr_date(date_match.group(1))
            if parsed_date is None or not (start_date <= parsed_date <= end_date):
                continue

            seen_urls.add(full_url)

            # Kart formatı: "<Başlık> DD.MM.YYYY HH:MM <Mekân> Ayrıntılar"
            before_date = card_text[: date_match.start()].strip(" -|")
            after_date = card_text[date_match.end() :].strip()
            after_date = re.sub(r"\s*Ayrıntılar\s*$", "", after_date, flags=re.IGNORECASE).strip()

            time_match = re.match(r"^(\d{1,2}:\d{2})\s*(.*)$", after_date)
            if time_match:
                time_text = time_match.group(1)
                venue = time_match.group(2).strip(" -|") or "Sakarya Barosu"
            else:
                time_text = "Saat duyuruda"
                venue = after_date.strip(" -|") or "Sakarya Barosu"

            title = before_date or " ".join(a.get_text(" ", strip=True).split())
            if not title or _tr_lower(title) == "ayrıntılar":
                continue

            if not is_relevant_academic_event(
                title=title,
                summary=f"Sakarya Barosu etkinliği ({venue}).",
                source_name="Sakarya Barosu",
                source_url=full_url,
                venue=venue,
            ):
                continue

            events.append(
                RawEventItem(
                    title=title,
                    date=parsed_date.isoformat(),
                    time=time_text,
                    city="Sakarya",
                    venue=venue,
                    category="Akademik / İş Hukuku",
                    summary=f"Sakarya Barosu etkinliği ({venue}).",
                    source_url=full_url,
                    source_name="Sakarya Barosu",
                )
            )
    except Exception as exc:
        logger.warning("Sakarya Barosu etkinlik taraması başarısız: %s", exc)

    logger.info("Sakarya Barosu resmi etkinlikler -> %d etkinlik", len(events))
    return events


def collect_official_academic_feeds(start_date: date, end_date: date) -> list[RawEventItem]:
    """Kocaeli Üniversitesi ve Sakarya Barosu'ndan yapılandırılmış doğrudan etkinlik toplar."""
    items: list[RawEventItem] = []
    items.extend(_collect_kou_events(start_date, end_date))
    items.extend(_collect_sakarya_barosu_events(start_date, end_date))
    logger.info("Doğrudan resmi akademik/baro kaynakları toplamı: %d etkinlik", len(items))
    return items


def _fetch_kocaeli_barosu_docs(
    client: httpx.Client,
    start_date: date,
    max_details: int = 6,
) -> list[WebDocument]:
    """Kocaeli Barosu `/DuyuruArsivi` ve `/Etkinlikler` sayfalarındaki güncel eğitim/atölye
    duyurularının detay sayfalarını temiz `WebDocument` olarak döndürür."""
    docs: list[WebDocument] = []
    cutoff_date = start_date - timedelta(days=45)
    candidates: list[tuple[str, str]] = []
    seen_urls: set[str] = set()

    for list_url in (_KOCAELI_BAROSU_ARCHIVE_URL, _KOCAELI_BAROSU_EVENTS_URL):
        try:
            resp = client.get(list_url)
            if resp.status_code != 200:
                continue
            soup = BeautifulSoup(resp.text, "lxml")
        except Exception as exc:
            logger.debug("Kocaeli Barosu liste çekilemedi (%s): %s", list_url, exc)
            continue

        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if "/Detay/" not in href:
                continue
            full_url = urljoin(list_url, href)
            if full_url in seen_urls:
                continue

            parent_text = " ".join(a.parent.get_text(" ", strip=True).split()) if a.parent else ""
            pub_date = _parse_tr_date(parent_text)
            if pub_date is None or pub_date < cutoff_date:
                continue

            title = re.sub(r"\b\d{1,2}\.\d{1,2}\.20\d{2}\b.*$", "", parent_text).strip()
            if not title or not _is_baro_event_title(title):
                continue

            seen_urls.add(full_url)
            candidates.append((title, full_url))

    for title, detail_url in candidates[:max_details]:
        try:
            resp = client.get(detail_url)
            if resp.status_code != 200:
                continue
            soup = BeautifulSoup(resp.text, "lxml")
            for tag in soup(["script", "style", "nav", "header", "footer"]):
                tag.decompose()
            full_text = " ".join(soup.get_text(" ", strip=True).split())

            # Menü ön ekini atla; başlığın ilk 20 karakterinden itibaren gövdeyi al
            anchor = title[:20].strip()
            idx = _tr_lower(full_text).find(_tr_lower(anchor)) if anchor else -1
            body = full_text[idx : idx + 2500] if idx >= 0 else full_text[:2000]
            # Sağ/alt kenar çubuğundaki "Ruhsat Alanlar" blokunu kes
            sidebar_idx = body.find("Ruhsat Alanlar")
            if sidebar_idx > 20:
                body = body[:sidebar_idx].strip()

            docs.append(
                WebDocument(
                    title=f"Kocaeli Barosu — {title}",
                    url=detail_url,
                    snippet=f"Kocaeli Barosu eğitim/etkinlik duyurusu ({title}). Şehir: Kocaeli.",
                    page_excerpt=body,
                )
            )
        except Exception as exc:
            logger.debug("Kocaeli Barosu detay çekilemedi (%s): %s", detail_url, exc)

    logger.info("Kocaeli Barosu detay belgeleri -> %d belge", len(docs))
    return docs


def _fetch_bursa_barosu_docs(
    client: httpx.Client,
    max_details: int = 5,
) -> list[WebDocument]:
    """Bursa Barosu `/tr/duyurular` altındaki konferans/eğitim duyurularının detaylarını çeker.
    (Bursa hafta sonu kuralı doğrulayıcıda otomatik uygulanır.)"""
    docs: list[WebDocument] = []
    candidates: list[tuple[str, str]] = []
    seen_urls: set[str] = set()

    try:
        resp = client.get(_BURSA_BAROSU_URL)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")
    except Exception as exc:
        logger.debug("Bursa Barosu duyurular çekilemedi: %s", exc)
        return docs

    for h in soup.select("h3"):
        title = " ".join(h.get_text(" ", strip=True).split())
        if not title or not _is_baro_event_title(title):
            continue
        a = h.find("a", href=True) or h.find_parent("a", href=True)
        if not a:
            continue
        href = a["href"].strip()
        if not href or href.startswith("#"):
            continue
        full_url = urljoin("https://bursabarosu.org.tr/tr/", href)
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)
        candidates.append((title, full_url))

    for title, detail_url in candidates[:max_details]:
        try:
            resp = client.get(detail_url)
            if resp.status_code != 200:
                continue
            soup = BeautifulSoup(resp.text, "lxml")
            for tag in soup(["script", "style", "nav", "header", "footer"]):
                tag.decompose()
            article = soup.select_one("article.page-content") or soup
            body = " ".join(article.get_text(" ", strip=True).split())
            # 'Diğer Duyurular' kenar çubuğunu ve 'PAYLAŞ' etiketini kes
            cut_idx = body.find("Diğer Duyurular")
            if cut_idx >= 0:
                body = body[:cut_idx].strip()
            body = re.sub(r"\bPAYLAŞ\b", "", body).strip()
            # Yalnızca afiş görseli içeren metinsiz duyuruları kenar gürültüsü olmadan geç
            if len(body) < 25:
                continue

            docs.append(
                WebDocument(
                    title=f"Bursa Barosu — {title}",
                    url=detail_url,
                    snippet=(
                        f"Bursa Barosu etkinliği ({title}). Şehir: Bursa "
                        "(YALNIZCA Cumartesi–Pazar gününe denk geliyorsa al)."
                    ),
                    page_excerpt=body[:2200],
                )
            )
        except Exception as exc:
            logger.debug("Bursa Barosu detay çekilemedi (%s): %s", detail_url, exc)

    logger.info("Bursa Barosu detay belgeleri -> %d belge", len(docs))
    return docs


def _fetch_sau_events_doc(
    client: httpx.Client,
    start_date: date,
    end_date: date,
    max_cards: int = 12,
) -> WebDocument | None:
    """Sakarya Üniversitesi `etkinlik.sakarya.edu.tr` takviminden tarih aralığındaki
    etkinlik kartlarını ve organizasyon bilgilerini toplar."""
    try:
        resp = client.get(_SAU_EVENTS_URL)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")
    except Exception as exc:
        logger.debug("Sakarya Üniversitesi etkinlik takvimi çekilemedi: %s", exc)
        return None

    card_lines: list[str] = []
    seen_urls: set[str] = set()

    for card in soup.select(".rts__single--event"):
        date_el = card.select_one(".date")
        loc_el = card.select_one(".location")
        link_el = card.select_one("a[href]")
        if not date_el or not link_el:
            continue

        date_raw = " ".join(date_el.get_text(" ", strip=True).split())
        parsed_date = _parse_tr_date(date_raw)
        if parsed_date is None or not (start_date <= parsed_date <= end_date):
            continue

        href = link_el["href"].strip()
        full_url = urljoin(_SAU_EVENTS_URL, href)
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)

        venue = " ".join(loc_el.get_text(" ", strip=True).split()) if loc_el else "Sakarya Üniversitesi"
        venue_low = _tr_lower(venue)
        if any(out_tok in venue_low for out_tok in _OUT_OF_REGION_TOKENS):
            continue

        city = "Kocaeli" if any(k in venue_low for k in ("izmit", "kocaeli", "gebze")) else "Sakarya"

        time_match = re.search(r"\b(\d{1,2}:\d{2})\b", date_raw)
        time_text = time_match.group(1) if time_match else "Saat duyuruda"

        title_el = card.select_one("h5")
        raw_title = " ".join(title_el.get_text(" ", strip=True).split()) if title_el else ""
        slug_hint = href.strip("/").replace("-", " ")

        org = ""
        if len(card_lines) < max_cards:
            try:
                dr = client.get(full_url)
                if dr.status_code == 200:
                    ds = BeautifulSoup(dr.text, "lxml")
                    dtext = " ".join(ds.get_text(" ", strip=True).split())
                    org_match = re.search(r"Organizasyon:\s*([^\n]{2,90}?)(?:\s+1992-2026|\s+©|$)", dtext)
                    if org_match:
                        org = org_match.group(1).strip()
            except Exception:
                pass

        if not _is_relevant_sau_card(raw_title, slug_hint, org, venue):
            continue

        label = raw_title if raw_title else f"(URL slug ipucu: {slug_hint})"
        org_part = f" | Düzenleyen: {org}" if org else ""
        card_lines.append(
            f"- {parsed_date.isoformat()} {time_text} | Şehir: {city} | Mekân: {venue}{org_part} | "
            f"Başlık: {label} | URL: {full_url}"
        )
        if len(card_lines) >= max_cards:
            break

    if not card_lines:
        return None

    logger.info("Sakarya Üniversitesi resmi takvim -> %d kart", len(card_lines))
    return WebDocument(
        title="Sakarya Üniversitesi Resmi Etkinlik Takvimi (etkinlik.sakarya.edu.tr)",
        url=_SAU_EVENTS_URL,
        snippet=(
            "Sakarya Üniversitesi resmi etkinlik takviminden tarama penceresindeki güncel etkinlikler. "
            "Not: Kartlarda başlık alanı boşsa URL slug ipucunu düzgün Türkçe başlığa çevir "
            "(ör. '10 aralk dnya nsan haklar paneli' -> '10 Aralık Dünya İnsan Hakları Paneli')."
        ),
        event_cards=card_lines,
    )


def fetch_academic_baro_documents(start_date: date, end_date: date) -> list[WebDocument]:
    """8. küme (Akademik / İş Hukuku) için Baro ve Sakarya Üni. zenginleştirilmiş belgelerini toplar."""
    docs: list[WebDocument] = []
    with httpx.Client(headers=_HEADERS, timeout=15.0, follow_redirects=True) as client:
        sau_doc = _fetch_sau_events_doc(client, start_date, end_date)
        if sau_doc is not None:
            docs.append(sau_doc)
        docs.extend(_fetch_kocaeli_barosu_docs(client, start_date))
        docs.extend(_fetch_bursa_barosu_docs(client))

    logger.info("Akademik/Baro zenginleştirilmiş kaynak belgesi toplamı: %d", len(docs))
    return docs
