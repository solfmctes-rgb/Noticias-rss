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
from bs4 import BeautifulSoup

# ==========================================
# CONFIGURACIÓN DE DEPORTES: UN XML POR MEDIO
# ==========================================
FUENTES_DEPORTES = [
    {
        "nombre": "OLE",
        "url": "https://www.ole.com.ar/rss/ultimas-noticias/",
        "archivo": "rss_ole.xml",
        "prefijo_guid": "ole",
        "cantidad": 5,
    },
    {
        "nombre": "TYC SPORTS",
        "url": "https://www.tycsports.com/rss/futbol.xml",
        "archivo": "rss_tyc.xml",
        "prefijo_guid": "tyc",
        "cantidad": 5,
    },
    {
        "nombre": "ESPN",
        "url": "https://www.espn.com.ar/espn/rss/futbol/news",
        "archivo": "rss_espn.xml",
        "prefijo_guid": "espn",
        "cantidad": 5,
    },
]

CARPETA_IMAGENES = "imagenes"
URL_BASE_IMAGENES = "https://solfmctes-rgb.github.io/Noticias-rss/imagenes"
CATEGORIA_FIJA = "Deportes"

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


def obtener_imagen_estable(query: str, prefijo: str, huella: str) -> tuple[str, int]:
    os.makedirs(CARPETA_IMAGENES, exist_ok=True)
    nombre_archivo = f"{prefijo}_{huella[:16]}.jpg"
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


def reescribir_con_gemini(
    titulo_orig: str, parrafos_nota: list[str], medio: str, enlace: str
) -> tuple[str, str]:
    texto_base = " ".join(parrafos_nota)[:2400] if parrafos_nota else titulo_orig
    pie_enlace = f"Ver nota original: {enlace}"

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
                            return titulo_nuevo, "\n\n".join(parrafos_limpios) + f"\n\n{pie_enlace}"
                else:
                    print(f"[Gemini {modelo}] HTTP {resp.status_code}")
            except Exception as e:
                print(f"[Error Gemini {modelo}] {e}")
            time.sleep(1.2)

    if len(parrafos_nota) >= 2:
        bloque_1 = limpiar_texto(parrafos_nota[0])
        bloque_2 = limpiar_texto(" ".join(parrafos_nota[1:3])[:700])
        return limpiar_texto(titulo_orig), f"{bloque_1}\n\n{bloque_2}\n\n{pie_enlace}"
    elif len(parrafos_nota) == 1:
        return limpiar_texto(titulo_orig), f"{limpiar_texto(parrafos_nota[0])}\n\n{pie_enlace}"
    return limpiar_texto(titulo_orig), f"{limpiar_texto(titulo_orig)}\n\n{pie_enlace}"


def generar_xml_de_medio(fuente: dict):
    medio = fuente["nombre"]
    url_feed = fuente["url"]
    archivo_salida = fuente["archivo"]
    prefijo = fuente["prefijo_guid"]
    cupo = fuente["cantidad"]

    print(f"Leyendo feed deportivo de {medio}: {url_feed}")
    try:
        resp = requests.get(url_feed, headers=HEADERS_WEB, timeout=20)
        feed = feedparser.parse(resp.content)
    except Exception as e:
        print(f"[Error leyendo {medio}] {e}")
        return

    rss = ET.Element(
        "rss",
        {
            "version": "2.0",
            "xmlns:media": "http://search.yahoo.com/mrss/",
        },
    )
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = medio
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = f"Noticias deportivas de {medio}."
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    enlaces_vistos = set()
    procesadas = 0

    for entry in feed.entries:
        if procesadas >= cupo:
            break

        titulo_orig = limpiar_texto(getattr(entry, "title", ""))
        enlace = getattr(entry, "link", "").strip()
        resumen_orig = limpiar_texto(
            getattr(entry, "summary", "") or getattr(entry, "description", "")
        )

        if not titulo_orig or not enlace or enlace in enlaces_vistos:
            continue

        enlaces_vistos.add(enlace)
        parrafos_nota = extraer_cuerpo_ampliado(enlace, resumen_orig)
        titulo_final, cuerpo_final = reescribir_con_gemini(titulo_orig, parrafos_nota, medio, enlace)
        query_img = detectar_query_deporte(titulo_orig, " ".join(parrafos_nota))
        huella = hashlib.md5(enlace.encode("utf-8")).hexdigest()
        url_imagen, tamano_bytes = obtener_imagen_estable(query_img, prefijo, huella)

        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = titulo_final
        ET.SubElement(item, "link").text = enlace
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = f"{prefijo}-{huella}"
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
        print(f"[{procesadas}/{cupo}] ({medio}) OK -> {titulo_final}")
        time.sleep(1.0)

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    tree.write(archivo_salida, encoding="utf-8", xml_declaration=True)
    print(f"Archivo {archivo_salida} generado con {procesadas} noticias de {medio}.")


def generar_rss_deportes():
    for fuente in FUENTES_DEPORTES:
        generar_xml_de_medio(fuente)


if __name__ == "__main__":
    generar_rss_deportes()
