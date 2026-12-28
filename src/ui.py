from __future__ import annotations

import base64
import hashlib
from uuid import uuid4
import html
import mimetypes
from pathlib import Path
from statistics import median
from typing import Iterable

import streamlit as st
from PIL import Image, ImageOps, UnidentifiedImageError

from src.item_types import item_type_label, normalize_item_type


CARD_THUMBNAIL_DIR = Path(__file__).resolve().parents[1] / "data" / "image_thumbnails"
CARD_THUMBNAIL_SIZE = (580, 500)
CARD_THUMBNAIL_QUALITY = 76


def escape_html(value: object) -> str:
    if value is None:
        return ""
    return html.escape(str(value).strip())


def mineral_initial(name: str | None) -> str:
    for character in str(name or "").strip():
        if character.isalnum():
            return character.upper()
    return "?"


def status_label(sold: bool) -> str:
    return "Vendido" if sold else "Disponible"


def status_class(sold: bool) -> str:
    return "is-sold" if sold else "is-available"


def type_class(item_type: str | None) -> str:
    return f"is-{normalize_item_type(item_type)}"


def render_html(markup: str) -> None:
    st.markdown(
        "\n".join(line.lstrip() for line in markup.splitlines() if line.strip()),
        unsafe_allow_html=True,
    )


def render_global_styles() -> None:
    css = Path(__file__).with_name("museum.css").read_text(encoding="utf-8")
    render_html("<style>" + css + "</style>")


def render_exhibit(item, path):
    artwork = Path(__file__).with_name("crystal.svg").read_text(encoding="utf-8")
    image = "data:image/svg+xml;base64," + base64.b64encode(artwork.encode()).decode()
    if path:
        image = media_url(path) or image
    label = (
        escape_html(item.display_name or item.mineral.name)
        if item
        else "Archivo mineral"
    )
    code = escape_html(item.item_code) if item else "IS Minerals"
    render_html(f"""
        <section class="exhibit">
            <div class="exhibit-text"><div class="eyebrow">Colección privada &nbsp; / &nbsp; Ismael Guessous</div>
            <h1>Minerales<span>.</span></h1>
            <p>Minerales, colgantes y fósiles.<br>Explora la colección por pieza o por lugar de origen.</p></div>
            <figure><img src="{image}" alt="{label}"><figcaption>{code} &nbsp; · &nbsp; {label}</figcaption></figure>
        </section>""")


def render_page_header(
    kicker: str,
    title: str,
    subtitle: str,
    meta: Iterable[str] | None = None,
) -> None:
    meta_html = ""
    if meta:
        chips = "".join(
            f'<span class="premium-chip">{escape_html(item)}</span>'
            for item in meta
            if item
        )
        if chips:
            meta_html = f'<div class="hero-meta">{chips}</div>'

    render_html(
        f"""
        <section class="premium-hero">
            <p class="hero-kicker">{escape_html(kicker)}</p>
            <div class="hero-title" role="heading" aria-level="1">{escape_html(title)}</div>
            <p class="hero-copy">{escape_html(subtitle)}</p>
            {meta_html}
        </section>
        """
    )


def render_section_heading(
    title: str, subtitle: str | None = None, aside: str | None = None
) -> None:
    subtitle_html = f"<p>{escape_html(subtitle)}</p>" if subtitle else ""
    aside_html = (
        f'<span class="premium-chip">{escape_html(aside)}</span>' if aside else ""
    )
    render_html(
        f"""
        <div class="section-heading">
            <div>

                <div class="section-title" role="heading" aria-level="2">{escape_html(title)}</div>
                {subtitle_html}
            </div>
            {aside_html}
        </div>
        """
    )


def render_metric_cards(metrics: Iterable[tuple[str, object, str | None]]) -> None:
    cards = []
    for label, value, note in metrics:
        note_html = f'<p class="metric-note">{escape_html(note)}</p>' if note else ""
        cards.append(
            '<article class="metric-card">'
            f'<p class="metric-label">{escape_html(label)}</p>'
            f'<p class="metric-value">{escape_html(value)}</p>'
            f"{note_html}"
            "</article>"
        )

    render_html(f'<div class="metric-strip">{"".join(cards)}</div>')


def render_filter_shell(label: str, count_label: str) -> None:
    render_html(
        f"""
        <div class="filter-shell">
            <div class="filter-title">
                <span>{escape_html(label)}</span>
                <span>{escape_html(count_label)}</span>
            </div>
        </div>
        """
    )


def render_detail_grid(
    rows: Iterable[tuple[str, object]], empty_message: str | None = None
) -> bool:
    cards = []
    for label, value in rows:
        clean_value = str(value or "").strip()
        if not clean_value:
            continue
        cards.append(
            '<article class="detail-card">'
            f'<p class="detail-label">{escape_html(label)}</p>'
            f'<p class="detail-value">{escape_html(clean_value)}</p>'
            "</article>"
        )

    if not cards:
        if empty_message:
            st.info(empty_message)
        return False

    render_html(f'<div class="detail-grid">{"".join(cards)}</div>')
    return True


def render_status_chip(sold: bool) -> str:
    return f'<span class="status-chip {status_class(sold)}">{status_label(sold)}</span>'


def render_type_chip(item_type: str | None) -> str:
    return f'<span class="type-chip {type_class(item_type)}">{item_type_label(item_type)}</span>'


def _placeholder_markup(title: str, subtitle: str | None = None) -> str:
    subtitle_html = (
        f'<span class="premium-photo-placeholder-label">{escape_html(subtitle)}</span>'
        if subtitle
        else ""
    )
    return (
        '<div class="premium-photo-placeholder">'
        '<div class="premium-photo-placeholder-inner">'
        f'<span class="premium-photo-placeholder-initial">{escape_html(mineral_initial(title))}</span>'
        f"{subtitle_html}"
        "</div>"
        "</div>"
    )


def render_photo_placeholder(
    title: str, subtitle: str | None = None, frame_ratio: float = 1.0
) -> None:
    render_html(
        f'<div style="--photo-frame-ratio: {frame_ratio:.6f};">{_placeholder_markup(title, subtitle)}</div>',
    )


def media_url(path: Path, thumbnail=False):
    """Use Streamlit's session-managed media route for processed public photos only."""
    from streamlit import runtime

    try:
        stamp = path.stat().st_mtime_ns
        if thumbnail:
            target = _thumbnail_cache_path(path, stamp, CARD_THUMBNAIL_SIZE)
            if not target.exists() and not _save_collection_thumbnail(
                path, target, CARD_THUMBNAIL_SIZE
            ):
                return None
        else:
            target = path
        if runtime.exists() and hasattr(runtime.get_instance(), "media_file_mgr"):
            mime = mimetypes.guess_type(target.name)[0] or "image/webp"
            return runtime.get_instance().media_file_mgr.add(
                str(target), mime, "mineral-" + target.name
            )
        return image_data_uri(target)
    except OSError:
        return None


def render_collection_card(
    *,
    item_code: str,
    item_type: str | None = None,
    title: str,
    mineral_name: str,
    country: str | None,
    sold: bool,
    cover_path: Path | None,
) -> None:
    image_html = ""
    if cover_path and cover_path.exists():
        data_uri = media_url(cover_path, thumbnail=True)
        if data_uri:
            image_html = (
                f'<img src="{data_uri}" alt="{escape_html(title)}" '
                'loading="lazy" decoding="async" fetchpriority="low">'
            )

    if not image_html:
        image_html = (
            '<div class="collection-placeholder">'
            '<div class="collection-placeholder-inner">'
            f'<span class="collection-placeholder-initial">{escape_html(mineral_initial(mineral_name))}</span>'
            '<span class="collection-placeholder-label">Foto pendiente</span>'
            "</div>"
            "</div>"
        )

    locality = country or "Origen pendiente"
    render_html(
        f"""
        <article class="collection-card">
            <div class="collection-visual">
                {image_html}
                <div class="collection-status">{render_status_chip(sold)}</div>
                <div class="collection-type">{render_type_chip(item_type)}</div>
            </div>
            <div class="collection-body">
                <div class="collection-code">{escape_html(item_code)}</div>
                <h3 class="collection-title">{escape_html(title)}</h3>
                <p class="collection-meta">{escape_html(mineral_name)} · {escape_html(locality)}</p>
            </div>
        </article>
        """
    )


def image_height_ratio(path: Path) -> float | None:
    try:
        with Image.open(path) as image:
            width, height = image.size
    except (FileNotFoundError, OSError, UnidentifiedImageError):
        return None

    if width <= 0 or height <= 0:
        return None
    return height / width


def max_image_height_ratio(paths: list[Path], default: float = 1.0) -> float:
    ratios = [ratio for path in paths if (ratio := image_height_ratio(path))]
    return max(ratios, default=default)


def shared_image_frame_ratio(
    paths: list[Path],
    default: float = 1.0,
    min_ratio: float = 0.75,
    max_ratio: float = 1.35,
) -> float:
    ratios = [ratio for path in paths if (ratio := image_height_ratio(path))]
    if not ratios:
        return default

    baseline = float(median(ratios))
    return min(max(baseline, min_ratio), max_ratio)


def _thumbnail_cache_path(path: Path, mtime_ns: int, size: tuple[int, int]) -> Path:
    digest = hashlib.sha1(
        f"{path.resolve()}:{mtime_ns}:{size[0]}x{size[1]}".encode("utf-8")
    ).hexdigest()
    return CARD_THUMBNAIL_DIR / f"{digest}.jpg"


def _save_collection_thumbnail(
    source_path: Path, cache_path: Path, size: tuple[int, int]
) -> bool:
    try:
        with Image.open(source_path) as image:
            image = ImageOps.exif_transpose(image)
            if "A" in image.getbands():
                background = Image.new("RGB", image.size, (255, 250, 242))
                background.paste(image, mask=image.getchannel("A"))
                image = background
            else:
                image = image.convert("RGB")

            try:
                resample = Image.Resampling.LANCZOS
            except AttributeError:
                resample = Image.LANCZOS

            thumbnail = ImageOps.fit(image, size, method=resample)
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            temp = cache_path.with_suffix("." + uuid4().hex + ".tmp")
            try:
                thumbnail.save(
                    temp,
                    format="JPEG",
                    quality=CARD_THUMBNAIL_QUALITY,
                    optimize=True,
                    progressive=True,
                )
                temp.replace(cache_path)
            finally:
                temp.unlink(missing_ok=True)
            return True
    except (FileNotFoundError, OSError, UnidentifiedImageError):
        return False


@st.cache_data(show_spinner=False, max_entries=128)
def _collection_thumbnail_data_uri(path_text: str, mtime_ns: int) -> str | None:
    path = Path(path_text)
    if not path.exists():
        return None

    cache_path = _thumbnail_cache_path(path, mtime_ns, CARD_THUMBNAIL_SIZE)
    if not cache_path.exists() and not _save_collection_thumbnail(
        path, cache_path, CARD_THUMBNAIL_SIZE
    ):
        return None

    encoded = base64.b64encode(cache_path.read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


@st.cache_data(show_spinner=False, max_entries=128)
def _image_data_uri(path_text: str, mtime_ns: int) -> str | None:
    path = Path(path_text)
    if not path.exists():
        return None

    mime_type = mimetypes.guess_type(path.name)[0] or "image/webp"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def image_data_uri(path: Path) -> str | None:
    if not path.exists():
        return None
    return _image_data_uri(str(path), path.stat().st_mtime_ns)


def render_stable_photo(
    path: Path, frame_ratio: float, caption: str | None = None
) -> None:
    if not path.exists():
        st.warning("Archivo no encontrado.")
        return

    st.image(
        str(path),
        caption=caption or None,
        width="stretch",
        alt=caption or "Fotografía de la pieza",
    )
