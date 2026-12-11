import os
import re
import time
import hashlib
import random
from urllib.parse import urljoin, urlparse
from datetime import datetime, timezone
from email.utils import format_datetime
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

# ==========================================
# CONFIGURACIÓN DEL FEED DE LA MUNICIPALIDAD DE CORRIENTES
# ==========================================
URLS_LISTADO = [
    "https://ciudaddecorrientes.gov.ar/te-puede-interesar",
]
DOMINIO_BASE = "https://ciudaddecorrientes.gov.ar"
ARCHIVO_SALIDA = "rss_municipalidad.xml"
CARPETA_IMAGENES = "imagenes"
URL_BASE_IMAGENES = "https://solfmctes-rgb.github.io/Noticias-rss/imagenes"
CATEGORIA_FIJA = "Locales"
MAX_NOTICIAS = 10

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY", "").strip()
UNSPLASH_ACCESS_KEY = os.getenv("UNSPLASH_ACCESS_KEY", "").strip()

HEADERS_WEB = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "es-AR,es;q=0.9",
}

MODELOS_GEMINI = [
    "gemini-1.5-flash",
    "gemini-2.0-flash-lite",
    "gemini-2.0-flash",
]

QUERIES_MUNICIPALES = [
    "city street urban park",
    "municipal building city hall",
    "urban road maintenance city",
    "community festival city square",
    "public transport city street",
    "trees park green city",
]

IMAGENES_RESPALDO = [
    "https://images.unsplash.com/photo-1477959858617-67f85cf4f1df?w=1200&q=80",
    "https://images.unsplash.com/photo-1449824913935-59a10b8d2000?w=1200&q=80",
    "https://images.unsplash.com/photo-1519501025264-65ba15a82390?w=1200&q=80",
]


def limpiar_espacios(texto: str) -> str:
    if not texto:
        return ""
    limpio = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", texto)
    return re.sub(r"\s+", " ", limpio).strip()


def detectar_query_tematica(titulo: str, texto: str) -> str:
    contenido = f"{titulo} {texto}".lower()
    if any(p in contenido for p in ["navidad", "navideñ", "vidriera", "fiestas", "árbol", "mercado"]):
        return "christmas market lights city"
    if any(p in contenido for p in ["natación", "playa", "arazaty", "pileta", "aquagym", "verano", "costanera"]):
        return "beach riverfront swimming summer"
    if any(p in contenido for p in ["bacheo", "pavimento", "calle", "avenida", "obra", "desagüe", "iluminación"]):
        return "road construction street city"
    if any(p in contenido for p in ["tránsito", "colectivo", "estacionamiento", "licencia", "semáforo"]):
        return "city traffic street urban"
    if any(p in contenido for p in ["salud", "saps", "vacun", "dengue", "castración", "mascota"]):
        return "healthcare clinic community"
    if any(p in contenido for p in ["plaza", "parque", "cultura", "feria", "turismo"]):
        return "city park riverfront square"
    if any(p in contenido for p in ["residuos", "recolección", "limpieza", "ambiente"]):
        return "clean green city park"
    return random.choice(QUERIES_MUNICIPALES)


def buscar_candidatas_imagen(query: str) -> list[str]:
    candidatas = []

    if UNSPLASH_ACCESS_KEY:
        try:
            resp = requests.get(
                "https://api.unsplash.com/search/photos",
                headers={"Authorization": f"Client-ID {UNSPLASH_ACCESS_KEY}"},
                params={
                    "query": query,
                    "orientation": "landscape",
                    "per_page": 10,
                },
                timeout=12,
            )
            if resp.status_code == 200:
                for item in resp.json().get("results", [])[:5]:
                    url_u = item.get("urls", {}).get("regular")
                    if url_u:
                        candidatas.append(url_u)
        except Exception as e:
            print(f"[Aviso Unsplash] {e}")

    if PIXABAY_API_KEY:
        try:
            resp = requests.get(
                "https://pixabay.com/api/",
                params={
                    "key": PIXABAY_API_KEY,
                    "q": query,
                    "image_type": "photo",
                    "orientation": "horizontal",
                    "safesearch": "true",
                    "per_page": 10,
                },
                timeout=12,
            )
            if resp.status_code == 200:
                for hit in resp.json().get("hits", [])[:5]:
                    url_p = hit.get("webformatURL") or hit.get("largeImageURL")
                    if url_p:
                        candidatas.append(url_p)
        except Exception as e:
            print(f"[Aviso Pixabay] {e}")

    random.shuffle(candidatas)
    candidatas.extend(IMAGENES_RESPALDO)
    return candidatas


def obtener_imagen_estable(query: str, huella: str) -> tuple[str, int]:
    """
    Descarga la imagen en imagenes/muni_<huella>.jpg dentro del repo para que
    GitHub Pages la sirva sin bloqueos de hotlink ni vencimientos de URL.
    """
    os.makedirs(CARPETA_IMAGENES, exist_ok=True)
    nombre_archivo = f"muni_{huella[:16]}.jpg"
    ruta_local = os.path.join(CARPETA_IMAGENES, nombre_archivo)
    url_publica = f"{URL_BASE_IMAGENES}/{nombre_archivo}"

    if os.path.exists(ruta_local) and os.path.getsize(ruta_local) > 5000:
        return url_publica, os.path.getsize(ruta_local)

    for url_origen in buscar_candidatas_imagen(query):
        try:
            resp = requests.get(url_origen, headers=HEADERS_WEB, timeout=15)
            content_type = resp.headers.get("Content-Type", "").lower()
            if resp.status_code == 200 and "image" in content_type and len(resp.content) > 5000:
                with open(ruta_local, "wb") as f:
                    f.write(resp.content)
                return url_publica, len(resp.content)
        except Exception as e:
            print(f"[Aviso descargando imagen {url_origen}] {e}")

    return IMAGENES_RESPALDO[0], 100000


def extraer_enlaces_noticias() -> list[tuple[str, str]]:
    candidatos = []
    vistos = set()

    for url_base in URLS_LISTADO:
        try:
            resp = requests.get(url_base, headers=HEADERS_WEB, timeout=20)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")

            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                url_abs = urljoin(DOMINIO_BASE, href)
                parsed = urlparse(url_abs)

                if "ciudaddecorrientes.gov.ar" not in parsed.netloc:
                    continue

                path = parsed.path.rstrip("/")
                if not path.startswith("/content/"):
                    continue

                heading = a.find(["h1", "h2", "h3", "h4"])
                titulo = limpiar_espacios(heading.get_text(" ") if heading else a.get_text(" "))

                if len(titulo) < 22:
                    continue
                if any(p in titulo.lower() for p in ["leer más", "ver más", "siguiente", "anterior"]):
                    continue

                if url_abs not in vistos:
                    vistos.add(url_abs)
                    candidatos.append((titulo, url_abs))

            if len(candidatos) >= MAX_NOTICIAS:
                break
        except Exception as e:
            print(f"[Aviso leyendo listado {url_base}] {e}")

    return candidatos[:MAX_NOTICIAS]


def extraer_contenido_nota(url_nota: str) -> tuple[str, str]:
    try:
        resp = requests.get(url_nota, headers=HEADERS_WEB, timeout=20)
        if resp.status_code != 200:
            return "", ""
        soup = BeautifulSoup(resp.text, "html.parser")

        h1 = soup.find("h1")
        titulo_nota = limpiar_espacios(h1.get_text(" ")) if h1 else ""

        contenedor = (
            soup.find("article")
            or soup.find("div", class_=re.compile(r"(field-name-body|node-content|content|contenido)", re.I))
            or soup.find("main")
            or soup
        )

        parrafos = []
        for p in contenedor.find_all("p"):
            txt = limpiar_espacios(p.get_text(" "))
            if len(txt) >= 40 and not any(
                basura in txt.lower()
                for basura in ["todos los derechos", "municipalidad de la ciudad de corrientes", "25 de mayo 1132", "cookies"]
            ):
                parrafos.append(txt)

        cuerpo_base = " ".join(parrafos[:6])
        return titulo_nota, cuerpo_base[:2800]
    except Exception as e:
        print(f"[Aviso leyendo nota {url_nota}] {e}")
        return "", ""


def reescribir_con_gemini(titulo_orig: str, texto_orig: str) -> tuple[str, str]:
    prompt = f"""
Sos un periodista redactor de un portal de noticias de radio en Corrientes, Argentina (Sol FM 104.9).
Redactá una noticia completa, descriptiva y en español rioplatense neutro a partir de la siguiente gacetilla oficial, SIN copiar frases literales del comunicado original.

Reglas estrictas:
1. No inventes datos, montos, fechas ni declaraciones que no figuren en el texto base.
2. Estructurá el cuerpo en 2 bloques claros: primero un párrafo de resumen y luego un segundo párrafo que amplíe los detalles y el alcance del anuncio.
3. No incluyas líneas de "Fuente:" ni enlaces dentro del cuerpo.
4. Devolvé exactamente este formato:
TITULO: <titular informativo y claro para SEO, máximo 85 caracteres>
CUERPO:
<Párrafo 1: síntesis principal>

<Párrafo 2: desarrollo descriptivo con más detalles>

Datos base:
Título original: {titulo_orig}
Texto base: {texto_orig if texto_orig else titulo_orig}
""".strip()

    if GEMINI_API_KEY:
        for modelo in MODELOS_GEMINI:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={GEMINI_API_KEY}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.5, "maxOutputTokens": 600},
            }
            try:
                resp = requests.post(url, json=payload, timeout=22)
                if resp.status_code == 200:
                    data = resp.json()
                    texto = (
                        data.get("candidates", [{}])[0]
                        .get("content", {})
                        .get("parts", [{}])[0]
                        .get("text", "")
                        .strip()
                    )
                    titulo_nuevo = ""
                    cuerpo_nuevo = ""
                    for linea in texto.splitlines():
                        if linea.upper().startswith("TITULO:"):
                            titulo_nuevo = limpiar_espacios(linea.split(":", 1)[1])
                    if "CUERPO:" in texto:
                        cuerpo_nuevo = texto.split("CUERPO:", 1)[1].strip()
                    if titulo_nuevo and cuerpo_nuevo:
                        parrafos_limpios = [
                            limpiar_espacios(p) for p in cuerpo_nuevo.splitlines() if limpiar_espacios(p)
                        ]
                        if parrafos_limpios:
                            return titulo_nuevo, "\n\n".join(parrafos_limpios)
                else:
                    print(f"[Gemini {modelo}] HTTP {resp.status_code}")
            except Exception as e:
                print(f"[Error Gemini {modelo}] {e}")
            time.sleep(1.5)

    resumen_fallback = texto_orig[:650] + "..." if len(texto_orig) > 650 else (texto_orig or titulo_orig)
    return limpiar_espacios(titulo_orig), limpiar_espacios(resumen_fallback)


def generar_rss_municipalidad():
    print("Consultando https://ciudaddecorrientes.gov.ar/te-puede-interesar ...")
    enlaces = extraer_enlaces_noticias()

    if not enlaces:
        print("No se detectaron enlaces /content/ en el listado municipal.")
        return

    rss = ET.Element(
        "rss",
        {
            "version": "2.0",
            "xmlns:media": "http://search.yahoo.com/mrss/",
        },
    )
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "MUNICIPALIDAD DE CORRIENTES"
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = (
        "Noticias de la Municipalidad de la Ciudad de Corrientes."
    )
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    procesadas = 0
    for titulo_lista, url_nota in enlaces:
        titulo_interno, cuerpo_base = extraer_contenido_nota(url_nota)
        titulo_orig = titulo_interno if len(titulo_interno) >= 15 else titulo_lista

        titulo_final, cuerpo_final = reescribir_con_gemini(titulo_orig, cuerpo_base)
        query_img = detectar_query_tematica(titulo_orig, cuerpo_base)
        huella = hashlib.md5(url_nota.encode("utf-8")).hexdigest()
        url_imagen, tamano_bytes = obtener_imagen_estable(query_img, huella)

        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = titulo_final
        ET.SubElement(item, "link").text = url_nota
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = f"munictes-{huella}"
        ET.SubElement(item, "pubDate").text = format_datetime(datetime.now(timezone.utc))
        ET.SubElement(item, "category").text = CATEGORIA_FIJA
        ET.SubElement(item, "description").text = cuerpo_final

        ET.SubElement(
            item,
            "enclosure",
            {"url": url_imagen, "type": "image/jpeg", "length": str(tamano_bytes)},
        )
        ET.SubElement(
            item,
            "media:content",
            {"url": url_imagen, "medium": "image", "type": "image/jpeg"},
        )

        procesadas += 1
        print(f"[{procesadas}/{len(enlaces)}] OK -> {titulo_final}")
        time.sleep(1.2)

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    tree.write(ARCHIVO_SALIDA, encoding="utf-8", xml_declaration=True)
    print(f"Archivo {ARCHIVO_SALIDA} generado con {procesadas} noticias.")


if __name__ == "__main__":
    generar_rss_municipalidad()
