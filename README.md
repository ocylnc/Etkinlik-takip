# Marmara Etkinlik Bülteni

**Kocaeli, Bursa, İstanbul Anadolu Yakası ve Sakarya** bölgelerindeki önümüzdeki 2–3 haftanın güncel etkinliklerini **Gemini + Google Search Grounding** ile otomatik olarak tarayan, iki bölümlü **HTML** (`output/bulten.html`) ve **PDF** (`output/bulten.pdf`) bülten üreten ve **Gmail SMTP** üzerinden e-posta ile gönderen GitHub Actions tabanlı Python otomasyon projesidir.

## Kapsam

- **Tarih aralığı:** Çalıştırıldığı günden itibaren önümüzdeki 14–21 gün (varsayılan `21` gün).
- **Bölgeler:** Kocaeli, Bursa, İstanbul Anadolu Yakası, Sakarya.
- **Etkinlik dalları:**
  - **Spor:** Fenerbahçe'nin tüm spor branşları (futbol, erkek/kadın basketbol, erkek/kadın voleybol, atletizm, tekerlekli sandalye basketbol, masa tenisi, yüzme, boks vb.), Kocaelispor, Sakaryaspor, Bursaspor maçları ve bölgesel turnuvalar.
  - **Tiyatro:** Devlet Tiyatroları, Kocaeli ve İBB Şehir Tiyatroları (Anadolu Yakası), Süreyya Operası, DasDas (Ataşehir/Bursa), Merinos AKKM, Bursa BAOB Sahne ve bilet platformları.
  - **Konser & Sinema:** Bölgedeki canlı müzik konserleri, senfoni/resitaller ve özel sinema gösterimleri.
  - **Akademik / İş Hukuku:** İş hukuku, çalışma ekonomisi ve üniversite/baro sempozyum, panel ve konferansları (Kocaeli, Sakarya, Bursa Uludağ, Marmara üniversiteleri ve bölge baroları).
  - **Teknoloji / 3D Baskı / Drone:** 3D baskı, drone/İHA, robotik ve otomasyon etkinlikleri.
  - **Bilim / Kültür-Sanat / Kahve:** Bilim merkezleri, belediye kültür-sanat duyuruları ve nitelikli kahve etkinlikleri.
- **Doğruluk kuralı:** Yalnızca geçerli tarih, saat (`SS:DD`), mekân ve doğrudan `http/https` kaynak/bilet bağlantısı doğrulanabilen güncel etkinlikler rapora alınır; geçmiş tarihli veya eksik kayıtlar otomatik elenir.

## Rapor Yapısı (HTML & PDF)

1. **1. Bölüm — Tarihe Göre Sıralama:** Her tarih ayrı başlık altında; saat, kategori, etkinlik adı, şehir/mekân, kısa detay ve tıklanabilir bağlantı.
2. **2. Bölüm — Etkinlik Dalına Göre Sıralama:** 7 kategori başlığı altında tarih, saat, şehir/mekân, detay ve tıklanabilir bağlantı.

## Proje Yapısı

```text
marmara-etkinlik-bulteni/
├── .github/workflows/etkinlik-bulteni.yml   # Pazartesi & Perşembe 09:00 TSİ zamanlı iş akışı
├── src/
│   ├── config.py                            # Ayarlar, kategoriler ve Türkçe tarih yardımcıları
│   ├── models.py                            # Pydantic veri ve Gemini JSON çıktı şemaları
│   ├── collector.py                         # google-genai + Google Search Grounding tarayıcı
│   ├── validator.py                         # Tarih/saat/mekân/URL doğrulama ve tekilleştirme
│   ├── renderer.py                          # Jinja2 HTML ve PDF şablon işleyici
│   ├── pdf_generator.py                     # Playwright/Chromium A4 PDF üretici
│   ├── mailer.py                            # Gmail SMTP SSL (465) e-posta gönderici
│   ├── sample_data.py                       # Çevrimdışı test için Türkçe örnek veri
│   └── main.py                              # CLI giriş noktası (--dry-run dahil)
├── templates/
│   ├── bulten_email.html                    # Mobil ve e-posta uyumlu HTML bülten şablonu
│   └── bulten_pdf.html                      # A4 baskı düzenine özel PDF şablonu
├── tests/test_pipeline.py                   # Birim ve entegrasyon testleri
├── .env.example                             # Örnek ortam değişkenleri
├── requirements.txt                         # Python bağımlılıkları
└── README.md
```

---

## Kurulum ve Anahtar Alma Adımları

### 1. Google AI Studio'dan `GEMINI_API_KEY` Alma
1. [Google AI Studio](https://aistudio.google.com/) adresine Google hesabınızla giriş yapın.
2. Sol menüden **Get API key** (API anahtarı al) bölümünü açın.
3. **Create API key** düğmesine tıklayın ve bir Google Cloud projesi seçip (veya yeni oluşturup) anahtarı kopyalayın.
4. Anahtarı yerel test için `.env` dosyasına, otomatik çalışma için GitHub Secrets'a `GEMINI_API_KEY` adıyla ekleyin.

### 2. Gmail Uygulama Şifresi (`GMAIL_APP_PASSWORD`) Oluşturma
> Not: Normal Gmail şifreniz SMTP için çalışmaz; **2 Adımlı Doğrulama** açık bir hesapta **Uygulama Şifresi** oluşturmanız gerekir.

1. [Google Hesabı Güvenlik](https://myaccount.google.com/security) sayfasını açın.
2. **2 Adımlı Doğrulama (2-Step Verification)** özelliğini etkinleştirin.
3. Aynı sayfada arama çubuğuna **Uygulama şifreleri** (**App passwords**) yazıp ilgili ekrana girin (veya doğrudan [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) adresini açın).
4. Uygulama adı olarak örneğin `Marmara Etkinlik Bülteni` yazıp **Oluştur** düğmesine tıklayın.
5. Ekranda gösterilen 16 haneli şifreyi kopyalayın (boşluksuz veya boşluklu saklayabilirsiniz; kod boşlukları otomatik temizler).

### 3. GitHub Secrets Tanımlama
1. Bu projeyi GitHub deponuza yükleyin.
2. Depoda **Settings → Secrets and variables → Actions** yolunu izleyin.
3. **New repository secret** düğmesiyle aşağıdaki gizli değişkenleri ekleyin:
   - `GEMINI_API_KEY`: Google AI Studio'dan aldığınız API anahtarı.
   - `SMTP_SERVER`: `smtp.gmail.com`
   - `SMTP_PORT`: `465` (SSL) veya `587` (STARTTLS) — her ikisi de otomatik desteklenir.
   - `SMTP_USERNAME`: Gönderici Gmail adresiniz (ör. `adiniz@gmail.com`).
   - `SMTP_PASSWORD`: 16 haneli Gmail Uygulama Şifresi.
   - `MAIL_TO` *(isteğe bağlı)*: Alıcı e-posta adresi (boş bırakılırsa `SMTP_USERNAME` kullanılır; birden fazla adres için virgülle ayırabilirsiniz).
   > *(Not: Alternatif olarak `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `RECIPIENT_EMAIL` isimleri de geriye dönük uyumlu olarak desteklenir.)*
4. **Actions → Marmara Etkinlik Bülteni → Run workflow** adımından manuel test çalıştırabilirsiniz. İş akışı her **Pazartesi ve Perşembe 09:00 TSİ** (`cron: '0 6 * * 1,4'`) otomatik çalışır ve `output/bulten.html` ile `output/bulten.pdf` dosyalarını artifact olarak da saklar.

---

## Lokal Kurulum ve Test (`--dry-run`)

```bash
# 1. Sanal ortam oluşturun ve bağımlılıkları kurun
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium

# 2. Ortam değişkenleri dosyasını hazırlayın
cp .env.example .env
# .env içine GEMINI_API_KEY (ve e-posta için Gmail bilgilerini) girin
```

### E-posta Göndermeden Lokal Test (`--dry-run`)

- **Gerçek Gemini + Google Search araması ile (e-posta göndermeden):**
  ```bash
  python -m src.main --dry-run
  ```
- **API anahtarı olmadan HTML & PDF tasarımını hızlı test etmek için:**
  ```bash
  python -m src.main --dry-run --sample-data
  ```
- **Canlı çalıştırma (HTML + PDF üret ve Gmail ile gönder):**
  ```bash
  python -m src.main
  ```
- **Otomatik birim testlerini çalıştırma:**
  ```bash
  pytest -v
  ```

Üretilen dosyalar `output/bulten.html`, `output/bulten.pdf` ve `output/events.json` yollarına kaydedilir.
