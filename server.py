"""
Servidor MCP: Claude -> este servidor (Render) -> API Mart (imágenes y videos) -> Claude
Bloom Universo Digital  ·  Versión con video agregada para Luis (las herramientas
de imagen no cambian; las de video están al final del archivo)

API Mart trabaja por "tareas":
  1) se pide la imagen y API Mart devuelve un task_id
  2) se consulta la tarea hasta que esté lista
  3) se descarga la imagen y se le entrega a Claude
"""
import asyncio
import os
import time

import httpx
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.utilities.types import Image
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import PlainTextResponse

# ---------- Configuración (todo viene de variables de entorno) ----------
APIMART_KEY = os.getenv("APIMART_API_KEY", "").strip()
MODELO = os.getenv("APIMART_IMAGE_MODEL", "gpt-image-2").strip()
RESOLUCION = os.getenv("APIMART_RESOLUTION", "1k").strip()       # 1k, 2k o 4k
ESPERA_MAXIMA = int(os.getenv("APIMART_MAX_WAIT", "110"))          # segundos
CLAVE_SECRETA = os.getenv("MCP_SECRET", "").strip()               # protege tu URL
DOMINIO_RENDER = os.getenv("RENDER_EXTERNAL_HOSTNAME", "")        # Render lo pone solo

BASE_URL = "https://api.apimart.ai/v1"

# Si hay MCP_SECRET, la URL será /mcp/<tu-clave>; si no, /mcp
RUTA_MCP = f"/mcp/{CLAVE_SECRETA}" if CLAVE_SECRETA else "/mcp"

# Hosts permitidos: el dominio de Render se detecta automáticamente
HOSTS = ["127.0.0.1:*", "localhost:*"]
if DOMINIO_RENDER:
    HOSTS += [DOMINIO_RENDER, f"{DOMINIO_RENDER}:*"]

# Formatos disponibles (API Mart acepta la proporción directamente)
FORMATOS = {"1:1", "2:3", "3:2", "4:5", "9:16", "16:9"}

mcp = FastMCP(
    "generador-de-imagenes",
    instructions=(
        "Usa generar_imagen cuando el usuario pida crear una imagen. "
        "Si generar_imagen responde que la imagen sigue en proceso, espera unos "
        "segundos y llama a consultar_imagen con el task_id que te dio. "
        "Usa generar_video cuando el usuario pida crear un video. Los videos tardan "
        "de 1 a 5 minutos: si generar_video responde que sigue en proceso, llama a "
        "consultar_video con el task_id (puedes repetirlo varias veces). Entrega al "
        "usuario el enlace del video y recuérdale descargarlo porque caduca."
    ),
    streamable_http_path=RUTA_MCP,
    stateless_http=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=HOSTS,
    ),
)


def _encabezados():
    if not APIMART_KEY:
        raise ValueError("Falta la variable APIMART_API_KEY en Render.")
    return {"Authorization": f"Bearer {APIMART_KEY}", "Content-Type": "application/json"}


def _error_de(respuesta_json):
    err = (respuesta_json or {}).get("error") or {}
    if isinstance(err, dict):
        return err.get("message") or str(respuesta_json)
    return str(err) or str(respuesta_json)


async def _esperar_y_descargar(http, task_id, espera_maxima):
    """Consulta la tarea hasta que termine. Devuelve Image o un texto de 'sigue en proceso'."""
    limite = time.monotonic() + espera_maxima
    pausa = 3
    while True:
        r = await http.get(f"{BASE_URL}/tasks/{task_id}", headers=_encabezados())
        j = r.json()
        if r.status_code != 200:
            raise ValueError(f"API Mart respondió con error al consultar la tarea: {_error_de(j)}")
        datos = j.get("data") or {}
        estado = datos.get("status")

        if estado == "completed":
            url = datos["result"]["images"][0]["url"][0]
            img = await http.get(url)
            img.raise_for_status()
            formato = "jpeg" if url.lower().endswith((".jpg", ".jpeg")) else (
                "webp" if url.lower().endswith(".webp") else "png")
            return Image(data=img.content, format=formato)

        if estado == "failed":
            raise ValueError(f"API Mart no pudo crear la imagen: {_error_de(j)}")

        if time.monotonic() > limite:
            return (
                f"La imagen sigue en proceso en API Mart (estado: {estado}). "
                f"task_id: {task_id}. Espera unos segundos y llama a "
                f"consultar_imagen con ese task_id."
            )
        await asyncio.sleep(pausa)
        pausa = min(pausa + 1, 6)


# Página de comprobación: abre https://TU-APP.onrender.com/ en el navegador
@mcp.custom_route("/", methods=["GET"])
async def estado(request):
    return PlainTextResponse("Servidor activo (API Mart). Conecta Claude a la URL /mcp/TU_MCP_SECRET")


@mcp.tool()
async def generar_imagen(prompt: str, formato: str = "1:1"):
    """Genera una imagen con API Mart a partir de una descripción.

    prompt: descripción detallada de la imagen.
    formato: "1:1" (cuadrado), "2:3" (vertical), "3:2" (horizontal), "4:5",
             "9:16" (historia/reel) o "16:9" (panorámico).
    """
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("El prompt está vacío.")
    if len(prompt) > 4000:
        raise ValueError("El prompt supera 4,000 caracteres. Acórtalo.")

    formato = (formato or "1:1").strip()
    if formato not in FORMATOS:
        formato = "1:1"

    cuerpo = {
        "model": MODELO,
        "prompt": prompt,
        "n": 1,
        "size": formato,
        "resolution": RESOLUCION,
    }
    async with httpx.AsyncClient(timeout=60) as http:
        r = await http.post(f"{BASE_URL}/images/generations", headers=_encabezados(), json=cuerpo)
        j = r.json()
        if r.status_code != 200 or not j.get("data"):
            raise ValueError(f"API Mart rechazó la solicitud: {_error_de(j)}")
        datos = j["data"]
        task_id = (datos[0] if isinstance(datos, list) else datos).get("task_id")
        if not task_id:
            raise ValueError(f"API Mart no devolvió task_id: {j}")
        return await _esperar_y_descargar(http, task_id, ESPERA_MAXIMA)


@mcp.tool()
async def consultar_imagen(task_id: str):
    """Recupera una imagen que generar_imagen dejó en proceso.

    task_id: el identificador que devolvió generar_imagen (empieza con "task_").
    """
    task_id = (task_id or "").strip()
    if not task_id:
        raise ValueError("Falta el task_id.")
    async with httpx.AsyncClient(timeout=60) as http:
        return await _esperar_y_descargar(http, task_id, ESPERA_MAXIMA)


# =====================================================================
#  VIDEOS (agregado): generar_video y consultar_video
# =====================================================================
MODELO_VIDEO = os.getenv("APIMART_VIDEO_MODEL", "veo3.1-fast").strip()
ESPERA_VIDEO = int(os.getenv("APIMART_VIDEO_MAX_WAIT", "100"))      # segundos por llamada
FORMATOS_VIDEO = {"9:16", "16:9", "1:1"}


def _cuerpo_video(modelo, prompt, formato, duracion, imagen_url, audio):
    """Arma la solicitud según la familia del modelo (cada una usa campos distintos)."""
    imagenes = [imagen_url] if imagen_url else []
    m = modelo.lower()

    if m.startswith("veo"):
        # Veo 3.1: siempre 8 segundos, solo 16:9 o 9:16
        cuerpo = {"model": modelo, "prompt": prompt, "duration": 8,
                  "aspect_ratio": formato if formato in ("16:9", "9:16") else "9:16",
                  "resolution": "720p"}
        if imagenes:
            cuerpo["image_urls"] = imagenes
        return cuerpo

    if m.startswith("kling"):
        cuerpo = {"model": modelo, "prompt": prompt, "mode": "std",
                  "duration": max(3, min(int(duracion or 5), 15)),
                  "aspect_ratio": formato, "audio": bool(audio)}
        if imagenes:
            cuerpo["image_urls"] = imagenes
        return cuerpo

    if m.startswith("seedance"):
        cuerpo = {"model": modelo, "prompt": prompt, "size": formato,
                  "resolution": "720p",
                  "duration": max(4, min(int(duracion or 5), 30)),
                  "generate_audio": bool(audio)}
        if imagenes:
            cuerpo["image_with_roles"] = [{"url": imagen_url, "role": "first_frame"}]
        return cuerpo

    # Otros modelos de API Mart: campos más comunes
    cuerpo = {"model": modelo, "prompt": prompt, "aspect_ratio": formato}
    if duracion:
        cuerpo["duration"] = int(duracion)
    if imagenes:
        cuerpo["image_urls"] = imagenes
    return cuerpo


def _url_video(datos):
    videos = (datos.get("result") or {}).get("videos") or []
    if not videos:
        return None
    url = videos[0].get("url")
    if isinstance(url, list):
        url = url[0] if url else None
    return url


async def _esperar_video(http, task_id, espera_maxima):
    """Consulta la tarea de video hasta que termine o se acabe el tiempo. Devuelve texto."""
    limite = time.monotonic() + espera_maxima
    pausa = 5
    while True:
        r = await http.get(f"{BASE_URL}/tasks/{task_id}", headers=_encabezados())
        j = r.json()
        if r.status_code != 200:
            raise ValueError(f"API Mart respondió con error al consultar el video: {_error_de(j)}")
        datos = j.get("data") or {}
        estado = datos.get("status")

        if estado == "completed":
            url = _url_video(datos)
            if not url:
                return f"El video terminó pero API Mart no mandó enlace. Respuesta: {datos}"
            return (
                f"Video listo.\nEnlace: {url}\n"
                "Descárgalo pronto: el enlace de API Mart caduca en 1 a 3 días."
            )

        if estado in ("failed", "cancelled"):
            raise ValueError(f"API Mart no pudo crear el video: {_error_de(j)}")

        if time.monotonic() > limite:
            progreso = datos.get("progress")
            extra = f", avance {progreso}%" if progreso is not None else ""
            return (
                f"El video sigue en proceso en API Mart (estado: {estado}{extra}). "
                f"task_id: {task_id}. Espera un momento y llama a consultar_video "
                f"con ese task_id."
            )
        await asyncio.sleep(pausa)
        pausa = min(pausa + 2, 10)


@mcp.tool()
async def generar_video(prompt: str, formato: str = "9:16", modelo: str = "",
                        duracion: int = 0, imagen_url: str = "", audio: bool = True):
    """Genera un video con API Mart a partir de una descripción (y opcionalmente una imagen).

    prompt: descripción del video (quién, qué pasa, cámara, luz, estilo). Mejor en inglés.
    formato: "9:16" (reel/TikTok), "16:9" (horizontal) o "1:1".
    modelo: vacío = el predeterminado (veo3.1-fast, 8 s, el más barato). Otros:
            "veo3.1-quality", "kling-v3", "seedance-2.5", u otro id de API Mart.
    duracion: segundos (0 = el del modelo). Veo siempre hace 8 s; Kling 3-15; Seedance 4-30.
    imagen_url: enlace público de una imagen para animarla (primer cuadro). Opcional.
    audio: True para video con sonido (si el modelo lo permite).
    """
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("El prompt está vacío.")
    if len(prompt) > 4000:
        raise ValueError("El prompt supera 4,000 caracteres. Acórtalo.")
    formato = (formato or "9:16").strip()
    if formato not in FORMATOS_VIDEO:
        formato = "9:16"
    modelo = (modelo or MODELO_VIDEO).strip()
    imagen_url = (imagen_url or "").strip()
    if imagen_url and not imagen_url.startswith(("http://", "https://")):
        raise ValueError("imagen_url debe ser un enlace público que empiece con https://")

    cuerpo = _cuerpo_video(modelo, prompt, formato, duracion, imagen_url, audio)
    async with httpx.AsyncClient(timeout=60) as http:
        r = await http.post(f"{BASE_URL}/videos/generations", headers=_encabezados(), json=cuerpo)
        j = r.json()
        if r.status_code != 200 or not j.get("data"):
            raise ValueError(f"API Mart rechazó la solicitud de video: {_error_de(j)}")
        datos = j["data"]
        task_id = (datos[0] if isinstance(datos, list) else datos).get("task_id")
        if not task_id:
            raise ValueError(f"API Mart no devolvió task_id: {j}")
        return await _esperar_video(http, task_id, ESPERA_VIDEO)


@mcp.tool()
async def consultar_video(task_id: str):
    """Revisa un video que generar_video dejó en proceso y da el enlace cuando esté listo.

    task_id: el identificador que devolvió generar_video (empieza con "task_").
    """
    task_id = (task_id or "").strip()
    if not task_id:
        raise ValueError("Falta el task_id.")
    async with httpx.AsyncClient(timeout=60) as http:
        return await _esperar_video(http, task_id, ESPERA_VIDEO)


# LA PARTE CRÍTICA: la app de FastMCP es la aplicación raíz de Uvicorn
app = mcp.streamable_http_app()

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
