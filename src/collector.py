"""Etkinlik toplayıcı: 9 dengeli kümede ücretsiz web araması + Free Tier Gemini JSON çıkarımı.

Varsayılan mod (`use_gemini_search=False`) Google AI Studio Ücretsiz Katmanında
(faturalandırma/kart bağlamadan) çalışır:
  1. Her kümede `web_collector.py` yalnızca BİR kez çalışır (kısa, yüksek isabetli
     sorgular + doğrulanmış 200 OK resmi fikstür ve Biletinial/kültür sayfaları).
  2. Toplanan ham kaynaklar `google_search` aracı KAPALI şekilde Free Tier Gemini
     (`gemini-3.5-flash-lite`) modeline verilerek yapılandırılmış JSON'a dönüştürülür.
     Geçici 503/429 hatalarında yalnızca Gemini çağrısı tekrarlanır; web verisi sıfırlanmaz.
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

from src.academic_feeds import fetch_academic_baro_documents
from src.config import CANONICAL_CATEGORIES, TARGET_CITIES
from src.models import EventCollectionResponse, RawEventItem
from src.web_collector import (
    WebDocument,
    build_month_year_phrase,
    format_web_documents_for_llm,
    gather_cluster_web_context,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SearchCluster:
    """Belirli bölge ve ilgi alanına odaklanan dengeli arama kümesi."""

    name: str
    focus: str
    sources: str
    allowed_categories: tuple[str, ...]
    query_templates: tuple[str, ...]
    seed_urls: tuple[str, ...] = ()
    allow_away_matches: bool = False
    day_rule_hint: str = ""
    include_academic_baro_docs: bool = False


SEARCH_CLUSTERS: tuple[SearchCluster, ...] = (
    # 1. Spor — Fenerbahçe Tüm Branşlar (Kadın & Erkek, 7 gün)
    SearchCluster(
        name="Spor — Fenerbahçe Tüm Branşlar (Kadın & Erkek)",
        focus=(
            "Fenerbahçe SK'nın TÜM spor branşlarındaki (futbol, erkek ve kadın basketbol, "
            "erkek ve kadın voleybol, kadın futbol, tekerlekli sandalye basketbol, atletizm, "
            "masa tenisi, yüzme, boks vb.) ev sahibi (İstanbul Anadolu Yakası: Ülker Stadyumu / "
            "Şükrü Saracoğlu, Ülker Spor ve Etkinlik Salonu, Metro Enerji Spor Salonu, Burhan Felek, "
            "Dereağzı) ve deplasman resmi maçları."
        ),
        sources=(
            "fenerbahce.org/fikstur, branş fikstürleri (futbolatakimi, basketbolerkek, "
            "basketbolkadin, voleybolkadin, voleybolerkek), passo.com.tr, biletix.com, tff.org, tbf.org.tr, tvf.org.tr."
        ),
        allowed_categories=("Spor",),
        query_templates=(
            "Fenerbahçe Beko BSL fikstür {month_year}",
            "Fenerbahçe kadın basketbol KBSL fikstür {month_year}",
            "Fenerbahçe tekerlekli sandalye basketbol maç {month_year}",
            "Fenerbahçe kadın futbol fikstür {month_year}",
        ),
        seed_urls=(
            "https://www.fenerbahce.org/fikstur",
            "https://www.fenerbahce.org/branslar/basketbolerkek/fikstur",
            "https://www.fenerbahce.org/branslar/basketbolkadin/fikstur",
            "https://www.fenerbahce.org/branslar/voleybolkadin/fikstur",
            "https://www.fenerbahce.org/branslar/voleybolerkek/fikstur",
            "https://www.eurobasket.com/Turkey/basketball-BSL.aspx",
            "https://www.eurobasket.com/Turkey/basketball-KBSL.aspx",
            "https://www.fiba.basketball/en/events/euroleague-women-26-27/teams/fenerbahce-opet",
        ),
        allow_away_matches=False,
        day_rule_hint=(
            "YALNIZCA İstanbul Anadolu Yakası, Kocaeli, Sakarya ve Bursa'da oynanan "
            "Fenerbahçe maçlarını al (gün sınırı YOKTUR, Bursa hafta içi dahil 7 gün). "
            "Bu 4 bölge dışındaki uzak deplasmanları alma."
        ),
    ),
    # 2. Spor — Bölgesel Kulüpler ve Turnuvalar (Kocaelispor, Sakaryaspor, Bursaspor, Turnuvalar)
    SearchCluster(
        name="Spor — Kocaelispor, Sakaryaspor, Bursaspor ve Turnuvalar",
        focus=(
            "Kocaelispor (Kocaeli), Sakaryaspor (Sakarya) ve Bursaspor (Bursa, hafta sonu) "
            "iç saha maçları ile Kocaeli, Sakarya, İstanbul Anadolu Yakası ve Bursa'daki (Bursa için "
            "Fenerbahçe hariç yalnızca Cumartesi–Pazar) basketbol, voleybol, tenis ve atletizm turnuvaları."
        ),
        sources=(
            "kocaelispor.com.tr/fikstur, bursaspor.org.tr/fikstur, sporradar.com, mackolik.com, "
            "fanatik.com.tr, tff.org, tbf.org.tr, tvf.org.tr, ttf.org.tr, taf.org.tr, biletix.com."
        ),
        allowed_categories=("Spor",),
        query_templates=(
            "Kocaelispor fikstür {year}",
            "Sakaryaspor fikstür {year}",
            "Bursaspor fikstür {year}",
            "Türkiye Tenis Federasyonu takvim {year}",
        ),
        seed_urls=(
            "https://kocaelispor.com.tr/fikstur",
            "https://sporradar.com/takim/kocaelispor/fikstur",
            "https://sporradar.com/takim/sakaryaspor/fikstur",
            "https://www.bursaspor.org.tr/fikstur",
        ),
        allow_away_matches=False,
        day_rule_hint=(
            "YALNIZCA Kocaeli, Sakarya, İstanbul Anadolu Yakası ve Bursa içinde oynanan maçları al; "
            "bu 4 bölge dışındaki deplasmanları alma. Bursa'da Fenerbahçe hariç yalnızca Cumartesi–Pazar."
        ),
    ),
    # 3. Tiyatro — Kocaeli (Şehir Tiyatroları, SDKM, Gebze ve Özel Sahneler — 7 gün)
    SearchCluster(
        name="Tiyatro — Kocaeli (Şehir Tiyatroları, SDKM, Gebze)",
        focus=(
            "Kocaeli Büyükşehir Belediyesi Şehir Tiyatroları (SDKM Büyük Salon, Oda Tiyatrosu), "
            "Gebze Osman Hamdi Bey Kültür Merkezi, Kocaeli Kongre Merkezi ve Kocaeli'deki tüm "
            "özel tiyatro / Devlet Tiyatroları turne oyunları."
        ),
        sources="biletinial.com, biletix.com, bubilet.com.tr, Kocaeli Şehir Tiyatroları.",
        allowed_categories=("Tiyatro",),
        query_templates=(
            "Kocaeli tiyatro {month_year} biletix",
            "Kocaeli Şehir Tiyatroları {month_year}",
            "Devlet Tiyatroları Kocaeli {month_year}",
        ),
        seed_urls=(
            "https://biletinial.com/tr-tr/mekan/kocaeli-buyuksehir-belediyesi-sehir-tiyatrolari",
            "https://biletinial.com/tr-tr/mekan/kocaeli-suleyman-demirel-kultur-merkezi",
            "https://biletinial.com/tr-tr/mekan/gebze-osman-hamdi-bey-kultur-merkezi",
            "https://biletinial.com/tr-tr/tiyatro/kocaeli",
        ),
        day_rule_hint="Kocaeli için gün sınırı YOKTUR (haftanın 7 günü tüm tiyatro oyunları).",
    ),
    # 4. Tiyatro — Sakarya (7 gün) ve Bursa (yalnızca Cumartesi–Pazar)
    SearchCluster(
        name="Tiyatro — Sakarya ve Bursa (Hafta Sonu)",
        focus=(
            "Sakarya'daki tüm tiyatro oyunları (7 gün) ile Bursa Devlet Tiyatrosu, Merinos AKKM, "
            "Bursa BAOB Sahne ve Bursa özel tiyatrolarının YALNIZCA Cumartesi ve Pazar oyunları."
        ),
        sources="biletinial.com, biletix.com, bubilet.com.tr, Bursa Devlet Tiyatrosu, BAOB Sahne, Merinos AKKM.",
        allowed_categories=("Tiyatro",),
        query_templates=(
            "Sakarya tiyatro {month_year} biletix bubilet",
            "Bursa tiyatro {month_year} biletix bubilet",
        ),
        seed_urls=(
            "https://biletinial.com/tr-tr/tiyatro/sakarya",
            "https://biletinial.com/tr-tr/tiyatro/bursa",
        ),
        day_rule_hint="Sakarya 7 gün sınırsız; Bursa için YALNIZCA Cumartesi ve Pazar günlerini al.",
    ),
    # 5. Tiyatro — İstanbul Anadolu Yakası (Cuma–Cumartesi–Pazar)
    SearchCluster(
        name="Tiyatro — İstanbul Anadolu Yakası (Cuma–Pazar)",
        focus=(
            "İstanbul Anadolu Yakası'ndaki (Kadıköy, Ataşehir, Üsküdar, Maltepe, Kartal, Pendik, "
            "Ümraniye, Bostancı) tiyatro, opera ve sahne gösterileri: DasDas, Süreyya Operası, "
            "İBB Şehir Tiyatroları Anadolu Yakası, İstanbul DT Anadolu Yakası ve özel sahneler."
        ),
        sources="biletinial.com, biletix.com, mobilet.com, dasdas.com.tr, sureyyaoperasi.kadikoy.bel.tr.",
        allowed_categories=("Tiyatro",),
        query_templates=(
            "Kadıköy Ataşehir tiyatro {month_year} biletix",
            "DasDas Süreyya Operası {month_year}",
        ),
        seed_urls=(
            "https://biletinial.com/tr-tr/tiyatro/istanbul-anadolu",
            "https://sureyyaoperasi.kadikoy.bel.tr/",
            "https://www.dasdas.com.tr/",
        ),
        day_rule_hint="İstanbul Anadolu Yakası tiyatro etkinliklerinde YALNIZCA Cuma, Cumartesi ve Pazar günlerini al.",
    ),
    # 6. Konser ve Sinema — Kocaeli ve Sakarya (7 gün)
    SearchCluster(
        name="Konser ve Sinema — Kocaeli ve Sakarya",
        focus=(
            "Kocaeli (Kocaeli Kongre Merkezi, Jolly Joker Kocaeli, Hayal Kahvesi, SDKM vb.) ve "
            "Sakarya'daki tüm canlı müzik konserleri, resitaller ve özel sinema gösterimleri."
        ),
        sources="biletinial.com, biletix.com, bubilet.com.tr, mobilet.com, passo.com.tr.",
        allowed_categories=("Konser", "Sinema"),
        query_templates=(
            "Kocaeli konser {month_year} biletix bubilet",
            "Sakarya konser {month_year} biletix bubilet",
        ),
        seed_urls=(
            "https://biletinial.com/tr-tr/mekan/kocaeli-kongre-merkezi",
            "https://biletinial.com/tr-tr/muzik/kocaeli",
            "https://biletinial.com/tr-tr/muzik/sakarya",
        ),
        day_rule_hint="Kocaeli ve Sakarya için gün sınırı YOKTUR (haftanın 7 günü).",
    ),
    # 7. Konser ve Sinema — İstanbul Anadolu (Cuma–Pazar) ve Bursa (Cumartesi–Pazar)
    SearchCluster(
        name="Konser ve Sinema — İstanbul Anadolu (Cuma–Pazar) ve Bursa (Hafta Sonu)",
        focus=(
            "İstanbul Anadolu Yakası (Kadıköy, Ataşehir, Bostancı Gösteri Merkezi, Dorock XL, "
            "JJ Arena, Süreyya Operası, Sinematek / Sinema Evi) Cuma–Cumartesi–Pazar konser ve "
            "özel sinema gösterimleri ile Bursa (Merinos AKKM, Hayal Kahvesi vb.) Cumartesi–Pazar konserleri."
        ),
        sources="biletinial.com, biletix.com, bubilet.com.tr, sinematek.kadikoy.bel.tr, Başka Sinema.",
        allowed_categories=("Konser", "Sinema"),
        query_templates=(
            "Kadıköy Ataşehir konser {month_year} biletix",
            "Bursa konser {month_year} biletix bubilet",
            "Kadıköy Sinematek gösterim {month_year}",
        ),
        seed_urls=(
            "https://biletinial.com/tr-tr/muzik/istanbul-anadolu",
            "https://biletinial.com/tr-tr/muzik/bursa",
            "https://sinematek.kadikoy.bel.tr/",
        ),
        day_rule_hint=(
            "İstanbul Anadolu Yakası için YALNIZCA Cuma, Cumartesi ve Pazar; "
            "Bursa için YALNIZCA Cumartesi ve Pazar günlerini al."
        ),
    ),
    # 8. Akademik, İş Hukuku ve Çalışma Ekonomisi
    SearchCluster(
        name="Akademik, İş Hukuku ve Çalışma Ekonomisi",
        focus=(
            "Üniversitelerde YALNIZCA şu konulardaki sempozyum, panel, konferans, kongre, zirve ve "
            "atölyeler: İş Hukuku, İnsan Hakları, Çalışma Ekonomisi, Çalışma Yaşamı, Sosyal Güvenlik (SGK), "
            "İş Sağlığı ve Güvenliği (İSG), İnsan Kaynakları ve Arabuluculuk. "
            "Kocaeli/Sakarya/Bursa Barolarında ise meslek içi hukuk eğitimleri, seminerler, atölyeler ve "
            "konferanslar dahildir (kuruluş yıl dönümü kutlaması, balo, resepsiyon, genel kurul ve idari duyurular HARİÇ). "
            "Tıp/sağlık farkındalığı, fen/mühendislik, konser ve genel üniversite duyurularını KESİNLİKLE alma. "
            "Bir baro duyurusu içinde birden fazla tarih veya mekân (ör. İzmit ve Gebze ayrı oturumları) "
            "geçiyorsa her oturumu ayrı etkinlik olarak çıkar."
        ),
        sources=(
            "kocaeli.edu.tr/etkinlikler, etkinlik.sakarya.edu.tr, kocaelibarosu.org.tr/DuyuruArsivi, "
            "sakaryabarosu.org.tr/etkinlikler, bursabarosu.org.tr/tr/duyurular, uludag.edu.tr, marmara.edu.tr."
        ),
        allowed_categories=("Akademik / İş Hukuku",),
        query_templates=(
            "iş hukuku çalışma ekonomisi sempozyum panel {month_year}",
            "insan hakları çalışma yaşamı panel sempozyum {month_year}",
            "Kocaeli Üniversitesi iş hukuku çalışma ekonomisi {month_year}",
            "Kocaeli Barosu eğitim seminer atölye {month_year}",
        ),
        day_rule_hint=(
            "Kocaeli ve Sakarya 7 gün sınırsız; İstanbul Anadolu Yakası yalnızca Cuma–Pazar; "
            "Bursa yalnızca Cumartesi–Pazar."
        ),
        include_academic_baro_docs=True,
    ),
    # 9. Teknoloji / 3D Baskı / Drone & Bilim / Kültür-Sanat / Kahve
    SearchCluster(
        name="Teknoloji / 3D Baskı / Drone & Bilim / Kültür-Sanat / Kahve",
        focus=(
            "3D baskı, drone/İHA, robotik, teknoloji ve otomasyon buluşmaları (Bilişim Vadisi Gebze vb.); "
            "bilim fuarları ve bilim merkezleri (Kocaeli Bilim Merkezi, Bursa BTM); belediye kültür-sanat "
            "sergileri/söyleşileri (Kocaeli Kültür Sanat, Bursa BB, Kadıköy/Ataşehir) ve nitelikli kahve "
            "festivalleri veya atölyeleri."
        ),
        sources=(
            "kultursanat.kocaeli.bel.tr, bilisimvadisi.com.tr, kocaeli.bel.tr, btm.bursa.bel.tr, "
            "bursa.bel.tr/etkinlik, biletix.com, biletino.com."
        ),
        allowed_categories=(
            "Teknoloji / 3D Baskı / Drone",
            "Bilim / Kültür-Sanat / Kahve",
        ),
        query_templates=(
            "Bilişim Vadisi etkinlik {year}",
            "3D baskı drone robotik etkinlik {month_year}",
            "nitelikli kahve festivali atölye {month_year}",
            "Kocaeli Bilim Merkezi atölye {month_year}",
        ),
        seed_urls=(
            "https://kultursanat.kocaeli.bel.tr/",
            "https://bilisimvadisi.com.tr/etkinlikler/",
            "https://www.kocaeli.bel.tr/hizmet/kocaeli-bilim-merkezi-162.html",
            "https://www.bursa.bel.tr/etkinlik",
            "https://btm.bursa.bel.tr/",
        ),
        day_rule_hint=(
            "Kocaeli ve Sakarya 7 gün sınırsız; İstanbul Anadolu Yakası yalnızca Cuma–Pazar; "
            "Bursa yalnızca Cumartesi–Pazar."
        ),
    ),
)

_FREE_EXTRACTION_SYSTEM_INSTRUCTION = """Sen Marmara Bölgesi (Kocaeli, Bursa, İstanbul Anadolu Yakası, Sakarya) için çalışan titiz bir etkinlik veri çıkarım editörüsün.

KESİN DOĞRULUK VE KAPSAM KURALLARI:
1. YALNIZCA sana verilen web arama sonuçları, sayfa içi etkinlik kartları, fikstür metinleri ve JSON-LD bloklarında AÇIKÇA yer alan gerçek etkinlikleri çıkar.
2. Verilen tarih aralığına ve bölge/gün kurallarına uyan TÜM etkinlikleri eksiksiz çıkar (sadece birkaç örnek seçip durma).
3. Kendi hafızandan etkinlik veya URL UYDURMA. Kaynaklarda geçmeyen hiçbir etkinliği ekleme.
4. BÖLGE VE GÜN KURALLARI:
   - YALNIZCA şu 4 bölge içinde gerçekleşen etkinlikleri al: `Kocaeli`, `Bursa`, `İstanbul Anadolu Yakası`, `Sakarya`. Bu 4 bölge dışındaki deplasmanları veya İstanbul Avrupa Yakası etkinliklerini KESİNLİKLE ekleme.
   - Fenerbahçe (tüm spor branşları): Bu 4 bölgenin tamamında (Bursa hafta içi dahil) haftanın 7 günü sınırsız.
   - Kocaeli ve Sakarya: Tüm kategoriler, haftanın 7 günü sınırsız.
   - İstanbul Anadolu Yakası: 'Spor' kategorisi haftanın 7 günü sınırsız (yalnızca takip edilen kulüpler ve bölgesel turnuvalar); SPOR DIŞI kategoriler YALNIZCA Cuma, Cumartesi ve Pazar günleri.
   - Bursa: Fenerbahçe maçları 7 gün sınırsız; diğer tüm kategoriler YALNIZCA Cumartesi ve Pazar günleri.
5. ALAN BİÇİMLERİ:
   - `date`: Kesinlikle `YYYY-AA-GG` biçiminde ve verilen tarih aralığında olmalı. Kartta yıl yazmıyorsa (ör. '19 Aralık'), verilen tarama penceresinin yılına göre doğru `YYYY-AA-GG` tarihini yaz.
   - `time`: Kaynakta saat varsa `SS:DD` (ör. `20:00`) veya saat aralığı (`19:00-22:00`); tam gün/çok günlük etkinlikse `Gün boyu`; bilet listeleme kartında kesin tarih + mekân + doğrudan bilet linki var ancak saat yazmıyorsa `Bilet sayfasında` yaz (saat uydurma).
   - `city`: Yalnızca `Kocaeli`, `Bursa`, `İstanbul Anadolu Yakası` veya `Sakarya`.
   - `venue`: Salon, stadyum, kampüs veya ilçe bilgisi.
   - `source_url`: ÖNCELİKLE `Sayfa İçi Etkinlik Kartları` bölümündeki etkinliğe ait DOĞRUDAN tekil bilet/etkinlik URL'sini (veya JSON-LD içindeki `url` değerini) kullan! Tekil URL yoksa ilgili `KAYNAK [n]` bloğunun `Sayfa URL` adresini kullan.
   - `summary`: Kısa, akıcı Türkçe açıklama (1-2 cümle; varsa branş, kadın/erkek kategorisi, yayın kanalı veya bilet başlangıç fiyatını ekle).
6. İstanbul etkinliklerinde (takip edilen spor kulübü deplasmanı hariç) YALNIZCA Anadolu Yakası mekânlarını al; Avrupa Yakası kültür-sanat etkinliklerini kesinlikle ekleme.
7. Geçmiş tarihli veya verilen tarih aralığı dışındaki (ör. gelecek ay/yıl) etkinlikleri kesinlikle ekleme.
"""

_RESEARCH_SYSTEM_INSTRUCTION = """Sen Marmara Bölgesi (Kocaeli, Bursa, İstanbul Anadolu Yakası, Sakarya) için çalışan titiz bir etkinlik araştırma editörüsün.

GÖREVİN:
- Google Arama aracını aktif kullanarak belirtilen tarih aralığındaki GERÇEK ve GÜNCEL etkinlikleri kapsamlı şekilde bul.
- Her etkinlik için mutlaka Tarih (YYYY-AA-GG), Saat, Bölge, Mekân, Etkinlik Adı, Kısa Detay ve Kaynak URL'sini belirt.
- Geçmiş tarihli, uydurma veya Avrupa Yakası kültür-sanat etkinliklerini kesinlikle yazma.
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


def _prepare_free_web_payload(
    cluster: SearchCluster,
    start_date: date,
    end_date: date,
) -> tuple[list[WebDocument], str]:
    """Kümenin web kaynaklarını YALNIZCA BİR KEZ toplar (Gemini 503/429 tekrarında sıfırlanmaz)."""
    month_year = build_month_year_phrase(start_date, end_date)
    queries = tuple(
        tmpl.format(month_year=month_year, year=start_date.year)
        for tmpl in cluster.query_templates
    )

    docs = gather_cluster_web_context(
        queries=queries,
        seed_urls=cluster.seed_urls,
        max_results_per_query=6,
        max_pages_to_fetch=max(8, len(cluster.seed_urls) + 4),
    )

    if cluster.include_academic_baro_docs:
        academic_docs = fetch_academic_baro_documents(start_date, end_date)
        seen_urls = {d.url for d in academic_docs}
        docs = academic_docs + [d for d in docs if d.url not in seen_urls]

    if not docs:
        return [], ""

    web_context = format_web_documents_for_llm(docs)
    return docs, web_context


def _extract_events_from_web_context(
    *,
    client: genai.Client,
    model: str,
    cluster: SearchCluster,
    start_date: date,
    end_date: date,
    docs: list[WebDocument],
    web_context: str,
) -> list[RawEventItem]:
    """Toplanmış web bağlamından Free Tier Gemini ile yapılandırılmış JSON çıkarır."""
    categories_text = ", ".join(cluster.allowed_categories)
    regions_text = ", ".join(TARGET_CITIES)
    away_note = (
        "Fenerbahçe, Kocaelispor, Sakaryaspor ve Bursaspor deplasman maçları için city='Deplasman' kullanabilirsin."
        if cluster.allow_away_matches
        else "İstanbul için yalnızca Anadolu Yakası mekânlarını al."
    )
    day_rule = f"\nGÜN KURALI: {cluster.day_rule_hint}" if cluster.day_rule_hint else ""

    prompt = (
        f"Aşağıdaki gerçek web arama sonuçları, fikstür metinleri ve etkinlik kartlarından "
        f"{start_date.isoformat()} ile {end_date.isoformat()} (dahil) tarihleri arasındaki "
        f"TÜM doğrulanabilir etkinlikleri eksiksiz çıkar.\n\n"
        f"ARAMA KÜMESİ: {cluster.name}\n"
        f"ODAK: {cluster.focus}\n"
        f"HEDEF BÖLGELER: {regions_text}. {away_note}{day_rule}\n"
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

    logger.info("Google Search Grounding -> sorgu: %d, kaynak URL: %d", len(queries), len(sources))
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
        f"GÜN KURALI: {cluster.day_rule_hint}\n"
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
        f"GÜN KURALI: {cluster.day_rule_hint}\n"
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

    logger.info("Toplama modu: %s | Model: %s | Küme sayısı: %d", mode_label, active_model, len(SEARCH_CLUSTERS))

    for idx, cluster in enumerate(SEARCH_CLUSTERS):
        logger.info(
            "Küme (%d/%d) taranıyor [%s]: %s",
            idx + 1,
            len(SEARCH_CLUSTERS),
            active_model,
            cluster.name,
        )

        # Ücretsiz web modunda web taramasını YALNIZCA BİR KEZ yap;
        # Gemini 503/429 hatasında retry yaparken aynı web verisini tekrar kullan!
        docs: list[WebDocument] = []
        web_context = ""
        if not use_gemini_search:
            docs, web_context = _prepare_free_web_payload(cluster, start_date, end_date)
            if not docs or not web_context:
                logger.warning("[%s] Ücretsiz web aramasından kaynak dönmedi, atlanıyor.", cluster.name)
                continue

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
                    cluster_events = _extract_events_from_web_context(
                        client=client,
                        model=active_model,
                        cluster=cluster,
                        start_date=start_date,
                        end_date=end_date,
                        docs=docs,
                        web_context=web_context,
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
                    wait = (12.0 if exc.code == 429 else pause_seconds) * attempt
                    logger.warning(
                        "[%s] Deneme %d/%d hata verdi (HTTP %s). Aynı web verisiyle %.1f sn sonra tekrarlanacak...",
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
                    wait = (8.0 if "503" in str(exc) else pause_seconds) * attempt
                    logger.warning(
                        "[%s] Deneme %d/%d hata verdi (%s). Aynı web verisiyle %.1f sn sonra tekrarlanacak...",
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
