from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text


def test_alembic_initial_migration_creates_schema(monkeypatch, tmp_path):
    db_path = tmp_path / "migration.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")

    inspector = inspect(create_engine(f"sqlite:///{db_path.as_posix()}", future=True))
    tables = set(inspector.get_table_names())

    assert "alembic_version" in tables
    assert "collection_items" in tables
    assert "mineral_species" in tables
    assert "item_images" in tables
    assert "sort_order" in [
        column["name"] for column in inspector.get_columns("item_images")
    ]
    assert "item_type" in [
        column["name"] for column in inspector.get_columns("collection_items")
    ]
    assert "normalized_key" in [
        column["name"] for column in inspector.get_columns("localities")
    ]
    assert "elements" in [
        column["name"] for column in inspector.get_columns("mineral_species")
    ]
    assert any(
        index["name"] == "ix_localities_normalized_key" and index["unique"]
        for index in inspector.get_indexes("localities")
    )
    with create_engine(
        f"sqlite:///{db_path.as_posix()}", future=True
    ).connect() as connection:
        fossil_count = connection.scalar(
            text("SELECT COUNT(*) FROM mineral_species WHERE name = 'Fósil'")
        )
    assert fossil_count == 1


def test_locality_migration_deduplicates_existing_rows(monkeypatch, tmp_path):
    db_path = tmp_path / "migration-dedupe.db"
    database_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", database_url)

    cfg = Config("alembic.ini")
    command.upgrade(cfg, "20260708_0004")

    engine = create_engine(database_url, future=True)
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO mineral_species (id, name, updated_at)
                VALUES (1, 'Quartz', '2026-01-01 00:00:00')
                """
            )
        )
        connection.execute(
            text(
                """
                INSERT INTO localities (id, name, mine, region, country)
                VALUES
                    (1, 'Colmenarejo', 'Mina Antigua Pilar', 'Comunidad de Madrid', 'Espana'),
                    (2, ' colmenarejo ', 'Mina   Antigua Pilar', 'Comunidad de Madrid', 'España')
                """
            )
        )
        connection.execute(
            text(
                """
                INSERT INTO localities (id, mindat_locality_id, name, mine, region, country)
                VALUES
                    (3, 9876, 'Colmenarejo', 'Mina Antigua Pilar', 'Comunidad de Madrid', 'Spain')
                """
            )
        )
        connection.execute(
            text(
                """
                INSERT INTO collection_items
                    (id, item_code, mineral_id, locality_id, sold, created_at, item_type)
                VALUES
                    (1, 'MIN-0001', 1, 1, 0, '2026-01-01 00:00:00', 'mineral'),
                    (2, 'MIN-0002', 1, 2, 0, '2026-01-01 00:00:00', 'mineral'),
                    (3, 'MIN-0003', 1, 3, 0, '2026-01-01 00:00:00', 'mineral')
                """
            )
        )

    command.upgrade(cfg, "head")

    with engine.connect() as connection:
        locality_rows = connection.execute(
            text("SELECT id, country, normalized_key FROM localities")
        ).all()
        item_locality_ids = (
            connection.execute(
                text(
                    "SELECT DISTINCT locality_id FROM collection_items ORDER BY locality_id"
                )
            )
            .scalars()
            .all()
        )

    assert len(locality_rows) == 1
    assert locality_rows[0].country == "España"
    assert locality_rows[0].normalized_key == "mindat:9876"
    assert item_locality_ids == [locality_rows[0].id]


def test_upgrade_from_0007_preserves_existing_collection(monkeypatch, tmp_path):
    url = f"sqlite:///{(tmp_path/'legacy.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "20260817_0007")
    engine = create_engine(url)
    snapshot = text(
        "SELECT item_code,file_path,sort_order FROM collection_items c "
        "JOIN item_images i ON c.id=i.item_id ORDER BY i.id"
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO mineral_species (id,name,updated_at) VALUES (1,'Quartz',CURRENT_TIMESTAMP)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO collection_items (id,item_code,mineral_id,created_at,sold,item_type) "
                "VALUES (:id,:code,1,CURRENT_TIMESTAMP,0,'mineral')"
            ),
            [dict(id=i, code=f"MIN-{i:04d}") for i in range(1, 53)],
        )
        conn.execute(
            text(
                "INSERT INTO item_images (item_id,file_path,sort_order,is_cover) "
                "VALUES (:item,:path,:pos,:cover)"
            ),
            [
                dict(
                    item=i % 52 + 1,
                    path=f"uploads/{i}.webp",
                    pos=i // 52 + 1,
                    cover=int(i < 52),
                )
                for i in range(144)
            ],
        )
        before = conn.execute(snapshot).all()
    command.upgrade(cfg, "head")
    with engine.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM collection_items WHERE published AND deleted_at IS NULL"
                )
            )
            == 52
        )
        assert conn.execute(snapshot).all() == before
    engine.dispose()
