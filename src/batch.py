"""Import template and transactional batch creation, shared by CSV and Excel."""

import csv
from io import StringIO
from math import isfinite
from zipfile import ZipFile, BadZipFile
from openpyxl import load_workbook
from sqlalchemy import select, func
from src.crud import reserve_code, record
from src.image_utils import save_photo, delete_uploaded_images, image_files
from src.models import CollectionItem, MineralSpecies, ItemImage
from src.localities import get_or_create_locality, normalized_text_key
from src.item_types import normalize_item_type

COLUMNS = [
    "Material",
    "Nombre",
    "Tipo",
    "País",
    "Región",
    "Mina",
    "Localidad",
    "Peso (g)",
    "Dimensiones (mm)",
    "Ubicación",
    "Colección",
    "Compra",
    "Venta",
    "Notas",
    "Fotos",
]
TEMPLATE = (";".join(COLUMNS) + "\n").encode("utf-8-sig")
TYPES = {"mineral", "colgante", "fosil", "fossil", "pendant"}


def parse_rows(file):
    if file.size > 5 * 1024**2:
        raise ValueError("La plantilla supera 5 MB.")
    if file.name.lower().endswith(".xlsx"):
        try:
            with ZipFile(file) as archive:
                if (
                    sum(member.file_size for member in archive.infolist())
                    > 40 * 1024**2
                ):
                    raise ValueError("El libro descomprimido supera 40 MB.")
            file.seek(0)
            workbook = load_workbook(
                file, read_only=True, data_only=True, keep_links=False
            )
            try:
                sheet = workbook.active
                if sheet.max_column and sheet.max_column > len(COLUMNS):
                    raise ValueError("Utiliza las columnas de la plantilla.")
                rows = list(
                    sheet.iter_rows(
                        max_row=min(sheet.max_row or 502, 502), values_only=True
                    )
                )
            finally:
                workbook.close()
        except (BadZipFile, KeyError, OSError) as exc:
            raise ValueError("El archivo Excel está dañado.") from exc
    else:
        text = file.getvalue().decode("utf-8-sig")
        delim = ";" if ";" in text.split("\n")[0] else ","
        rows = list(csv.reader(StringIO(text), delimiter=delim))
    if (
        not rows
        or "Material" not in rows[0]
        or set(rows[0]) - set(COLUMNS)
        or len(set(rows[0])) != len(rows[0])
    ):
        raise ValueError("Revisa los nombres de las columnas. Material es obligatorio.")
    if len(rows) > 501:
        raise ValueError("Importa hasta 500 piezas por lote.")
    data = []
    for n, row in enumerate(rows[1:], 2):
        fields = [str(c).strip() if c is not None else "" for c in row]
        if not any(fields):
            continue
        if len(fields) != len(rows[0]):
            raise ValueError(f"Fila {n} con un número incorrecto de columnas.")
        data.append(dict(zip(rows[0], fields)))
    if not data:
        raise ValueError("Añade al menos una fila.")
    return data


def number(value):
    if not value:
        return None
    n = float(value.replace(",", "."))
    if not isfinite(n) or n < 0:
        raise ValueError("Número no válido")
    return n


def validate_rows(db, rows, photos):
    errors, warnings = [], []
    known = {
        normalized_text_key(v)
        for v in db.scalars(
            select(CollectionItem.display_name).where(
                CollectionItem.deleted_at.is_(None),
                CollectionItem.display_name.is_not(None),
            )
        )
    }
    used = set()
    for index, row in enumerate(rows, 2):
        if (
            not row.get("Material")
            or normalized_text_key(row.get("Tipo") or "Mineral") not in TYPES
        ):
            errors.append(f"Fila {index} · falta material o el tipo no es válido.")
        for column, limit in zip(
            COLUMNS,
            [160, 180, 20, 120, 255, 255, 255, 40, 120, 160, 120, 40, 40, 20000, 4000],
        ):
            if len(row.get(column, "")) > limit:
                errors.append(f"Fila {index} · {column} supera {limit} caracteres.")
        for col in ("Peso (g)", "Compra", "Venta"):
            try:
                number(row.get(col))
            except ValueError:
                errors.append(f"Fila {index} · revisa {col}.")
        title = normalized_text_key(row.get("Nombre"))
        if title and title in known:
            warnings.append(f"Fila {index} · el nombre ya existe.")
        known.add(title)
        for name in photo_names(row):
            if name not in photos or name in used:
                errors.append(f"Fila {index} · foto ausente o repetida {name}.")
            used.add(name)
    for name in set(photos) - used:
        warnings.append(f"{name} no está asignada y se omitirá.")
    return errors, warnings


def photo_names(row):
    return [s.strip() for s in row.get("Fotos", "").split("|") if s.strip()]


def import_rows(db, rows, photos, publish=False):
    errors, _ = validate_rows(db, rows, photos)
    if errors:
        raise ValueError(errors[0])
    created = []
    try:
        for row in rows:
            name = row["Material"]
            ref = db.scalar(
                select(MineralSpecies).where(
                    func.lower(MineralSpecies.name) == func.lower(name)
                )
            )
            if ref is None:
                ref = MineralSpecies(name=name)
            loc = get_or_create_locality(
                db,
                name=row.get("Localidad"),
                mine=row.get("Mina"),
                region=row.get("Región"),
                country=row.get("País"),
            )
            item = CollectionItem(
                item_code=reserve_code(db),
                mineral=ref,
                locality=loc,
                display_name=row.get("Nombre") or None,
                item_type=normalize_item_type(row.get("Tipo")),
                published=publish,
                storage=row.get("Ubicación") or None,
                album=row.get("Colección") or None,
                weight_g=number(row.get("Peso (g)")),
                dimensions=row.get("Dimensiones (mm)") or None,
                notes=row.get("Notas") or None,
                purchase_price=number(row.get("Compra")),
                sale_price=number(row.get("Venta")),
            )
            db.add(item)
            for i, filename in enumerate(photo_names(row), 1):
                saved = save_photo(item.item_code, photos[filename])
                created.extend(image_files(saved))
                item.images.append(
                    ItemImage(**vars(saved), sort_order=i, is_cover=i == 1)
                )
            record(db, item, "Importación en lote")
            db.flush()
        db.commit()
    except Exception:
        db.rollback()
        delete_uploaded_images(created)
        raise
