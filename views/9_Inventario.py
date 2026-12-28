from datetime import timedelta
import logging
import streamlit as st
from sqlalchemy import select, func, String
from sqlalchemy.orm import joinedload, selectinload
from src.auth import require_admin_access
from src.batch import TEMPLATE, parse_rows, validate_rows, import_rows
from src.crud import record, delete_collection_item
from src.db import get_session
from src.image_utils import EXTENSIONS, resolve_uploaded_path
from src.models import CollectionItem as Piece, ItemEvent, Locality, utc_now
from src.navigation import switch_to_admin_edit
from src.ui import render_page_header, render_metric_cards

require_admin_access()
render_page_header(
    "Administración",
    "Inventario",
    "Gestiona altas, ventas, borradores y archivos desde un solo lugar.",
)
if msg := st.session_state.pop("inventory_notice", None):
    st.success(msg)
mode = st.radio(
    "Herramienta",
    ["Resumen", "Piezas", "Importar lote", "Diagnóstico", "Actividad", "Papelera"],
    horizontal=True,
    label_visibility="collapsed",
)
active = select(Piece).where(Piece.deleted_at.is_(None))


def notice(message):
    st.session_state.inventory_notice = message
    st.rerun()


def batch():
    st.download_button(
        "Descargar plantilla CSV", TEMPLATE, "plantilla-piezas.csv", "text/csv"
    )
    st.caption(
        "Completa la plantilla y súbela en CSV o XLSX. Utiliza Mineral, Fósil o Colgante. Separa varias fotos con |, por ejemplo frente.jpg|dorso.jpeg."
    )
    version = st.session_state.get("batch_version", 0)
    file = st.file_uploader("Plantilla", type=["csv", "xlsx"], key=f"book{version}")
    uploads = st.file_uploader(
        "Fotografías del lote",
        type=EXTENSIONS,
        accept_multiple_files=True,
        key=f"lot{version}",
    )
    if not file:
        return
    photos = {p.name: p for p in uploads}
    if len(photos) != len(uploads):
        st.error("Hay fotos con nombres repetidos.")
        return
    try:
        file.seek(0)
        rows = parse_rows(file)
        st.dataframe(rows, hide_index=True, width="stretch")
        errors, warnings = validate_rows(db, rows, photos)
        if errors:
            st.error("\n\n".join(errors))
            return
        if warnings:
            st.warning("\n\n".join(warnings))
        publish = st.checkbox("Publicar directamente en la galería")
        confirm = st.checkbox(f"He revisado las {len(rows)} piezas")
        if st.button("Importar lote", type="primary", disabled=not confirm):
            with st.spinner("Guardando piezas y fotos…"):
                import_rows(db, rows, photos, publish)
            st.session_state.batch_version = version + 1
            notice(
                f"{len(rows)} piezas importadas "
                + ("y publicadas." if publish else "como borradores.")
            )
    except ValueError as exc:
        st.error(str(exc))
    except Exception:
        logging.exception("Fallo al importar lote")
        st.error("No se pudo importar el lote. Revisa el formato y los archivos.")


def summary():
    count, drafts, bought, sales, profit = db.execute(
        select(
            func.count(),
            func.count().filter(Piece.published.is_(False)),
            func.sum(Piece.purchase_price),
            func.sum(Piece.sale_price).filter(Piece.sold),
            func.sum(Piece.sale_price - Piece.purchase_price).filter(Piece.sold),
        ).where(Piece.deleted_at.is_(None))
    ).one()

    def eur(n):
        return f"{n or 0:,.2f} €".replace(",", " ").replace(".", ",")

    render_metric_cards(
        [
            ("Inventario", count, f"{drafts} borradores"),
            ("Inversión", eur(bought), "Compras registradas"),
            ("Ventas", eur(sales), "Piezas vendidas"),
            ("Beneficio", eur(profit), "Ventas con ambos precios"),
        ]
    )
    if count:
        a, b = st.columns(2)
        for col, title, field in [
            (a, "Procedencias", func.coalesce(Locality.country, "Sin país")),
            (
                b,
                "Altas por mes",
                func.substr(func.cast(Piece.created_at, String), 1, 7),
            ),
        ]:
            rows = db.execute(
                select(field, func.count(Piece.id))
                .select_from(Piece)
                .outerjoin(Piece.locality)
                .where(Piece.deleted_at.is_(None))
                .group_by(field)
                .order_by(field)
            ).all()
            col.subheader(title)
            col.bar_chart(
                [{"Grupo": key, "Piezas": value} for key, value in rows],
                x="Grupo",
                y="Piezas",
                color="#397864",
            )
    if st.button("Añadir pieza", type="primary"):
        st.session_state.next_template = "__empty_item_template__"
        switch_to_admin_edit()


def edit_many():
    state = st.selectbox(
        "Mostrar",
        [
            "Todas",
            "Borradores",
            "Publicadas",
            "Favoritas",
            "Sin fotos",
            "Sin procedencia",
        ],
    )
    query = active
    filters = {
        "Borradores": ~Piece.published,
        "Publicadas": Piece.published,
        "Favoritas": Piece.favorite,
        "Sin fotos": ~Piece.images.any(),
        "Sin procedencia": Piece.locality_id.is_(None),
    }
    if state in filters:
        query = query.where(filters[state])
    items = db.scalars(
        query.options(joinedload(Piece.mineral)).order_by(Piece.created_at.desc())
    ).all()
    if not items:
        st.info("No hay piezas para esta selección.")
        return
    table = [
        {
            "Código": i.item_code,
            "Nombre": i.display_name or i.mineral.name,
            "Estado": "Publicada" if i.published else "Borrador",
            "Colección": i.album,
            "Ubicación": i.storage,
            "Compra": i.purchase_price,
            "Venta": i.sale_price,
            "Favorita": i.favorite,
        }
        for i in items
    ]
    selection = st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="multi-row",
        key="bulk" + state + str(st.session_state.get("inventory_version", 0)),
    )
    selected = [items[i] for i in selection.selection.rows if i < len(items)]
    if not selected:
        st.caption("Selecciona filas para editar, publicar o mover varias piezas.")
        return
    if len(selected) == 1 and st.button("Editar pieza", type="primary"):
        switch_to_admin_edit(selected[0].item_code)
    options = {
        "Publicar": ("published", True),
        "Pasar a borrador": ("published", False),
        "Destacar": ("featured", True),
        "Quitar destacado": ("featured", False),
        "Favorita": ("favorite", True),
        "Quitar favorita": ("favorite", False),
        "Cambiar ubicación": ("storage", None),
        "Cambiar colección": ("album", None),
        "Papelera": ("deleted_at", utc_now()),
    }
    action = st.selectbox("Acción en grupo", list(options))
    field, value = options[action]
    if value is None:
        value = st.text_input("Nuevo valor", max_chars=120).strip() or None
    confirm = st.checkbox(
        f"Aplicar «{action}» a {len(selected)} piezas",
        key=f"apply_{field}_{action}_{[i.id for i in selected]}",
    )
    if st.button("Aplicar cambios", disabled=not confirm):
        for item in selected:
            setattr(item, field, value)
            record(db, item, action)
        db.commit()
        st.session_state.inventory_version = (
            st.session_state.get("inventory_version", 0) + 1
        )
        notice("Selección actualizada.")


def diagnose():
    issues = []
    hashes = {}
    for i in db.scalars(active.options(selectinload(Piece.images))):
        missing = []
        if not i.locality_id:
            missing.append("Sin procedencia")
        if not i.images:
            missing.append("Sin fotos")
        if not i.weight_g or not i.dimensions:
            missing.append("Medidas incompletas")
        for im in i.images:
            for path in [im.file_path, im.original_path]:
                if path and not (
                    (target := resolve_uploaded_path(path)) and target.is_file()
                ):
                    missing.append("Archivo ausente")
            if im.digest:
                earlier = hashes.setdefault(im.digest, i.item_code)
                if earlier != i.item_code:
                    missing.append(f"Foto compartida con {earlier}")
        if missing:
            issues.append({"Pieza": i.item_code, "Revisar": " · ".join(missing)})
    if issues:
        sel = st.dataframe(
            issues, hide_index=True, on_select="rerun", selection_mode="single-row"
        )
        if sel.selection.rows:
            switch_to_admin_edit(issues[sel.selection.rows[0]]["Pieza"])
    else:
        st.success("Inventario sin incidencias.")


def trash():
    st.caption(
        "Puedes recuperar las piezas durante 30 días. Después se eliminan al ejecutar la limpieza programada."
    )
    items = db.scalars(
        select(Piece)
        .where(Piece.deleted_at.is_not(None))
        .order_by(Piece.deleted_at.desc())
    ).all()
    for item in items:
        a, b, c = st.columns([3, 1, 1])
        a.write(f"{item.item_code} · {item.display_name or item.mineral.name}")
        a.caption(
            "Recuperable hasta "
            + (item.deleted_at + timedelta(days=30)).strftime("%d/%m/%Y")
        )
        if b.button("Restaurar", key=f"restore{item.id}"):
            item.deleted_at = None
            record(db, item, "Restaurada")
            db.commit()
            notice("Pieza restaurada.")
        with c.popover("Eliminar"):
            st.warning("Se borrarán la pieza y todas sus fotos de forma permanente.")
            if st.button("Confirmar borrado definitivo", key=f"erase{item.id}"):
                record(db, item, "Borrado definitivo")
                _, failed = delete_collection_item(db, item)
                notice(
                    "Pieza borrada."
                    if not failed
                    else "Pieza borrada con fotos pendientes de eliminar."
                )


with get_session() as db:
    if mode == "Resumen":
        summary()
    elif mode == "Importar lote":
        batch()
    elif mode == "Piezas":
        edit_many()
    elif mode == "Diagnóstico":
        diagnose()
    elif mode == "Papelera":
        trash()
    else:
        history = db.execute(
            select(ItemEvent.created_at, ItemEvent.code, ItemEvent.action)
            .order_by(ItemEvent.id.desc())
            .limit(500)
        ).all()
        st.dataframe(
            [{"Fecha UTC": d, "Pieza": c, "Acción": a} for d, c, a in history],
            hide_index=True,
            width="stretch",
        )
