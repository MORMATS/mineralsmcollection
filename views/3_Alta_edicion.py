import streamlit as st
from sqlalchemy import select, func
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from src.auth import require_admin_access
from src.db import get_session
from src.crud import reserve_code, record
from src.photo_editor import photo_tray, apply_photos
from src.models import utc_now
from src.navigation import switch_to_item
from src.image_utils import delete_uploaded_images
from datetime import date
import logging
from uuid import uuid4
from urllib.parse import urlparse
from src.item_types import ITEM_TYPE_LABELS, item_type_label, normalize_item_type
from src.localities import get_or_create_locality, has_locality_data, locality_label
from src.mindat_api import MindatConfigError, get_mindat_locality_data
from src.models import MineralSpecies, CollectionItem, Locality
from src.image_utils import ImageUploadError
from src.ui import render_page_header


NEW_LOCALITY_OPTION = "__new_locality__"
NO_LOCALITY_OPTION = "__no_locality__"
LOCALITY_OPTION_PREFIX = "locality:"
EMPTY_ITEM_TEMPLATE_OPTION = "__empty_item_template__"


def clean_text(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    return value or None


def parse_coordinate(
    value: str, label: str, minimum: float, maximum: float
) -> float | None:
    clean_value = clean_text(value)
    if clean_value is None:
        return None

    try:
        coordinate = float(clean_value.replace(",", "."))
    except ValueError as exc:
        raise ValueError(f"{label} debe ser un número válido.") from exc

    if not minimum <= coordinate <= maximum:
        raise ValueError(f"{label} debe estar entre {minimum:g} y {maximum:g}.")
    return coordinate


def parse_optional_positive_int(value: str, label: str) -> int | None:
    clean_value = clean_text(value)
    if clean_value is None:
        return None
    try:
        parsed = int(clean_value)
    except ValueError as exc:
        raise ValueError(f"{label} debe ser un numero entero positivo.") from exc
    if parsed <= 0:
        raise ValueError(f"{label} debe ser un numero entero positivo.")
    return parsed


def locality_option_value(locality_id: int) -> str:
    return f"{LOCALITY_OPTION_PREFIX}{locality_id}"


def locality_id_from_option(option: str) -> int | None:
    if not option.startswith(LOCALITY_OPTION_PREFIX):
        return None
    try:
        return int(option.removeprefix(LOCALITY_OPTION_PREFIX))
    except ValueError:
        return None


def locality_option_label(option: str, locality_by_id: dict[int, Locality]) -> str:
    if option == NEW_LOCALITY_OPTION:
        return "Añadir nueva localidad…"
    if option == NO_LOCALITY_OPTION:
        return "Sin localidad"

    locality_id = locality_id_from_option(option)
    if locality_id not in locality_by_id:
        return option
    locality = locality_by_id[locality_id]
    identifier = (
        f"Mindat {locality.mindat_locality_id}"
        if locality.mindat_locality_id
        else f"ID {locality.id}"
    )
    return f"{locality_label(locality)} · {identifier}"


def enrich_locality_from_mindat(
    mindat_locality_id: int | None,
    locality_name: str,
    mine: str,
    region: str,
    country: str,
    latitude: float | None,
    longitude: float | None,
) -> tuple[str, str, str, str, float | None, float | None]:
    if not mindat_locality_id:
        return locality_name, mine, region, country, latitude, longitude

    needs_text = any(
        not clean_text(value) for value in (locality_name, mine, region, country)
    )
    needs_coordinates = latitude is None or longitude is None
    if not needs_text and not needs_coordinates:
        return locality_name, mine, region, country, latitude, longitude

    try:
        data = get_mindat_locality_data(mindat_locality_id)
    except MindatConfigError:
        return locality_name, mine, region, country, latitude, longitude
    except Exception:
        st.warning(
            "No se pudo consultar Mindat para esa localidad. Se guardaran los datos manuales."
        )
        return locality_name, mine, region, country, latitude, longitude

    if not data:
        return locality_name, mine, region, country, latitude, longitude

    return (
        locality_name or str(data.get("name") or ""),
        mine or str(data.get("mine") or ""),
        region or str(data.get("region") or ""),
        country or str(data.get("country") or ""),
        latitude if latitude is not None else data.get("latitude"),
        longitude if longitude is not None else data.get("longitude"),
    )


def apply_locality(
    db,
    item: CollectionItem,
    existing_locality: Locality | None,
    mindat_locality_id: int | None,
    locality_name: str,
    mine: str,
    region: str,
    country: str,
    latitude: float | None,
    longitude: float | None,
) -> None:
    if existing_locality is not None:
        item.locality = existing_locality
        return

    if not has_locality_data(
        locality_name, mine, region, country, latitude, longitude, mindat_locality_id
    ):
        item.locality = None
        return

    item.locality = get_or_create_locality(
        db,
        mindat_locality_id=mindat_locality_id,
        name=locality_name,
        mine=mine,
        region=region,
        country=country,
        latitude=latitude,
        longitude=longitude,
    )


def clear_editor():
    state.pop("draft_values", None)
    state.pop("editor_token", None)
    state.pop("draft_source", None)
    state.pop("tray_" + key, None)


def remember():
    state["draft_values"] = {k: v for k, v in state.items() if k.startswith(prefix)}
    state["draft_source"] = (editing, code)


require_admin_access()
state = st.session_state
render_page_header(
    "Inventario",
    "Alta y edición",
    "Añade una pieza, reutiliza otra o completa un borrador.",
)
if msg := state.pop("editor_message", None):
    st.success(msg)
if warning := state.pop("file_warning", None):
    st.warning(warning)

db = get_session()
try:
    requested = state.pop("editing_item_code", None)
    last = state.get("draft_source", (False, None))
    search = ""
    if (db.scalar(select(func.count(CollectionItem.id))) or 0) > 250:
        search = st.text_input(
            "Filtrar piezas por nombre, mineral o código",
            key="find_source",
            placeholder="Se muestran las 250 más recientes",
        )
    choices_query = select(
        CollectionItem.item_code,
        CollectionItem.display_name,
        MineralSpecies.name,
        CollectionItem.published,
    ).join(CollectionItem.mineral)
    include = [requested, last[1], state.get("next_template")]
    if search:
        from sqlalchemy import or_
        from src.crud import normalize_item_code

        pattern = f"%{search}%"
        choices_query = choices_query.where(
            or_(
                CollectionItem.item_code.ilike(pattern),
                CollectionItem.item_code == normalize_item_code(search),
                CollectionItem.display_name.ilike(pattern),
                MineralSpecies.name.ilike(pattern),
                CollectionItem.item_code.in_(include),
            )
        )
    choices = db.execute(
        choices_query.where(CollectionItem.deleted_at.is_(None))
        .order_by(
            CollectionItem.item_code.in_([c for c in include if c]).desc(),
            CollectionItem.created_at.desc(),
        )
        .limit(250)
    ).all()
    labels = {
        c: f"{c} · {title or name}" + ("" if pub else " · Borrador")
        for c, title, name, pub in choices
    }
    if requested or "next_template" in state:
        state["editor_mode"] = "Editar existente" if requested else "Alta nueva"
        state["editor_target" if requested else "editor_template"] = (
            requested or state.pop("next_template")
        )
    editing = (
        st.radio(
            "Modo",
            ["Alta nueva", "Editar existente"],
            index=int(last[0]),
            key="editor_mode",
            horizontal=True,
        )
        == "Editar existente"
    )
    if editing and not labels:
        st.info("Aún no hay piezas.")
        st.stop()
    code = None
    if labels:
        options = list(labels) if editing else [EMPTY_ITEM_TEMPLATE_OPTION, *labels]
        default = last[1] if last[0] == editing and last[1] in options else options[0]
        code = st.selectbox(
            "Pieza a editar"
            if editing
            else "Rellenar desde una pieza anterior (opcional)",
            options,
            index=options.index(default),
            format_func=lambda k: labels.get(k, "Empezar desde cero"),
            key="editor_target" if editing else "editor_template",
        )
    if last != (editing, code):
        state.pop("draft_values", None)
        state.pop("tray_" + state.pop("editor_token", ""), None)
    source = (
        db.scalar(select(CollectionItem).where(CollectionItem.item_code == code))
        if code in labels
        else None
    )
    item = source if editing else None
    key = state.setdefault("editor_token", uuid4().hex)
    prefix = "piece_" + key + "_"
    if "files_" + key not in state and "tray_" + key in state:
        state["tray_" + key]["attached"] = set()
    for field, value in state.get("draft_values", {}).items():
        if field not in state:
            state[field] = value

    excluded = set()
    if source and not editing:
        groups = {
            "Identificación": ["display_name", "item_type"],
            "Procedencia": ["locality_id"],
            "Características": [
                "secondary_minerals",
                "special_features",
                "weight_g",
                "dimensions",
                "storage",
                "album",
            ],
            "Compra": ["acquisition_source", "purchase_price", "acquisition_date"],
            "Venta y enlace": ["sold", "sold_at", "sale_price", "purchase_link"],
            "Notas": ["notes"],
        }
        fields = st.multiselect(
            "Datos para reutilizar",
            list(groups),
            default=list(groups),
            key="copy_" + key,
        )
        excluded = {a for group in groups if group not in fields for a in groups[group]}
        if state.get("excluded_" + key, set()) != excluded:
            for k in list(state):
                if k.startswith(prefix):
                    state.pop(k, None)
            state["excluded_" + key] = excluded

    def val(attr, default=""):
        value = getattr(source, attr, None) if attr not in excluded else None
        return value if value is not None else default

    with st.container(border=True):
        st.markdown("#### Identificación")
        types = list(ITEM_TYPE_LABELS)
        minerals = db.scalars(
            select(MineralSpecies.name).order_by(MineralSpecies.name)
        ).all()
        current = source.mineral.name if source else None
        a, b = st.columns([1, 2])
        kind = a.selectbox(
            "Tipo de pieza",
            types,
            index=types.index(normalize_item_type(val("item_type"))),
            format_func=item_type_label,
            key=prefix + "type",
        )
        current = current or (
            "Fósil" if kind == "fossil" and "Fósil" in minerals else None
        )
        mineral = b.selectbox(
            "Mineral / material principal",
            minerals,
            index=minerals.index(current)
            if current
            else (0 if len(minerals) == 1 else None),
            accept_new_options=True,
            placeholder="Buscar o escribir uno nuevo",
            key=prefix + "mineral",
        )
        if mineral and mineral not in minerals:
            st.caption(
                "Se creará la referencia al guardar. Puedes completar la wiki desde Importar API."
            )
        name = st.text_input(
            "Nombre visible",
            val("display_name"),
            placeholder=mineral or "Se usará el material principal",
            max_chars=180,
            key=prefix + "title",
        )
        st.caption(item.item_code if item else "El código MIN se asignará al guardar.")
        if source and not editing:
            st.caption(
                "Plantilla sin fotografías. Revisa los datos comerciales antes de guardar."
            )

    with st.container(border=True):
        st.markdown("#### Fotografías")
        st.caption(
            "JPG, JPEG, JFIF, PNG, WebP, HEIC, HEIF y AVIF · Selecciona o arrastra una o varias fotos."
        )
        try:
            plan = photo_tray(db, item, key)
        except (ImageUploadError, OSError) as exc:
            st.error(str(exc))
            st.stop()
    with st.expander("Procedencia"):
        localities = db.scalars(
            select(Locality).order_by(Locality.country, Locality.region, Locality.name)
        ).all()
        by_id = {loc.id: loc for loc in localities}
        opts = [
            NEW_LOCALITY_OPTION,
            NO_LOCALITY_OPTION,
            *(locality_option_value(i) for i in by_id),
        ]
        default = (
            locality_option_value(source.locality_id)
            if val("locality_id")
            else (NO_LOCALITY_OPTION if source else NEW_LOCALITY_OPTION)
        )
        choice = st.selectbox(
            "Localidad",
            opts,
            index=opts.index(default),
            format_func=lambda o: locality_option_label(o, by_id),
            key=prefix + "location",
        )
        existing = by_id.get(locality_id_from_option(choice))
        country = region = mine = place = lat = lon = mindat = ""
        if existing:
            st.info("Se usará " + locality_label(existing))
        if choice == NEW_LOCALITY_OPTION:
            mindat = st.text_input(
                "ID localidad Mindat",
                key=prefix + "mindat",
                help="Al guardar se completarán los campos vacíos.",
            )
            a, b = st.columns(2)
            country = a.text_input("País", max_chars=120, key=prefix + "country")
            region = b.text_input("Región", max_chars=255, key=prefix + "region")
            mine = a.text_input("Mina / yacimiento", max_chars=255, key=prefix + "mine")
            place = b.text_input(
                "Nombre localidad", max_chars=255, key=prefix + "place"
            )
            lat = a.text_input("Latitud", key=prefix + "lat")
            lon = b.text_input("Longitud", key=prefix + "lon")

    with st.expander("Características, medidas y organización"):
        secondary = st.text_area(
            "Minerales secundarios", val("secondary_minerals"), key=prefix + "secondary"
        )
        features = st.text_area(
            "Características especiales",
            val("special_features"),
            key=prefix + "features",
        )
        a, b = st.columns(2)
        weight = a.number_input(
            "Peso (g)",
            min_value=0.0,
            value=val("weight_g", None),
            format="%.3f",
            key=prefix + "weight",
        )
        dimensions = b.text_input(
            "Dimensiones (mm)",
            val("dimensions"),
            placeholder="45 × 38 × 20",
            max_chars=120,
            key=prefix + "dimensions",
        )
        storage = a.text_input(
            "Ubicación privada",
            val("storage"),
            placeholder="Vitrina, caja o estante",
            max_chars=160,
            key=prefix + "storage",
        )
        album = b.text_input(
            "Colección", val("album"), max_chars=120, key=prefix + "album"
        )
        featured = a.checkbox(
            "Destacar en inicio",
            value=bool(item and item.featured),
            key=prefix + "featured",
        )
        favorite = b.checkbox(
            "Favorita", value=bool(item and item.favorite), key=prefix + "favorite"
        )

    with st.expander("Compra, venta y notas privadas"):
        a, b = st.columns(2)
        provider = a.text_input(
            "Proveedor / origen adquisición",
            val("acquisition_source"),
            max_chars=255,
            key=prefix + "provider",
        )
        acquired = b.date_input(
            "Fecha de adquisición",
            val("acquisition_date", None),
            min_value=date(1800, 1, 1),
            key=prefix + "acquired",
        )
        buy = a.number_input(
            "Precio compra",
            min_value=0.0,
            value=val("purchase_price", None),
            step=1.0,
            key=prefix + "buy",
        )
        sell = b.number_input(
            "Precio venta",
            min_value=0.0,
            value=val("sale_price", None),
            step=1.0,
            key=prefix + "sell",
        )
        sold = a.checkbox("Vendido", val("sold", False), key=prefix + "sold")
        sold_at = (
            b.date_input(
                "Fecha venta",
                val("sold_at", None),
                min_value=date(1800, 1, 1),
                key=prefix + "sold_at",
            )
            if sold
            else None
        )
        link = st.text_input(
            "Link de compra / anuncio",
            val("purchase_link"),
            max_chars=800,
            key=prefix + "link",
            help="Este enlace se mostrará en la ficha pública.",
        )
        notes = st.text_area("Notas internas", val("notes"), key=prefix + "notes")

    remember()
    st.caption(
        "Autoguardado en esta sesión. Para continuar en otro dispositivo, guarda un borrador."
    )
    a, b, c = st.columns(3)
    publish = a.button(
        "Guardar cambios"
        if item and item.published
        else "Publicar pieza"
        if item
        else "Guardar pieza",
        type="primary",
        width="stretch",
    )
    more = b.button("Guardar y repetir datos", width="stretch") if not item else False
    draft = c.button(
        "Guardar borrador" if not item or not item.published else "Pasar a borrador",
        width="stretch",
    )
    if publish or more or draft:
        created, removed = [], []
        try:
            if not mineral or not mineral.strip() or len(mineral.strip()) > 160:
                raise ValueError(
                    "Indica un mineral o material de hasta 160 caracteres."
                )
            if link.strip() and (
                urlparse(link.strip()).scheme not in {"https", "http"}
                or not urlparse(link.strip()).hostname
            ):
                raise ValueError("Introduce un enlace http o https válido.")
            mid = parse_optional_positive_int(mindat, "ID Mindat")
            latitude = parse_coordinate(lat, "Latitud", -90, 90)
            longitude = parse_coordinate(lon, "Longitud", -180, 180)
            if (latitude is None) != (longitude is None):
                raise ValueError("Introduce la latitud y la longitud juntas.")
            place, mine, region, country, latitude, longitude = (
                enrich_locality_from_mindat(
                    mid, place, mine, region, country, latitude, longitude
                )
            )
            ref = db.scalar(
                select(MineralSpecies).where(
                    func.lower(MineralSpecies.name) == func.lower(mineral.strip())
                )
            )
            if ref is None:
                ref = MineralSpecies(name=mineral.strip())
                db.add(ref)
            if not item:
                item = CollectionItem(item_code=reserve_code(db))
                db.add(item)
            item.mineral = ref
            item.item_type = kind
            item.published = not draft
            item.weight_g, item.favorite, item.featured = weight, favorite, featured
            item.acquisition_date, item.sold, item.sold_at = acquired, sold, sold_at
            item.purchase_price, item.sale_price = buy, sell
            for attr, value in dict(
                display_name=name,
                secondary_minerals=secondary,
                special_features=features,
                acquisition_source=provider,
                purchase_link=link,
                notes=notes,
                dimensions=dimensions,
                storage=storage,
                album=album,
            ).items():
                setattr(item, attr, clean_text(value))
            apply_locality(
                db,
                item,
                existing,
                mid,
                place,
                mine,
                region,
                country,
                latitude,
                longitude,
            )
            apply_photos(item, plan, created, removed)
            record(db, item, "Borrador" if draft else "Edición" if editing else "Alta")
            saved = item.item_code
            db.commit()
        except (ValueError, OSError, SQLAlchemyError) as exc:
            db.rollback()
            delete_uploaded_images(created)
            if isinstance(exc, ValueError):
                st.error(str(exc))
            elif isinstance(exc, IntegrityError):
                st.error(
                    "Conflicto de datos. Revisa las referencias y vuelve a guardar."
                )
            else:
                logging.exception("Fallo al guardar pieza")
                st.error(
                    "No se pudo guardar. Comprueba el almacenamiento y la base de datos."
                )
            st.stop()
        _, failures = delete_uploaded_images(removed)
        if failures:
            state["file_warning"] = (
                "Hay archivos pendientes de limpiar. Revisa el inventario."
            )
        clear_editor()
        state["editor_message"] = f"Pieza {saved} " + (
            "guardada como borrador."
            if draft
            else "actualizada."
            if editing
            else "guardada. El formulario ya está listo para la siguiente alta."
        )
        if editing:
            state["editing_item_code"] = saved
        else:
            state["next_template"] = saved if more else EMPTY_ITEM_TEMPLATE_OPTION
        st.rerun()

    if item:
        if item.published and st.button("Abrir ficha pública"):
            switch_to_item(item.item_code)
        with st.expander("Retirar pieza"):
            confirm = st.checkbox(
                f"Enviar {item.item_code} a la papelera durante 30 días",
                key=prefix + "remove",
            )
            if st.button("Mover a la papelera", disabled=not confirm):
                item.deleted_at = utc_now()
                record(db, item, "Papelera")
                db.commit()
                clear_editor()
                state["next_template"] = EMPTY_ITEM_TEMPLATE_OPTION
                st.rerun()
    elif st.button("Descartar formulario"):
        clear_editor()
        state["next_template"] = EMPTY_ITEM_TEMPLATE_OPTION
        st.rerun()
finally:
    db.close()
