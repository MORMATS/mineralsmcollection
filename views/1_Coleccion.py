from __future__ import annotations

from pathlib import Path
from src.image_utils import public_photo

import streamlit as st

from src.auth import admin_unlocked
from src.collection_export import build_collection_workbook
from src.crud import (
    collection_query,
    collection_counts,
    load_gallery,
    option_lists,
    visible_items,
)
from src.models import CollectionItem, MineralSpecies
from src.settings import get_setting
from sqlalchemy import select
from sqlalchemy.orm import selectinload, joinedload
from urllib.parse import quote
from src.db import get_session
from src.item_types import (
    ITEM_TYPE_FILTER_ALL,
    item_type_filter_label,
    item_type_from_filter,
    item_type_label,
    normalize_item_type,
)
from src.item_images import ordered_images
from src.labels import (
    generate_labels_pdf,
    labels_preview_html,
    mineral_label_from_item,
)
from src.navigation import (
    clear_collection_filters,
    collection_filters,
    switch_to_admin_edit,
    switch_to_item,
)
from src.ui import (
    render_collection_card,
    render_metric_cards,
    render_page_header,
    render_section_heading,
)


GALLERY_PAGE_SIZE_OPTIONS = [12, 24, 48, "Todos"]
LABEL_SELECTION_KEY = "collection_label_selection"
LABEL_PANEL_KEY = "collection_labels_open"
EXCEL_SELECTION_KEY = "collection_excel_selection"
EXCEL_PANEL_KEY = "collection_excel_open"
FILTER_WIDGET_KEYS = (
    "collection_search",
    "collection_album",
    "collection_favorites",
    "collection_type",
    "collection_status",
    "collection_mineral",
    "collection_country",
    "collection_chakra",
    "collection_sort",
    "collection_page_number",
    "collection_page_size",
)


def cover_image_path(item) -> Path | None:
    for image in ordered_images(item):
        path = public_photo(image.file_path)
        if path and path.is_file():
            return path
    return None


def item_label(item) -> str:
    return item.display_name or item.mineral.name


def reset_collection_view() -> None:
    for key in FILTER_WIDGET_KEYS:
        st.session_state.pop(key, None)
    clear_collection_filters()
    st.query_params.clear()


def parse_locality_ids(value: object) -> list[int]:
    if not value:
        return []

    raw_value = value[0] if isinstance(value, list) else value
    locality_ids = []
    for chunk in str(raw_value).split(","):
        try:
            locality_ids.append(int(chunk.strip()))
        except ValueError:
            continue
    return [locality_id for locality_id in locality_ids if locality_id > 0]


def render_gallery(items) -> None:
    item_covers = [(item, cover_image_path(item)) for item in items]

    for row_start in range(0, len(item_covers), 4):
        cols = st.columns(4)
        for offset, (item, cover_path) in enumerate(
            item_covers[row_start : row_start + 4]
        ):
            with cols[offset]:
                render_collection_card(
                    item_code=item.item_code,
                    item_type=item.item_type,
                    title=item_label(item),
                    mineral_name=item.mineral.name,
                    country=item.locality.country if item.locality else None,
                    sold=bool(item.sold),
                    cover_path=cover_path,
                )
                if st.button(
                    "Ver ficha",
                    key=f"open_item_{item.id}",
                    width="stretch",
                    type="primary",
                ):
                    switch_to_item(item.item_code)


def paginated_items(db, query, total):
    if total <= 12:
        return load_gallery(db, query)
    control, page, info = st.columns([1, 1, 2])
    options = GALLERY_PAGE_SIZE_OPTIONS
    size = control.selectbox(
        "Piezas por página",
        options,
        index=3 if total <= 24 else 1,
        key="collection_page_size",
    )
    if size == "Todos":
        return load_gallery(db, query)
    pages = (total + size - 1) // size
    current = page.number_input("Página", 1, pages, key="collection_page_number")
    info.caption(f"Página {current} de {pages} · {total} resultados")
    return load_gallery(db, query.limit(size).offset((current - 1) * size))


def render_labels_panel(items: list) -> None:
    item_by_code = {item.item_code: item for item in items}
    valid_codes = list(item_by_code)
    current_selection = [
        code
        for code in st.session_state.get(LABEL_SELECTION_KEY, [])
        if code in item_by_code
    ]
    st.session_state[LABEL_SELECTION_KEY] = current_selection

    with st.container(border=True):
        title_col, close_col = st.columns([5, 1])
        with title_col:
            render_section_heading(
                "Etiquetas",
                "Elige las piezas. Cada etiqueta mide exactamente 30 × 15 mm en el PDF.",
                aside="Vista previa ×2",
            )
        if close_col.button("Cerrar", key="close_collection_labels", width="stretch"):
            st.session_state[LABEL_PANEL_KEY] = False
            st.rerun()

        action_col, clear_col = st.columns(2)
        if action_col.button(
            "Seleccionar todos",
            key="select_all_collection_labels",
            width="stretch",
        ):
            st.session_state[LABEL_SELECTION_KEY] = valid_codes
            st.rerun()
        if clear_col.button(
            "Limpiar selección",
            key="clear_collection_labels",
            width="stretch",
        ):
            st.session_state[LABEL_SELECTION_KEY] = []
            st.rerun()

        selected_codes = st.multiselect(
            "Piezas para imprimir",
            valid_codes,
            key=LABEL_SELECTION_KEY,
            format_func=lambda code: f"{code} · {item_label(item_by_code[code])}",
            placeholder="Selecciona una o varias piezas",
        )
        selected_labels = [
            mineral_label_from_item(item_by_code[code]) for code in selected_codes
        ]

        if not selected_labels:
            st.info("Selecciona al menos una pieza para ver sus etiquetas.")
            return

        st.caption(
            f"Vista previa de {len(selected_labels)} etiqueta(s). "
            "El PDF las distribuye en hojas A4, listas para imprimir al 100 % de escala."
        )
        st.iframe(
            labels_preview_html(selected_labels),
            height=500,
        )
        qr = st.checkbox("Incluir código QR en las etiquetas")
        urls = None
        if qr:
            base = st.text_input(
                "Dirección pública",
                get_setting("PUBLIC_URL", "https://isminerals.neodataglobal.com"),
            )
            if not base.startswith(("http://", "https://")):
                st.warning("Indica una dirección web completa.")
                return
            urls = [
                base.rstrip("/") + "/ficha?pieza=" + quote(code, safe="")
                for code in selected_codes
            ]
            st.caption(
                "El PDF reserva 12 mm a la derecha para el QR. La vista previa muestra el texto."
            )
        pdf_data = generate_labels_pdf(selected_labels, urls)
        st.download_button(
            "Descargar PDF de etiquetas",
            data=pdf_data,
            file_name="etiquetas-minerales.pdf",
            mime="application/pdf",
            type="primary",
            width="stretch",
        )


def render_excel_panel(items: list) -> None:
    item_by_code = {item.item_code: item for item in items}
    valid_codes = list(item_by_code)
    current_selection = [
        code
        for code in st.session_state.get(EXCEL_SELECTION_KEY, [])
        if code in item_by_code
    ]
    st.session_state[EXCEL_SELECTION_KEY] = current_selection

    with st.container(border=True):
        title_col, close_col = st.columns([5, 1])
        with title_col:
            render_section_heading(
                "Exportar a Excel",
                "Selecciona las piezas que quieres incluir. La lista respeta los filtros actuales.",
                aside="Excel · .xlsx",
            )
        if close_col.button("Cerrar", key="close_collection_excel", width="stretch"):
            st.session_state[EXCEL_PANEL_KEY] = False
            st.rerun()

        action_col, clear_col = st.columns(2)
        if action_col.button(
            "Seleccionar todas",
            key="select_all_collection_excel",
            width="stretch",
        ):
            st.session_state[EXCEL_SELECTION_KEY] = valid_codes
            st.rerun()
        if clear_col.button(
            "Limpiar selección",
            key="clear_collection_excel",
            width="stretch",
        ):
            st.session_state[EXCEL_SELECTION_KEY] = []
            st.rerun()

        selected_codes = st.multiselect(
            "Piezas para exportar",
            valid_codes,
            key=EXCEL_SELECTION_KEY,
            format_func=lambda code: f"{code} · {item_label(item_by_code[code])}",
            placeholder="Selecciona una o varias piezas",
        )

        if not selected_codes:
            st.info("Selecciona al menos una pieza para preparar el archivo Excel.")
            return

        selected_code_set = set(selected_codes)
        selected_items = [item for item in items if item.item_code in selected_code_set]
        st.caption(
            f"El archivo incluirá {len(selected_items)} pieza(s), con datos de inventario, "
            "material principal y procedencia."
        )
        workbook_data = build_collection_workbook(selected_items)
        st.download_button(
            "Descargar Excel",
            data=workbook_data,
            file_name=f"coleccion-minerales-{len(selected_items)}-piezas.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            icon=":material/download:",
            type="primary",
            width="stretch",
        )


render_page_header(
    "Galería",
    "Colección completa",
    "Busca por código, nombre, mineral o características.",
    meta=["Piezas únicas", "Ficha detallada", "Filtros rápidos"],
)
db = get_session()

try:
    opts = option_lists(db)
    active_map_filters = collection_filters()
    map_locality_ids = parse_locality_ids(active_map_filters.get("localidades"))
    map_zone_label = active_map_filters.get("zona", "")
    requested_country = active_map_filters.get("pais", "")
    requested_item_type = active_map_filters.get("tipo", "")
    default_item_type_filter = ITEM_TYPE_FILTER_ALL
    if requested_item_type:
        default_item_type_filter = item_type_filter_label(
            normalize_item_type(requested_item_type)
        )

    with st.container(border=False):
        search_col, type_col, sold_col = st.columns([2, 1, 1])
        text = search_col.text_input(
            "Buscar texto o ID",
            placeholder="Ej.: 1, MIN-0001 o cuarzo",
            key="collection_search",
            live="300ms",
            type="search",
            max_chars=200,
        )
        type_filter = type_col.selectbox(
            "Tipo",
            opts["item_types"],
            index=opts["item_types"].index(default_item_type_filter),
            key="collection_type",
        )
        sold_filter = sold_col.selectbox(
            "Estado",
            ["Todos", "Disponible", "Vendido"],
            key="collection_status",
            index=["Todos", "Disponible", "Vendido"].index(active_map_filters["estado"])
            if active_map_filters.get("estado") in ("Disponible", "Vendido")
            else 0,
        )

        with st.expander(
            "Más filtros y ordenación",
            expanded=bool(requested_country or map_locality_ids),
        ):
            mineral_col, country_col, chakra_col, sort_col = st.columns(4)
            mineral = mineral_col.selectbox(
                "Mineral",
                opts["minerals"],
                key="collection_mineral",
                index=opts["minerals"].index(active_map_filters["mineral"])
                if active_map_filters.get("mineral") in opts["minerals"]
                else 0,
            )
            default_country_index = (
                opts["countries"].index(requested_country)
                if requested_country in opts["countries"]
                else 0
            )
            country = country_col.selectbox(
                "Ubicación / país",
                opts["countries"],
                index=default_country_index,
                key="collection_country",
            )
            chakra = chakra_col.selectbox(
                "Chakra", opts["chakras"], key="collection_chakra"
            )
            sort_mode = sort_col.selectbox(
                "Ordenar",
                ["Más recientes", "Nombre A–Z", "ID ascendente", "Disponibles primero"],
                key="collection_sort",
            )

            albums = db.scalars(
                select(CollectionItem.album)
                .where(visible_items(), CollectionItem.album.is_not(None))
                .distinct()
                .order_by(CollectionItem.album)
            ).all()
            album = (
                st.selectbox("Colección", ["Todas", *albums], key="collection_album")
                if albums
                else "Todas"
            )
            favorites = admin_unlocked() and st.checkbox(
                "Solo favoritas", key="collection_favorites"
            )
        active_filter_count = (
            int(album != "Todas")
            + int(favorites)
            + sum(
                (
                    bool(text.strip()),
                    type_filter != ITEM_TYPE_FILTER_ALL,
                    sold_filter != "Todos",
                    mineral != "Todos",
                    country != "Todos",
                    chakra != "Todos",
                    bool(map_locality_ids),
                )
            )
        )
        if active_filter_count:
            st.button(
                f"Limpiar filtros ({active_filter_count})",
                icon=":material/filter_alt_off:",
                key="collection_reset_filters",
                on_click=reset_collection_view,
            )

    sold = None
    if sold_filter == "Disponible":
        sold = False
    elif sold_filter == "Vendido":
        sold = True
    selected_item_type = item_type_from_filter(type_filter)

    if map_locality_ids or requested_country:
        zone_name = map_zone_label or "zona seleccionada"
        st.info(f"Filtro de mapa activo: {zone_name}.")
        st.button("Quitar filtro del mapa", on_click=reset_collection_view)

    query = collection_query(
        db,
        text=text,
        sold=sold,
        item_type=selected_item_type,
        mineral_name=mineral,
        country=country,
        chakra=chakra,
        locality_ids=map_locality_ids,
        order=sort_mode,
        album=None if album == "Todas" else album,
        favorites=favorites,
    )
    total, sold_count, mineral_count, pendant_count, fossil_count = collection_counts(
        db, query
    )
    available_count = total - sold_count
    with st.expander(
        f"{total} resultados · {available_count} disponibles · {sold_count} vendidas"
    ):
        render_metric_cards(
            [
                ("Resultados", total, "Piezas encontradas"),
                ("Minerales", mineral_count, item_type_label("mineral", plural=True)),
                ("Colgantes", pendant_count, item_type_label("pendant", plural=True)),
                ("Fósiles", fossil_count, item_type_label("fossil", plural=True)),
                ("Estado", f"{available_count}/{sold_count}", "Disponibles / vendidas"),
            ]
        )

    if not total:
        st.info("No hay piezas que coincidan con los filtros actuales.")
        st.button("Restablecer búsqueda", on_click=reset_collection_view)
        st.stop()
    view_col, labels_col, excel_col = st.columns([2, 1, 1])
    view = view_col.radio(
        "Vista", ["Galería", "Tabla"], horizontal=True, label_visibility="collapsed"
    )
    if labels_col.button(
        "Imprimir etiquetas", icon=":material/label:", width="stretch"
    ):
        st.session_state[LABEL_PANEL_KEY] = True
    if admin_unlocked() and excel_col.button(
        "Exportar Excel", icon=":material/table_view:", width="stretch"
    ):
        st.session_state[EXCEL_PANEL_KEY] = True
    if st.session_state.get(LABEL_PANEL_KEY):
        render_labels_panel(load_gallery(db, query))
    if admin_unlocked() and st.session_state.get(EXCEL_PANEL_KEY):
        render_excel_panel(
            db.scalars(
                query.options(
                    joinedload(CollectionItem.locality),
                    selectinload(CollectionItem.images),
                    joinedload(CollectionItem.mineral).selectinload(
                        MineralSpecies.chakras
                    ),
                    joinedload(CollectionItem.mineral).selectinload(
                        MineralSpecies.zodiac_signs
                    ),
                )
            ).all()
        )

    visible = paginated_items(db, query, total)
    render_section_heading("Piezas", aside=f"{total} resultado(s)")
    if view == "Galería":
        render_gallery(visible)
    else:
        selection = st.dataframe(
            [
                {
                    "Código": i.item_code,
                    "Pieza": item_label(i),
                    "Material": i.mineral.name,
                    "Tipo": item_type_label(i.item_type),
                    "País": i.locality.country if i.locality else "",
                    "Estado": "Vendido" if i.sold else "Disponible",
                    "Peso (g)": i.weight_g,
                }
                for i in visible
            ],
            width="stretch",
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
        )
        if selection.selection.rows:
            switch_to_item(visible[selection.selection.rows[0]].item_code)
    if admin_unlocked() and visible:
        lookup = {i.item_code: f"{i.item_code} · {item_label(i)}" for i in visible}
        edit_code = st.selectbox("Edición rápida", list(lookup), format_func=lookup.get)
        if st.button("Editar pieza seleccionada"):
            switch_to_admin_edit(edit_code)
finally:
    db.close()
