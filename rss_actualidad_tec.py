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
# CONFIGURACIÓN DE ACTUALIDAD, ESPECTÁCULOS Y TEC
# ==========================================
FUENTES_ACTUALIDAD = [
    {
        "nombre": "INFOBAE",
        "url": "https://www.infobae.com/arc/outboundfeeds/rss/",
        "archivo": "rss_infobae.xml",
        "prefijo_guid": "infobae",
        "categoria": "Actualidad",
        "cantidad": 5,
    },
    {
        "nombre": "CLARIN",
        "url": "https://www.clarin.com/rss/espectaculos/",
        "archivo": "rss_clarin_espectaculos.xml",
        "prefijo_guid": "clarin-esp",
        "categoria": "Espectáculos",
        "cantidad": 4,
    },
    {
        "nombre": "CLARIN",
        "url": "https://www.clarin.com/rss/tecnologia/",
        "archivo": "rss_clarin_tecnologia.xml",
        "prefijo_guid": "clarin-tec",
        "categoria": "Tecnología",
        "cantidad": 4,
    },
]

CARPETA_IMAGENES = "imagenes"
URL_BASE_IMAGENES = "https://solfmctes-rgb.github.io/Noticias-rss/imagenes"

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
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
    "gemini-1.5-flash",
]

QUERIES_ACTUALIDAD = [
    "city news journalism press",
    "modern office technology workspace",
    "theater stage spotlight entertainment",
    "digital technology screen code",
]

IMAGENES_RESPALDO = [
    "https://images.unsplash.com/photo-1504711434969-e33886168f5c?w=1200&q=80",
    "https://images.unsplash.com/photo-1518770660439-4636190af475?w=1200&q=80",
    "https://images.unsplash.com/photo-1514525253161-7a46d19cd819?w=1200&q=80",
]

FRASES_BASURA = [
    "suscribite",
    "todos los derechos",
    "política de privacidad",
    "cookies",
    "iniciá sesión",
    "seguí leyendo",
    "temas que aparecen",
    "mirá también",
    "te puede interesar",
    "descargá la app",
    "registrate",
    "más noticias",
]


def limpiar_texto(texto: str) -> str:
    if not texto:
        return ""
    limpio = BeautifulSoup(texto, "html.parser").get_text(" ", strip=True)
    limpio = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", limpio)
    return re.sub(r"\s+", " ", limpio).strip()


def extraer_parrafos_html(html_crudo: str) -> list[str]:
    if not html_crudo:
        return []
    soup = BeautifulSoup(html_crudo, "html.parser")
    parrafos = []
    for p in soup.find_all("p"):
        txt = limpiar_texto(p.get_text(" "))
        if len(txt) >= 55 and not any(b in txt.lower() for b in FRASES_BASURA):
            if txt not in parrafos:
                parrafos.append(txt)
    return parrafos


def obtener_cuerpo_completo(entry, url_nota: str, resumen_feed: str) -> list[str]:
    if hasattr(entry, "content") and entry.content:
        html_feed = entry.content[0].get("value", "")
        parrafos_feed = extraer_parrafos_html(html_feed)
        if len(parrafos_feed) >= 2:
            return parrafos_feed[:10]

    try:
        resp = requests.get(url_nota, headers=HEADERS_WEB, timeout=18)
        if resp.status_code == 200:
            parrafos_web = extraer_parrafos_html(resp.text)
            if len(parrafos_web) >= 2:
                return parrafos_web[:10]
    except Exception as e:
        print(f"[Aviso leyendo nota {url_nota}] {e}")

    resumen_limpio = re.sub(r"\.\.\.$", "", resumen_feed).strip()
    return [resumen_limpio] if resumen_limpio else []


def detectar_query_tema(titulo: str, resumen: str, categoria: str) -> str:
    contenido = f"{titulo} {resumen}".lower()
    if categoria == "Tecnología" or any(p in contenido for p in ["ia", "inteligencia artificial", "celular", "smartphone", "app", "google", "apple", "tecnología"]):
        return "technology computer circuit digital"
    if categoria == "Espectáculos" or any(p in contenido for p in ["serie", "película", "cine", "música", "recital", "teatro", "actor", "actriz"]):
        return "concert stage spotlight cinema"
    return random.choice(QUERIES_ACTUALIDAD)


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
    titulo_orig: str, parrafos_nota: list[str], medio: str, categoria: str, enlace: str
) -> tuple[str, str]:
    texto_base = "\n".join(parrafos_nota)[:5500] if parrafos_nota else titulo_orig
    pie_enlace = f"Ver nota original: {enlace}"

    prompt = f"""
Sos un periodista redactor de una radio en Corrientes, Argentina (Sol FM 104.9).
Redactá una nota de {categoria.lower()} completa y detallada (entre 250 y 350 palabras) en español rioplatense a partir de esta información de {medio}, usando tus propias palabras y SIN copiar frases literales.

Reglas estrictas:
1. Usá únicamente los hechos, nombres, fechas y cifras presentes en el texto base; nunca inventes datos.
2. Estructurá el texto en 3 o 4 párrafos largos y bien desarrollados:
   - Párrafo 1: lead informativo con el hecho principal, protagonistas y contexto inmediato.
   - Párrafo 2: desarrollo detallado de lo ocurrido y aspectos centrales.
   - Párrafo 3: contexto, antecedentes, impacto o repercusiones.
   - Párrafo 4: cierre con próximos pasos o novedades destacadas.
3. No agregues líneas de "Fuente:" ni enlaces dentro del cuerpo.
4. Devolvé exactamente este formato:
TITULO: <titular claro y atractivo para SEO, máximo 85 caracteres>
CUERPO:
<Párrafo 1>

<Párrafo 2>

<Párrafo 3>

<Párrafo 4>

Datos base:
Título original: {titulo_orig}
Texto base:
{texto_base}
""".strip()

    if GEMINI_API_KEY:
        for modelo in MODELOS_GEMINI:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={GEMINI_API_KEY}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.45, "maxOutputTokens": 1200},
            }
            try:
                resp = requests.post(url, json=payload, timeout=25)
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
                        if len(parrafos_limpios) >= 2:
                            return titulo_nuevo, "\n\n".join(parrafos_limpios) + f"\n\n{pie_enlace}"
                else:
                    print(f"[Gemini {modelo}] HTTP {resp.status_code}")
            except Exception as e:
                print(f"[Error Gemini {modelo}] {e}")
            time.sleep(1.2)

    bloques = [limpiar_texto(p) for p in parrafos_nota[:5] if limpiar_texto(p)]
    if bloques:
        return limpiar_texto(titulo_orig), "\n\n".join(bloques) + f"\n\n{pie_enlace}"
    return limpiar_texto(titulo_orig), f"{limpiar_texto(titulo_orig)}\n\n{pie_enlace}"


def generar_xml_actualidad(fuente: dict):
    medio = fuente["nombre"]
    url_feed = fuente["url"]
    archivo_salida = fuente["archivo"]
    prefijo = fuente["prefijo_guid"]
    categoria = fuente["categoria"]
    cupo = fuente["cantidad"]

    print(f"Leyendo feed de {categoria} ({medio}): {url_feed}")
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
            "xmlns:content": "http://purl.org/rss/1.0/modules/content/",
        },
    )
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = medio
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = f"Noticias de {categoria} de {medio}."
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
        parrafos_nota = obtener_cuerpo_completo(entry, enlace, resumen_orig)
        print(f"  -> Párrafos extraídos de origen ({medio} - {categoria}): {len(parrafos_nota)}")
        titulo_final, cuerpo_final = reescribir_con_gemini(
            titulo_orig, parrafos_nota, medio, categoria, enlace
        )
        query_img = detectar_query_tema(titulo_orig, " ".join(parrafos_nota), categoria)
        huella = hashlib.md5(enlace.encode("utf-8")).hexdigest()
        url_imagen, tamano_bytes = obtener_imagen_estable(query_img, prefijo, huella)

        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = titulo_final
        ET.SubElement(item, "link").text = enlace
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = f"{prefijo}-{huella}"
        ET.SubElement(item, "pubDate").text = format_datetime(datetime.now(timezone.utc))
        ET.SubElement(item, "category").text = categoria
        ET.SubElement(item, "description").text = cuerpo_final

        parrafos_html = "".join(
            f"<p>{p}</p>" for p in cuerpo_final.split("\n\n") if p.strip()
        )
        ET.SubElement(item, "content:encoded").text = parrafos_html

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
        print(f"[{procesadas}/{cupo}] ({medio} - {categoria}) OK -> {titulo_final}")
        time.sleep(1.0)

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    tree.write(archivo_salida, encoding="utf-8", xml_declaration=True)
    print(f"Archivo {archivo_salida} generado con {procesadas} noticias de {categoria}.")


def generar_rss_actualidad_tec():
    for fuente in FUENTES_ACTUALIDAD:
        generar_xml_actualidad(fuente)


if __name__ == "__main__":
    generar_rss_actualidad_tec()
