"""Audit uploaded files or purge expired trash after a successful backup."""

from datetime import timedelta
import argparse
from sqlalchemy import select
from src.db import get_session
from src.models import CollectionItem, ItemImage, utc_now
from src.crud import delete_collection_item, record
from src.image_utils import resolve_uploaded_path, image_files


def purge(db):
    cutoff = utc_now() - timedelta(days=30)
    expired = db.scalars(
        select(CollectionItem.id).where(CollectionItem.deleted_at < cutoff)
    ).all()
    failed = []
    for pk in expired:
        item = db.scalar(
            select(CollectionItem)
            .where(CollectionItem.id == pk, CollectionItem.deleted_at < cutoff)
            .with_for_update()
        )
        if item:
            record(db, item, "Papelera caducada")
            _, errors = delete_collection_item(db, item)
            failed.extend(errors)
    if failed:
        raise RuntimeError(f"No se pudieron retirar {len(failed)} archivos.")


def audit(db):
    missing = 0
    count = 0
    for image in db.scalars(select(ItemImage)):
        count += 1
        for path in image_files(image):
            source = resolve_uploaded_path(path)
            if not source or not source.is_file():
                print(
                    f"Archivo no disponible para foto {image.id} de pieza {image.item_id}"
                )
                missing += 1
    print(f"{count} fotografías, {missing} archivos ausentes.")
    return missing


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--purge-expired", action="store_true")
    args = parser.parse_args()
    with get_session() as db:
        if args.purge_expired:
            purge(db)
        else:
            raise SystemExit(1 if audit(db) else 0)
