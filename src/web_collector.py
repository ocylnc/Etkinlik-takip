"""Ücretsiz web araması (ddgs) ve doğrudan kaynak sayfası / JSON-LD toplayıcı.

Google AI Studio Ücretsiz Katmanında (Free Tier) `google_search` aracı kapalı
olduğundan, bu modül güncel etkinlik verilerini ücretsiz arama motorları ve
doğrudan kamuya açık etkinlik/fikstür sayfalarından toplar; ardından ham
metinler ve gerçek URL'ler yalnızca yapılandırılmış JSON çıkarımı için
Free Tier Gemini'ye verilir.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlparse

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
    "tff.org",
    "tbf.org.tr",
    "tvf.org.tr",
    "ttf.org.tr",
    "taf.org.tr",
    "bubilet.com.tr",
    "biletinial.com",
    "biletino.com",
    "biletix.com",
    "mobilet.com",
    "passo.com.tr",
    "iticket.com.tr",
    "dasdas.com.tr",
    "kocaelisehirtiyatrolari.com",
    "sureyyaoperasi.kadikoy.bel.tr",
    "sinematek.kadikoy.bel.tr",
    "kadikoy.bel.tr",
    "atasehir.bel.tr",
    "kocaeli.bel.tr",
    "bursa.bel.tr",
    "nilufer.bel.tr",
    "sakarya.bel.tr",
    "kocaeli.edu.tr",
    "sakarya.edu.tr",
    "uludag.edu.tr",
    "marmara.edu.tr",
    "bilisimvadisi.com.tr",
    "kocaelibilimmerkezi.com",
    "bursabtm.org",
    "tiyatrolar.com.tr",
    "trtspor.com.tr",
    "mackolik.com",
    "tofasspor.com",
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


@dataclass
class WebDocument:
    """Aramadan veya doğrudan çekimden elde edilen gerçek kaynak belgesi."""

    title: str
    url: str
    snippet: str
    page_excerpt: str = ""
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
    """Sayfadaki schema.org/Event JSON-LD bloklarını ayıklar."""
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for elem in node:
                walk(elem)
        elif isinstance(node, dict):
            node_type = node.get("@type", "")
            types = node_type if isinstance(node_type, list) else [node_type]
            if any(
                isinstance(t, str) and "Event" in t
                for t in types
            ):
                loc = node.get("location")
                loc_name = ""
                if isinstance(loc, dict):
                    addr = loc.get("address")
                    addr_txt = ""
                    if isinstance(addr, dict):
                        addr_txt = " ".join(
                            str(addr.get(k, ""))
                            for k in ("addressLocality", "addressRegion", "streetAddress")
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
                        "endDate": str(node.get("endDate", "")).strip(),
                        "location": loc_name,
                        "url": str(node.get("url", "")).strip(),
                        "description": str(node.get("description", ""))[:240].strip(),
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

    return found[:25]


def _extract_clean_text(soup: BeautifulSoup, max_chars: int = 3200) -> str:
    """HTML sayfasından menü/script gürültüsünü temizleyip okunabilir metni döndürür."""
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "header", "footer", "nav"]):
        tag.decompose()
    raw_text = soup.get_text(separator="\n")
    lines = [" ".join(line.split()) for line in raw_text.splitlines()]
    non_empty = [line for line in lines if len(line) >= 3]
    text = "\n".join(non_empty)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:max_chars]


def _fetch_page_details(
    url: str, client: httpx.Client
) -> tuple[str, list[dict[str, Any]]]:
    """Bir web sayfasını çekip özet metnini ve varsa JSON-LD Event kayıtlarını döndürür."""
    parsed = urlparse(url)
    if any(parsed.path.lower().endswith(ext) for ext in _SKIP_EXTENSIONS):
        return "", []
    try:
        resp = client.get(url, follow_redirects=True)
        if resp.status_code >= 400:
            return "", []
        ctype = resp.headers.get("content-type", "").lower()
        if "html" not in ctype and "xml" not in ctype:
            return "", []
        soup = BeautifulSoup(resp.text, "html.parser")
        json_ld = _extract_json_ld_events(soup)
        clean_text = _extract_clean_text(soup)
        return clean_text, json_ld
    except Exception as exc:
        logger.debug("Sayfa çekilemedi (%s): %s", url, exc)
        return "", []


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
    max_results_per_query: int = 8,
    max_pages_to_fetch: int = 5,
) -> list[WebDocument]:
    """Bir küme için ücretsiz web araması + öncelikli sayfa içeriği toplar."""
    docs_by_url: dict[str, WebDocument] = {}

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
            time.sleep(0.8)

    # 3. En yüksek öncelikli sayfaların içeriğini ve JSON-LD bloklarını çek
    ranked_urls = sorted(docs_by_url.keys(), key=_domain_priority)
    urls_to_fetch = ranked_urls[:max_pages_to_fetch]

    if urls_to_fetch:
        with httpx.Client(
            timeout=8.0,
            headers={
                "User-Agent": _USER_AGENT,
                "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
            },
        ) as client:
            for url in urls_to_fetch:
                excerpt, json_ld = _fetch_page_details(url, client)
                if excerpt or json_ld:
                    doc = docs_by_url[url]
                    doc.page_excerpt = excerpt
                    doc.json_ld_events = json_ld or None

    docs = list(docs_by_url.values())
    logger.info(
        "Küme web toplamı: %d benzersiz kaynak (%d sayfa içeriği zenginleştirildi).",
        len(docs),
        sum(1 for d in docs if d.page_excerpt or d.json_ld_events),
    )
    return docs


def format_web_documents_for_llm(docs: list[WebDocument], max_total_chars: int = 24000) -> str:
    """Toplanan web sonuçlarını ve JSON-LD bloklarını Gemini'ye uygun metne çevirir."""
    blocks: list[str] = []
    total_len = 0

    for idx, doc in enumerate(docs, start=1):
        parts = [
            f"### KAYNAK [{idx}]: {doc.title}",
            f"URL: {doc.url}",
        ]
        if doc.snippet:
            parts.append(f"Özet: {doc.snippet}")
        if doc.json_ld_events:
            parts.append(
                "Yapılandırılmış Etkinlik Verisi (JSON-LD):\n"
                + json.dumps(doc.json_ld_events, ensure_ascii=False)
            )
        if doc.page_excerpt:
            parts.append(f"Sayfa İçeriği:\n{doc.page_excerpt[:2400]}")

        block = "\n".join(parts) + "\n"
        if total_len + len(block) > max_total_chars:
            # Sadece kısa özet ve URL'yi sığdır
            short_block = (
                f"### KAYNAK [{idx}]: {doc.title}\n"
                f"URL: {doc.url}\n"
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
