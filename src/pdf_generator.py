"""HTML içeriğini Türkçe karakter destekli A4 PDF dosyasına dönüştürür."""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

_SYSTEM_CHROME_CANDIDATES: tuple[str, ...] = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
)


def _find_system_chrome() -> str | None:
    """Sistemde kurulu Chrome/Chromium yürütülebilir dosyasını bulur."""
    for candidate in _SYSTEM_CHROME_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    for binary in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(binary)
        if found:
            return found
    return None


def _render_with_playwright(html_content: str, output_pdf_path: Path, date_range_text: str) -> bool:
    """Playwright + Chromium ile A4 PDF üretir."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.debug("Playwright paketi kurulu değil, yedek motorlara bakılıyor.")
        return False

    footer_template = (
        '<div style="width:100%; font-family: DejaVu Sans, Arial, sans-serif; '
        'font-size: 8px; color: #64748b; padding: 0 13mm; '
        'display: flex; justify-content: space-between;">'
        f"<span>Marmara Etkinlik Bülteni &bull; {date_range_text}</span>"
        '<span>Sayfa <span class="pageNumber"></span> / <span class="totalPages"></span></span>'
        "</div>"
    )

    with sync_playwright() as p:
        browser = None
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as launch_err:
            system_chrome = _find_system_chrome()
            if system_chrome:
                logger.info(
                    "Playwright Chromium bulunamadı, sistem Chrome kullanılıyor: %s",
                    system_chrome,
                )
                browser = p.chromium.launch(headless=True, executable_path=system_chrome)
            else:
                logger.warning("Playwright Chromium başlatılamadı: %s", launch_err)
                return False

        try:
            page = browser.new_page()
            page.set_content(html_content, wait_until="load")
            page.emulate_media(media="print")
            page.pdf(
                path=str(output_pdf_path),
                format="A4",
                print_background=True,
                prefer_css_page_size=True,
                display_header_footer=True,
                header_template="<div></div>",
                footer_template=footer_template,
                margin={
                    "top": "14mm",
                    "right": "12mm",
                    "bottom": "17mm",
                    "left": "12mm",
                },
            )
            return output_pdf_path.is_file() and output_pdf_path.stat().st_size > 0
        finally:
            browser.close()


def _render_with_system_chrome_cli(html_content: str, output_pdf_path: Path) -> bool:
    """Playwright yoksa doğrudan sistem Chrome headless CLI ile PDF üretir."""
    chrome = _find_system_chrome()
    if not chrome:
        return False

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".html", encoding="utf-8", delete=False
    ) as tmp:
        tmp.write(html_content)
        tmp_html_path = Path(tmp.name)

    try:
        cmd = [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            f"--print-to-pdf={output_pdf_path}",
            "--no-pdf-header-footer",
            tmp_html_path.as_uri(),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
        if result.returncode != 0:
            logger.warning("Chrome CLI PDF üretimi başarısız oldu: %s", result.stderr.strip())
            return False
        return output_pdf_path.is_file() and output_pdf_path.stat().st_size > 0
    finally:
        tmp_html_path.unlink(missing_ok=True)


def _render_with_weasyprint(html_content: str, output_pdf_path: Path) -> bool:
    """İsteğe bağlı WeasyPrint yedeği."""
    try:
        from weasyprint import HTML  # type: ignore[import-not-found]
    except Exception:
        return False

    HTML(string=html_content).write_pdf(str(output_pdf_path))
    return output_pdf_path.is_file() and output_pdf_path.stat().st_size > 0


def generate_pdf(
    html_content: str,
    output_pdf_path: Path,
    *,
    date_range_text: str = "",
) -> Path:
    """HTML metnini PDF dosyasına dönüştürür ve çıktı yolunu döndürür."""
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    if _render_with_playwright(html_content, output_pdf_path, date_range_text):
        logger.info("PDF Playwright/Chromium ile oluşturuldu: %s", output_pdf_path)
        return output_pdf_path

    if _render_with_system_chrome_cli(html_content, output_pdf_path):
        logger.info("PDF sistem Chrome CLI ile oluşturuldu: %s", output_pdf_path)
        return output_pdf_path

    if _render_with_weasyprint(html_content, output_pdf_path):
        logger.info("PDF WeasyPrint ile oluşturuldu: %s", output_pdf_path)
        return output_pdf_path

    raise RuntimeError(
        "PDF üretilemedi. Lütfen Playwright Chromium kurun (`playwright install chromium`) "
        "veya sistemde Google Chrome/Chromium bulunduğundan emin olun."
    )
