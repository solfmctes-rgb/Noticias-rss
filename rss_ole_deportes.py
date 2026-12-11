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
# CONFIGURACIÓN DE FUENTES DEPORTIVAS (OLÉ + TYC + ESPN)
# ==========================================
FUENTES_DEPORTES = [
    {
        "nombre": "Olé",
        "url": "https://www.ole.com.ar/rss/ultimas-noticias/",
        "cupo": 4,
    },
    {
        "nombre": "TyC Sports",
        "url": "https://www.tycsports.com/rss/futbol.xml",
        "cupo": 4,
    },
    {
        "nombre": "ESPN",
        "url": "https://www.espn.com.ar/espn/rss/futbol/news",
        "cupo": 4,
    },
]

ARCHIVO_SALIDA = "rss_deportes.xml"
CATEGORIA_FIJA = "Deportes"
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

QUERIES_FUTBOL = [
    "soccer stadium night match",
    "football ball green pitch",
    "soccer players stadium grass",
    "football goal net stadium",
]

IMAGENES_RESPALDO = [
    "https://images.unsplash.com/photo-1579952363873-27f3bade9f55?w=1200&q=80",
    "https://images.unsplash.com/photo-1508098682722-e99c43a406b2?w=1200&q=80",
    "https://images.unsplash.com/photo-1522778119026-d647f0596c20?w=1200&q=80",
    "https://images.unsplash.com/photo-1431324155629-1a6deb1dec8d?w=1200&q=80",
]


def limpiar_texto(texto: str) -> str:
    if not texto:
        return ""
    limpio = BeautifulSoup(texto, "html.parser").get_text(" ", strip=True)
    limpio = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", limpio)
    return re.sub(r"\s+", " ", limpio).strip()


def extraer_cuerpo_ampliado(url_nota: str, resumen_feed: str) -> list[str]:
    try:
        resp = requests.get(url_nota, headers=HEADERS_WEB, timeout=14)
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            contenedor = soup.find("article") or soup.find("main") or soup
            parrafos = []
            for p in contenedor.find_all("p"):
                txt = limpiar_texto(p.get_text(" "))
                if (
                    len(txt) >= 55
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
    palabras_1 = {p for p in t1.split() if len(p) > 3}

    for previo in titulos_aceptados:
        t2 = re.sub(r"[^a-z0-9áéíóúñ\s]", "", previo.lower()).strip()
        if SequenceMatcher(None, t1, t2).ratio() >= umbral:
            return True
        palabras_2 = {p for p in t2.split() if len(p) > 3}
        if palabras_1 and palabras_2:
            coincidencia = len(palabras_1 & palabras_2) / min(len(palabras_1), len(palabras_2))
            if coincidencia >= 0.65:
                return True
    return False


def detectar_query_deporte(titulo: str, resumen: str) -> str:
    contenido = f"{titulo} {resumen}".lower()
    if any(p in contenido for p in ["tenis", "atp", "wta", "roland garros", "wimbledon", "us open", "australian open"]):
        return "tennis court racket ball"
    if any(p in contenido for p in ["básquet", "nba", "basquet", "liga nacional"]):
        return "basketball court hoop"
    if any(p in contenido for p in ["fórmula 1", "f1", "colapinto", "tc", "turismo carretera", "automovilismo", "motogp"]):
        return "formula 1 race car track"
    if any(p in contenido for p in ["rugby", "pumas", "los pumas"]):
        return "rugby stadium ball"
    if any(p in contenido for p in ["boxeo", "pelea", "ufc"]):
        return "boxing ring gloves"
    if any(p in contenido for p in ["hockey", "leonas", "leones"]):
        return "field hockey match"
    return random.choice(QUERIES_FUTBOL)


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
                    "per_page": 12,
                },
                timeout=12,
            )
            if resp.status_code == 200:
                hits = resp.json().get("hits", [])
                if hits:
                    elegida = random.choice(hits[:6])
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
                    "per_page": 12,
                },
                timeout=12,
            )
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                if results:
                    elegida = random.choice(results[:6])
                    return elegida.get("urls", {}).get("regular")
        except Exception as e:
            print(f"[Aviso Unsplash] {e}")

    return random.choice(IMAGENES_RESPALDO)


def reescribir_con_gemini(titulo_orig: str, parrafos_nota: list[str], medio: str) -> tuple[str, str]:
    texto_base = " ".join(parrafos_nota)[:2400] if parrafos_nota else titulo_orig

    prompt = f"""
Sos un periodista deportivo de una radio en Corrientes, Argentina (Sol FM 104.9).
Redactá una nota deportiva clara, descriptiva y en español rioplatense a partir de esta información de {medio}, SIN copiar frases literales del texto original.

Reglas estrictas:
1. No inventes resultados, goles, horarios ni nombres que no estén en el texto base.
2. Estructurá el cuerpo en 2 párrafos distintos y complementarios:
   - Párrafo 1: síntesis clara del hecho principal.
   - Párrafo 2: ampliación descriptiva con contexto o detalles.
3. No agregues líneas de "Fuente:" ni enlaces dentro del texto.
4. Devolvé exactamente este formato:
TITULO: <titular deportivo atractivo y claro para SEO, máximo 85 caracteres>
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
                "generationConfig": {"temperature": 0.55, "maxOutputTokens": 600},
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
                            titulo_nuevo = limpiar_texto(linea.split(":", 1)[1])
                    if "CUERPO:" in texto:
                        cuerpo_nuevo = texto.split("CUERPO:", 1)[1].strip()
                    if titulo_nuevo and cuerpo_nuevo:
                        parrafos_limpios = [
                            limpiar_texto(p) for p in cuerpo_nuevo.splitlines() if limpiar_texto(p)
                        ]
                        if parrafos_limpios:
                            return titulo_nuevo, "\n\n".join(parrafos_limpios) + f"\n\n{medio}"
                else:
                    print(f"[Gemini {modelo}] HTTP {resp.status_code}")
            except Exception as e:
                print(f"[Error Gemini {modelo}] {e}")
            time.sleep(1.2)

    if len(parrafos_nota) >= 2:
        bloque_1 = limpiar_texto(parrafos_nota[0])
        bloque_2 = limpiar_texto(" ".join(parrafos_nota[1:3])[:700])
        return limpiar_texto(titulo_orig), f"{bloque_1}\n\n{bloque_2}\n\n{medio}"
    elif len(parrafos_nota) == 1:
        return limpiar_texto(titulo_orig), f"{limpiar_texto(parrafos_nota[0])}\n\n{medio}"
    return limpiar_texto(titulo_orig), f"{limpiar_texto(titulo_orig)}\n\n{medio}"


def generar_rss_deportes():
    rss = ET.Element(
        "rss",
        {
            "version": "2.0",
            "xmlns:media": "http://search.yahoo.com/mrss/",
        },
    )
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "Sol FM 104.9 - Deportes"
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = (
        "Noticias de fútbol y deportes con desarrollo ampliado e imágenes libres."
    )
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    titulos_aceptados = []
    enlaces_vistos = set()
    procesadas = 0

    for fuente in FUENTES_DEPORTES:
        medio = fuente["nombre"]
        url_feed = fuente["url"]
        cupo = fuente["cupo"]
        print(f"Leyendo feed deportivo de {medio}: {url_feed}")

        try:
            resp = requests.get(url_feed, headers=HEADERS_WEB, timeout=20)
            feed = feedparser.parse(resp.content)
        except Exception as e:
            print(f"[Error leyendo {medio}] {e}")
            continue

        tomadas_medio = 0
        for entry in feed.entries:
            if tomadas_medio >= cupo or procesadas >= MAX_TOTAL_NOTICIAS:
                break

            titulo_orig = limpiar_texto(getattr(entry, "title", ""))
            enlace = getattr(entry, "link", "").strip()
            resumen_orig = limpiar_texto(
                getattr(entry, "summary", "") or getattr(entry, "description", "")
            )

            if not titulo_orig or not enlace or enlace in enlaces_vistos:
                continue

            if es_titulo_duplicado(titulo_orig, titulos_aceptados):
                print(f"[Duplicada descartada] ({medio}) {titulo_orig}")
                continue

            enlaces_vistos.add(enlace)
            titulos_aceptados.append(titulo_orig)

            parrafos_nota = extraer_cuerpo_ampliado(enlace, resumen_orig)
            titulo_final, cuerpo_final = reescribir_con_gemini(titulo_orig, parrafos_nota, medio)
            query_img = detectar_query_deporte(titulo_orig, " ".join(parrafos_nota))
            url_imagen = obtener_imagen_libre(query_img)
            huella = hashlib.md5(enlace.encode("utf-8")).hexdigest()

            item = ET.SubElement(channel, "item")
            ET.SubElement(item, "title").text = titulo_final
            ET.SubElement(item, "link").text = enlace
            ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = f"dep-{huella}"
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

            tomadas_medio += 1
            procesadas += 1
            print(f"[{procesadas}/{MAX_TOTAL_NOTICIAS}] ({medio}) OK -> {titulo_final}")
            time.sleep(1.0)

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    tree.write(ARCHIVO_SALIDA, encoding="utf-8", xml_declaration=True)
    print(f"Archivo {ARCHIVO_SALIDA} generado con {procesadas} noticias deportivas.")


if __name__ == "__main__":
    generar_rss_deportes()
