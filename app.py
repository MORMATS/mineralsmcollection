import logging
import os
from pathlib import Path
from src.image_utils import public_photo

import streamlit as st
from sqlalchemy import func, select

from src.auth import admin_unlocked, render_admin_sidebar
from src.crud import get_item_by_code, visible_items, collection_counts, load_gallery
from src.db import get_session
from src.errors import is_schema_migration_error
from src.item_images import ordered_images
from src.models import CollectionItem, MineralSpecies
from src.navigation import (
    admin_data_page,
    admin_edit_page,
    admin_import_page,
    admin_localities_page,
    collection_page,
    item_page,
    map_page,
    switch_to_collection,
    switch_to_item,
    wiki_page,
)
from src.settings import is_production
from src.ui import (
    render_collection_card,
    render_exhibit,
    render_global_styles,
    render_metric_cards,
    render_section_heading,
)


st.set_page_config(page_title="Minerales", page_icon=":gem:", layout="wide")
render_global_styles()
logger = logging.getLogger(__name__)


def cover_image_path(item: CollectionItem) -> Path | None:
    for image in ordered_images(item):
        path = public_photo(image.file_path)
        if path and path.is_file():
            return path
    return None


def item_label(item: CollectionItem) -> str:
    return item.display_name or item.mineral.name


def home_page() -> None:
    db = get_session()
    try:
        feed = select(CollectionItem).where(visible_items())
        total_items, sold_items, mineral_items, pendant_items, fossil_items = (
            collection_counts(db, feed)
        )
        total_minerals = db.scalar(select(func.count(MineralSpecies.id)))
        available_items = total_items - sold_items
        featured = load_gallery(
            db,
            feed.where(CollectionItem.images.any())
            .order_by(CollectionItem.featured.desc(), CollectionItem.created_at.desc())
            .limit(6),
        )
        hero = next((i for i in featured if cover_image_path(i)), None)
        render_exhibit(hero, cover_image_path(hero) if hero else None)
        explore_col, map_col, wiki_col = st.columns(3)
        if explore_col.button(
            "Explorar colección",
            icon=":material/grid_view:",
            type="primary",
            width="stretch",
        ):
            switch_to_collection()
        if map_col.button(
            "Mapa de orígenes", icon=":material/travel_explore:", width="stretch"
        ):
            st.switch_page(map_page())
        if wiki_col.button(
            "Wiki mineral", icon=":material/menu_book:", width="stretch"
        ):
            st.switch_page(wiki_page())
        render_metric_cards(
            [
                ("Piezas", total_items, f"{available_items} disponibles"),
                ("Minerales", mineral_items, f"{total_minerals} fichas de referencia"),
                ("Colgantes", pendant_items, "Piezas tipo joya"),
                ("Fósiles", fossil_items, "Ejemplares paleontológicos"),
                ("Vendidas", sold_items, "Histórico de la colección"),
            ]
        )

        with st.expander("Buscar una ficha por código", icon=":material/search:"):
            with st.form("home_item_lookup"):
                item_code = st.text_input(
                    "ID o código de pieza", placeholder="12 o MIN-0012"
                )
                if st.form_submit_button("Abrir ficha"):
                    if get_item_by_code(db, item_code) is None:
                        st.warning("No hay una pieza publicada con ese código.")
                    else:
                        switch_to_item(item_code)
        latest_items = load_gallery(
            db,
            feed.order_by(
                CollectionItem.created_at.desc(), CollectionItem.id.desc()
            ).limit(4),
        )
        if latest_items:
            render_section_heading(
                "Últimas piezas",
                None,
                aside="Novedades",
            )
            cols = st.columns(min(len(latest_items), 4))
            for col, item in zip(cols, latest_items):
                with col:
                    render_collection_card(
                        item_code=item.item_code,
                        item_type=item.item_type,
                        title=item_label(item),
                        mineral_name=item.mineral.name,
                        country=item.locality.country if item.locality else None,
                        sold=bool(item.sold),
                        cover_path=cover_image_path(item),
                    )
                    if st.button(
                        "Ver ficha",
                        key=f"home_open_item_{item.id}",
                        width="stretch",
                    ):
                        switch_to_item(item.item_code)
    finally:
        db.close()


public_pages = [
    st.Page(home_page, title="Inicio", icon=":material/home:", default=True),
    collection_page(),
    map_page(),
    item_page(),
    wiki_page(),
]

admin_pages = [
    admin_edit_page(),
    st.Page(
        "views/9_Inventario.py",
        title="Inventario",
        icon=":material/inventory_2:",
        url_path="inventario",
    ),
    admin_localities_page(),
    admin_data_page(),
    admin_import_page(),
]

pages = {"Catálogo": public_pages}
if admin_unlocked():
    pages["Administración"] = admin_pages


def handle_map_link_navigation() -> None:
    map_item = st.query_params.get("map_item")
    map_country = st.query_params.get("map_pais")
    map_localities = st.query_params.get("map_localidades")
    map_zone = st.query_params.get("map_zona")
    map_type = st.query_params.get("map_tipo")
    status = st.query_params.get("map_estado")
    mineral = st.query_params.get("map_mineral")

    if map_item:
        st.query_params.clear()
        switch_to_item(map_item)

    if map_country or map_localities:
        st.query_params.clear()
        switch_to_collection(
            country=map_country,
            locality_ids=map_localities,
            zone=map_zone,
            item_type=map_type,
            status=status,
            mineral=mineral,
        )


selected_page = st.navigation(
    pages if admin_unlocked() else public_pages, position="top"
)
handle_map_link_navigation()
render_admin_sidebar()
if os.environ.get("ISMINERALS_PREVIEW") == "1":
    st.caption(
        "Vista previa local · Datos de ejemplo · Los cambios quedan separados de tu colección."
    )
try:
    selected_page.run()
except Exception as exc:
    logger.exception("Unhandled application error")
    if is_schema_migration_error(exc):
        st.error(
            "La base de datos necesita una actualización. Ejecuta las migraciones y reinicia el servicio."
        )
    elif is_production():
        st.error(
            "No se pudo cargar esta vista. Revisa el servicio o inténtalo de nuevo más tarde."
        )
    else:
        raise
