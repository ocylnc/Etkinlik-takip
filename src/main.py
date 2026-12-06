"""Marmara Etkinlik Bülteni ana çalıştırma ve CLI modülü."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from src.academic_feeds import collect_official_academic_feeds
from src.collector import collect_events_with_gemini
from src.config import Settings, now_istanbul
from src.mailer import send_bulletin_email
from src.pdf_generator import generate_pdf
from src.renderer import write_outputs
from src.sample_data import build_sample_events
from src.sports_feeds import collect_official_sports_feeds
from src.validator import build_bulletin_context, validate_and_deduplicate


def _configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="marmara-etkinlik-bulteni",
        description=(
            "Kocaeli, Bursa, İstanbul Anadolu Yakası ve Sakarya etkinliklerini tarayıp "
            "HTML ve PDF bülten üreten ve Gmail üzerinden gönderen otomasyon aracı."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="E-posta göndermeden yalnızca HTML (output/bulten.html) ve PDF (output/bulten.pdf) üretir.",
    )
    parser.add_argument(
        "--sample-data",
        action="store_true",
        help="Gemini API çağırmadan yerleşik Türkçe örnek veriyle bülten üretir (yerel tasarım/PDF testi için).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help="Tarama aralığı gün sayısı (varsayılan: EVENT_HORIZON_DAYS veya 21).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Kullanılacak Gemini model adı (varsayılan: gemini-3.5-flash-lite).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Çıktı klasörü (varsayılan: output/).",
    )
    parser.add_argument(
        "--verify-urls",
        action="store_true",
        help="Toplanan URL'lere hafif HTTP kontrolü uygular ve kesin 404/410 bağlantılarını eler.",
    )
    parser.add_argument(
        "--use-gemini-search",
        action="store_true",
        help="Ücretsiz web araması yerine ücretli katman Gemini Google Search Grounding aracını kullanır.",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Ayrıntılı hata ayıklama loglarını etkinleştirir.",
    )
    return parser.parse_args(argv)


def run_pipeline(args: argparse.Namespace) -> int:
    logger = logging.getLogger("src.main")
    settings = Settings.from_env(
        horizon_days_override=args.days,
        model_override=args.model,
        output_dir_override=args.output_dir,
    )

    now = now_istanbul()
    start_date, end_date = settings.date_window(now.date())
    logger.info(
        "Tarama aralığı: %s -> %s (%d gün) | Mod: %s",
        start_date.isoformat(),
        end_date.isoformat(),
        settings.horizon_days,
        "DRY-RUN" if args.dry_run else "CANLI (E-POSTA GÖNDERİLECEK)",
    )

    if args.sample_data:
        logger.info("Örnek veri modu etkin (--sample-data). Gemini API çağrılmayacak.")
        raw_events = build_sample_events(start_date)
    else:
        import os

        use_gemini_search = (
            args.use_gemini_search
            or os.getenv("USE_GEMINI_SEARCH", "").strip().lower() in ("1", "true", "yes")
        )
        direct_sports = collect_official_sports_feeds(start_date, end_date)
        direct_academic = collect_official_academic_feeds(start_date, end_date)
        gemini_events = collect_events_with_gemini(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            start_date=start_date,
            end_date=end_date,
            use_gemini_search=use_gemini_search,
        )
        raw_events = direct_sports + direct_academic + gemini_events

    validated_events = validate_and_deduplicate(
        raw_events,
        start_date=start_date,
        end_date=end_date,
        verify_urls=args.verify_urls and not args.sample_data,
    )
    logger.info("Doğrulanmış ve tekilleştirilmiş etkinlik sayısı: %d", len(validated_events))

    context = build_bulletin_context(
        validated_events,
        start_date=start_date,
        end_date=end_date,
        generated_at=now,
        is_sample=args.sample_data,
        model_used="sample-data" if args.sample_data else settings.gemini_model,
    )

    html_path, pdf_html, json_path = write_outputs(context, settings.output_dir)
    logger.info("HTML bülten kaydedildi: %s", html_path)
    logger.info("JSON özeti kaydedildi: %s", json_path)

    pdf_path = settings.output_dir / "bulten.pdf"
    generate_pdf(
        pdf_html,
        pdf_path,
        date_range_text=context.date_range_text,
    )
    logger.info(
        "PDF bülten kaydedildi: %s (%.1f KB)",
        pdf_path,
        pdf_path.stat().st_size / 1024,
    )

    if args.dry_run:
        logger.info("--dry-run etkin olduğu için e-posta gönderimi atlandı.")
        return 0

    if context.total_events == 0:
        raise RuntimeError(
            "Doğrulanmış etkinlik sayısı 0 olduğu için boş bülten e-postası gönderilmedi. "
            "Lütfen yukarıdaki Gemini tarama ve doğrulama loglarını inceleyin."
        )

    send_bulletin_email(
        smtp_server=settings.smtp_server,
        smtp_port=settings.smtp_port,
        smtp_username=settings.smtp_username,
        smtp_password=settings.smtp_password,
        recipients=settings.recipient_emails,
        context=context,
        html_path=html_path,
        pdf_path=pdf_path,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    _configure_logging(args.verbose)
    try:
        return run_pipeline(args)
    except Exception as exc:
        logging.getLogger("src.main").error("İşlem sırasında hata oluştu: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
