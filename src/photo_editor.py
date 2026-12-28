"""Streamlit photo tray. All changes remain staged until the piece is saved."""

import base64
import hashlib
from io import BytesIO

import streamlit as st
from sqlalchemy import select

from src.image_utils import (
    EXTENSIONS,
    MAX_UPLOAD_MB,
    ImageUploadError,
    decode,
    image_files,
    resolve_uploaded_path,
    save_photo,
)
from src.item_images import assign_image_order, ordered_images
from src.models import ItemImage, CollectionItem


clipboard = st.components.v2.component(
    "photo_clipboard",
    html='<button type="button">Pegar foto · Ctrl + V</button><small></small>',
    css="button{background:transparent;color:inherit;border:1px dashed currentColor;border-radius:10px;padding:.55rem 1rem;cursor:pointer}small{padding-left:12px}",
    js="""
    export default function({parentElement, setTriggerValue, data}) {
      const button = parentElement.querySelector("button");
      const note = parentElement.querySelector("small");
      const read = file => {
        if (!file || !file.type.startsWith("image/")) {note.textContent="Copia una imagen primero.";return;}
        if (file.size>data) {note.textContent="Imagen demasiado grande.";return;}
        const reader=new FileReader();
        reader.onload=()=>setTriggerValue("photo",reader.result.split(",")[1]);
        reader.readAsDataURL(file);
      };
      button.onpaste=e=>{e.preventDefault();read(e.clipboardData.files[0]);};
      button.onclick=async()=>{
        try {
          const [item]=await navigator.clipboard.read();
          const type=item.types.find(t=>t.startsWith("image/"));
          read(type && await item.getType(type));
        } catch {note.textContent="Con el botón seleccionado, pulsa Ctrl + V o ⌘ + V.";}
      };
    }""",
)

sorter = st.components.v2.component(
    "photo_order",
    html='<div class="strip"></div>',
    css=""".strip{display:flex;flex-wrap:wrap;gap:8px}button{cursor:grab;border:1px solid #8a9e97;background:none;color:inherit;padding:5px;border-radius:10px}
           img{height:74px;width:86px;display:block;object-fit:cover;border-radius:6px;margin-bottom:4px}button:first-child{border:2px solid #39a282}""",
    js="""
    export default function({parentElement,data,setTriggerValue}){
      const strip=parentElement.querySelector(".strip");strip.replaceChildren();
      for (const [i,url] of data.entries()){
        const btn=document.createElement("button"),img=document.createElement("img");
        img.src=url;img.draggable=false;btn.append(img,i===0?"Portada":"Foto "+(i+1));
        btn.draggable=true;btn.title="Arrastra para mover o pulsa para poner en portada";
        btn.ondragstart=e=>e.dataTransfer.setData("text/plain",String(i));
        btn.ondragover=e=>e.preventDefault();
        btn.ondrop=e=>{e.preventDefault();setTriggerValue("move",[Number(e.dataTransfer.getData("text/plain")),i]);};
        btn.onclick=()=>{if(i)setTriggerValue("move",[i,0]);};strip.append(btn);
      }
    }""",
)


def as_upload(data, name):
    buf = BytesIO(data)
    buf.name = name
    return buf


@st.cache_data(show_spinner=False, max_entries=100, ttl=600)
def preview(digest, _upload, rotation, crop):
    photo, _ = decode(_upload.getbuffer(), _upload.name, (360, 360), rotation, crop)
    result = BytesIO()
    photo.save(result, "WEBP")
    return "data:image/webp;base64," + base64.b64encode(result.getvalue()).decode()


def photo_tray(db, item, key):
    state = st.session_state
    tray = state.setdefault("tray_" + key, {"files": {}, "order": [], "seen": set()})
    files, order = tray["files"], tray["order"]
    existing = {str(im.id): im for im in ordered_images(item)} if item else {}
    if "loaded" not in tray:
        order.extend(existing)
        tray["loaded"] = True

    uploads = st.file_uploader(
        "Añadir fotos",
        type=EXTENSIONS,
        accept_multiple_files=True,
        max_upload_size=MAX_UPLOAD_MB,
        key="files_" + key,
        help=f"JPEG · JFIF · PNG · WebP · HEIC · AVIF. Hasta {MAX_UPLOAD_MB} MB por foto.",
    )
    current = {u.file_id for u in uploads}
    with st.expander("Usar la cámara o pegar desde el portapapeles"):
        if st.toggle("Activar cámara", key="camera_" + key):
            shot = st.camera_input("Fotografiar pieza", key="shot_" + key)
            if shot:
                uploads = [*uploads, shot]
        result = clipboard(
            key="paste_" + key,
            data=MAX_UPLOAD_MB * 1024**2,
            on_photo_change=lambda: None,
        )
        if result.photo:
            uploads = [
                *uploads,
                as_upload(base64.b64decode(result.photo), "portapapeles.png"),
            ]

    for uid in tray.get("attached", set()) - current:
        token = tray["by_id"].pop(uid, None)
        if token in files:
            files.pop(token)
            if token in order:
                order.remove(token)
    tray["attached"] = current
    tray.setdefault("by_id", {})
    for upload in uploads:
        uid = (
            getattr(upload, "file_id", None)
            or hashlib.sha256(upload.getbuffer()).hexdigest()
        )
        if uid in tray["seen"]:
            continue
        token = hashlib.sha256(upload.getbuffer()).hexdigest()
        if token in files or any(
            im.digest == token and str(im.id) in order for im in existing.values()
        ):
            st.warning(f"{upload.name} ya está en esta pieza.")
            tray["seen"].add(uid)
            continue
        try:
            preview(token, upload, 0, "Original")
        except ImageUploadError as exc:
            st.error(f"{exc} No se incluirá. Retira el archivo y vuelve a intentarlo.")
            continue
        other = db.scalar(
            select(CollectionItem.item_code)
            .join(ItemImage)
            .where(ItemImage.digest == token)
        )
        if other:
            st.warning(
                f"Esta imagen también está en {other}. Comprueba que sea la correcta."
            )
        tray["by_id"][uid] = token
        files[token] = upload
        order.append(token)
        tray["seen"].add(uid)
    order[:] = [k for k in order if k in files or k in existing]
    if not order:
        return []
    st.caption(
        "Arrastra para ordenar o pulsa una foto para hacerla portada. Los cambios se aplican al guardar."
    )
    plan, thumbnails = [], []
    for i, token in enumerate(order):
        im = existing.get(token)
        upload = files.get(token)
        tag = key + "_" + token
        with st.expander(
            f"Foto {i+1} · " + (upload.name if upload else im.caption or "Guardada")
        ):
            left, right = st.columns(2)
            rotation = left.selectbox(
                "Girar",
                [0, 90, 180, 270],
                format_func=lambda a: f"{a}°",
                key="rot_" + tag,
            )
            crop = right.selectbox(
                "Recorte centrado",
                ["Original", "1:1", "4:3", "3:4", "16:9"],
                key="crop_" + tag,
            )
            caption = st.text_input(
                "Pie de foto",
                value=im.caption or "" if im else "",
                max_chars=255,
                key="caption_" + tag,
            )
            if im:
                source = resolve_uploaded_path(im.original_path or im.file_path)
                if source and source.is_file() and (rotation or crop != "Original"):
                    upload = as_upload(source.read_bytes(), source.name)
                if (
                    im.original_path
                    and source
                    and source.is_file()
                    and st.checkbox("Preparar descarga original", key="orig_" + tag)
                ):
                    st.download_button(
                        "Descargar original",
                        source.read_bytes(),
                        file_name=source.name,
                        key="dl_" + tag,
                    )
            if upload:
                thumb = preview(im.file_path if im else token, upload, rotation, crop)
            else:
                source = resolve_uploaded_path(im.file_path)
                try:
                    if not source or not source.is_file():
                        raise OSError()
                    thumb = preview(
                        im.file_path,
                        as_upload(source.read_bytes(), source.name),
                        0,
                        "Original",
                    )
                except (OSError, ImageUploadError):
                    thumb = ""
                    st.warning("Imagen no disponible. Puedes sustituirla.")
            replacement = st.file_uploader(
                "Sustituir foto",
                type=EXTENSIONS,
                key="replace_" + tag,
                max_upload_size=MAX_UPLOAD_MB,
            )
            if replacement:
                upload = replacement
                thumb = preview(
                    hashlib.sha256(upload.getbuffer()).hexdigest(),
                    upload,
                    rotation,
                    crop,
                )
            if thumb:
                st.markdown(
                    f'<img src="{thumb}" style="max-width:100%;max-height:220px">',
                    unsafe_allow_html=True,
                )
            a, b, c = st.columns(3)
            if a.button("Subir", key="up_" + tag, disabled=i == 0):
                order.insert(i - 1, order.pop(i))
                st.rerun()
            if b.button("Bajar", key="down_" + tag, disabled=i == len(order) - 1):
                order.insert(i + 1, order.pop(i))
                st.rerun()
            if c.button("Quitar", key="remove_" + tag):
                order.remove(token)
                files.pop(token, None)
                st.rerun()
        thumbnails.append(thumb)
        plan.append((im, upload, rotation, crop, caption))
    move = sorter(key="sort_" + key, data=thumbnails, on_move_change=lambda: None).move
    if (
        move
        and len(move) == 2
        and all(isinstance(n, int) and 0 <= n < len(order) for n in move)
        and move[0] != move[1]
    ):
        order.insert(move[1], order.pop(move[0]))
        st.rerun()
    return plan


def apply_photos(item, plan, created, removed):
    images = []
    progress = st.progress(0, text="Preparando fotos") if plan else None
    for index, (im, upload, rotation, crop, caption) in enumerate(plan):
        if upload:
            photo = save_photo(item.item_code, upload, rotation, crop)
            created.extend(image_files(photo))
            im = ItemImage(**vars(photo))
        im.caption = caption.strip() or None
        images.append(im)
        progress.progress(
            (index + 1) / len(plan), text=f"Foto {index+1} de {len(plan)}"
        )
    for previous in item.images:
        if previous not in images:
            removed.extend(image_files(previous))
    assign_image_order(images)
    item.images = images
