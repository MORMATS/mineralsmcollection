"""Local Streamlit preview, kept completely separate from the configured database."""

import os
from pathlib import Path
import subprocess
import sys
from alembic import command
from alembic.config import Config


def main():
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    directory = root / "data" / "preview"
    directory.mkdir(exist_ok=True, parents=True)
    os.environ.update(
        APP_ENV="development",
        ISMINERALS_PREVIEW="1",
        DATABASE_URL=f"sqlite:///{(directory/'preview.db').as_posix()}",
        UPLOAD_DIR=str(directory / "uploads"),
        PUBLIC_URL="http://127.0.0.1:8519",
    )
    command.upgrade(Config("alembic.ini"), "head")
    from src.db import get_session
    from src.models import CollectionItem
    from src.batch import import_rows
    from sqlalchemy import select

    with get_session() as db:
        if not db.scalar(select(CollectionItem.id).limit(1)):
            rows = [
                {"Material": name, "Tipo": kind, "País": country, "Nombre": title}
                for name, kind, country, title in [
                    ("Pirita", "Mineral", "España", "Pirita cúbica"),
                    ("Amatista", "Colgante", "Brasil", "Colgante de amatista"),
                    ("Fósil", "Fósil", "Marruecos", "Ammonite"),
                    ("Fluorita", "Mineral", "México", "Fluorita verde"),
                ]
            ]
            import_rows(db, rows, {}, publish=True)
    return subprocess.call(
        [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            "app.py",
            "--server.address",
            "127.0.0.1",
            "--server.port",
            "8519",
            "--server.headless",
            "true",
        ]
    )


if __name__ == "__main__":
    sys.exit(main())
