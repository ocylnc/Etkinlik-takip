"""Yerel --dry-run --sample-data doğrulaması için Türkçe örnek etkinlik verisi."""

from __future__ import annotations

from datetime import date, timedelta

from src.models import RawEventItem


def build_sample_events(start_date: date) -> list[RawEventItem]:
    """Önümüzdeki 2-3 haftaya yayılan, bölge/gün kurallarına uygun örnek veri üretir."""

    def day(offset: int) -> str:
        return (start_date + timedelta(days=offset)).isoformat()

    def next_weekday(min_offset: int, target_weekday: int) -> str:
        """min_offset ve sonrasında istenen güne (4=Cum, 5=Cmt, 6=Paz) denk gelen tarihi döndürür."""
        d = start_date + timedelta(days=min_offset)
        delta = (target_weekday - d.weekday()) % 7
        return (d + timedelta(days=delta)).isoformat()

    return [
        RawEventItem(
            title="Fenerbahçe Beko – Anadolu Efes (Erkek Basketbol)",
            date=day(2),
            time="20:30",
            city="İstanbul Anadolu Yakası",
            venue="Ülker Spor ve Etkinlik Salonu, Ataşehir",
            category="Spor",
            summary="Fenerbahçe Beko Erkek Basketbol Takımı'nın Ataşehir'deki ev sahibi karşılaşması. Biletler Passo üzerinden satışta.",
            source_name="Fenerbahçe SK / Passo",
            source_url="https://www.fenerbahce.org/branslar/basketbolerkek/fikstur",
        ),
        RawEventItem(
            title="Fenerbahçe Medicana – VakıfBank (Kadın Voleybol)",
            date=day(4),
            time="19:00",
            city="İstanbul Anadolu Yakası",
            venue="TVF Burhan Felek Vestel Voleybol Salonu, Üsküdar",
            category="Spor",
            summary="Sultanlar Ligi kapsamında kadın voleybol mücadelesi. Üsküdar Burhan Felek Salonu'nda oynanacak.",
            source_name="TVF / Biletinial",
            source_url="https://tvf.org.tr/",
        ),
        RawEventItem(
            title="Fenerbahçe Göksel Çelik Tekerlekli Sandalye Basketbol Maçı",
            date=day(6),
            time="14:00",
            city="İstanbul Anadolu Yakası",
            venue="Metro Enerji Spor Salonu, Ataşehir",
            category="Spor",
            summary="Fenerbahçe Tekerlekli Sandalye Basketbol Takımı'nın lig karşılaşması. Girişler ücretsizdir.",
            source_name="Fenerbahçe SK",
            source_url="https://www.fenerbahce.org/branslar/tekerleklisandalyebasketbol/fikstur",
        ),
        RawEventItem(
            title="Kocaelispor – Sakaryaspor Marmara Derbisi",
            date=day(5),
            time="19:00",
            city="Kocaeli",
            venue="Kocaeli Stadyumu, İzmit",
            category="Spor",
            summary="İki komşu kentin karşı karşıya geldiği futbol müsabakası. Passo kart ile stadyum girişi sağlanacak.",
            source_name="TFF / Passo",
            source_url="https://www.tff.org/",
        ),
        RawEventItem(
            title="Bursaspor İç Saha Futbol Karşılaşması",
            date=next_weekday(2, 6),
            time="16:00",
            city="Bursa",
            venue="Atatürk Spor Kompleksi Matlı Stadyumu, Osmangazi",
            category="Spor",
            summary="Bursaspor'un Bursa'daki hafta sonu lig mücadelesi.",
            source_name="TFF",
            source_url="https://www.tff.org/",
        ),
        RawEventItem(
            title="Bursa Devlet Tiyatrosu: Hürrem Sultan",
            date=next_weekday(1, 5),
            time="20:00",
            city="Bursa",
            venue="Ahmet Vefik Paşa Sahnesi, Osmangazi",
            category="Tiyatro",
            summary="Bursa Devlet Tiyatrosu repertuvarından iki perdelik tarihî dram oyunu.",
            source_name="Biletinial / Devlet Tiyatroları",
            source_url="https://biletinial.com/tr-tr/tiyatro",
        ),
        RawEventItem(
            title="Kocaeli Şehir Tiyatroları: Vatan Yahut Silistre",
            date=day(7),
            time="20:00",
            city="Kocaeli",
            venue="Süleyman Demirel Kültür Merkezi (SDKM), İzmit",
            category="Tiyatro",
            summary="Kocaeli Büyükşehir Belediyesi Şehir Tiyatroları büyük salon temsili.",
            source_name="Kocaeli Şehir Tiyatroları",
            source_url="https://biletinial.com/tr-tr/mekan/kocaeli-buyuksehir-belediyesi-sehir-tiyatrolari",
        ),
        RawEventItem(
            title="DasDas Sahne: Zengin Mutfağı",
            date=next_weekday(8, 5),
            time="20:30",
            city="İstanbul Anadolu Yakası",
            venue="DasDas Metropol İstanbul, Ataşehir",
            category="Tiyatro",
            summary="Vasıf Öngören'in klasikleşen eseri Ataşehir DasDas ana sahnede seyirciyle buluşuyor.",
            source_name="Mobilet / DasDas",
            source_url="https://www.dasdas.com.tr/",
        ),
        RawEventItem(
            title="Süreyya Operası Oda Müziği Akşamı",
            date=next_weekday(1, 4),
            time="20:00",
            city="İstanbul Anadolu Yakası",
            venue="Kadıköy Belediyesi Süreyya Operası, Kadıköy",
            category="Konser",
            summary="Kadıköy Süreyya Operası'nda yaylı dörtlü ve piyano eşliğinde klasik müzik konseri.",
            source_name="Biletinial / Süreyya Operası",
            source_url="https://sureyyaoperasi.kadikoy.bel.tr/",
        ),
        RawEventItem(
            title="Merinos AKKM Senfoni Orkestrası Konseri",
            date=next_weekday(8, 5),
            time="20:00",
            city="Bursa",
            venue="Merinos Atatürk Kongre ve Kültür Merkezi, Osmangazi",
            category="Konser",
            summary="Bursa Bölge Devlet Senfoni Orkestrası hafta sonu konser programı.",
            source_name="Biletinial",
            source_url="https://biletinial.com/tr-tr/muzik",
        ),
        RawEventItem(
            title="Sinematek / Sinema Evi: Yönetmen Söyleşili Özel Gösterim",
            date=next_weekday(2, 6),
            time="18:30",
            city="İstanbul Anadolu Yakası",
            venue="Kadıköy Sinematek / Sinema Evi, Kadıköy",
            category="Sinema",
            summary="Restorasyonlu klasik film seçkisi ve gösterim sonrası sinema yazarlarıyla söyleşi.",
            source_name="Sinematek / Biletinial",
            source_url="https://sinematek.kadikoy.bel.tr/",
        ),
        RawEventItem(
            title="Güncel Yargı Kararları Işığında İş Hukuku ve Arabuluculuk Sempozyumu",
            date=day(9),
            time="09:30",
            city="Kocaeli",
            venue="Kocaeli Üniversitesi Prof. Dr. Baki Komsuoğlu Kültür Merkezi, İzmit",
            category="Akademik / İş Hukuku",
            summary="Kocaeli Üniversitesi Hukuk Fakültesi ve Kocaeli Barosu iş birliğiyle düzenlenen tam günlük akademik sempozyum.",
            source_name="Kocaeli Üniversitesi",
            source_url="https://www.kocaeli.edu.tr/",
        ),
        RawEventItem(
            title="Çalışma Ekonomisi ve Dijital Platform Emeği Paneli",
            date=day(13),
            time="14:00",
            city="Sakarya",
            venue="Sakarya Üniversitesi Kültür ve Kongre Merkezi, Serdivan",
            category="Akademik / İş Hukuku",
            summary="Sakarya Üniversitesi Çalışma Ekonomisi ve Endüstri İlişkileri Bölümü tarafından düzenlenen açık panel.",
            source_name="Sakarya Üniversitesi",
            source_url="https://www.sakarya.edu.tr/",
        ),
        RawEventItem(
            title="Bilişim Vadisi Eklemeli İmalat (3D Baskı) ve Otonom Drone Günü",
            date=day(12),
            time="10:30",
            city="Kocaeli",
            venue="Bilişim Vadisi Kongre Merkezi, Gebze",
            category="Teknoloji / 3D Baskı / Drone",
            summary="Endüstriyel 3D yazıcı uygulamaları, İHA/drone uçuş kontrol sistemleri ve robotik otomasyon sunumları.",
            source_name="Bilişim Vadisi / Biletino",
            source_url="https://bilisimvadisi.com.tr/",
        ),
        RawEventItem(
            title="Nitelikli Kahve Demleme Atölyesi ve Tadım Buluşması",
            date=next_weekday(9, 6),
            time="13:00",
            city="Bursa",
            venue="Nilüfer Kültür ve Sanat Evi, Nilüfer",
            category="Bilim / Kültür-Sanat / Kahve",
            summary="V60, Chemex ve espresso ekstraksiyon teknikleri üzerine uygulamalı nitelikli kahve tadım etkinliği.",
            source_name="Biletino",
            source_url="https://www.biletino.com/",
        ),
        RawEventItem(
            title="Kocaeli Bilim Merkezi Hafta Sonu Gökbilim ve Robotik Atölyeleri",
            date=day(15),
            time="11:00",
            city="Kocaeli",
            venue="Kocaeli Bilim Merkezi (SEKA), İzmit",
            category="Bilim / Kültür-Sanat / Kahve",
            summary="Her yaş grubuna yönelik uygulamalı bilim deneyleri, sergi turu ve teknoloji söyleşileri.",
            source_name="Kocaeli Bilim Merkezi",
            source_url="https://www.kocaelibilimmerkezi.com/",
        ),
    ]
