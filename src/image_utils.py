from __future__ import annotations

from collections.abc import Iterable
from io import BytesIO
import re
from pathlib import Path
from uuid import uuid4
from dataclasses import dataclass
import hashlib

from PIL import Image, ImageOps, JpegImagePlugin
from pillow_heif import register_heif_opener

from src.db import UPLOAD_DIR
from src.settings import get_int_setting


register_heif_opener()

MAX_UPLOAD_MB = get_int_setting("IMAGE_MAX_UPLOAD_MB", 30)
MAX_IMAGE_PIXELS = get_int_setting("IMAGE_MAX_PIXELS", 64_000_000)
THUMBNAIL_SIZE = (
    get_int_setting("IMAGE_MAX_WIDTH", 2560),
    get_int_setting("IMAGE_MAX_HEIGHT", 2560),
)
ALLOWED_FORMATS = {
    "JPEG": "jpg",
    "PNG": "png",
    "WEBP": "webp",
    "HEIF": "heic",
    "AVIF": "avif",
}
EXTENSIONS = ["jpg", "jpeg", "jfif", "png", "webp", "heic", "heif", "avif"]


class ImageUploadError(ValueError):
    pass


def safe_slug(value: str) -> str:
    value = value.lower().strip()
    value = re.sub(r"[^a-z0-9_-]+", "-", value)
    value = re.sub(r"-+", "-", value).strip("-")
    return value or "item"


def resolve_uploaded_path(file_path: str) -> Path | None:
    storage_root = UPLOAD_DIR.parent.resolve()
    upload_root = UPLOAD_DIR.resolve()
    relative = Path(file_path.replace("\\", "/"))
    if relative.parts and relative.parts[0] == "uploads":
        relative = Path(upload_root.name, *relative.parts[1:])
    path = (storage_root / relative).resolve()
    try:
        path.relative_to(upload_root)
    except ValueError:
        return None
    return path


def public_photo(file_path: str) -> Path | None:
    path = resolve_uploaded_path(file_path)
    if path and ".originals" not in path.relative_to(UPLOAD_DIR.resolve()).parts:
        return path
    return None


def delete_uploaded_images(file_paths: Iterable[str]) -> tuple[int, list[str]]:
    deleted_count = 0
    failures: list[str] = []
    parent_dirs: set[Path] = set()
    upload_root = UPLOAD_DIR.resolve()

    for file_path in file_paths:
        path = resolve_uploaded_path(file_path)
        if path is None:
            failures.append(f"{file_path}: ruta fuera de la carpeta de subidas")
            continue

        parent_dirs.add(path.parent)
        try:
            if path.exists():
                path.unlink()
                deleted_count += 1
        except OSError as exc:
            failures.append(f"{file_path}: {exc}")

    for parent_dir in sorted(
        parent_dirs, key=lambda path: len(path.parts), reverse=True
    ):
        try:
            parent_dir.relative_to(upload_root)
        except ValueError:
            continue

        try:
            parent_dir.rmdir()
        except OSError:
            pass

    return deleted_count, failures


@dataclass
class Photo:
    file_path: str
    original_path: str
    digest: str


def _open_primary(content):
    # Some phone JPEGs include a second image (e.g. an HDR gain map).
    # Decode the primary JPEG directly, ignoring the auxiliary MPF directory.
    stream = BytesIO(content)
    if content[:3] == b"\xff\xd8\xff":
        return JpegImagePlugin.JpegImageFile(stream)
    return Image.open(stream)


def decode(content, name, size=THUMBNAIL_SIZE, rotation=0, crop="Original"):
    if len(content) > MAX_UPLOAD_MB * 1024**2:
        raise ImageUploadError(f"{name} supera el límite de {MAX_UPLOAD_MB} MB.")
    if not content:
        raise ImageUploadError(
            f"{name} llegó vacío. Descarga el original en el móvil y vuelve a subirlo."
        )
    try:
        with _open_primary(content) as source:
            if source.format not in ALLOWED_FORMATS:
                raise ImageUploadError(f"Formato no admitido en {name}.")
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise ImageUploadError(
                    f"{name} supera los {MAX_IMAGE_PIXELS / 1e6:g} megapíxeles."
                )
            ext = ALLOWED_FORMATS[source.format]
            source.thumbnail(size, Image.Resampling.LANCZOS)
            photo = ImageOps.exif_transpose(source)
            if rotation:
                photo = photo.rotate(-rotation, expand=True)
            if crop != "Original":
                ratio = {"1:1": 1, "4:3": 4 / 3, "3:4": 3 / 4, "16:9": 16 / 9}[crop]
                w, h = photo.size
                photo = ImageOps.fit(
                    photo,
                    (
                        max(1, min(w, round(h * ratio))),
                        max(1, min(h, round(w / ratio))),
                    ),
                )
            photo = photo.convert(
                "RGBA"
                if "A" in photo.getbands() or "transparency" in photo.info
                else "RGB"
            )
            photo.info.clear()
            return photo, ext
    except ImageUploadError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageUploadError(
            f"{name} supera el límite de resolución segura."
        ) from exc
    except (OSError, ValueError, SyntaxError) as exc:
        if content[:3] == b"\xff\xd8\xff":
            raise ImageUploadError(
                f"No se pudo leer el JPEG {name}. Comprueba que se descargó completo o exporta una copia en JPEG estándar."
            ) from exc
        if content[4:8] == b"ftyp":
            raise ImageUploadError(
                f"No se pudo decodificar {name}. Comprueba que es una foto HEIC o AVIF y no un vídeo."
            ) from exc
        raise ImageUploadError(
            f"{name} no es una imagen válida o está dañada."
        ) from exc


def save_photo(item_code, uploaded, rotation=0, crop="Original"):
    content = uploaded.getbuffer()
    photo, ext = decode(content, uploaded.name, rotation=rotation, crop=crop)
    folder = UPLOAD_DIR / safe_slug(item_code)
    originals = UPLOAD_DIR / ".originals" / safe_slug(item_code)
    folder.mkdir(parents=True, exist_ok=True)
    originals.mkdir(parents=True, exist_ok=True)
    token = uuid4().hex
    target, original = folder / (token + ".webp"), originals / (token + "." + ext)
    try:
        original.write_bytes(content)
        photo.save(target, format="WEBP", quality=89, method=4)
        return Photo(
            target.relative_to(UPLOAD_DIR.parent).as_posix(),
            original.relative_to(UPLOAD_DIR.parent).as_posix(),
            hashlib.sha256(content).hexdigest(),
        )
    except Exception:
        target.unlink(missing_ok=True)
        original.unlink(missing_ok=True)
        raise


def save_uploaded_images(
    item_code: str, uploaded_files, start_index: int = 0
) -> list[str]:
    saved = []
    try:
        for upload in uploaded_files or ():
            saved.append(save_photo(item_code, upload))
        return [p.file_path for p in saved]
    except Exception:
        delete_uploaded_images(
            path for p in saved for path in (p.file_path, p.original_path)
        )
        raise


def image_files(image):
    return [p for p in (image.file_path, image.original_path) if p]
