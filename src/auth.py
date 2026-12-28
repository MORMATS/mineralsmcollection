from __future__ import annotations

import hashlib
import time
from threading import Lock
import hmac
import secrets

import streamlit as st

from src.settings import get_setting
from src.ui import render_page_header


ADMIN_PASSWORD_ENV = "ADMIN_PASSWORD_HASH"
HASH_PREFIX = "pbkdf2_sha256"
HASH_ITERATIONS = 600_000


def hash_admin_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt),
        HASH_ITERATIONS,
    ).hex()
    return f"{HASH_PREFIX}:{HASH_ITERATIONS}:{salt}:{digest}"


def verify_admin_password(password: str, stored_hash: str | None = None) -> bool:
    stored_hash = stored_hash or get_admin_password_hash()
    if not stored_hash:
        return False

    if not stored_hash.startswith(f"{HASH_PREFIX}:"):
        return hmac.compare_digest(password.encode(), stored_hash.encode())

    try:
        prefix, iterations_text, salt, expected_digest = stored_hash.split(":", 3)
        iterations = int(iterations_text)
        if not 0 < iterations <= 5_000_000 or len(expected_digest) != 64:
            return False
        bytes.fromhex(salt)
        bytes.fromhex(expected_digest)
    except ValueError:
        return False

    if prefix != HASH_PREFIX:
        return False

    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt),
        iterations,
    ).hex()
    return hmac.compare_digest(digest, expected_digest)


def get_admin_password_hash() -> str | None:
    return get_setting(ADMIN_PASSWORD_ENV, "")


def admin_password_configured() -> bool:
    return bool(get_admin_password_hash())


def admin_unlocked() -> bool:
    if not st.session_state.get("admin_unlocked") or not admin_password_configured():
        return False
    last = st.session_state.get("admin_last_action", time.monotonic())
    if time.monotonic() - last > 3600:
        lock_admin()
        return False
    st.session_state["admin_last_action"] = time.monotonic()
    return True


def lock_admin() -> None:
    st.session_state.clear()


def render_admin_sidebar() -> None:
    login_requested = st.query_params.get("admin") == "1"

    with st.container(horizontal=True, vertical_alignment="center", key="account"):
        st.markdown(
            '<div class="signature"><span>◇</span> &nbsp;IS Minerals</div>',
            unsafe_allow_html=True,
            width="stretch",
        )
        if admin_unlocked():
            if st.button("Bloquear", key="admin_lock", icon=":material/lock:"):
                lock_admin()
                st.rerun()
        elif login_requested:
            _render_unlock_form("direct")
        else:
            with st.popover("Administración", icon=":material/lock:"):
                if admin_password_configured():
                    _render_unlock_form("popover")
                else:
                    st.caption("Configura ADMIN_PASSWORD_HASH para activar el acceso.")


@st.cache_resource
def _attempts():
    return Lock(), {}


def _throttled(client, failed=False, reset=False):
    lock, clients = _attempts()
    now = time.monotonic()
    with lock:
        recent = [t for t in clients.get(client, []) if now - t < 300]
        if failed:
            recent.append(now)
        if reset or not recent:
            clients.pop(client, None)
        else:
            clients[client] = recent
        return len(recent) >= 6


def require_admin_access() -> None:
    if admin_unlocked():
        return

    render_page_header(
        "Administración",
        "Acceso protegido",
        "Introduce la contraseña de administración para continuar.",
        meta=["Zona privada", "Control de edición"],
    )
    if admin_password_configured():
        _render_unlock_form("main")
    else:
        st.error("ADMIN_PASSWORD_HASH no está configurado en el entorno.")

    st.stop()


def _render_unlock_form(key_prefix: str) -> None:
    with st.form(f"{key_prefix}_admin_unlock"):
        password = st.text_input(
            "Contraseña", type="password", key=f"{key_prefix}_admin_password"
        )
        submitted = st.form_submit_button("Desbloquear")

    if not submitted:
        return

    client = getattr(st.context, "ip_address", None) or "local"
    if _throttled(client):
        st.error("Demasiados intentos. Espera cinco minutos.")
        return
    if verify_admin_password(password):
        _throttled(client, reset=True)
        st.query_params.pop("admin", None)
        st.session_state["admin_unlocked"] = True
        st.rerun()

    _throttled(client, failed=True)
    st.error("Contraseña incorrecta.")
