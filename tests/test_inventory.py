from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from datetime import timedelta

from PIL import Image
import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from openpyxl import Workbook

from src import image_utils
from src.batch import parse_rows, import_rows, validate_rows
from src.crud import (
    collection_query,
    collection_counts,
    load_gallery,
    get_item_by_code,
    list_collection_map_items,
    reserve_code,
)
from src.db import Base
from src.labels import generate_labels_pdf, MineralLabel
from src.models import CollectionItem, MineralSpecies, ItemEvent, utc_now


@pytest.fixture
def database(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path/'inventory.db').as_posix()}")
    monkeypatch.setattr(image_utils, "UPLOAD_DIR", tmp_path / "uploads")
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False) as db:
        yield db
    engine.dispose()


def upload(data, name):
    f = BytesIO(data)
    f.name = name
    f.size = len(data)
    return f


def photo(fmt="JPEG", name="PRUEBA.JPEG"):
    buf = BytesIO()
    img = Image.new("RGB", (64, 40), "gold")
    img.save(buf, format=fmt)
    return upload(buf.getvalue(), name)


@pytest.mark.parametrize("fmt", ["JPEG", "HEIF", "AVIF", "WEBP", "PNG"])
def test_phone_images(database, fmt):
    data = photo(fmt)
    p = image_utils.save_photo("MIN-0012", data, 90, "1:1")
    original = image_utils.resolve_uploaded_path(p.original_path)
    assert original.read_bytes() == data.getvalue()
    assert ".originals" in original.parts
    with Image.open(image_utils.resolve_uploaded_path(p.file_path)) as img:
        assert img.size == (40, 40) and img.format == "WEBP"
        assert not img.getexif()


def test_exif_and_unique_names(database):
    buf = BytesIO()
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (50, 80), "navy").save(buf, "JPEG", exif=exif)
    source = upload(buf.getvalue(), "phone.jfif")
    p = image_utils.save_photo("A", source)
    q = image_utils.save_photo("A", source)
    assert p.digest == q.digest and p.file_path != q.file_path
    with Image.open(image_utils.resolve_uploaded_path(p.file_path)) as img:
        assert img.size == (80, 50)
        assert not img.getexif()


def test_no_leaks_and_page_counts(database):
    db = database
    m = MineralSpecies(name="Cuarzo")
    for n in range(1, 33):
        db.add(
            CollectionItem(
                item_code=f"MIN-{n:04d}",
                mineral=m,
                published=n != 1,
                deleted_at=utc_now() if n == 2 else None,
                sold=n % 2 == 0,
            )
        )
    db.commit()
    assert get_item_by_code(db, "1") is None
    assert get_item_by_code(db, "2") is None
    stmt = collection_query(db, order="ID ascendente")
    assert tuple(collection_counts(db, stmt)) == (30, 15, 30, 0, 0)
    assert load_gallery(db, stmt.limit(12).offset(12))[0].item_code == "MIN-0015"
    assert len(list_collection_map_items(db)) == 30


def test_import_and_rollback(database, tmp_path):
    db = database
    rows = parse_rows(
        upload(
            "Material;Nombre;Fotos;Compra;País\nCuarzo;A;a.jpeg;0;España\nCuarzo;B;b.jpeg;1,5;España".encode(),
            "piezas.csv",
        )
    )
    photos = {"a.jpeg": photo(), "b.jpeg": upload(b"bad", "b.jpeg")}
    with pytest.raises(image_utils.ImageUploadError):
        import_rows(db, rows, photos)
    assert not any(f.is_file() for f in (tmp_path / "uploads").rglob("*"))
    assert not db.scalar(select(CollectionItem))
    photos["b.jpeg"] = photo()
    import_rows(db, rows, photos)
    a, b = db.scalars(select(CollectionItem).order_by(CollectionItem.id)).all()
    assert a.purchase_price == 0 and b.purchase_price == 1.5
    assert a.locality_id == b.locality_id and a.mineral_id == b.mineral_id
    assert db.scalar(select(func.count(ItemEvent.id))) == 2
    assert not a.published and a.images[0].is_cover
    assert validate_rows(db, rows, photos)[1]


def test_import_excel_and_invalid_values(database):
    book = Workbook()
    book.active.append(["Material", "Peso (g)"])
    book.active.append(["Pirita", -1])
    out = BytesIO()
    book.save(out)
    data = parse_rows(upload(out.getvalue(), "piezas.xlsx"))
    assert validate_rows(database, data, {})[0]
    with pytest.raises(ValueError):
        import_rows(database, data, {})


def test_concurrent_code_allocation(database):
    def save(n):
        with Session(database.get_bind()) as db:
            code = reserve_code(db)
            db.add(CollectionItem(item_code=code, mineral=MineralSpecies(name=str(n))))
            db.commit()
            return code

    with ThreadPoolExecutor(4) as pool:
        assert len(set(pool.map(save, range(12)))) == 12


def test_print_with_qr():
    pdf = generate_labels_pdf(
        [MineralLabel("Cuarzo", "0024", "España")],
        ["https://example.com/ficha?pieza=MIN-0024"],
    )
    assert b"/Subtype /Image" in pdf


def test_only_expired_trash_is_purged(database):
    from scripts.inventory import purge

    db = database
    m = MineralSpecies(name="Galena")
    for n, age in enumerate([None, 1, 29, 31], 1):
        db.add(
            CollectionItem(
                item_code=f"MIN-{n:04d}",
                mineral=m,
                deleted_at=utc_now() - timedelta(days=age) if age else None,
            )
        )
    db.commit()
    purge(db)
    assert db.scalars(
        select(CollectionItem.item_code).order_by(CollectionItem.id)
    ).all() == ["MIN-0001", "MIN-0002", "MIN-0003"]


def test_phone_multi_image_jpeg_preserves_original_and_uses_primary(database):
    buf = BytesIO()
    primary = Image.new("RGB", (800, 600), "red")
    auxiliary = Image.new("RGB", (200, 150), "black")
    primary.save(buf, "MPO", save_all=True, append_images=[auxiliary])
    with Image.open(buf) as image:
        assert image.format == "MPO"
    data = upload(buf.getvalue(), "IMG_2789.jpeg")
    preview, ext = image_utils.decode(data.getbuffer(), data.name, (360, 360))
    assert preview.size == (360, 270) and ext == "jpg"
    saved = image_utils.save_photo("MIN-2789", data)
    assert (
        image_utils.resolve_uploaded_path(saved.original_path).read_bytes()
        == buf.getvalue()
    )
    with Image.open(image_utils.resolve_uploaded_path(saved.file_path)) as result:
        assert result.size == (800, 600)
        assert result.getpixel((10, 10))[0] > 240


def test_photo_errors_keep_specific_reason(monkeypatch):
    monkeypatch.setattr(image_utils, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(image_utils.ImageUploadError, match="megapíxeles"):
        image_utils.decode(photo().getbuffer(), "IMG_2790.jpeg")
    with pytest.raises(image_utils.ImageUploadError, match="vacío"):
        image_utils.decode(b"", "empty.jpeg")
    with pytest.raises(image_utils.ImageUploadError, match="Formato no admitido"):
        image_utils.decode(photo("GIF").getbuffer(), "fake.jpeg")
