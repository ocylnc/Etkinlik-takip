"""Jinja2 şablonları ile HTML e-posta ve PDF kaynak HTML çıktıları üretir."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from src.config import TEMPLATES_DIR
from src.models import BulletinContext


def _create_jinja_env(templates_dir: Path = TEMPLATES_DIR) -> Environment:
    return Environment(
        loader=FileSystemLoader(str(templates_dir)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )


def _template_vars(context: BulletinContext) -> dict[str, Any]:
    """Şablon değişkenlerini model özelliklerini (property) koruyarak hazırlar."""
    return {
        "generated_at_text": context.generated_at_text,
        "date_range_text": context.date_range_text,
        "start_date_iso": context.start_date_iso,
        "end_date_iso": context.end_date_iso,
        "total_events": context.total_events,
        "city_counts": context.city_counts,
        "city_slugs": context.city_slugs,
        "category_counts": context.category_counts,
        "by_date": context.by_date,
        "by_category": context.by_category,
        "by_city": context.by_city,
        "is_sample": context.is_sample,
        "model_used": context.model_used,
        "canonical_categories": context.canonical_categories,
    }


def render_email_html(
    context: BulletinContext,
    *,
    templates_dir: Path = TEMPLATES_DIR,
) -> str:
    """E-posta istemcileri ve tarayıcılar için HTML bülten metnini üretir."""
    env = _create_jinja_env(templates_dir)
    template = env.get_template("bulten_email.html")
    return template.render(**_template_vars(context))


def render_pdf_html(
    context: BulletinContext,
    *,
    templates_dir: Path = TEMPLATES_DIR,
) -> str:
    """A4 PDF üretimine özel temiz sayfa düzenine sahip HTML metnini üretir."""
    env = _create_jinja_env(templates_dir)
    template = env.get_template("bulten_pdf.html")
    return template.render(**_template_vars(context))


def write_outputs(
    context: BulletinContext,
    output_dir: Path,
    *,
    templates_dir: Path = TEMPLATES_DIR,
) -> tuple[Path, str, Path]:
    """HTML bülteni (`bulten.html`) ve JSON özetini (`events.json`) diske yazar.

    Returns:
        (email_html_path, pdf_html_content, events_json_path)
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    email_html = render_email_html(context, templates_dir=templates_dir)
    pdf_html = render_pdf_html(context, templates_dir=templates_dir)

    email_html_path = output_dir / "bulten.html"
    email_html_path.write_text(email_html, encoding="utf-8")

    events_json_path = output_dir / "events.json"
    events_json_path.write_text(
        json.dumps(context.model_dump(mode="json"), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return email_html_path, pdf_html, events_json_path
