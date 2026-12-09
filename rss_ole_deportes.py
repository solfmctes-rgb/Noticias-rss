import os
import re
import time
import hashlib
import random
from datetime import datetime, timezone
from email.utils import format_datetime
import xml.etree.ElementTree as ET

import feedparser
import requests

# ==========================================
# CONFIGURACIÓN DEL FEED EXCLUSIVO DE OLÉ
# ==========================================
FEED_OLE_URL = "https://www.ole.com.ar/rss/ultimas-noticias/"
ARCHIVO_SALIDA = "rss_deportes.xml"
CATEGORIA_FIJA = "Deportes"
MAX_NOTICIAS = 12  # Cantidad máxima de notas en el XML final

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY", "").strip()
UNSPLASH_ACCESS_KEY = os.getenv("UNSPLASH_ACCESS_KEY", "").strip()

MODELOS_GEMINI = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
]

# Consultas seguras en inglés para evitar fotos con copyright
QUERIES_DEPORTES = [
    "soccer stadium match",
    "football pitch ball",
    "soccer players action",
    "football fans stadium",
    "soccer goalkeeper field",
    "sports stadium lights",
]

# Respaldo final libre de derechos si ambas APIs fallan o llegan al límite
IMAGENES_RESPALDO = [
    "https://images.unsplash.com/photo-1574629810360-7efbbe195018?w=1200&q=80",
    "https://images.unsplash.com/photo-1508098682722-e99c43a406b2?w=1200&q=80",
    "https://images.unsplash.com/photo-1518605368461-1ee7e33f0d3d?w=1200&q=80",
]


def limpiar_html(texto: str) -> str:
    if not texto:
        return ""
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto


def detectar_query_deportiva(titulo: str, resumen: str) -> str:
    texto = f"{titulo} {resumen}".lower()
    if any(p in texto for p in ["arquero", "atajada", "penal", "dibu", "armani", "romero"]):
        return "soccer goalkeeper"
    if any(p in texto for p in ["selección", "scaloni", "messi", "eliminatorias", "mundial"]):
        return "soccer stadium celebration"
    if any(p in texto for p in ["básquet", "nba", "liga nacional", "basquet"]):
        return "basketball court game"
    if any(p in texto for p in ["tenis", "atp", "roland garros", "wimbledon"]):
        return "tennis court match"
    if any(p in texto for p in ["fórmula 1", "colapinto", "tc", "turismo carretera", "autos"]):
        return "race car track"
    return random.choice(QUERIES_DEPORTES)


def obtener_imagen_libre(query: str) -> str:
    # 1. Intentar con Pixabay
    if PIXABAY_API_KEY:
        try:
            resp = requests.get(
                "https://pixabay.com/api/",
                params={
                    "key": PIXABAY_API_KEY,
                    "q": query,
                    "image_type": "photo",
                    "orientation": "horizontal",
                    "category": "sports",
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

    # 2. Intentar con Unsplash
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

    # 3. Respaldo fijo seguro
    return random.choice(IMAGENES_RESPALDO)


def reescribir_con_gemini(titulo_orig: str, resumen_orig: str) -> tuple[str, str]:
    prompt = f"""
Sos un redactor deportivo para un portal de noticias de radio en Argentina (Sol FM 104.9).
Reescribí desde cero la siguiente noticia deportiva con estilo periodístico ágil, claro y en español rioplatense neutro, SIN copiar frases literales del texto original.

Reglas estrictas:
1. No inventes datos, resultados ni declaraciones que no estén en el texto base.
2. Devolvé exactamente dos líneas con este formato:
TITULO: <titular atractivo y claro para SEO, máximo 85 caracteres>
CUERPO: <2 párrafos cortos y bien redactados que resuman lo principal>

Datos base:
Título original: {titulo_orig}
Resumen original: {resumen_orig}
""".strip()

    if GEMINI_API_KEY:
        for modelo in MODELOS_GEMINI:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={GEMINI_API_KEY}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.6, "maxOutputTokens": 450},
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
                        elif linea.upper().startswith("CUERPO:"):
                            cuerpo_nuevo = linea.split(":", 1)[1].strip()
                    if not cuerpo_nuevo and "CUERPO:" in texto:
                        cuerpo_nuevo = texto.split("CUERPO:", 1)[1].strip()
                    if titulo_nuevo and cuerpo_nuevo:
                        return titulo_nuevo, f"{cuerpo_nuevo}\n\nFuente: Olé"
                else:
                    print(f"[Gemini {modelo}] HTTP {resp.status_code}")
            except Exception as e:
                print(f"[Error Gemini {modelo}] {e}")
            time.sleep(1.5)

    # Fallback sin IA si se agota la cuota: síntesis limpia con atribución
    resumen_limpio = resumen_orig if resumen_orig else titulo_orig
    cuerpo_fallback = (
        f"Novedades en el ámbito deportivo: {resumen_limpio}\n\n"
        f"Fuente: Olé"
    )
    return titulo_orig, cuerpo_fallback


def generar_rss_ole():
    print(f"Leyendo feed oficial de Olé: {FEED_OLE_URL}")
    feed = feedparser.parse(FEED_OLE_URL)

    if not feed.entries:
        print("No se encontraron entradas en el feed de Olé.")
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
    ET.SubElement(channel, "title").text = "Sol FM 104.9 - Deportes (Olé)"
    ET.SubElement(channel, "link").text = "https://solfm.ar/categoria/deportes"
    ET.SubElement(channel, "description").text = (
        "Noticias deportivas reescritas con atribución a Olé e imágenes libres de derechos."
    )
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    procesadas = 0
    vistos = set()

    for entry in feed.entries:
        if procesadas >= MAX_NOTICIAS:
            break

        titulo_orig = limpiar_html(entry.get("title", ""))
        resumen_orig = limpiar_html(entry.get("summary", "") or entry.get("description", ""))
        link_orig = entry.get("link", "https://www.ole.com.ar/").strip()

        if not titulo_orig:
            continue

        huella = hashlib.md5(titulo_orig.lower().encode("utf-8")).hexdigest()
        if huella in vistos:
            continue
        vistos.add(huella)

        titulo_final, cuerpo_final = reescribir_con_gemini(titulo_orig, resumen_orig)
        query_img = detectar_query_deportiva(titulo_orig, resumen_orig)
        url_imagen = obtener_imagen_libre(query_img)

        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = titulo_final
        ET.SubElement(item, "link").text = link_orig
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = f"ole-{huella}"
        ET.SubElement(item, "pubDate").text = format_datetime(datetime.now(timezone.utc))
        ET.SubElement(item, "category").text = CATEGORIA_FIJA
        ET.SubElement(item, "description").text = cuerpo_final

        # Descarta cualquier foto original de Olé y adjunta solo la imagen libre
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
        print(f"[{procesadas}/{MAX_NOTICIAS}] OK -> {titulo_final}")
        time.sleep(1.2)

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    tree.write(ARCHIVO_SALIDA, encoding="utf-8", xml_declaration=True)
    print(f"Archivo {ARCHIVO_SALIDA} generado con {procesadas} noticias.")


if __name__ == "__main__":
    generar_rss_ole()
