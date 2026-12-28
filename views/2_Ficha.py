import json
import logging

import streamlit as st

from sqlalchemy import select
from src.models import CollectionItem
from src.localities import locality_coordinate_guess
from src.crud import visible_items
from src.auth import admin_unlocked
from src.viewer import display_photos
from src.crud import get_item_by_code, normalize_item_code
from src.db import get_session
from src.image_utils import public_photo
from src.item_types import item_type_label
from src.item_images import ordered_images
from src.mindat_api import MindatConfigError, update_mindat_locality
from src.navigation import switch_to_admin_edit
from src.ui import (
    render_detail_grid,
    render_page_header,
    status_label,
)
from src.wiki import load_mindat_raw, mineral_elements, mineral_formula
from src.wiki_view import render_generic_photo, render_mineral_wiki


logger = logging.getLogger(__name__)


def clean_display(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def visible_rows(rows: list[tuple[str, object]]) -> list[tuple[str, str]]:
    result = []
    for label, value in rows:
        display_value = clean_display(value)
        if display_value:
            result.append((label, display_value))
    return result


def render_visible_section(title: str, rows: list[tuple[str, str]]) -> None:
    st.markdown(f"#### {title}")
    render_detail_grid(rows)


def render_optional_section(title: str, rows: list[tuple[str, object]]) -> bool:
    visible = visible_rows(rows)
    if not visible:
        return False

    render_visible_section(title, visible)
    return True


def render_item_details(item) -> bool:
    sections = []
    if item.locality:
        locality_rows = visible_rows(
            [
                ("Localidad", item.locality.name),
                ("Mina / yacimiento", item.locality.mine),
                ("Región", item.locality.region),
                ("País", item.locality.country),
                ("ID localidad", item.locality_id),
                ("Mindat locality ID", item.locality.mindat_locality_id),
                ("Latitud", item.locality.latitude),
                ("Longitud", item.locality.longitude),
                ("Fuente Mindat", item.locality.source_url),
                ("Actualizada", item.locality.updated_at),
                ("Descripcion", item.locality.notes),
            ]
        )
        if locality_rows:
            sections.append(("Origen", locality_rows))

    index_rows = visible_rows(
        [
            ("Tipo", item_type_label(item.item_type)),
            ("Características especiales", item.special_features),
            ("Minerales secundarios", item.secondary_minerals),
            ("Peso", f"{item.weight_g:g} g" if item.weight_g is not None else ""),
            ("Dimensiones (mm)", item.dimensions),
            ("Colección", item.album),
        ]
    )
    if index_rows:
        sections.append(("Características", index_rows))

    raw = load_mindat_raw(item.mineral)
    mineral_rows = visible_rows(
        [
            ("Fórmula", mineral_formula(item.mineral, raw)),
            ("Elementos", mineral_elements(item.mineral, raw)),
            ("ID Mindat", item.mineral.mindat_id),
        ]
    )
    if mineral_rows:
        sections.append(("Mineral Mindat", mineral_rows))

    if admin_unlocked():
        private = visible_rows(
            [
                ("Notas internas", item.notes),
                ("Ubicación privada", item.storage),
                ("Compra (€)", item.purchase_price),
                ("Venta (€)", item.sale_price),
                ("Proveedor", item.acquisition_source),
                ("Fecha de adquisición", item.acquisition_date),
            ]
        )
        if private:
            sections.append(("Inventario privado", private))
    if not sections:
        st.info("Esta pieza todavía no tiene datos descriptivos adicionales.")
        return False

    for title, rows in sections:
        render_visible_section(title, rows)

    if point := locality_coordinate_guess(item.locality):
        with st.expander("Mapa de procedencia · " + point.note):
            st.map(
                [{"lat": point.latitude, "lon": point.longitude}],
                zoom=7 if "exacta" in point.note else 4,
                height=260,
            )
    if item.locality and item.locality.api_raw_json:
        try:
            raw_locality = json.loads(item.locality.api_raw_json)
        except (TypeError, ValueError):
            raw_locality = item.locality.api_raw_json
        with st.expander("Datos completos de la localidad en Mindat"):
            if isinstance(raw_locality, str):
                st.code(raw_locality, language="json")
            else:
                st.json(raw_locality)
    return True


def existing_item_images(item):
    return [
        image
        for image in ordered_images(item)
        if (path := public_photo(image.file_path)) and path.is_file()
    ]


def render_item_photos(item) -> None:
    images = existing_item_images(item)

    if not images:
        st.info("Esta pieza no tiene fotos locales disponibles.")
        st.caption("Foto genérica del mineral")
        if st.button("Buscar una imagen en Wikimedia Commons"):
            render_generic_photo(item.mineral.name)
        return

    display_photos(images, item.id)


def item_location_label(item) -> str:
    if not item.locality:
        return "Origen por completar"
    parts = [item.locality.mine, item.locality.region, item.locality.country]
    return " · ".join(part for part in parts if part) or "Origen por completar"


query_code = st.query_params.get("pieza")
default_code = (
    normalize_item_code(query_code)
    if query_code
    else st.session_state.get("selected_item_code", "")
)

if not default_code:
    render_page_header(
        "Ficha de pieza",
        "Buscar pieza",
        "Introduce el número o el código que figura en la etiqueta.",
    )
with st.expander(
    "Buscar otra pieza" if default_code else "Buscar por ID", expanded=not default_code
):
    with st.form("item_lookup", border=False):
        search_col, button_col = st.columns([3, 1])
        typed_code = search_col.text_input(
            "ID de pieza",
            value=default_code,
            placeholder="Ej: 1 o MIN-0001",
        )
        lookup_submitted = button_col.form_submit_button(
            "Buscar",
            type="primary",
            width="stretch",
        )

if lookup_submitted:
    if typed_code.strip():
        st.query_params["pieza"] = normalize_item_code(typed_code)
        st.session_state["selected_item_code"] = normalize_item_code(typed_code)
        st.rerun()
    else:
        st.warning("Escribe un ID de pieza para realizar la búsqueda.")

item_code = normalize_item_code(
    query_code or st.session_state.get("selected_item_code", typed_code)
)

db = get_session()
try:
    if item_code:
        item = get_item_by_code(db, item_code.strip())
        if not item:
            st.warning("No existe una pieza con ese ID.")
            st.stop()

        render_page_header(
            f"{item.item_code}   /   {item_type_label(item.item_type)}   /   {status_label(bool(item.sold))}",
            item.display_name or item.mineral.name,
            f"{item.mineral.name} · {item_location_label(item)}",
        )

        action_cols = st.columns([1.3, 1.1, 1.7, 1.9])
        if item.purchase_link and item.purchase_link.startswith(
            ("http://", "https://")
        ):
            action_cols[0].link_button(
                "Comprar / ver anuncio", item.purchase_link, width="stretch"
            )
        if admin_unlocked() and action_cols[1].button("Editar pieza", width="stretch"):
            switch_to_admin_edit(item.item_code)
        if admin_unlocked():
            can_update_locality = bool(
                item.locality and item.locality.mindat_locality_id
            )
            if action_cols[2].button(
                "Actualizar localización",
                disabled=not can_update_locality,
                help=(
                    "Consulta Mindat y actualiza todas las piezas vinculadas a esta localidad."
                    if can_update_locality
                    else "Asigna primero el ID de localidad Mindat desde Editar pieza."
                ),
                width="stretch",
            ):
                try:
                    with st.spinner("Consultando la localidad en Mindat..."):
                        _, message = update_mindat_locality(db, item.locality)
                    st.success(message)
                except MindatConfigError as exc:
                    st.error(str(exc))
                except LookupError as exc:
                    st.warning(str(exc))
                except Exception:
                    logger.exception(
                        "Error updating Mindat locality for item %s", item.item_code
                    )
                    st.error(
                        "No se pudo actualizar la localidad. Revisa los logs del servicio."
                    )

        pieza_tab, wiki_tab = st.tabs(["Pieza", "Wiki mineral"], on_change="rerun")

        with pieza_tab:
            left, right = st.columns([1.35, 1])
            with left:
                render_item_photos(item)

            with right:
                render_item_details(item)

            others = db.scalars(
                select(CollectionItem)
                .where(
                    visible_items(),
                    CollectionItem.id != item.id,
                    CollectionItem.mineral_id == item.mineral_id,
                )
                .order_by(CollectionItem.created_at.desc())
                .limit(4)
            ).all()
            if others:
                st.markdown("#### Del mismo material")
                for col, other in zip(st.columns(len(others)), others):
                    if col.button(
                        f"{other.item_code} · {other.display_name or other.mineral.name}",
                        width="stretch",
                    ):
                        st.query_params["pieza"] = other.item_code
                        st.rerun()
        with wiki_tab:
            if wiki_tab.open:
                render_mineral_wiki(item.mineral)
            chakra_names = ", ".join(c.name for c in item.mineral.chakras)
            zodiac_names = ", ".join(z.name for z in item.mineral.zodiac_signs)
            render_optional_section(
                "Asociaciones personales",
                [
                    ("Chakras", chakra_names),
                    ("Zodiaco", zodiac_names),
                ],
            )
    else:
        st.info("Introduce un ID para buscar una pieza.")
finally:
    db.close()
