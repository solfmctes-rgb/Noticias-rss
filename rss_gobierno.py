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
# CONFIGURACIÓN DEL FEED DEL GOBIERNO DE CORRIENTES
# ==========================================
URL_PORTAL = "https://corrientes.gob.ar/noticias"
DOMINIO_BASE = "https://corrientes.gob.ar"
ARCHIVO_SALIDA = "rss_gobierno.xml"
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
    "gemini-2.5-flash",
]

QUERIES_INSTITUCIONALES = [
    "government building architecture",
    "city hall public service",
    "infrastructure road construction",
    "hospital healthcare medical",
    "school education classroom",
    "community meeting conference",
]

IMAGENES_RESPALDO = [
    "https://images.unsplash.com/photo-1541872703-74c5e44368f9?w=1200&q=80",
    "https://images.unsplash.com/photo-1486406146926-c627a92ad1ab?w=1200&q=80",
    "https://images.unsplash.com/photo-1517245386807-bb43f82c33c4?w=1200&q=80",
]


def limpiar_espacios(texto: str) -> str:
    if not texto:
        return ""
    return re.sub(r"\s+", " ", texto).strip()


def formatear_pie_fuente(medio: str, url_origen: str) -> str:
    return (
        f'<p><strong>Fuente:</strong> {medio} — '
        f'<a href="{url_origen}" target="_blank" rel="noopener noreferrer">'
        f'Leer nota completa en {medio}</a></p>'
    )


def detectar_query_tematica(titulo: str, texto: str) -> str:
    contenido = f"{titulo} {texto}".lower()
    if any(p in contenido for p in ["salud", "hospital", "vacun", "médic", "dengue", "sanitari"]):
        return "hospital healthcare medical"
    if any(p in contenido for p in ["educación", "escuela", "docente", "alumno", "colegio", "universidad"]):
        return "school education classroom"
    if any(p in contenido for p in ["obra", "pavimento", "ruta", "vivienda", "infraestructura", "energía", "dpec"]):
        return "infrastructure road construction"
    if any(p in contenido for p in ["seguridad", "policía", "bombero", "prevención"]):
        return "emergency services city"
    if any(p in contenido for p in ["producción", "campo", "ganader", "agro", "industria", "turismo"]):
        return "agriculture green field"
    if any(p in contenido for p in ["sueldo", "bono", "economía", "hacienda", "inversión"]):
        return "finance economy office"
    return random.choice(QUERIES_INSTITUCIONALES)


def obtener_imagen_libre(query: str) -> str:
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
                hits = resp.json().get("hits", [])
                if hits:
                    elegida = random.choice(hits[:5])
                    return elegida.get("largeImageURL") or elegida.get("webformatURL")
        except Exception as e:
            print(f"[Aviso Pixabay] {e}")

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
                results = resp.json().get("results", [])
                if results:
                    elegida = random.choice(results[:5])
                    return elegida.get("urls", {}).get("regular")
        except Exception as e:
            print(f"[Aviso Unsplash] {e}")

    return random.choice(IMAGENES_RESPALDO)


def extraer_enlaces_noticias() -> list[tuple[str, str]]:
    resp = requests.get(URL_PORTAL, headers=HEADERS_WEB, timeout=20)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    candidatos = []
    vistos = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        url_abs = urljoin(DOMINIO_BASE, href)
        parsed = urlparse(url_abs)

        if "corrientes.gob.ar" not in parsed.netloc:
            continue

        path = parsed.path.rstrip("/")
        if not path or path in ("/noticias", "/noticia"):
            continue
        if any(x in path.lower() for x in ["/categoria", "/tag", "/page", "/autor", "buscar", "#"]):
            continue

        heading = a.find(["h1", "h2", "h3", "h4"])
        titulo = limpiar_espacios(heading.get_text(" ") if heading else a.get_text(" "))

        if len(titulo) < 22:
            continue
        if any(p in titulo.lower() for p in ["leer más", "ver más", "siguiente", "anterior", "inicio"]):
            continue

        if url_abs not in vistos:
            vistos.add(url_abs)
            candidatos.append((titulo, url_abs))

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
            or soup.find("main")
            or soup.find("div", class_=re.compile(r"(content|contenido|noticia|articulo|entry|body)", re.I))
            or soup
        )

        parrafos = []
        for p in contenedor.find_all("p"):
            txt = limpiar_espacios(p.get_text(" "))
            if len(txt) >= 45 and not any(
                basura in txt.lower()
                for basura in ["todos los derechos", "política de privacidad", "compartir en", "cookies"]
            ):
                parrafos.append(txt)

        cuerpo_base = " ".join(parrafos[:6])
        return titulo_nota, cuerpo_base[:2800]
    except Exception as e:
        print(f"[Aviso leyendo nota {url_nota}] {e}")
        return "", ""


def reescribir_con_gemini(titulo_orig: str, texto_orig: str, url_nota: str) -> tuple[str, str]:
    pie_fuente = formatear_pie_fuente("Gobierno de Corrientes", url_nota)
    prompt = f"""
Sos un periodista redactor de un portal de noticias de radio en Corrientes, Argentina (Sol FM 104.9).
Redacta una noticia periodística clara, objetiva y en español rioplatense neutro a partir de la siguiente gacetilla oficial del Gobierno de Corrientes, SIN copiar frases literales del comunicado original.

Reglas estrictas:
1. No inventes datos, montos, fechas ni declaraciones que no figuren en el texto base.
2. Devolvé exactamente este formato:
TITULO: <titular informativo y claro para SEO, máximo 85 caracteres>
CUERPO: <2 a 3 párrafos cortos y bien redactados que expliquen el anuncio o medida>

Datos base:
Título original: {titulo_orig}
Texto base: {texto_orig if texto_orig else titulo_orig}
""".strip()

    if GEMINI_API_KEY:
        for modelo in MODELOS_GEMINI:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={GEMINI_API_KEY}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.5, "maxOutputTokens": 550},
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
                            titulo_nuevo = linea.split(":", 1)[1].strip()
                        elif linea.upper().startswith("CUERPO:"):
                            cuerpo_nuevo = linea.split(":", 1)[1].strip()
                    if not cuerpo_nuevo and "CUERPO:" in texto:
                        cuerpo_nuevo = texto.split("CUERPO:", 1)[1].strip()
                    if titulo_nuevo and cuerpo_nuevo:
                        parrafos_html = "".join(
                            f"<p>{p.strip()}</p>" for p in cuerpo_nuevo.splitlines() if p.strip()
                        )
                        return titulo_nuevo, f"{parrafos_html}{pie_fuente}"
                else:
                    print(f"[Gemini {modelo}] HTTP {resp.status_code}")
            except Exception as e:
                print(f"[Error Gemini {modelo}] {e}")
            time.sleep(1.5)

    resumen_fallback = texto_orig[:450] + "..." if len(texto_orig) > 450 else (texto_orig or titulo_orig)
    cuerpo_fallback = (
        f"<p>Información oficial de la provincia: {resumen_fallback}</p>"
        f"{pie_fuente}"
    )
    return titulo_orig, cuerpo_fallback


def generar_rss_gobierno():
    print(f"Consultando portal oficial: {URL_PORTAL}")
    try:
        enlaces = extraer_enlaces_noticias()
    except Exception as e:
        print(f"Error al acceder a {URL_PORTAL}: {e}")
        return

    if not enlaces:
        print("No se detectaron enlaces de noticias en el portal.")
        return

    rss = ET.Element(
        "rss",
        {
            "version": "2.0",
            "xmlns:media": "http://search.yahoo.com/mrss/",
            "xmlns:dc": "http://purl.org/dc/elements/1.1/",
        },
    )
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "Sol FM 104.9 - Gobierno de Corrientes"
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = (
        "Novedades oficiales de la Provincia de Corrientes reescritas con atribución, enlace a fuente e imágenes libres."
    )
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    procesadas = 0
    for titulo_lista, url_nota in enlaces:
        titulo_interno, cuerpo_base = extraer_contenido_nota(url_nota)
        titulo_orig = titulo_interno if len(titulo_interno) >= 15 else titulo_lista

        titulo_final, cuerpo_final = reescribir_con_gemini(titulo_orig, cuerpo_base, url_nota)
        query_img = detectar_query_tematica(titulo_orig, cuerpo_base)
        url_imagen = obtener_imagen_libre(query_img)
        huella = hashlib.md5(url_nota.encode("utf-8")).hexdigest()

        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = titulo_final
        ET.SubElement(item, "link").text = url_nota
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = f"gobctes-{huella}"
        ET.SubElement(item, "pubDate").text = format_datetime(datetime.now(timezone.utc))
        ET.SubElement(item, "category").text = CATEGORIA_FIJA
        ET.SubElement(item, "description").text = cuerpo_final

        ET.SubElement(
            item,
            "enclosure",
            {"url": url_imagen, "type": "image/jpeg", "length": "0"},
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
    generar_rss_gobierno()
