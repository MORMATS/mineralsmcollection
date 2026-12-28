"""Keyboard and touch photo gallery. Only processed gallery media are exposed."""

import streamlit as st
from src.image_utils import public_photo
from src.ui import media_url

viewer = st.components.v2.component(
    "specimen_viewer",
    html="""
    <section tabindex="0" aria-label="Fotografías de la pieza">
      <button class="stage" aria-label="Ampliar fotografía"><img><span>⤢</span></button>
      <nav><button class="prev">← Anterior</button><small aria-live="polite"></small><button class="next">Siguiente →</button></nav>
      <div class="caption"></div>
      <dialog><button class="close" aria-label="Cerrar ampliación">✕</button><img alt="Fotografía ampliada"></dialog>
    </section>
    """,
    css="""
    .stage,nav {display:flex;align-items:center;justify-content:space-between;width:100%;margin-bottom:10px}
    .stage {background:#80968d18;position:relative;cursor:zoom-in;padding:0;touch-action:pan-y;overflow:hidden}
    button{font:inherit;border:1px solid #829c925c;border-radius:12px;padding:8px 14px;cursor:pointer;background:transparent;color:inherit}
    button:disabled{visibility:hidden}
    .stage img{display:block;width:100%;height:clamp(280px,49vh,610px);object-fit:contain}
    .stage span,.close{position:absolute;background:#143f36dd;color:#fff;right:12px;top:12px;border-radius:50%;font-size:20px;line-height:38px;width:40px;height:40px;padding:0}
    .caption{overflow-wrap:anywhere;text-align:center}
    dialog{border:0;padding:0;margin:auto;background:#0d1917;color:white;max-width:96vw;max-height:92vh;border-radius:14px;overflow:auto}
    dialog::backdrop{background:#071816df}
    dialog img{display:block;cursor:zoom-in;max-width:94vw;max-height:90vh;object-fit:contain}
    dialog img.zoom{max-width:none;max-height:none;cursor:zoom-out}
    .close{position:fixed;right:4vw;top:5vh;z-index:2}
    """,
    js="""
    export default function({data,parentElement}){
      const el=s=>parentElement.querySelector(s),root=el("section"),picture=el(".stage img");
      const modal=el("dialog"),big=el("dialog img");
      let index=Number(root.dataset.index)||0,start=null;
      function display(next){
        index=(next+data.length)%data.length;
        root.dataset.index=index;
        const frame=data[index];
        picture.src=frame.src;picture.alt=frame.caption||"Foto de la pieza";
        el(".caption").textContent=frame.caption;
        el("small").textContent="Foto "+(index+1)+" de "+data.length;
        if(modal.open)big.src=frame.src;
      }
      el(".prev").disabled=el(".next").disabled=data.length<2;
      el(".prev").onclick=()=>display(index-1);
      el(".next").onclick=()=>display(index+1);
      el(".stage").ontouchstart=e=>{start=e.touches[0].clientX;};
      el(".stage").ontouchend=e=>{
        if(start===null)return;
        const dx=e.changedTouches[0].clientX-start;
        if(Math.abs(dx)>50)display(index+(dx<0?1:-1));
        start=null;
      };
      root.onkeydown=e=>{
        if(e.key==="ArrowLeft")display(index-1);
        if(e.key==="ArrowRight")display(index+1);
      };
      el(".stage").onclick=()=>{big.src=picture.src;big.className="";modal.showModal();};
      big.onclick=()=>big.classList.toggle("zoom");
      el(".close").onclick=()=>modal.close();
      display(index);
    }
    """,
)


def display_photos(images, item_id):
    frames = []
    for image in images:
        path = public_photo(image.file_path)
        if path and (src := media_url(path)):
            frames.append({"src": src, "caption": image.caption or ""})
    if frames:
        viewer(key=f"specimen_{item_id}", data=frames)
    else:
        st.warning("No hay archivos disponibles para esta ficha.")
