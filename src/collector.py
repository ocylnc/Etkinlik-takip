"""Resmi google-genai SDK ve iki aşamalı Google Search Grounding etkinlik toplayıcısı.

Aşama 1: Yalnızca `google_search` aracı ile (JSON kısıtı olmadan) serbest ve kapsamlı web araması
         yapılır; böylece Gemini tam arama kapasitesini kullanır ve `grounding_chunks` URL'leri korunur.
Aşama 2: Aşama 1'in ham araştırma metni ve `grounding_metadata` içinden çıkarılan gerçek kaynak URL'leri,
         araçsız bir ikinci çağrıda `response_mime_type="application/json"` + Pydantic şemasıyla
         yapılandırılmış JSON'a dönüştürülür.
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

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SearchCluster:
    """Belirli ilgi alanlarına odaklanan arama kümesi tanımı."""

    name: str
    focus: str
    sources: str
    allowed_categories: tuple[str, ...]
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
    ),
)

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
- Sadece arama sonuçlarında doğruladığın gerçek etkinlikleri listele; ancak doğrulayabildiğin tüm güncel etkinlikleri eksiksiz derle.
"""

_STRUCTURING_SYSTEM_INSTRUCTION = """Sen bir veri yapılandırma asistanısın.
Sana verilen Google Arama destekli araştırma metnindeki ve doğrulanmış kaynak bağlantılarındaki etkinlikleri eksiksiz biçimde istenen JSON şemasına dönüştür.

KURALLAR:
1. Yalnızca araştırma metninde yer alan etkinlikleri dönüştür; yeni veya uydurma etkinlik EKLEME.
2. Her etkinlik için `date` mutlaka `YYYY-AA-GG` formatında olsun. Bir etkinlik birden fazla kesin tarihte yapılıyorsa (ör. 3, 4 ve 8 Aralık), her tarih için ayrı kayıt oluşturabilirsin.
3. `time` alanı `SS:DD` (ör. `20:00`), saat aralığı (`19:00-22:00`) veya tam gün/çok günlük etkinlikler için `Gün boyu` olabilir.
4. `source_url` alanına ÖNCELİKLE araştırma metninde geçen gerçek `https://` adresini veya verilen `DOĞRULANMIŞ KAYNAK BAĞLANTILARI` listesindeki o etkinlikle en ilgili gerçek URL'yi yaz. Asla sahte/örnek URL uydurma.
5. `city` yalnızca şu 5 değerden biri olabilir: `Kocaeli`, `Bursa`, `İstanbul Anadolu Yakası`, `Sakarya`, `Deplasman`.
6. `category` yalnızca izin verilen 7 kanonik kategoriden biri olabilir.
"""


def _build_research_prompt(
    cluster: SearchCluster,
    start_date: date,
    end_date: date,
) -> str:
    regions_text = ", ".join(TARGET_CITIES)
    away_note = (
        "- Fenerbahçe, Kocaelispor, Sakaryaspor ve Bursaspor'un deplasman maçlarını da ekle (bölge olarak 'Deplasman' yaz).\n"
        if cluster.allow_away_matches
        else "- İstanbul etkinliklerinde YALNIZCA Anadolu Yakası (Kadıköy, Ataşehir, Üsküdar, Maltepe, Kartal, Pendik, Ümraniye, Beykoz, Tuzla, Bostancı) mekânlarını al; Avrupa Yakası etkinliklerini alma.\n"
    )
    return (
        f"Google Arama kullanarak {start_date.isoformat()} ile {end_date.isoformat()} tarihleri "
        f"(her iki tarih dahil) arasında gerçekleşecek TÜM güncel ve doğrulanabilir etkinlikleri araştır.\n\n"
        f"ARAMA KÜMESİ: {cluster.name}\n"
        f"HEDEF BÖLGELER: {regions_text}\n"
        f"ODAK KONULAR: {cluster.focus}\n"
        f"ÖNCELİKLİ KAYNAKLAR: {cluster.sources}\n\n"
        f"ARAMA VE LİSTELEME NOTLARI:\n"
        f"- Tarih kesinlikle {start_date.isoformat()} ile {end_date.isoformat()} arasında olmalı.\n"
        f"{away_note}"
        f"- Farklı şehirleri ve kaynakları tarayarak mümkün olduğunca kapsamlı, eksiksiz bir Türkçe liste çıkar.\n"
        f"- Her maddede Tarih (YYYY-AA-GG), Saat, Bölge, Mekân, Etkinlik Adı, Kısa Detay ve Kaynak adını açıkça belirt."
    )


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

    # Grounding destek eşleşmelerini metne [1][2] şeklinde ekleyerek Aşama 2'ye kesin URL bağlantısı sağla
    supports = getattr(metadata, "grounding_supports", None) or []
    if text and supports and sources:
        valid_indices = {s[0] for s in sources}
        # Byte offset yerine karakter uzunluğu güvenliği için UTF-8 baytları üzerinde ters sırayla ekle
        text_bytes = text.encode("utf-8")
        insertions: list[tuple[int, str]] = []
        for sup in supports:
            seg = getattr(sup, "segment", None)
            chunk_indices = getattr(sup, "grounding_chunk_indices", None) or []
            if not seg or not chunk_indices:
                continue
            end_idx = getattr(seg, "end_index", None)
            if end_idx is None or end_idx < 0 or end_idx > len(text_bytes):
                continue
            refs = [
                f"[{ci + 1}]" for ci in chunk_indices if (ci + 1) in valid_indices
            ]
            if refs:
                insertions.append((end_idx, " " + "".join(refs)))

        if insertions:
            for pos, marker in sorted(insertions, key=lambda x: x[0], reverse=True):
                text_bytes = text_bytes[:pos] + marker.encode("utf-8") + text_bytes[pos:]
            try:
                text = text_bytes.decode("utf-8")
            except UnicodeDecodeError:
                pass

    logger.info(
        "Google Search Grounding -> sorgu: %d, kaynak URL: %d, metin uzunluğu: %d karakter",
        len(queries),
        len(sources),
        len(text),
    )
    return sources, text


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


def _query_cluster_two_step(
    client: genai.Client,
    model: str,
    cluster: SearchCluster,
    start_date: date,
    end_date: date,
) -> list[RawEventItem]:
    """İki aşamalı tarama: (1) saf Google Search araştırma -> (2) yapılandırılmış JSON."""
    # --- AŞAMA 1: Saf Google Search Grounding (response_mime_type OLMADAN) ---
    research_prompt = _build_research_prompt(cluster, start_date, end_date)
    research_config = types.GenerateContentConfig(
        system_instruction=_RESEARCH_SYSTEM_INSTRUCTION,
        tools=[types.Tool(google_search=types.GoogleSearch())],
        temperature=0.2,
    )

    research_resp = client.models.generate_content(
        model=model,
        contents=research_prompt,
        config=research_config,
    )
    sources, annotated_text = _extract_grounding_sources(research_resp)

    if not annotated_text:
        logger.warning("[%s] Aşama 1 boş metin döndürdü.", cluster.name)
        return []

    # --- AŞAMA 2: Yapılandırılmış JSON dönüşümü (araç OLMADAN, gerçek URL listesiyle) ---
    sources_block = (
        "\n".join(f"[{idx}] {title} -> {uri}" for idx, title, uri in sources)
        if sources
        else "(Grounding metadata kaynak listesi boş; metin içindeki gerçek URL'leri kullan.)"
    )
    categories_text = ", ".join(cluster.allowed_categories)
    structuring_prompt = (
        f"Aşağıdaki Google Arama araştırma notlarını {start_date.isoformat()} ile {end_date.isoformat()} "
        f"tarihleri arasındaki etkinlikler için yapılandırılmış JSON'a dönüştür.\n\n"
        f"İZİN VERİLEN KATEGORİLER: {categories_text} (tüm kanonik liste: {', '.join(CANONICAL_CATEGORIES)})\n\n"
        f"DOĞRULANMIŞ KAYNAK BAĞLANTILARI (metindeki [1], [2] numaraları bunlara karşılık gelir):\n"
        f"{sources_block}\n\n"
        f"ARAŞTIRMA NOTLARI:\n"
        f"{annotated_text}"
    )

    structuring_config = types.GenerateContentConfig(
        system_instruction=_STRUCTURING_SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=EventCollectionResponse,
        temperature=0.0,
    )

    struct_resp = client.models.generate_content(
        model=model,
        contents=structuring_prompt,
        config=structuring_config,
    )

    events: list[RawEventItem] = []
    if struct_resp.parsed is not None:
        parsed = struct_resp.parsed
        if isinstance(parsed, EventCollectionResponse):
            events = list(parsed.events)
        else:
            events = EventCollectionResponse.model_validate(parsed).events
    elif struct_resp.text:
        events = _extract_json_fallback(struct_resp.text).events

    # Eğer bir etkinlikte source_url boş/hatalı kaldıysa ancak kümede doğrulanmış kaynak varsa
    # kaynak adı eşleşmesiyle zenginleştir (uydurma URL yerine gerçek grounding URL kullan)
    if events and sources:
        fallback_uri = sources[0][2]
        for ev in events:
            if not ev.source_url.strip().startswith(("http://", "https://")):
                matched_uri = fallback_uri
                src_lower = ev.source_name.lower()
                for _, s_title, s_uri in sources:
                    if src_lower and (src_lower in s_title.lower() or src_lower in s_uri.lower()):
                        matched_uri = s_uri
                        break
                ev.source_url = matched_uri

    return events


_FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-2.5-flash-lite",
)


def collect_events_with_gemini(
    *,
    api_key: str,
    model: str,
    start_date: date,
    end_date: date,
    max_retries: int = 3,
    pause_seconds: float = 2.0,
) -> list[RawEventItem]:
    """Tüm arama kümeleri üzerinden Gemini + Google Search Grounding ile etkinlik toplar."""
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
                cluster_events = _query_cluster_two_step(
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
