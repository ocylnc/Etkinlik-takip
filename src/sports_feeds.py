"""Cloudflare engeli olmayan resmi/açık spor veri akışlarından doğrudan fikstür toplayıcı.

`fenerbahce.org` GitHub Actions veri merkezi IP'lerinde Cloudflare engeline
(`403 Just a moment...`) takılabildiği için, bu modül Fenerbahçe ve Kocaelispor'un
resmi/açık veri kaynaklarından (ESPN Süper Lig & UEFA JSON API, EuroLeague resmi
JSON akışı ve TVF VolleyStation Sultanlar/Efeler Ligi takvimleri) kesin tarih,
saat, salon ve doğrudan bağlantı bilgilerini deterministik olarak çeker.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from src.config import ISTANBUL_TZ
from src.models import RawEventItem

logger = logging.getLogger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_TR_MONTH_MAP: dict[str, int] = {
    "ocak": 1,
    "şubat": 2,
    "subat": 2,
    "mart": 3,
    "nisan": 4,
    "mayıs": 5,
    "mayis": 5,
    "haziran": 6,
    "temmuz": 7,
    "ağustos": 8,
    "agustos": 8,
    "eylül": 9,
    "eylul": 9,
    "ekim": 10,
    "kasım": 11,
    "kasim": 11,
    "aralık": 12,
    "aralik": 12,
}

# İstanbul Anadolu Yakası spor salonları ve stadyumları
_ANADOLU_VENUE_HINTS = (
    "ülker",
    "ulker",
    "şükrü saracoğlu",
    "sukru saracoglu",
    "chobani",
    "burhan felek",
    "metro enerji",
    "dereağzı",
    "dereagzi",
    "ataşehir",
    "atasehir",
    "kadıköy",
    "kadikoy",
    "üsküdar",
    "uskudar",
    "şehit mustafa özel",
    "sehit mustafa ozel",
    "maltepe",
    "kartal",
    "pendik",
    "ümraniye",
    "umraniye",
    "beykoz",
)


def _euroleague_season_code(ref_date: date) -> str:
    """Sezon kodunu tarihten otomatik hesaplar (Eyl-Ara: E{yıl}, Oca-Ağu: E{yıl-1})."""
    season_year = ref_date.year if ref_date.month >= 9 else ref_date.year - 1
    return f"E{season_year}"


def _turkish_title(text: str) -> str:
    """Türkçe büyük/küçük harf kurallarına (İ->i, I->ı) uygun başlık biçimi üretir."""
    low = text.replace("İ", "i").replace("I", "ı").lower()
    words: list[str] = []
    for w in low.split():
        if not w:
            continue
        first = "İ" if w[0] == "i" else ("I" if w[0] == "ı" else w[0].upper())
        words.append(first + w[1:])
    result = " ".join(words)
    for src_w, dst_w in (
        ("Vakıfbank", "VakıfBank"),
        ("Daıkın", "Daikin"),
        ("Daikin", "Daikin"),
        ("Medıcana", "Medicana"),
        ("Bld.", "Bld."),
    ):
        result = result.replace(src_w, dst_w)
    return result


def _classify_venue_city(venue: str, *, home_team: str) -> str | None:
    """Mekân adına göre 4 hedef bölgeden birini döndürür; bölge dışı ise None."""
    v_low = venue.replace("İ", "i").replace("I", "ı").lower().strip()
    h_low = home_team.replace("İ", "i").replace("I", "ı").lower().strip()

    if any(hint in v_low for hint in _ANADOLU_VENUE_HINTS):
        return "İstanbul Anadolu Yakası"
    if "kocaeli" in v_low or "izmit" in v_low:
        return "Kocaeli"
    if "sakarya" in v_low or "adapazar" in v_low:
        return "Sakarya"
    if "bursa" in v_low or "nilüfer" in v_low or "nilufer" in v_low or "tofaş" in v_low or "cengiz göllü" in v_low:
        return "Bursa"

    # Yalnızca salon adı belirsiz/genel ise ev sahibi takıma göre sınıflandır;
    # aksi halde (ör. BMW Park Münih, Papara Park Trabzon, Recep Tayyip Erdoğan Stadı) bölge dışıdır
    generic_venues = ("", "stadyum bilgisi kaynakta", "euroleague salonu", "tvf voleybol salonu")
    if v_low in generic_venues:
        if "fenerbah" in h_low:
            return "İstanbul Anadolu Yakası"
        if "kocaelispor" in h_low:
            return "Kocaeli"
        if "sakaryaspor" in h_low:
            return "Sakarya"
        if "bursaspor" in h_low or "nilüfer" in h_low or "bursa büyükşehir" in h_low:
            return "Bursa"
    return None


def _fetch_espn_team_fixtures(
    client: httpx.Client,
    *,
    league_slug: str,
    league_label: str,
    team_id: str,
    team_display: str,
    start_date: date,
    end_date: date,
) -> list[RawEventItem]:
    """ESPN açık JSON API'sinden bir futbol takımının gelecek fikstürünü çeker."""
    url = (
        f"https://site.api.espn.com/apis/site/v2/sports/soccer/"
        f"{league_slug}/teams/{team_id}/schedule?fixture=true"
    )
    items: list[RawEventItem] = []
    try:
        resp = client.get(url)
        if resp.status_code != 200:
            return items
        data = resp.json()
    except Exception as exc:
        logger.debug("ESPN fikstür çekilemedi (%s/%s): %s", league_slug, team_id, exc)
        return items

    for ev in data.get("events", []):
        raw_date = ev.get("date", "")
        if not raw_date:
            continue
        try:
            dt_ist = datetime.fromisoformat(raw_date.replace("Z", "+00:00")).astimezone(
                ISTANBUL_TZ
            )
        except ValueError:
            continue

        if not (start_date <= dt_ist.date() <= end_date):
            continue

        comps = ev.get("competitions") or []
        if not comps:
            continue
        comp = comps[0]
        competitors = comp.get("competitors") or []
        home_name = ""
        away_name = ""
        for c in competitors:
            tname = (c.get("team") or {}).get("displayName", "").strip()
            if c.get("homeAway") == "home":
                home_name = tname
            else:
                away_name = tname

        if not home_name or not away_name:
            title_base = ev.get("name", team_display)
        else:
            home_tr = home_name.replace("Fenerbahce", "Fenerbahçe")
            away_tr = away_name.replace("Fenerbahce", "Fenerbahçe")
            title_base = f"{home_tr} – {away_tr}"

        venue_obj = comp.get("venue") or {}
        venue_name = venue_obj.get("fullName", "").strip()
        addr = venue_obj.get("address") or {}
        venue_city_raw = addr.get("city", "").strip()
        if venue_name and venue_city_raw and venue_city_raw.lower() not in venue_name.lower():
            venue_full = f"{venue_name}, {venue_city_raw}"
        else:
            venue_full = venue_name or venue_city_raw or "Stadyum bilgisi kaynakta"

        # Fenerbahçe iç saha stadyumu adını Türkçeleştir
        if "şükrü saracoğlu" in venue_full.lower() or "sukru saracoglu" in venue_full.lower():
            venue_full = "Ülker Stadyumu Fenerbahçe Şükrü Saracoğlu Spor Kompleksi, Kadıköy"

        city = _classify_venue_city(venue_full, home_team=home_name)
        if city is None:
            continue

        links = ev.get("links") or []
        event_url = next(
            (lnk.get("href", "") for lnk in links if str(lnk.get("href", "")).startswith("http")),
            "https://www.tff.org/Default.aspx?pageID=198",
        )

        items.append(
            RawEventItem(
                title=f"{title_base} (Futbol / {league_label})",
                date=dt_ist.date().isoformat(),
                time=dt_ist.strftime("%H:%M"),
                city=city,  # type: ignore[arg-type]
                venue=venue_full,
                category="Spor",
                summary=f"{league_label} kapsamında futbol karşılaşması.",
                source_name="ESPN / Resmi Fikstür",
                source_url=event_url,
            )
        )

    return items


def _fetch_euroleague_fenerbahce(
    client: httpx.Client,
    *,
    start_date: date,
    end_date: date,
) -> list[RawEventItem]:
    """EuroLeague resmi JSON akışından Fenerbahçe Erkek Basketbol maçlarını çeker."""
    season_code = _euroleague_season_code(start_date)
    url = (
        f"https://feeds.incrowdsports.com/provider/euroleague-feeds/v2/"
        f"competitions/E/seasons/{season_code}/games?teamCode=ULK"
    )
    items: list[RawEventItem] = []
    try:
        resp = client.get(url)
        if resp.status_code != 200:
            return items
        games = resp.json().get("data") or []
    except Exception as exc:
        logger.debug("EuroLeague JSON çekilemedi: %s", exc)
        return items

    for g in games:
        raw_dt = g.get("utcDate") or g.get("date") or ""
        if not raw_dt:
            continue
        try:
            dt_ist = datetime.fromisoformat(raw_dt.replace("Z", "+00:00")).astimezone(
                ISTANBUL_TZ
            )
        except ValueError:
            continue

        if not (start_date <= dt_ist.date() <= end_date):
            continue

        home_name = ((g.get("home") or {}).get("name") or "").strip().replace(
            "Fenerbahce", "Fenerbahçe"
        )
        away_name = ((g.get("away") or {}).get("name") or "").strip().replace(
            "Fenerbahce", "Fenerbahçe"
        )
        venue_raw = ((g.get("venue") or {}).get("name") or "").strip()
        if "ulker sports" in venue_raw.lower() or "ülker" in venue_raw.lower():
            venue = "Ülker Spor ve Etkinlik Salonu, Ataşehir"
        else:
            venue = venue_raw or "EuroLeague Salonu"

        city = _classify_venue_city(venue, home_team=home_name)
        if city is None:
            continue
        round_name = (g.get("roundName") or "").strip()
        game_code = g.get("code", "")
        game_url = (
            f"https://www.euroleaguebasketball.net/en/euroleague/game-center/"
            f"{season_code.lower()}/{game_code}/"
            if game_code
            else "https://www.euroleaguebasketball.net/euroleague/teams/fenerbahce-beko-istanbul/games/ulk/"
        )

        items.append(
            RawEventItem(
                title=f"{home_name} – {away_name} (Erkek Basketbol / EuroLeague)",
                date=dt_ist.date().isoformat(),
                time=dt_ist.strftime("%H:%M"),
                city=city,  # type: ignore[arg-type]
                venue=venue,
                category="Spor",
                summary=(
                    f"EuroLeague {round_name} erkek basketbol karşılaşması."
                    if round_name
                    else "EuroLeague erkek basketbol karşılaşması."
                ),
                source_name="EuroLeague",
                source_url=game_url,
            )
        )

    return items


def _parse_turkish_date_text(text: str) -> date | None:
    """'8 Aralık 2026' biçimindeki Türkçe tarihi date nesnesine çevirir."""
    m = re.search(r"\b(\d{1,2})\s+([A-ZÇĞİÖŞÜa-zçğıöşü]+)\s+(202\d)\b", text)
    if not m:
        return None
    day_num = int(m.group(1))
    month_key = m.group(2).replace("İ", "i").replace("I", "ı").lower()
    year_num = int(m.group(3))
    month_num = _TR_MONTH_MAP.get(month_key)
    if not month_num:
        return None
    try:
        return date(year_num, month_num, day_num)
    except ValueError:
        return None


def _fetch_volleystation_league(
    client: httpx.Client,
    *,
    schedule_url: str,
    league_label: str,
    branch_label: str,
    start_date: date,
    end_date: date,
) -> list[RawEventItem]:
    """TVF resmi VolleyStation (Sultanlar / Efeler Ligi) fikstüründen maçları çeker."""
    items: list[RawEventItem] = []
    try:
        resp = client.get(schedule_url)
        if resp.status_code != 200:
            return items
        soup = BeautifulSoup(resp.text, "html.parser")
    except Exception as exc:
        logger.debug("VolleyStation çekilemedi (%s): %s", schedule_url, exc)
        return items

    seen_hrefs: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = a.get("href", "")
        if "/tr/matches/" not in href or href in seen_hrefs:
            continue

        parts = [" ".join(s.split()) for s in a.stripped_strings if s.strip()]
        joined_upper = " ".join(parts).upper()

        # Yalnızca Fenerbahçe Medicana voleybol maçlarını al (Burhan Felek'te takip edilmeyen kulüpleri alma)
        if "FENERBAH" not in joined_upper:
            continue

        # Üst kapsayıcılardan Türkçe tarihi bul
        ev_date: date | None = None
        parent = a.parent
        for _ in range(5):
            if parent is None:
                break
            ev_date = _parse_turkish_date_text(" ".join(parent.stripped_strings))
            if ev_date is not None:
                break
            parent = parent.parent

        if ev_date is None or not (start_date <= ev_date <= end_date):
            continue

        # Saat (SS:DD) bul
        time_match = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", " ".join(parts))
        ev_time = f"{int(time_match.group(1)):02d}:{time_match.group(2)}" if time_match else "Bilet sayfasında"

        # Parçalar tipik olarak: ['Round 3 • No. 18', 'Salon Adı', 'EV SAHİBİ', 'KOD', 'DEPLASMAN', 'KOD', '14:00', 'View details']
        filtered = [
            p
            for p in parts
            if p not in ("View details", "Detaylar", "Detayları gör")
            and not re.fullmatch(r"[01]?\d:[0-5]\d", p)
            and not re.fullmatch(r"\d+", p)
            and not re.fullmatch(r"[A-ZÇĞİÖŞÜ]{2,4}", p)
        ]

        round_txt = ""
        if filtered and ("round" in filtered[0].lower() or "hafta" in filtered[0].lower()):
            round_txt = filtered.pop(0)

        if len(filtered) >= 3:
            venue = filtered[0]
            home_team = _turkish_title(filtered[1])
            away_team = _turkish_title(filtered[2])
        elif len(filtered) == 2:
            venue = "TVF Voleybol Salonu"
            home_team = _turkish_title(filtered[0])
            away_team = _turkish_title(filtered[1])
        else:
            continue

        city = _classify_venue_city(venue, home_team=home_team)
        if city is None:
            continue

        seen_hrefs.add(href)
        full_url = urljoin(schedule_url, href)
        items.append(
            RawEventItem(
                title=f"{home_team} – {away_team} ({branch_label} / {league_label})",
                date=ev_date.isoformat(),
                time=ev_time,
                city=city,  # type: ignore[arg-type]
                venue=venue,
                category="Spor",
                summary=(
                    f"{league_label} ({round_txt}) {branch_label.lower()} müsabakası."
                    if round_txt
                    else f"{league_label} {branch_label.lower()} müsabakası."
                ),
                source_name=f"TVF / {league_label}",
                source_url=full_url,
            )
        )

    return items


def collect_official_sports_feeds(
    start_date: date,
    end_date: date,
) -> list[RawEventItem]:
    """Tüm açık/resmi spor veri akışlarından doğrulanmış maç fikstürlerini toplar."""
    collected: list[RawEventItem] = []

    with httpx.Client(
        timeout=12.0,
        follow_redirects=True,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8",
        },
    ) as client:
        # 1. Fenerbahçe Futbol (Trendyol Süper Lig + UEFA Şampiyonlar Ligi + Avrupa Ligi)
        for slug, label in (
            ("tur.1", "Trendyol Süper Lig"),
            ("uefa.champions", "UEFA Şampiyonlar Ligi"),
            ("uefa.europa", "UEFA Avrupa Ligi"),
        ):
            collected.extend(
                _fetch_espn_team_fixtures(
                    client,
                    league_slug=slug,
                    league_label=label,
                    team_id="436",
                    team_display="Fenerbahçe",
                    start_date=start_date,
                    end_date=end_date,
                )
            )

        # 2. Kocaelispor Futbol (Trendyol Süper Lig)
        collected.extend(
            _fetch_espn_team_fixtures(
                client,
                league_slug="tur.1",
                league_label="Trendyol Süper Lig",
                team_id="995",
                team_display="Kocaelispor",
                start_date=start_date,
                end_date=end_date,
            )
        )

        # 3. Fenerbahçe Erkek Basketbol (EuroLeague resmi JSON)
        collected.extend(
            _fetch_euroleague_fenerbahce(
                client,
                start_date=start_date,
                end_date=end_date,
            )
        )

        # 4. TVF Resmi VolleyStation (Kadın Sultanlar Ligi & Erkek Efeler Ligi)
        collected.extend(
            _fetch_volleystation_league(
                client,
                schedule_url="https://sultanlar.volleystation.com/tr/schedule/",
                league_label="Vodafone Sultanlar Ligi",
                branch_label="Kadın Voleybol",
                start_date=start_date,
                end_date=end_date,
            )
        )
        collected.extend(
            _fetch_volleystation_league(
                client,
                schedule_url="https://efeler.volleystation.com/tr/schedule/",
                league_label="SMS Grup Efeler Ligi",
                branch_label="Erkek Voleybol",
                start_date=start_date,
                end_date=end_date,
            )
        )

    logger.info(
        "Resmi/açık spor veri akışlarından %d maç doğrudan toplandı.",
        len(collected),
    )
    return collected
