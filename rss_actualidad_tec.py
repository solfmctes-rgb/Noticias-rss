import os
import re
import time
import hashlib
import random
from difflib import SequenceMatcher
from datetime import datetime, timezone
from email.utils import format_datetime
import xml.etree.ElementTree as ET

import feedparser
import requests
from bs4 import BeautifulSoup

# ==========================================
# CONFIGURACIÓN: INFOBAE + CLARÍN ESPECTÁCULOS Y TECNOLOGÍA
# ==========================================
FUENTES = [
    {
        "nombre": "Infobae",
        "url": "https://www.infobae.com/arc/outboundfeeds/rss/",
        "categoria": "Generales",
        "cupo": 4,
    },
    {
        "nombre": "Clarín",
        "url": "https://www.clarin.com/rss/espectaculos/",
        "categoria": "Espectáculos",
        "cupo": 4,
    },
    {
        "nombre": "Clarín",
        "url": "https://www.clarin.com/rss/tecnologia/",
        "categoria": "Tecnología",
        "cupo": 4,
    },
]

ARCHIVO_SALIDA = "rss_actualidad_tec.xml"
MAX_TOTAL_NOTICIAS = 12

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

IMAGENES_RESPALDO = [
    "https://images.unsplash.com/photo-1518770660439-4636190af475?w=1200&q=80",
    "https://images.unsplash.com/photo-1514525253161-7a46d19cd819?w=1200&q=80",
    "https://images.unsplash.com/photo-1504711434969-e33886168f5c?w=1200&q=80",
]


def limpiar_html(texto: str) -> str:
    if not texto:
        return ""
    limpio = BeautifulSoup(texto, "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", limpio).strip()


def formatear_pie_fuente(medio: str, url_origen: str) -> str:
    return f"Fuente: {medio} — Leer nota original completa en: {url_origen}"


def extraer_cuerpo_ampliado(url_nota: str, resumen_feed: str) -> list[str]:
    try:
        resp = requests.get(url_nota, headers=HEADERS_WEB, timeout=14)
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            contenedor = soup.find("article") or soup.find("main") or soup
            parrafos = []
            for p in contenedor.find_all("p"):
                txt = limpiar_html(p.get_text(" "))
                if (
                    len(txt) >= 60
                    and txt.lower() != resumen_feed.lower()
                    and not any(
                        b in txt.lower()
                        for b in [
                            "suscribite",
                            "todos los derechos",
                            "política de privacidad",
                            "cookies",
                            "iniciá sesión",
                            "seguí leyendo",
                            "temas que aparecen",
                            "mirá también",
                        ]
                    )
                ):
                    parrafos.append(txt)
            if len(parrafos) >= 2:
                return parrafos[:4]
    except Exception as e:
        print(f"[Aviso leyendo nota {url_nota}] {e}")

    return [resumen_feed] if resumen_feed else []


def es_titulo_duplicado(titulo_nuevo: str, titulos_aceptados: list[str], umbral: float = 0.62) -> bool:
    t1 = re.sub(r"[^a-z0-9áéíóúñ\s]", "", titulo_nuevo.lower()).strip()
    for previo in titulos_aceptados:
        t2 = re.sub(r"[^a-z0-9áéíóúñ\s]", "", previo.lower()).strip()
        if SequenceMatcher(None, t1, t2).ratio() >= umbral:
            return True
    return False


def detectar_query_imagen(titulo: str, resumen: str, categoria: str) -> str:
    contenido = f"{titulo} {resumen}".lower()
    if categoria == "Tecnología" or any(
        p in contenido for p in ["ia", "inteligencia artificial", "celular", "whatsapp", "app", "google", "chip", "robot"]
    ):
        return "technology digital innovation screen"
    if categoria == "Espectáculos" or any(
        p in contenido for p in ["música", "recital", "serie", "película", "cine", "teatro", "tv", "show"]
    ):
        return "concert stage spotlight entertainment"
    return "newspaper newsroom city journalism"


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


def reescribir_con_gemini(
    titulo_orig: str, parrafos_nota: list[str], medio: str, enlace: str
) -> tuple[str, str]:
    pie_fuente = formatear_pie_fuente(medio, enlace)
    texto_base = " ".join(parrafos_nota)[:2400] if parrafos_nota else titulo_orig

    prompt = f"""
Sos un redactor de noticias de una radio en Corrientes, Argentina (Sol FM 104.9).
Redactá una nota periodística completa, descriptiva y en español rioplatense a partir de la siguiente información de {medio}, SIN copiar frases literales del texto original.

Reglas estrictas:
1. No inventes datos, nombres ni cifras que no figuren en el texto base.
2. Estructurá el cuerpo en 2 párrafos distintos y complementarios:
   - Párrafo 1: síntesis clara del hecho principal.
   - Párrafo 2: ampliación descriptiva con contexto, detalles o consecuencias (sin repetir lo dicho en el primer párrafo).
3. Devolvé exactamente este formato:
TITULO: <titular claro y atractivo para SEO, máximo 85 caracteres>
CUERPO:
<Párrafo 1>

<Párrafo 2>

Datos base:
Título original: {titulo_orig}
Texto base: {texto_base}
""".strip()

    if GEMINI_API_KEY:
        for modelo in MODELOS_GEMINI:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={GEMINI_API_KEY}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.5, "maxOutputTokens": 600},
            }
            try:
                resp = requests.post(url, json=payload, timeout=20)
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
                    if "CUERPO:" in texto:
                        cuerpo_nuevo = texto.split("CUERPO:", 1)[1].strip()
                    if titulo_nuevo and cuerpo_nuevo:
                        parrafos_limpios = [p.strip() for p in cuerpo_nuevo.splitlines() if p.strip()]
                        cuerpo_final = "\n\n".join(parrafos_limpios) + f"\n\n{pie_fuente}"
                        return titulo_nuevo, cuerpo_final
                else:
                    print(f"[Gemini {modelo}] HTTP {resp.status_code}")
            except Exception as e:
                print(f"[Error Gemini {modelo}] {e}")
            time.sleep(1.2)

    # Respaldo sin repetición: usa los distintos párrafos extraídos de la nota real
    if len(parrafos_nota) >= 2:
        bloque_1 = parrafos_nota[0]
        bloque_2 = " ".join(parrafos_nota[1:3])[:700]
        cuerpo_fallback = f"{bloque_1}\n\n{bloque_2}\n\n{pie_fuente}"
    elif len(parrafos_nota) == 1:
        cuerpo_fallback = f"{parrafos_nota[0]}\n\n{pie_fuente}"
    else:
        cuerpo_fallback = f"{titulo_orig}\n\n{pie_fuente}"

    return titulo_orig, cuerpo_fallback


def generar_rss_actualidad_tec():
    rss = ET.Element(
        "rss",
        {
            "version": "2.0",
            "xmlns:media": "http://search.yahoo.com/mrss/",
            "xmlns:dc": "http://purl.org/dc/elements/1.1/",
        },
    )
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "Sol FM 104.9 - Actualidad, Espectáculos y Tecnología"
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = (
        "Noticias de Infobae y Clarín (Espectáculos y Tecnología) con desarrollo ampliado, fuente e imágenes libres."
    )
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    titulos_aceptados = []
    enlaces_vistos = set()
    procesadas = 0

    for fuente in FUENTES:
        medio = fuente["nombre"]
        url_feed = fuente["url"]
        categoria = fuente["categoria"]
        cupo = fuente["cupo"]
        print(f"Leyendo {medio} ({categoria}): {url_feed}")

        try:
            resp = requests.get(url_feed, headers=HEADERS_WEB, timeout=20)
            feed = feedparser.parse(resp.content)
        except Exception as e:
            print(f"[Error leyendo {url_feed}] {e}")
            continue

        tomadas = 0
        for entry in feed.entries:
            if tomadas >= cupo or procesadas >= MAX_TOTAL_NOTICIAS:
                break

            titulo_orig = limpiar_html(getattr(entry, "title", ""))
            enlace = getattr(entry, "link", "").strip()
            resumen_orig = limpiar_html(
                getattr(entry, "summary", "") or getattr(entry, "description", "")
            )

            if not titulo_orig or not enlace or enlace in enlaces_vistos:
                continue

            if es_titulo_duplicado(titulo_orig, titulos_aceptados):
                continue

            enlaces_vistos.add(enlace)
            titulos_aceptados.append(titulo_orig)

            parrafos_nota = extraer_cuerpo_ampliado(enlace, resumen_orig)
            titulo_final, cuerpo_final = reescribir_con_gemini(
                titulo_orig, parrafos_nota, medio, enlace
            )
            query_img = detectar_query_imagen(
                titulo_orig, " ".join(parrafos_nota), categoria
            )
            url_imagen = obtener_imagen_libre(query_img)
            huella = hashlib.md5(enlace.encode("utf-8")).hexdigest()

            item = ET.SubElement(channel, "item")
            ET.SubElement(item, "title").text = titulo_final
            ET.SubElement(item, "link").text = enlace
            ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = f"actec-{huella}"
            ET.SubElement(item, "pubDate").text = format_datetime(datetime.now(timezone.utc))
            ET.SubElement(item, "category").text = categoria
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

            tomadas += 1
            procesadas += 1
            print(f"[{procesadas}/{MAX_TOTAL_NOTICIAS}] ({medio} - {categoria}) OK -> {titulo_final}")
            time.sleep(1.0)

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    tree.write(ARCHIVO_SALIDA, encoding="utf-8", xml_declaration=True)
    print(f"Archivo {ARCHIVO_SALIDA} generado con {procesadas} noticias.")


if __name__ == "__main__":
    generar_rss_actualidad_tec()
