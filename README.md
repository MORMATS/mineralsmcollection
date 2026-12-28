# IS Minerals · Streamlit y PostgreSQL

Galería pública e inventario privado de minerales, fósiles y colgantes. La aplicación sigue en Python. Requiere Python 3.12 y las dependencias de este repositorio.

## Vista previa en Windows

Desde PowerShell, en la carpeta del proyecto, crea el entorno si todavía no existe y arranca la vista de ejemplo.

~~~powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m scripts.preview
~~~

Abre [la vista previa](http://127.0.0.1:8519). Las piezas y fotos de ejemplo se guardan en la carpeta privada local de pruebas `data/preview`. El acceso de administración usa la clave habitual configurada en el entorno. La opción de tema está en el menú superior de Streamlit.

## Actualizar una colección existente

Haz una copia de PostgreSQL y del directorio de fotos antes de migrar. Revisa [la guía de actualización en LXC](docs/production_deploy.md). El proceso conserva las piezas existentes como publicadas y mantiene las rutas y el orden de las fotos. Evita ejecutar altas desde un equipo que se conecte al PostgreSQL real sin acceso a su directorio de imágenes.

~~~bash
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m scripts.inventory
python -m streamlit run app.py
~~~

## Uso diario

- **Alta/edición** permite escribir un nuevo material en el selector y pulsar Intro. El nombre visible es opcional. Para duplicar una pieza, elige una plantilla y los grupos de campos que se deben repetir.
- **Fotos** admite JPEG, JPG, JFIF, WebP, PNG, HEIC, HEIF y AVIF. El valor inicial es de 30 MB y 64 megapíxeles por imagen. Las copias WebP se orientan automáticamente y se guardan sin metadatos. Los originales nuevos se conservan en `UPLOAD_DIR/.originals`. Las fotos antiguas siguen disponibles en su resolución anterior. La cámara y el portapapeles requieren localhost o HTTPS y permiso del navegador.
- El formulario recuerda los valores en la sesión. Guarda un borrador antes de cerrar, cambiar de plantilla o cambiar de dispositivo. Los borradores y la papelera se gestionan desde **Inventario**. Los originales y datos de adquisición son privados. El enlace de anuncio y la procedencia geográfica son públicos.
- **Importar lote** acepta la plantilla CSV UTF-8 o XLSX de hasta 500 filas. Separa los nombres de las fotos de cada pieza con una barra vertical. Sube las imágenes junto al archivo. La importación crea borradores por defecto. Un fallo de guardado revierte el lote completo.
- **Colección** incluye búsqueda en directo, tabla y galería. El PDF mantiene las etiquetas de 30 × 15 mm. Configura `PUBLIC_URL` con el dominio definitivo antes de imprimir QR. El Excel completo se descarga con sesión de administración.
- **Pruebas** con `python -m pytest -q`. El ensayo `python -m scripts.bench_gallery` usa 10.000 piezas sintéticas en memoria.

## 1. Preparar PostgreSQL en el LXC

Crea un LXC Debian 12 o Ubuntu Server en Proxmox, asígnale una IP fija o reserva DHCP, y entra por consola/SSH.

Dentro del LXC puedes ejecutar:

```bash
sudo bash scripts/setup_postgres_lxc.sh
```

O seguir la guía manual:

```text
docs/proxmox_lxc_postgresql.md
```

## 2. Configurar la app Streamlit

En la máquina donde correrá Streamlit:

```bash
cp .env.example .env
```

Edita `.env` y cambia la IP y password:

```env
DATABASE_URL=postgresql+psycopg://minerales_user:TU_PASSWORD@IP_DEL_LXC:5432/minerales
MINDAT_API_KEY=
```

## 3. Preparar una instalación nueva

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python scripts/test_db.py
python scripts/init_db.py
streamlit run app.py
```

Para produccion con `isminerals.neodataglobal.com`, sigue `docs/production_deploy.md`.

## 4. Usar Mindat API

Pon tu token en `.env`:

```env
MINDAT_API_KEY=tu_token
```

Importar desde terminal:

```bash
python scripts/import_mindat.py --names "Quartz,Amethyst,Fluorite"
```

O desde la web app: abre la página **Importar API**.

## 5. Acceso de administracion

Las paginas **Alta/edicion**, **Admin datos** e **Importar API** quedan ocultas hasta desbloquear el acceso admin.

Escribe tu contrasena en `.env` o en `/etc/isminerals/isminerals.env`:

```env
ADMIN_PASSWORD_HASH=tu_contrasena
```

Cuando pongas esa misma contrasena en la web, se desbloqueara el acceso.

Si prefieres no guardar la clave directa, genera un hash PBKDF2 y pegalo en la misma variable:

```bash
python scripts/hash_admin_password.py
```

```env
ADMIN_PASSWORD_HASH=pbkdf2_sha256:...
```

## 6. Estructura principal

```text
app.py
views/
  1_Coleccion.py
  2_Ficha.py
  3_Alta_edicion.py
  4_Admin_datos.py
  5_Importar_API.py
  6_Wiki_minerales.py
  7_Mapa.py
  8_Localizaciones.py
  9_Inventario.py
scripts/
  setup_postgres_lxc.sh
  init_db.py
  import_mindat.py
  test_db.py
docs/
  proxmox_lxc_postgresql.md
src/
  db.py
  models.py
  crud.py
  mindat_api.py
  seeds.py
  image_utils.py
```

## 7. Seguridad mínima recomendada

- Usa IP fija/reserva DHCP para el LXC.
- No abras PostgreSQL a Internet; limítalo a tu LAN o VPN.
- En `pg_hba.conf`, permite solo la IP de la máquina donde corre Streamlit.
- Usa una contraseña larga.
- Haz backups del LXC o dumps con `pg_dump`.
