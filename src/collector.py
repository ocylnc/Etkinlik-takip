"""Resmi google-genai SDK ve Google Search Grounding ile etkinlik toplayıcı."""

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

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SearchCluster:
    """Belirli ilgi alanlarına odaklanan arama kümesi tanımı."""

    name: str
    focus: str
    sources: str
    allowed_categories: tuple[str, ...]


SEARCH_CLUSTERS: tuple[SearchCluster, ...] = (
    SearchCluster(
        name="Spor — Fenerbahçe Tüm Branşlar (Kadın & Erkek)",
        focus=(
            "Fenerbahçe SK'nın TÜM spor branşlarındaki (futbol, erkek ve kadın basketbol, "
            "erkek ve kadın voleybol, atletizm, tekerlekli sandalye basketbol, masa tenisi, "
            "yüzme, boks, kürek, yelken vb.) İstanbul Anadolu Yakası (Ülker Stadyumu, "
            "Ülker Spor ve Etkinlik Salonu, Metro Enerji Spor Salonu, Burhan Felek Voleybol Salonu, "
            "Dereağzı Lefter Küçükandonyadis Tesisleri vb.) ile Kocaeli, Bursa ve Sakarya'daki "
            "resmi maçları ve müsabakaları."
        ),
        sources=(
            "fenerbahce.org fikstür sayfası, passo.com.tr, biletix.com, mobilet.com, "
            "tff.org, tbf.org.tr, tvf.org.tr, taf.org.tr, tmtf.gov.tr."
        ),
        allowed_categories=("Spor",),
    ),
    SearchCluster(
        name="Spor — Bölgesel Kulüpler ve Turnuvalar",
        focus=(
            "Kocaelispor, Sakaryaspor ve Bursaspor maçları ile Kocaeli, Bursa, Sakarya ve "
            "İstanbul Anadolu Yakası'nda düzenlenen kadın ve erkek kategorilerindeki basketbol, "
            "voleybol, tenis, atletizm, koşu, masa tenisi, yüzme ve diğer resmi spor turnuvaları."
        ),
        sources=(
            "tff.org, tbf.org.tr, tvf.org.tr, ttf.org.tr, taf.org.tr, passo.com.tr, "
            "biletinial.com, biletix.com, kulüp resmi siteleri ve gençlik spor il müdürlükleri."
        ),
        allowed_categories=("Spor",),
    ),
    SearchCluster(
        name="Tiyatro ve Sahne Sanatları",
        focus=(
            "Kocaeli, Bursa, İstanbul Anadolu Yakası (Kadıköy, Ataşehir, Üsküdar, Maltepe, "
            "Kartal, Pendik, Ümraniye, Bostancı) ve Sakarya'daki tiyatro oyunları, opera, "
            "bale ve sahne gösterileri."
        ),
        sources=(
            "biletinial.com, biletix.com, bubilet.com.tr, mobilet.com, iticket.com.tr, "
            "Devlet Tiyatroları (Bursa DT, İstanbul DT Anadolu Yakası), Kocaeli Şehir Tiyatroları, "
            "İBB Şehir Tiyatroları (Anadolu Yakası sahneleri), Süreyya Operası, DasDas (Ataşehir ve Bursa), "
            "Merinos AKKM, Bursa BAOB Sahne."
        ),
        allowed_categories=("Tiyatro",),
    ),
    SearchCluster(
        name="Konser ve Sinema",
        focus=(
            "Kocaeli, Bursa, İstanbul Anadolu Yakası ve Sakarya'daki canlı müzik konserleri, "
            "senfoni/resital etkinlikleri ile özel sinema gösterimleri, film festivalleri ve "
            "yönetmen söyleşili gösterimler."
        ),
        sources=(
            "biletix.com, biletinial.com, bubilet.com.tr, mobilet.com, passo.com.tr, "
            "biletino.com, iticket.com.tr, Bostancı Gösteri Merkezi, Dorock XL Kadıköy, "
            "IF Performance Hall Ataşehir, Süreyya Operası, Merinos AKKM, Hayal Kahvesi (Kocaeli/Bursa/Sakarya), "
            "Kadıköy Sinematek / Sinema Evi, Başka Sinema."
        ),
        allowed_categories=("Konser", "Sinema"),
    ),
    SearchCluster(
        name="Akademik, İş Hukuku ve Çalışma Ekonomisi",
        focus=(
            "İş hukuku, sosyal güvenlik hukuku, çalışma ekonomisi ve endüstri ilişkileri başta "
            "olmak üzere sempozyum, panel, konferans, kongre ve çalıştaylar."
        ),
        sources=(
            "Kocaeli Üniversitesi, Sakarya Üniversitesi, Bursa Uludağ Üniversitesi, "
            "Marmara Üniversitesi (Göztepe / Recep Tayyip Erdoğan Külliyesi), "
            "Kocaeli Barosu, Bursa Barosu, Sakarya Barosu, İstanbul Barosu (Anadolu Yakası etkinlikleri), "
            "biletino.com ve üniversite etkinlik takvimleri."
        ),
        allowed_categories=("Akademik / İş Hukuku",),
    ),
    SearchCluster(
        name="Teknoloji / 3D Baskı / Drone & Bilim / Kültür-Sanat / Kahve",
        focus=(
            "3D baskı (eklemeli imalat), drone/İHA, robotik, teknoloji ve otomasyon buluşmaları, "
            "hackathon ve atölyeler; ayrıca bilim fuarları, bilim merkezi etkinlikleri, "
            "kültür-sanat sergileri/söyleşileri ve nitelikli kahve festivalleri, tadımları veya atölyeleri."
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
    ),
)

_SYSTEM_INSTRUCTION = """Sen Marmara Bölgesi (Kocaeli, Bursa, İstanbul Anadolu Yakası, Sakarya) için çalışan titiz bir etkinlik araştırma editörüsün.

KESİN DOĞRULUK KURALLARI:
1. Yalnızca Google Arama (google_search) sonuçlarında fiilen doğrulayabildiğin güncel etkinlikleri listele.
2. Her etkinlik için şu 5 bilginin tamamı doğrulanmış olmalıdır:
   - Tarih (YYYY-AA-GG, belirtilen başlangıç ve bitiş tarihleri arasında)
   - Başlangıç saati (SS:DD, 24 saat biçiminde; saati kaynakta yazmıyorsa etkinliği EKLEME)
   - Şehir/bölge (yalnızca: Kocaeli, Bursa, İstanbul Anadolu Yakası, Sakarya)
   - Mekân (salon/stadyum/kampüs adı)
   - Doğrudan kaynak veya bilet URL'si (gerçek, çalışan https:// adresi; asla uydurma URL üretme)
3. Geçmiş tarihli etkinlikleri, iptal edilmiş etkinlikleri, İstanbul Avrupa Yakası etkinliklerini ve uydurma/tahmini kayıtları ASLA ekleme.
4. Emin olmadığın bir etkinlik için tahminde bulunmak yerine onu atla; gerekirse boş liste döndür.
5. Tüm metinler akıcı ve düzgün Türkçe olmalıdır.
"""


def _build_cluster_prompt(
    cluster: SearchCluster,
    start_date: date,
    end_date: date,
) -> str:
    categories_text = ", ".join(cluster.allowed_categories)
    regions_text = ", ".join(TARGET_CITIES)
    return (
        f"Google Arama kullanarak {start_date.isoformat()} ile {end_date.isoformat()} tarihleri "
        f"(her iki tarih dahil) arasında gerçekleşecek güncel etkinlikleri araştır.\n\n"
        f"ARAMA KÜMESİ: {cluster.name}\n"
        f"HEDEF BÖLGELER (yalnızca bunlar): {regions_text}\n"
        f"ODAK KONULAR: {cluster.focus}\n"
        f"ÖNCELİKLİ KAYNAKLAR: {cluster.sources}\n"
        f"KULLANILACAK KATEGORİ DEĞERLERİ: {categories_text}\n\n"
        f"ÇIKTI KURALLARI:\n"
        f"- Tarih kesinlikle {start_date.isoformat()} <= date <= {end_date.isoformat()} aralığında olmalı.\n"
        f"- Saat kesinlikle SS:DD (ör. 19:30, 20:00) biçiminde olmalı; saati netleşmemiş etkinlikleri alma.\n"
        f"- İstanbul etkinliklerinde YALNIZCA Anadolu Yakası (Kadıköy, Ataşehir, Üsküdar, Maltepe, Kartal, Pendik, Ümraniye, Beykoz, Tuzla, Çekmeköy, Sancaktepe, Sultanbeyli, Şile, Adalar) mekânlarını al; Avrupa Yakası mekânlarını kesinlikle alma.\n"
        f"- 'category' alanı yalnızca şu kanonik değerlerden biri olabilir: {', '.join(CANONICAL_CATEGORIES)}.\n"
        f"- 'source_url' mutlaka arama sonuçlarında gördüğün gerçek ve doğrudan etkinlik/bilet/duyuru bağlantısı olmalı.\n"
        f"- Doğrulayabildiğin kadar kapsamlı ve farklı şehirleri kapsayan gerçek etkinlikleri döndür (uydurma olmadan)."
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


def _log_grounding_info(cluster_name: str, response: types.GenerateContentResponse) -> None:
    """Google Search Grounding sorgularını bilgi düzeyinde loglar."""
    try:
        candidates = response.candidates or []
        if not candidates:
            return
        metadata = candidates[0].grounding_metadata
        if not metadata:
            return
        queries = getattr(metadata, "web_search_queries", None) or []
        chunks = getattr(metadata, "grounding_chunks", None) or []
        logger.info(
            "[%s] Google Search sorgu sayısı: %d, kaynak parçası: %d",
            cluster_name,
            len(queries),
            len(chunks),
        )
    except Exception:  # pragma: no cover - savunmacı loglama
        pass


def _query_cluster_once(
    client: genai.Client,
    model: str,
    cluster: SearchCluster,
    start_date: date,
    end_date: date,
) -> list[RawEventItem]:
    """Tek bir arama kümesini Gemini + Google Search Grounding ile sorgular."""
    prompt = _build_cluster_prompt(cluster, start_date, end_date)
    search_tool = types.Tool(google_search=types.GoogleSearch())

    # Birincil yol: Google Search Grounding + Structured JSON Output birlikte
    structured_config = types.GenerateContentConfig(
        system_instruction=_SYSTEM_INSTRUCTION,
        tools=[search_tool],
        response_mime_type="application/json",
        response_schema=EventCollectionResponse,
        temperature=0.1,
    )

    try:
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=structured_config,
        )
        _log_grounding_info(cluster.name, response)

        if response.parsed is not None:
            parsed = response.parsed
            if isinstance(parsed, EventCollectionResponse):
                return list(parsed.events)
            return EventCollectionResponse.model_validate(parsed).events

        if response.text:
            return _extract_json_fallback(response.text).events
        return []

    except genai_errors.ClientError as exc:
        # Bazı model sürümleri search + response_mime_type birleşimini 400 ile reddedebilir;
        # bu durumda search açık tutulup şema isteme metin olarak eklenir.
        if exc.code == 400:
            logger.warning(
                "[%s] Yapılandırılmış JSON + Search 400 döndürdü, metin-JSON yedek yoluna geçiliyor.",
                cluster.name,
            )
            fallback_prompt = (
                prompt
                + "\n\nYANITINI YALNIZCA geçerli bir JSON nesnesi olarak ver. Şema:\n"
                + json.dumps(EventCollectionResponse.model_json_schema(), ensure_ascii=False)
            )
            fallback_config = types.GenerateContentConfig(
                system_instruction=_SYSTEM_INSTRUCTION,
                tools=[search_tool],
                temperature=0.1,
            )
            response = client.models.generate_content(
                model=model,
                contents=fallback_prompt,
                config=fallback_config,
            )
            _log_grounding_info(cluster.name, response)
            if response.text:
                return _extract_json_fallback(response.text).events
            return []
        raise


def collect_events_with_gemini(
    *,
    api_key: str,
    model: str,
    start_date: date,
    end_date: date,
    max_retries: int = 3,
    pause_seconds: float = 1.5,
) -> list[RawEventItem]:
    """Tüm arama kümeleri üzerinden Gemini + Google Search Grounding ile etkinlik toplar."""
    if not api_key:
        raise ValueError(
            "GEMINI_API_KEY tanımlı değil. Lütfen .env dosyasını veya ortam değişkenini ayarlayın "
            "(çevrimdışı test için --sample-data bayrağını kullanabilirsiniz)."
        )

    client = genai.Client(api_key=api_key)
    all_raw_events: list[RawEventItem] = []

    for idx, cluster in enumerate(SEARCH_CLUSTERS):
        logger.info(
            "Küme (%d/%d) taranıyor: %s",
            idx + 1,
            len(SEARCH_CLUSTERS),
            cluster.name,
        )
        cluster_events: list[RawEventItem] = []

        for attempt in range(1, max_retries + 1):
            try:
                cluster_events = _query_cluster_once(
                    client=client,
                    model=model,
                    cluster=cluster,
                    start_date=start_date,
                    end_date=end_date,
                )
                break
            except (genai_errors.APIError, json.JSONDecodeError, ValueError) as exc:
                if attempt == max_retries:
                    logger.error(
                        "[%s] %d denemede başarısız oldu, atlanıyor: %s",
                        cluster.name,
                        max_retries,
                        exc,
                    )
                else:
                    wait = pause_seconds * (2 ** (attempt - 1))
                    logger.warning(
                        "[%s] Deneme %d/%d hata verdi (%s). %.1f sn bekleniyor...",
                        cluster.name,
                        attempt,
                        max_retries,
                        exc,
                        wait,
                    )
                    time.sleep(wait)

        logger.info("[%s] %d ham etkinlik döndü.", cluster.name, len(cluster_events))
        all_raw_events.extend(cluster_events)

        if idx < len(SEARCH_CLUSTERS) - 1 and pause_seconds > 0:
            time.sleep(pause_seconds)

    logger.info("Toplam %d ham etkinlik toplandı.", len(all_raw_events))
    return all_raw_events
