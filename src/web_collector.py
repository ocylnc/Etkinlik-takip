"""Ücretsiz web araması (ddgs) ve doğrudan kaynak sayfası / etkinlik kartı / JSON-LD toplayıcı.

Google AI Studio Ücretsiz Katmanında (Free Tier) `google_search` aracı kapalı
olduğundan, bu modül güncel etkinlik verilerini ücretsiz arama motorları ve
doğrudan kamuya açık etkinlik/fikstür sayfalarından toplar; sayfa içindeki
tekil etkinlik bağlantılarını (<a href>), JSON-LD bloklarını ve gün numaraları
korunmuş fikstür metinlerini adil karakter bütçesiyle Free Tier Gemini'ye verir.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from ddgs import DDGS

from src.config import TURKISH_MONTHS

logger = logging.getLogger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_PRIORITY_DOMAINS: tuple[str, ...] = (
    "fenerbahce.org",
    "kocaelispor.com.tr",
    "bursaspor.org.tr",
    "sporradar.com",
    "mackolik.com",
    "fanatik.com.tr",
    "tff.org",
    "tbf.org.tr",
    "tvf.org.tr",
    "ttf.org.tr",
    "taf.org.tr",
    "biletinial.com",
    "biletix.com",
    "bubilet.com.tr",
    "mobilet.com",
    "passo.com.tr",
    "iticket.com.tr",
    "biletino.com",
    "dasdas.com.tr",
    "sureyyaoperasi.kadikoy.bel.tr",
    "sinematek.kadikoy.bel.tr",
    "kultursanat.kocaeli.bel.tr",
    "tiyatrolar.com.tr",
    "kadikoy.bel.tr",
    "atasehir.bel.tr",
    "kocaeli.bel.tr",
    "bursa.bel.tr",
    "btm.bursa.bel.tr",
    "nilufer.bel.tr",
    "sakarya.bel.tr",
    "kocaeli.edu.tr",
    "sakarya.edu.tr",
    "kocaelibarosu.org.tr",
    "sakaryabarosu.org.tr",
    "bursabarosu.org.tr",
    "uludag.edu.tr",
    "marmara.edu.tr",
    "bilisimvadisi.com.tr",
    "kocaelibilimmerkezi.com",
    "trtspor.com.tr",
    "tofasspor.com",
)

# Doğrudan HTTP çekiminde giriş duvarı / boş kabuk döndüren sosyal medya alan adları
_SKIP_FETCH_DOMAINS: tuple[str, ...] = (
    "instagram.com",
    "facebook.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
    "youtube.com",
    "youtu.be",
    "linkedin.com",
    "scribd.com",
)

_SKIP_EXTENSIONS = (
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".mp4",
    ".zip",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
)

_NAV_LINK_BLACKLIST = (
    "login",
    "weblogin",
    "register",
    "myprofile",
    "mytickets",
    "mywallet",
    "fancard",
    "sepet",
    "gizlilik",
    "kvkk",
    "hakkimizda",
    "iletisim",
    "kariyer",
    "yardim",
    "sss",
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com/",
    "youtube.com",
    "linkedin.com",
    "tiktok.com",
    "apple.com",
    "play.google.com",
    "mailto:",
    "tel:",
    "javascript:",
)

_EVENT_LINK_HINTS = (
    "/tr-tr/tiyatro/",
    "/tr-tr/muzik/",
    "/tr-tr/sinema/",
    "/tr-tr/spor/",
    "/tr-tr/egitim/",
    "/tr-tr/etkinlik/",
    "/tr-tr/opera-bale/",
    "/etkinlik/",
    "/etkinlikler/",
    "/tr/e-",
    "/tiyatro/",
    "/konser/",
    "/oyun/",
    "/program/",
    "/fikstur",
    "/duyuru",
    "/haber/",
)

_MONTH_PATTERN = re.compile(
    r"\b(?:ocak|şubat|subat|mart|nisan|mayıs|mayis|haziran|temmuz|ağustos|agustos|eylül|eylul|ekim|kasım|kasim|aralık|aralik)\b",
    re.IGNORECASE,
)


@dataclass
class WebDocument:
    """Aramadan veya doğrudan çekimden elde edilen gerçek kaynak belgesi."""

    title: str
    url: str
    snippet: str
    page_excerpt: str = ""
    event_cards: list[str] = field(default_factory=list)
    json_ld_events: list[dict[str, Any]] | None = None


def build_month_year_phrase(start_date: date, end_date: date) -> str:
    """Tarama aralığındaki Türkçe ay ve yıl ifadesini üretir (ör. 'Aralık 2026')."""
    m1 = TURKISH_MONTHS[start_date.month]
    m2 = TURKISH_MONTHS[end_date.month]
    if start_date.month == end_date.month and start_date.year == end_date.year:
        return f"{m1} {start_date.year}"
    if start_date.year == end_date.year:
        return f"{m1} {m2} {start_date.year}"
    return f"{m1} {start_date.year} {m2} {end_date.year}"


def _search_ddgs(query: str, max_results: int = 8) -> list[dict[str, str]]:
    """ddgs üzerinden ücretsiz çoklu-motor web araması yapar."""
    try:
        with DDGS(timeout=12) as ddgs:
            raw = ddgs.text(
                query=query,
                region="tr-tr",
                safesearch="moderate",
                max_results=max_results,
                backend="auto",
            )
        results: list[dict[str, str]] = []
        for item in raw or []:
            href = (item.get("href") or item.get("url") or "").strip()
            title = (item.get("title") or "").strip()
            body = (item.get("body") or item.get("snippet") or "").strip()
            if href.startswith(("http://", "https://")):
                results.append({"title": title, "href": href, "body": body})
        return results
    except Exception as exc:
        logger.warning("Web araması başarısız (%s): %s", query[:60], exc)
        return []


def _extract_json_ld_events(soup: BeautifulSoup) -> list[dict[str, Any]]:
    """Sayfadaki schema.org/Event JSON-LD bloklarını kompakt biçimde ayıklar."""
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for elem in node:
                walk(elem)
        elif isinstance(node, dict):
            node_type = node.get("@type", "")
            types = node_type if isinstance(node_type, list) else [node_type]
            if any(isinstance(t, str) and "Event" in t for t in types):
                loc = node.get("location")
                loc_name = ""
                if isinstance(loc, dict):
                    addr = loc.get("address")
                    addr_txt = ""
                    if isinstance(addr, dict):
                        addr_txt = " ".join(
                            str(addr.get(k, ""))
                            for k in ("addressLocality", "addressRegion")
                            if addr.get(k)
                        )
                    elif isinstance(addr, str):
                        addr_txt = addr
                    loc_name = " - ".join(
                        p for p in (str(loc.get("name", "")).strip(), addr_txt.strip()) if p
                    )
                elif isinstance(loc, str):
                    loc_name = loc

                found.append(
                    {
                        "name": str(node.get("name", "")).strip(),
                        "startDate": str(node.get("startDate", "")).strip(),
                        "location": loc_name,
                        "url": str(node.get("url", "")).strip(),
                    }
                )
            for val in node.values():
                if isinstance(val, (dict, list)):
                    walk(val)

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw_json = (script.string or script.get_text() or "").strip()
        if not raw_json:
            continue
        try:
            parsed = json.loads(raw_json)
            walk(parsed)
        except Exception:
            continue

    return found[:35]


def _extract_event_cards(soup: BeautifulSoup, base_url: str, max_cards: int = 45) -> list[str]:
    """Sayfa içindeki tekil etkinlik kartlarını kendi doğrudan URL'leriyle ayıklar."""
    cards: list[str] = []
    seen_urls: set[str] = set()
    base_clean = base_url.rstrip("/")

    for a in soup.find_all("a", href=True):
        raw_href = (a.get("href") or "").strip()
        if not raw_href or raw_href.startswith("#"):
            continue
        lower_href = raw_href.lower()
        if any(bad in lower_href for bad in _NAV_LINK_BLACKLIST):
            continue

        abs_url = urljoin(base_url, raw_href).split("#")[0].rstrip("/")
        if not abs_url.startswith(("http://", "https://")):
            continue
        if abs_url == base_clean or abs_url in seen_urls:
            continue

        parent = a.find_parent(["li", "article"]) or a.find_parent("div")
        text_source = parent if parent is not None else a
        raw_parts = [" ".join(s.split()) for s in text_source.stripped_strings if s.strip()]
        card_text = " | ".join(raw_parts)

        if len(card_text) < 12 or len(card_text) > 420:
            card_text = " ".join(a.get_text(" ", strip=True).split())
            if len(card_text) < 10 or len(card_text) > 260:
                continue

        is_event_link = any(hint in abs_url.lower() for hint in _EVENT_LINK_HINTS)
        has_date_hint = bool(
            _MONTH_PATTERN.search(card_text)
            or re.search(r"\b\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?\b", card_text)
            or re.search(r"\b[012]?\d:[0-5]\d\b", card_text)
        )
        if not (is_event_link or has_date_hint):
            continue

        seen_urls.add(abs_url)
        cards.append(f"- {abs_url} ==> {card_text[:240]}")
        if len(cards) >= max_cards:
            break

    return cards


def _extract_clean_text(soup: BeautifulSoup, max_chars: int = 8000) -> str:
    """HTML sayfasından menü/script gürültüsünü temizler; 1-2 haneli gün numaralarını korur!"""
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "header", "footer", "nav"]):
        tag.decompose()
    raw_text = soup.get_text(separator="\n")
    lines: list[str] = []
    for line in raw_text.splitlines():
        cleaned = " ".join(line.split())
        if not cleaned:
            continue
        # 1-2 haneli gün numaralarını (ör. '6', '06', '13', '20') mutlaka koru;
        # yalnızca tek noktalama işareti gibi anlamsız karakterleri at
        if len(cleaned) >= 2 or cleaned.isdigit():
            lines.append(cleaned)
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:max_chars]


def _should_skip_fetch(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if any(host == d or host.endswith(f".{d}") for d in _SKIP_FETCH_DOMAINS):
        return True
    if any(parsed.path.lower().endswith(ext) for ext in _SKIP_EXTENSIONS):
        return True
    return False


def _fetch_page_details(
    url: str, client: httpx.Client
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Bir web sayfasını çekip özet metni, etkinlik kartlarını ve JSON-LD kayıtlarını döndürür."""
    if _should_skip_fetch(url):
        return "", [], []
    try:
        resp = client.get(url, follow_redirects=True)
        if resp.status_code >= 400:
            return "", [], []
        ctype = resp.headers.get("content-type", "").lower()
        if "html" not in ctype and "xml" not in ctype:
            return "", [], []
        soup = BeautifulSoup(resp.text, "html.parser")
        json_ld = _extract_json_ld_events(soup)
        cards = _extract_event_cards(soup, str(resp.url))
        clean_text = _extract_clean_text(soup)
        return clean_text, cards, json_ld
    except Exception as exc:
        logger.debug("Sayfa çekilemedi (%s): %s", url, exc)
        return "", [], []


def _domain_priority(url: str) -> int:
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    for idx, domain in enumerate(_PRIORITY_DOMAINS):
        if host == domain or host.endswith(f".{domain}"):
            return idx
    return 999


def gather_cluster_web_context(
    *,
    queries: tuple[str, ...],
    seed_urls: tuple[str, ...] = (),
    max_results_per_query: int = 6,
    max_pages_to_fetch: int = 9,
) -> list[WebDocument]:
    """Bir küme için ücretsiz web araması + öncelikli sayfa içeriği ve kart linkleri toplar."""
    docs_by_url: dict[str, WebDocument] = {}
    seed_set = set(seed_urls)

    # 1. Doğrudan öncelikli kaynak URL'lerini ekle
    for seed_url in seed_urls:
        docs_by_url[seed_url] = WebDocument(
            title=urlparse(seed_url).hostname or seed_url,
            url=seed_url,
            snippet="Doğrudan resmi/bilet kaynağı",
        )

    # 2. Ücretsiz web araması (ddgs)
    for idx, query in enumerate(queries):
        hits = _search_ddgs(query, max_results=max_results_per_query)
        logger.info("Arama (%d/%d) '%s' -> %d sonuç", idx + 1, len(queries), query[:70], len(hits))
        for hit in hits:
            url = hit["href"]
            if url not in docs_by_url:
                docs_by_url[url] = WebDocument(
                    title=hit["title"],
                    url=url,
                    snippet=hit["body"],
                )
        if idx < len(queries) - 1:
            time.sleep(0.9)

    # 3. Önce tüm seed_urls, ardından en yüksek öncelikli (sosyal medya dışı) arama sonuçlarını çek
    non_seed_ranked = sorted(
        (u for u in docs_by_url.keys() if u not in seed_set and not _should_skip_fetch(u)),
        key=_domain_priority,
    )
    urls_to_fetch = list(seed_urls) + non_seed_ranked[: max(0, max_pages_to_fetch - len(seed_urls))]

    if urls_to_fetch:
        with httpx.Client(
            timeout=9.0,
            headers={
                "User-Agent": _USER_AGENT,
                "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
            },
        ) as client:
            for url in urls_to_fetch:
                excerpt, cards, json_ld = _fetch_page_details(url, client)
                if excerpt or cards or json_ld:
                    doc = docs_by_url[url]
                    doc.page_excerpt = excerpt
                    doc.event_cards = cards
                    doc.json_ld_events = json_ld or None

    docs = list(docs_by_url.values())
    total_cards = sum(len(d.event_cards) for d in docs)
    logger.info(
        "Küme web toplamı: %d benzersiz kaynak (%d sayfa zenginleştirildi, %d tekil etkinlik kartı).",
        len(docs),
        sum(1 for d in docs if d.page_excerpt or d.event_cards or d.json_ld_events),
        total_cards,
    )
    return docs


def format_web_documents_for_llm(
    docs: list[WebDocument],
    *,
    max_total_chars: int = 56000,
    max_doc_chars: int = 9500,
) -> str:
    """Toplanan kaynakları 3x tekrardan arındırarak ve her sayfaya adil kota vererek biçimlendirir."""
    blocks: list[str] = []
    total_len = 0

    for idx, doc in enumerate(docs, start=1):
        parts = [
            f"### KAYNAK [{idx}]: {doc.title}",
            f"Sayfa URL: {doc.url}",
        ]
        if doc.snippet and doc.snippet != "Doğrudan resmi/bilet kaynağı":
            parts.append(f"Özet: {doc.snippet}")

        has_rich_cards = len(doc.event_cards) >= 5

        if doc.event_cards:
            parts.append(
                "Sayfa İçi Etkinlik Kartları (Doğrudan Tekil Bağlantılarla):\n"
                + "\n".join(doc.event_cards)
            )
        if doc.json_ld_events and not has_rich_cards:
            # Kartlar zaten çıkarıldıysa JSON-LD'yi tekrar basıp bütçeyi şişirme;
            # kart yoksa veya azsa kompakt JSON-LD'yi ekle
            parts.append(
                "Yapılandırılmış Etkinlik Verisi (JSON-LD):\n"
                + json.dumps(doc.json_ld_events, ensure_ascii=False)
            )
        if doc.page_excerpt and not has_rich_cards:
            # Fikstür tabloları ve duyuru sayfaları için geniş temiz metin
            parts.append(f"Sayfa İçeriği:\n{doc.page_excerpt[:7000]}")
        elif doc.page_excerpt and has_rich_cards:
            # Zengin kartları olan sayfalarda sadece kısa bağlam ver (ör. başlık/şehir)
            parts.append(f"Sayfa Özeti:\n{doc.page_excerpt[:600]}")

        block = "\n".join(parts)
        if len(block) > max_doc_chars:
            block = block[:max_doc_chars] + "\n...(kısaltıldı)"
        block += "\n"

        if total_len + len(block) > max_total_chars:
            short_block = (
                f"### KAYNAK [{idx}]: {doc.title}\n"
                f"Sayfa URL: {doc.url}\n"
                f"Özet: {doc.snippet}\n"
            )
            if total_len + len(short_block) > max_total_chars:
                break
            blocks.append(short_block)
            total_len += len(short_block)
        else:
            blocks.append(block)
            total_len += len(block)

    return "\n".join(blocks)
