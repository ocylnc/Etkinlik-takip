"""Etkinlik toplayıcı: Ücretsiz web araması (ddgs + sayfa/JSON-LD) + Free Tier Gemini JSON çıkarımı.

Varsayılan mod (`use_gemini_search=False`) Google AI Studio Ücretsiz Katmanında
(faturalandırma/kart bağlamadan) çalışır:
  1. `web_collector.py` ile ücretsiz arama motorlarından (`ddgs`) ve kamuya açık
     etkinlik/fikstür sayfalarından gerçek güncel veriler ve URL'ler toplanır.
  2. Toplanan ham kaynaklar `google_search` aracı KAPALI şekilde Free Tier Gemini
     (`gemini-3.5-flash-lite`) modeline verilerek yapılandırılmış JSON'a dönüştürülür.

İsteğe bağlı olarak (`USE_GEMINI_SEARCH=true` veya `--use-gemini-search`) ücretli
katmandaki yerleşik Google Search Grounding modu da kullanılabilir.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import date

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from src.config import CANONICAL_CATEGORIES, TARGET_CITIES
from src.models import EventCollectionResponse, RawEventItem
from src.web_collector import (
    build_month_year_phrase,
    format_web_documents_for_llm,
    gather_cluster_web_context,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SearchCluster:
    """Belirli ilgi alanlarına odaklanan arama kümesi tanımı."""

    name: str
    focus: str
    sources: str
    allowed_categories: tuple[str, ...]
    query_templates: tuple[str, ...]
    seed_urls: tuple[str, ...] = ()
    allow_away_matches: bool = False


SEARCH_CLUSTERS: tuple[SearchCluster, ...] = (
    SearchCluster(
        name="Spor — Fenerbahçe Tüm Branşlar (Kadın & Erkek)",
        focus=(
            "Fenerbahçe SK'nın TÜM spor branşlarındaki (futbol, erkek ve kadın basketbol, "
            "erkek ve kadın voleybol, atletizm, tekerlekli sandalye basketbol, masa tenisi, "
            "yüzme, boks, kürek, yelken vb.) ev sahibi (İstanbul Anadolu Yakası: Ülker Stadyumu, "
            "Ülker Spor ve Etkinlik Salonu, Metro Enerji Spor Salonu, Burhan Felek, Dereağzı vb.) "
            "ve deplasman resmi maçları ile müsabakaları."
        ),
        sources=(
            "fenerbahce.org fikstür sayfası, passo.com.tr, biletix.com, mobilet.com, "
            "tff.org, tbf.org.tr, tvf.org.tr, taf.org.tr, trtspor.com.tr."
        ),
        allowed_categories=("Spor",),
        query_templates=(
            "Fenerbahçe maç takvimi fikstür {month_year} futbol basketbol voleybol",
            "site:fenerbahce.org fikstür {month_year}",
            "Fenerbahçe Beko Fenerbahçe Medicana tekerlekli sandalye basketbol maçları {month_year}",
        ),
        seed_urls=(
            "https://www.fenerbahce.org/branslar/basketbolerkek/fikstur",
            "https://www.fenerbahce.org/branslar/basketbolkadin/fikstur",
            "https://www.fenerbahce.org/branslar/voleybolkadin/fikstur",
            "https://www.fenerbahce.org/branslar/voleybolerkek/fikstur",
        ),
        allow_away_matches=True,
    ),
    SearchCluster(
        name="Spor — Bölgesel Kulüpler ve Turnuvalar",
        focus=(
            "Kocaelispor, Sakaryaspor ve Bursaspor maçları (ev sahibi ve deplasman) ile "
            "Kocaeli, Bursa (Tofaş vb.), Sakarya ve İstanbul Anadolu Yakası'nda düzenlenen "
            "kadın ve erkek kategorilerindeki basketbol, voleybol, tenis, atletizm, koşu ve "
            "diğer resmi spor turnuvaları."
        ),
        sources=(
            "tff.org, tbf.org.tr, tvf.org.tr, ttf.org.tr, taf.org.tr, passo.com.tr, "
            "biletinial.com, biletix.com, kulüp resmi siteleri ve federasyon fikstürleri."
        ),
        allowed_categories=("Spor",),
        query_templates=(
            "Kocaelispor Sakaryaspor Bursaspor fikstür maç programı {month_year}",
            "Bursa Tofaş basketbol voleybol Kocaeli maç takvimi {month_year}",
            "Türkiye Tenis Federasyonu TVF TBF TAF turnuva takvimi İstanbul Kocaeli Bursa {month_year}",
        ),
        allow_away_matches=True,
    ),
    SearchCluster(
        name="Tiyatro ve Sahne Sanatları",
        focus=(
            "Kocaeli, Bursa, İstanbul Anadolu Yakası (Kadıköy, Ataşehir, Üsküdar, Maltepe, "
            "Kartal, Pendik, Ümraniye, Bostancı) ve Sakarya'daki tiyatro oyunları, müzikaller, "
            "opera, bale ve sahne gösterileri."
        ),
        sources=(
            "biletinial.com, biletix.com, bubilet.com.tr, mobilet.com, iticket.com.tr, "
            "Devlet Tiyatroları (Bursa DT, İstanbul DT Anadolu Yakası), Kocaeli Şehir Tiyatroları, "
            "İBB Şehir Tiyatroları (Anadolu Yakası sahneleri), Süreyya Operası, DasDas (Ataşehir ve Bursa), "
            "Merinos AKKM, Bursa BAOB Sahne, Sakarya Kale Sahne."
        ),
        allowed_categories=("Tiyatro",),
        query_templates=(
            "Kocaeli Şehir Tiyatroları SDKM Gebze Osman Hamdi Bey oyun takvimi {month_year} biletinial",
            "Devlet Tiyatroları Kocaeli turne Bursa Devlet Tiyatrosu İstanbul Devlet Tiyatrosu {month_year} biletinial",
            "Kadıköy Ataşehir DasDas Süreyya Operası Bursa BAOB Merinos Sakarya tiyatro {month_year} bubilet biletinial",
        ),
        seed_urls=(
            "https://biletinial.com/tr-tr/mekan/kocaeli-buyuksehir-belediyesi-sehir-tiyatrolari",
            "https://biletinial.com/tr-tr/mekan/kocaeli-suleyman-demirel-kultur-merkezi",
            "https://biletinial.com/tr-tr/mekan/gebze-osman-hamdi-bey-kultur-merkezi",
            "https://biletinial.com/tr-tr/tiyatro/kocaeli",
            "https://biletinial.com/tr-tr/tiyatro/bursa",
            "https://biletinial.com/tr-tr/tiyatro/sakarya",
            "https://biletinial.com/tr-tr/tiyatro/istanbul-anadolu",
            "https://sureyyaoperasi.kadikoy.bel.tr/",
            "https://www.dasdas.com.tr/",
        ),
    ),
    SearchCluster(
        name="Konser ve Sinema",
        focus=(
            "Kocaeli, Bursa, İstanbul Anadolu Yakası ve Sakarya'daki canlı müzik konserleri, "
            "senfoni/resital etkinlikleri ile özel sinema gösterimleri, film festivalleri ve "
            "sinema buluşmaları."
        ),
        sources=(
            "biletix.com, biletinial.com, bubilet.com.tr, mobilet.com, passo.com.tr, "
            "biletino.com, iticket.com.tr, Bostancı Gösteri Merkezi, Dorock XL Kadıköy, "
            "JJ Arena / IF Performance Hall Ataşehir, Süreyya Operası, Merinos AKKM, "
            "Kocaeli Kongre Merkezi, Kadıköy Sinematek / Sinema Evi, Başka Sinema."
        ),
        allowed_categories=("Konser", "Sinema"),
        query_templates=(
            "Kocaeli Bursa Sakarya konser takvimi {month_year} bubilet biletix biletinial",
            "Kadıköy Ataşehir Bostancı konser {month_year} bubilet biletix",
            "Kadıköy Sinematek Sinema Evi Başka Sinema özel gösterim film festivali {month_year}",
        ),
        seed_urls=(
            "https://biletinial.com/tr-tr/mekan/kocaeli-kongre-merkezi",
            "https://biletinial.com/tr-tr/muzik/kocaeli",
            "https://biletinial.com/tr-tr/muzik/bursa",
            "https://biletinial.com/tr-tr/muzik/sakarya",
            "https://biletinial.com/tr-tr/muzik/istanbul-anadolu",
            "https://sinematek.kadikoy.bel.tr/",
        ),
    ),
    SearchCluster(
        name="Akademik, İş Hukuku ve Çalışma Ekonomisi",
        focus=(
            "İş hukuku, çalışma ekonomisi, insan kaynakları ve üniversite/baro bünyesindeki "
            "sempozyum, panel, konferans, kongre, zirve ve çalıştaylar."
        ),
        sources=(
            "Kocaeli Üniversitesi, Sakarya Üniversitesi, Bursa Uludağ Üniversitesi, "
            "Marmara Üniversitesi (Göztepe / Maltepe / Pendik / Recep Tayyip Erdoğan Külliyesi), "
            "Kocaeli Barosu, Bursa Barosu, Sakarya Barosu, İstanbul Barosu (Anadolu Yakası), "
            "biletino.com ve üniversite etkinlik duyuruları."
        ),
        allowed_categories=("Akademik / İş Hukuku",),
        query_templates=(
            "iş hukuku çalışma ekonomisi sempozyum panel konferans {month_year} Kocaeli Bursa Sakarya İstanbul",
            "Kocaeli Üniversitesi Sakarya Üniversitesi Bursa Uludağ Üniversitesi Marmara Üniversitesi sempozyum etkinlik {month_year}",
            "Kocaeli Barosu Bursa Barosu Sakarya Barosu panel seminer konferans {month_year}",
        ),
    ),
    SearchCluster(
        name="Teknoloji / 3D Baskı / Drone & Bilim / Kültür-Sanat / Kahve",
        focus=(
            "3D baskı (eklemeli imalat), drone/İHA, robotik, teknoloji ve otomasyon buluşmaları, "
            "hackathon ve atölyeler; ayrıca bilim fuarları, bilim merkezi atölyeleri, "
            "kültür-sanat sergileri/söyleşileri ve nitelikli kahve festivalleri, konserleri veya tadımları."
        ),
        sources=(
            "biletino.com, biletix.com, biletinial.com, mobilet.com, Bilişim Vadisi (Gebze), "
            "Kocaeli Bilim Merkezi, Bursa Bilim ve Teknoloji Merkezi (BTM), "
            "Kocaeli / Bursa / Nilüfer / Sakarya / Kadıköy / Ataşehir / Üsküdar belediyelerinin "
            "kültür-sanat duyuruları, bölge teknoparkları ve kahve toplulukları."
        ),
        allowed_categories=(
            "Teknoloji / 3D Baskı / Drone",
            "Bilim / Kültür-Sanat / Kahve",
        ),
        query_templates=(
            "3D baskı drone robotik teknoloji otomasyon etkinlik Bilişim Vadisi Kocaeli Bursa İstanbul {month_year}",
            "Kocaeli Bilim Merkezi Bursa Bilim ve Teknoloji Merkezi etkinlik atölye {month_year}",
            "nitelikli kahve festivali tadım kültür sanat sergisi Kocaeli Bursa Kadıköy Ataşehir {month_year}",
        ),
        seed_urls=(
            "https://kultursanat.kocaeli.bel.tr/",
            "https://www.biletino.com/tr/e/kocaeli/",
            "https://www.biletino.com/tr/e/bursa/",
        ),
    ),
)

_FREE_EXTRACTION_SYSTEM_INSTRUCTION = """Sen Marmara Bölgesi (Kocaeli, Bursa, İstanbul Anadolu Yakası, Sakarya) için çalışan titiz bir etkinlik veri çıkarım editörüsün.

KESİN DOĞRULUK VE KAPSAM KURALLARI:
1. YALNIZCA sana verilen web arama sonuçları, sayfa içi etkinlik kartları, sayfa içerikleri ve JSON-LD bloklarında AÇIKÇA yer alan gerçek etkinlikleri çıkar.
2. Verilen tarih aralığına uyan TÜM etkinlikleri eksiksiz çıkar (sadece birkaç örnek seçip durma).
3. Kendi hafızandan etkinlik veya URL UYDURMA. Kaynaklarda geçmeyen hiçbir etkinliği ekleme.
4. Her etkinlik için:
   - `date`: Kesinlikle `YYYY-AA-GG` biçiminde ve verilen tarih aralığında olmalı. Kartta yıl yazmıyorsa (ör. '19 Aralık'), verilen tarama penceresinin yılına göre doğru `YYYY-AA-GG` tarihini yaz.
   - `time`: Kaynakta saat varsa `SS:DD` (ör. `20:00`) veya saat aralığı (`19:00-22:00`); tam gün/çok günlük etkinlikse `Gün boyu`; bilet listeleme kartında kesin tarih + mekân + doğrudan bilet linki var ancak saat yazmıyorsa `Bilet sayfasında` yaz (saat uydurma).
   - `city`: Yalnızca `Kocaeli`, `Bursa`, `İstanbul Anadolu Yakası`, `Sakarya` veya takip edilen kulüplerin (Fenerbahçe, Kocaelispor, Sakaryaspor, Bursaspor) deplasman maçları için `Deplasman`.
   - `venue`: Salon, stadyum, kampüs veya ilçe bilgisi.
   - `source_url`: ÖNCELİKLE `Sayfa İçi Etkinlik Kartları` bölümündeki etkinliğe ait DOĞRUDAN tekil bilet/etkinlik URL'sini (veya JSON-LD içindeki `url` değerini) kullan! Tekil URL yoksa ilgili `KAYNAK [n]` bloğunun `Sayfa URL` adresini kullan.
   - `summary`: Kısa, akıcı Türkçe açıklama (1-2 cümle; varsa bilet başlangıç fiyatı veya branş/yayın bilgisini ekle).
5. İstanbul etkinliklerinde (takip edilen spor kulübü deplasmanı hariç) YALNIZCA Anadolu Yakası mekânlarını al; Avrupa Yakası kültür-sanat etkinliklerini kesinlikle ekleme.
6. Geçmiş tarihli veya verilen tarih aralığı dışındaki (ör. gelecek ay/yıl) etkinlikleri kesinlikle ekleme.
"""

_RESEARCH_SYSTEM_INSTRUCTION = """Sen Marmara Bölgesi (Kocaeli, Bursa, İstanbul Anadolu Yakası, Sakarya) için çalışan titiz bir etkinlik araştırma editörüsün.

GÖREVİN:
- Google Arama aracını aktif ve çoklu sorgularla kullanarak belirtilen tarih aralığındaki GERÇEK ve GÜNCEL etkinlikleri kapsamlı şekilde bul.
- Her etkinlik için mutlaka şu bilgileri madde madde yaz:
  1. Etkinlik adı (spor için branş ve kadın/erkek kategorisiyle)
  2. Kesin tarih (YYYY-AA-GG)
  3. Başlangıç saati (ör. 20:00, 19:00-22:00 veya tam gün etkinliklerde 'Gün boyu')
  4. Şehir/bölge (Kocaeli, Bursa, İstanbul Anadolu Yakası, Sakarya; yalnızca takip edilen takımların deplasman maçlarında 'Deplasman')
  5. Mekân / salon / stadyum / kampüs
  6. Kısa açıklama (1-2 cümle)
  7. Kaynak adı ve varsa doğrudan URL
- Geçmiş tarihli etkinlikleri, uydurma/tahmini kayıtları ve İstanbul Avrupa Yakası kültür-sanat etkinliklerini kesinlikle yazma.
"""

_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-3-flash-preview",
)


def _extract_json_fallback(text: str) -> EventCollectionResponse:
    """Model ham metin döndürdüğünde JSON bloğunu güvenle ayrıştırır."""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        brace_start = cleaned.find("{")
        brace_end = cleaned.rfind("}")
        if brace_start != -1 and brace_end > brace_start:
            cleaned = cleaned[brace_start : brace_end + 1]
    data = json.loads(cleaned)
    return EventCollectionResponse.model_validate(data)


def _parse_structured_response(response: types.GenerateContentResponse) -> list[RawEventItem]:
    if response.parsed is not None:
        parsed = response.parsed
        if isinstance(parsed, EventCollectionResponse):
            return list(parsed.events)
        return EventCollectionResponse.model_validate(parsed).events
    if response.text:
        return _extract_json_fallback(response.text).events
    return []


def _query_cluster_free_web(
    client: genai.Client,
    model: str,
    cluster: SearchCluster,
    start_date: date,
    end_date: date,
) -> list[RawEventItem]:
    """Ücretsiz mod: ddgs + doğrudan sayfa çekimi -> Free Tier Gemini (araçsız JSON çıkarımı)."""
    month_year = build_month_year_phrase(start_date, end_date)
    queries = tuple(tmpl.format(month_year=month_year) for tmpl in cluster.query_templates)

    docs = gather_cluster_web_context(
        queries=queries,
        seed_urls=cluster.seed_urls,
        max_results_per_query=8,
        max_pages_to_fetch=14,
    )
    if not docs:
        logger.warning("[%s] Ücretsiz web aramasından hiç kaynak dönmedi.", cluster.name)
        return []

    web_context = format_web_documents_for_llm(docs)
    categories_text = ", ".join(cluster.allowed_categories)
    regions_text = ", ".join(TARGET_CITIES)
    away_note = (
        "Fenerbahçe, Kocaelispor, Sakaryaspor ve Bursaspor deplasman maçları için city='Deplasman' kullanabilirsin."
        if cluster.allow_away_matches
        else "İstanbul için yalnızca Anadolu Yakası mekânlarını al."
    )

    prompt = (
        f"Aşağıdaki gerçek web arama sonuçları ve kaynak sayfalarından "
        f"{start_date.isoformat()} ile {end_date.isoformat()} (dahil) tarihleri arasındaki "
        f"doğrulanabilir etkinlikleri çıkar.\n\n"
        f"ARAMA KÜMESİ: {cluster.name}\n"
        f"ODAK: {cluster.focus}\n"
        f"HEDEF BÖLGELER: {regions_text}. {away_note}\n"
        f"KULLANILACAK KATEGORİLER: {categories_text} (kanonik liste: {', '.join(CANONICAL_CATEGORIES)})\n\n"
        f"TOPLANAN WEB KAYNAKLARI:\n{web_context}"
    )

    config = types.GenerateContentConfig(
        system_instruction=_FREE_EXTRACTION_SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=EventCollectionResponse,
        temperature=0.0,
    )

    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=config,
    )
    events = _parse_structured_response(response)

    # Etkinlikte eksik/geçersiz URL kaldıysa yalnızca toplanan gerçek kaynaklardan eşleştir
    if events and docs:
        fallback_url = docs[0].url
        for ev in events:
            if not ev.source_url.strip().startswith(("http://", "https://")):
                matched_url = fallback_url
                src_lower = ev.source_name.lower()
                for doc in docs:
                    if src_lower and (src_lower in doc.title.lower() or src_lower in doc.url.lower()):
                        matched_url = doc.url
                        break
                ev.source_url = matched_url

    return events


def _extract_grounding_sources(
    response: types.GenerateContentResponse,
) -> tuple[list[tuple[int, str, str]], str]:
    """grounding_metadata içinden gerçek web URL'lerini ve metin içi [n] atıflarını çıkarır."""
    text = (response.text or "").strip()
    sources: list[tuple[int, str, str]] = []

    candidates = response.candidates or []
    if not candidates:
        return sources, text

    metadata = candidates[0].grounding_metadata
    if not metadata:
        return sources, text

    queries = getattr(metadata, "web_search_queries", None) or []
    chunks = getattr(metadata, "grounding_chunks", None) or []

    for idx, chunk in enumerate(chunks, start=1):
        web = getattr(chunk, "web", None)
        if not web:
            continue
        uri = (getattr(web, "uri", None) or "").strip()
        title = (getattr(web, "title", None) or "").strip()
        if uri.startswith(("http://", "https://")):
            sources.append((idx, title or f"Kaynak {idx}", uri))

    logger.info(
        "Google Search Grounding -> sorgu: %d, kaynak URL: %d",
        len(queries),
        len(sources),
    )
    return sources, text


def _query_cluster_gemini_search(
    client: genai.Client,
    model: str,
    cluster: SearchCluster,
    start_date: date,
    end_date: date,
) -> list[RawEventItem]:
    """İsteğe bağlı ücretli katman modu: iki aşamalı Gemini Google Search Grounding."""
    regions_text = ", ".join(TARGET_CITIES)
    research_prompt = (
        f"Google Arama kullanarak {start_date.isoformat()} ile {end_date.isoformat()} tarihleri "
        f"arasındaki tüm güncel etkinlikleri araştır.\n"
        f"ARAMA KÜMESİ: {cluster.name}\n"
        f"HEDEF BÖLGELER: {regions_text}\n"
        f"ODAK: {cluster.focus}\n"
        f"KAYNAKLAR: {cluster.sources}"
    )

    research_resp = client.models.generate_content(
        model=model,
        contents=research_prompt,
        config=types.GenerateContentConfig(
            system_instruction=_RESEARCH_SYSTEM_INSTRUCTION,
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.2,
        ),
    )
    sources, research_text = _extract_grounding_sources(research_resp)
    if not research_text:
        return []

    sources_block = "\n".join(f"[{idx}] {title} -> {uri}" for idx, title, uri in sources)
    struct_prompt = (
        f"{start_date.isoformat()} – {end_date.isoformat()} aralığı için aşağıdaki notları JSON'a çevir.\n"
        f"KATEGORİLER: {', '.join(cluster.allowed_categories)}\n"
        f"DOĞRULANMIŞ KAYNAKLAR:\n{sources_block}\n\n"
        f"NOTLAR:\n{research_text}"
    )
    struct_resp = client.models.generate_content(
        model=model,
        contents=struct_prompt,
        config=types.GenerateContentConfig(
            system_instruction=_FREE_EXTRACTION_SYSTEM_INSTRUCTION,
            response_mime_type="application/json",
            response_schema=EventCollectionResponse,
            temperature=0.0,
        ),
    )
    return _parse_structured_response(struct_resp)


def collect_events_with_gemini(
    *,
    api_key: str,
    model: str,
    start_date: date,
    end_date: date,
    use_gemini_search: bool = False,
    max_retries: int = 3,
    pause_seconds: float = 4.5,
) -> list[RawEventItem]:
    """Tüm arama kümeleri üzerinden etkinlik toplar (varsayılan: 100% ücretsiz Free Tier modu)."""
    if not api_key:
        raise ValueError(
            "GEMINI_API_KEY tanımlı değil. Lütfen .env dosyasını veya GitHub Secret'ı ayarlayın "
            "(çevrimdışı test için --sample-data bayrağını kullanabilirsiniz)."
        )

    client = genai.Client(api_key=api_key)
    all_raw_events: list[RawEventItem] = []
    failed_clusters = 0
    last_error: Exception | None = None
    active_model = model
    tried_models: set[str] = {active_model}
    mode_label = "Gemini Google Search" if use_gemini_search else "Ücretsiz Web + Free Tier Gemini"

    logger.info("Toplama modu: %s | Model: %s", mode_label, active_model)

    for idx, cluster in enumerate(SEARCH_CLUSTERS):
        logger.info(
            "Küme (%d/%d) taranıyor [%s]: %s",
            idx + 1,
            len(SEARCH_CLUSTERS),
            active_model,
            cluster.name,
        )
        cluster_events: list[RawEventItem] = []
        cluster_succeeded = False

        for attempt in range(1, max_retries + 1):
            try:
                if use_gemini_search:
                    cluster_events = _query_cluster_gemini_search(
                        client=client,
                        model=active_model,
                        cluster=cluster,
                        start_date=start_date,
                        end_date=end_date,
                    )
                else:
                    cluster_events = _query_cluster_free_web(
                        client=client,
                        model=active_model,
                        cluster=cluster,
                        start_date=start_date,
                        end_date=end_date,
                    )
                cluster_succeeded = True
                break
            except genai_errors.ClientError as exc:
                last_error = exc
                if exc.code == 404:
                    next_model = next(
                        (m for m in _FALLBACK_MODELS if m not in tried_models), None
                    )
                    if next_model:
                        logger.warning(
                            "[%s] Model '%s' bulunamadı (404), yedek modele geçiliyor: %s",
                            cluster.name,
                            active_model,
                            next_model,
                        )
                        active_model = next_model
                        tried_models.add(active_model)
                        continue
                    logger.error(
                        "[%s] Model 404 hatası verdi ve kullanılabilir yedek model kalmadı: %s",
                        cluster.name,
                        exc,
                    )
                    break

                # 429 RPM limitinde biraz daha uzun bekle (12s -> 24s)
                if attempt == max_retries:
                    logger.error(
                        "[%s] %d denemede başarısız oldu, atlanıyor: %s",
                        cluster.name,
                        max_retries,
                        exc,
                    )
                else:
                    wait = (12.0 if exc.code == 429 else pause_seconds) * attempt
                    logger.warning(
                        "[%s] Deneme %d/%d hata verdi (HTTP %s). %.1f sn bekleniyor...",
                        cluster.name,
                        attempt,
                        max_retries,
                        exc.code,
                        wait,
                    )
                    time.sleep(wait)
            except (genai_errors.APIError, json.JSONDecodeError, ValueError) as exc:
                last_error = exc
                if attempt == max_retries:
                    logger.error(
                        "[%s] %d denemede başarısız oldu, atlanıyor: %s",
                        cluster.name,
                        max_retries,
                        exc,
                    )
                else:
                    wait = pause_seconds * attempt
                    logger.warning(
                        "[%s] Deneme %d/%d hata verdi (%s). %.1f sn bekleniyor...",
                        cluster.name,
                        attempt,
                        max_retries,
                        exc,
                        wait,
                    )
                    time.sleep(wait)

        if not cluster_succeeded:
            failed_clusters += 1

        logger.info("[%s] %d ham etkinlik döndü.", cluster.name, len(cluster_events))
        all_raw_events.extend(cluster_events)

        if idx < len(SEARCH_CLUSTERS) - 1 and pause_seconds > 0:
            time.sleep(pause_seconds)

    if failed_clusters == len(SEARCH_CLUSTERS):
        raise RuntimeError(
            f"Tüm Gemini arama kümeleri ({failed_clusters}/{len(SEARCH_CLUSTERS)}) başarısız oldu. "
            f"Son hata: {last_error}"
        )

    logger.info(
        "Toplam %d ham etkinlik toplandı (başarılı küme: %d/%d, model: %s).",
        len(all_raw_events),
        len(SEARCH_CLUSTERS) - failed_clusters,
        len(SEARCH_CLUSTERS),
        active_model,
    )
    return all_raw_events
