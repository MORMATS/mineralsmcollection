"""Check the deployed interpreter and imports without querying the collection."""

from pathlib import Path
import sys


def main():
    import streamlit
    from src import image_utils
    from src.image_utils import public_photo, save_photo
    from src.crud import collection_counts, reserve_code, visible_items
    from src.ui import render_exhibit

    expected = Path(__file__).resolve().parents[1] / "src" / "image_utils.py"
    if not expected.samefile(image_utils.__file__):
        raise SystemExit(f"Módulo inesperado en {image_utils.__file__}")
    for fn in (
        public_photo,
        save_photo,
        collection_counts,
        reserve_code,
        visible_items,
        render_exhibit,
        streamlit.iframe,
        streamlit.components.v2.component,
    ):
        if not callable(fn):
            raise SystemExit(f"Función no disponible en {expected.parent}")
    print(f"Python {sys.executable} · Streamlit {streamlit.__version__}")
    print(f"Importaciones correctas en {expected}")


if __name__ == "__main__":
    main()
