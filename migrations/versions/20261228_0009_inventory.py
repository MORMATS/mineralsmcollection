"""Inventory metadata, reversible trash and private photo originals."""

from alembic import op
import sqlalchemy as sa

revision = "20261228_0009"
down_revision = "20260901_0008"
branch_labels = None
depends_on = None


def upgrade():
    for name in ("published", "favorite", "featured"):
        op.add_column(
            "collection_items",
            sa.Column(
                name,
                sa.Boolean(),
                nullable=False,
                server_default=sa.true() if name == "published" else sa.false(),
            ),
        )
    for name, kind in (
        ("weight_g", sa.Float()),
        ("dimensions", sa.String(120)),
        ("storage", sa.String(160)),
        ("album", sa.String(120)),
        ("deleted_at", sa.DateTime()),
    ):
        op.add_column("collection_items", sa.Column(name, kind))
    op.add_column("item_images", sa.Column("original_path", sa.String(500)))
    op.add_column("item_images", sa.Column("digest", sa.String(64)))
    op.create_index("ix_item_images_digest", "item_images", ["digest"])
    op.create_index(
        "ix_item_images_cover", "item_images", ["item_id", "sort_order", "id"]
    )
    op.create_index(
        "ix_collection_items_deleted_at", "collection_items", ["deleted_at"]
    )
    op.create_index(
        "ix_gallery_recent",
        "collection_items",
        ["published", "deleted_at", "created_at", "id"],
    )
    op.create_table(
        "code_counters",
        sa.Column("prefix", sa.String(20), primary_key=True),
        sa.Column("value", sa.Integer(), nullable=False),
    )
    op.create_table(
        "item_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("code", sa.String(80), nullable=False),
        sa.Column("action", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_item_events_code", "item_events", ["code"])


def downgrade():
    op.drop_table("item_events")
    op.drop_table("code_counters")
    op.drop_index("ix_gallery_recent", table_name="collection_items")
    op.drop_index("ix_collection_items_deleted_at", table_name="collection_items")
    op.drop_index("ix_item_images_digest", table_name="item_images")
    op.drop_index("ix_item_images_cover", table_name="item_images")
    for col in ("original_path", "digest"):
        op.drop_column("item_images", col)
    for col in (
        "published",
        "favorite",
        "featured",
        "weight_g",
        "dimensions",
        "storage",
        "album",
        "deleted_at",
    ):
        op.drop_column("collection_items", col)
