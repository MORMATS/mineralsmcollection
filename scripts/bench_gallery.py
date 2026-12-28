"""Synthetic database timing only. Never opens a connection to the configured collection."""

from statistics import quantiles
from time import perf_counter
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session
from src.crud import collection_query, collection_counts, load_gallery
from src.models import CollectionItem, MineralSpecies
from src.db import Base


def main():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(MineralSpecies(id=1, name="Cuarzo"))
        db.flush()
        db.execute(
            insert(CollectionItem),
            [
                dict(
                    item_code=f"MIN-{n:04d}",
                    mineral_id=1,
                    display_name=f"Cuarzo {n}",
                    sold=(n % 3 == 0),
                )
                for n in range(1, 10001)
            ],
        )
        db.commit()
        for term in ["", "Cuarzo 2"]:
            times = []
            for n in range(31):
                start = perf_counter()
                stmt = collection_query(db, text=term)
                totals = collection_counts(db, stmt)
                page = load_gallery(db, stmt.limit(24).offset((n % 10) * 24))
                assert len(page) == 24
                times.append(1000 * (perf_counter() - start))
                db.expunge_all()
            print(
                f"{totals[0]} resultados, conteo y 24 fichas, p95 = {quantiles(times[1:], n=100)[94]:.1f} ms"
            )


if __name__ == "__main__":
    main()
