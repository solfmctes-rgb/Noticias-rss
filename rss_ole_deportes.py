import base64
import html
import hashlib
import os
import random
import re
import time
import urllib.parse
from datetime import datetime, timezone
from email.utils import format_datetime
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
import feedparser
import requests

# =====================================
# CONFIGURACIÓN DE DEPORTES: UN XML POR MEDIO
# =====================================
FUENTES_DEPORTES = [
    {
        "nombre": "OLE",
        "urls": [
            "https://www.ole.com.ar/rss/ultimas-noticias/",
            "https://news.google.com/rss/search?q=site:ole.com.ar&hl=es-419&gl=AR&ceid=AR:es-419",
        ],
        "archivo": "rss_ole.xml",
        "prefijo_guid": "ole",
        "cantidad": 5,
    },
    {
        "nombre": "TYC SPORTS",
        "urls": [
            "https://www.tycsports.com/rss/futbol.xml",
            "https://www.tycsports.com/rss/ultimas-noticias.xml",
            "https://news.google.com/rss/search?q=site:tycsports.com+futbol&hl=es-419&gl=AR&ceid=AR:es-419",
        ],
        "archivo": "rss_tyc.xml",
        "prefijo_guid": "tyc",
        "cantidad": 5,
    },
    {
        "nombre": "ESPN",
        "urls": [
            "https://www.espn.com.ar/espn/rss/futbol/news",
            "https://www.espn.com.ar/espn/rss/news",
            "https://news.google.com/rss/search?q=site:espn.com.ar+futbol&hl=es-419&gl=AR&ceid=AR:es-419",
        ],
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
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-AR,es;q=0.9",
}

MODELOS_GEMINI_CANDIDATOS = [
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
    "gemini-flash-latest",
]

EXCLUIR_PALABRAS_MODELO = ("tts", "image", "audio", "embedding", "imagen", "veo")

_MODELOS_GEMINI_RESUELTOS = None

CONSULTAS_FUTBOL = [
    "football stadium night match",
    "soccer ball green pitch",
    "football players stadium grass",
    "stadium with soccer goal",
]

IMAGENES_RESPALDO = [
    "https://images.unsplash.com/photo-1579952363873-27f3bade9f55?w=1200&q=80",
    "https://images.unsplash.com/photo-1508098682722-e99c43a406b2?w=1200&q=80",
    "https://images.unsplash.com/photo-1522778119026-d647f0596c20?w=1200&q=80",
    "https://images.unsplash.com/photo-1431324155629-1a6deb1dec8d?w=1200&q=80",
]

FRASES_BASURA = [
    "suscribirse",
    "todos los derechos",
    "política de privacidad",
    "cookies",
    "inicia sesión",
    "seguí leyendo",
    "mira también",
    "te puede interesar",
    "descarga la app",
    "registrar",
    "más noticias",
]


def limpiar_texto(texto: str) -> str:
    if not texto:
        return ""
    limpio = BeautifulSoup(texto, "html.parser").get_text(" ", strip=True)
    limpio = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", limpio)
    return re.sub(r"\s+", " ", limpio).strip()


def limpiar_titulo(titulo: str, medio: str) -> str:
    titulo = limpiar_texto(titulo)
    if medio:
        medio_esc = re.escape(medio.strip())
        titulo = re.sub(rf"\s*[-–|]\s*{medio_esc}$", "", titulo, flags=re.IGNORECASE)
        titulo = re.sub(rf"\s+{medio_esc}$", "", titulo, flags=re.IGNORECASE)
    return titulo.strip()


def extraer_parrafos_html(html_crudo: str) -> list[str]:
    if not html_crudo:
        return []
    sopa = BeautifulSoup(html_crudo, "html.parser")
    parrafos = []
    for p in sopa.find_all("p"):
        txt = limpiar_texto(p.get_text(" "))
        if len(txt) >= 55 and not any(b in txt.lower() for b in FRASES_BASURA):
            if txt not in parrafos:
                parrafos.append(txt)
    return parrafos


def _es_url_externa_valida(url: str) -> bool:
    if not url or not url.startswith(("http://", "https://")):
        return False
    baja = url.lower()
    dominios_excluidos = (
        "news.google.com",
        "google.com/rss",
        "policies.google.com",
        "accounts.google.com",
        "support.google.com",
        "play.google.com",
        "gstatic.com",
        "w3.org",
    )
    return not any(d in baja for d in dominios_excluidos)


def _decodificar_base64_url_google_news(url_nota: str) -> str:
    parsed = urllib.parse.urlparse(url_nota)
    qs = urllib.parse.parse_qs(parsed.query)

    for clave in ("url", "q", "u"):
        if clave in qs and qs[clave]:
            candidata = urllib.parse.unquote(qs[clave][0]).strip()
            if _es_url_externa_valida(candidata):
                return candidata

    match = re.search(r"/(?:rss/)?articles/([A-Za-z0-9\-_]+)", parsed.path)
    if not match:
        return ""

    token = match.group(1)
    b64 = token.replace("-", "+").replace("_", "/")
    b64 += "=" * ((4 - len(b64) % 4) % 4)

    try:
        crudo = base64.b64decode(b64, validate=False)
        coincidencias = re.findall(
            rb"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+", crudo
        )
        for m in coincidencias:
            candidata = m.decode("utf-8", errors="ignore").rstrip(").,;\"'")
            if _es_url_externa_valida(candidata):
                return candidata
    except Exception:
        pass

    return ""


def resolver_url_final(url_nota: str) -> str:
    url_nota = (url_nota or "").strip()
    if not url_nota:
        return ""

    if "news.google.com" not in url_nota:
        return url_nota

    decodificada = _decodificar_base64_url_google_news(url_nota)
    if _es_url_externa_valida(decodificada):
        return decodificada

    try:
        resp = requests.get(
            url_nota, headers=HEADERS_WEB, timeout=15, allow_redirects=True
        )
        if _es_url_externa_valida(resp.url):
            return resp.url

        if resp.text:
            sopa = BeautifulSoup(resp.text, "html.parser")
            meta_ref = sopa.find(
                "meta", attrs={"http-equiv": re.compile(r"^refresh$", re.I)}
            )
            if meta_ref and meta_ref.get("content"):
                m_url = re.search(r"url=(.+)$", meta_ref["content"], re.I)
                if m_url:
                    candidata = m_url.group(1).strip().strip("'\"")
                    if _es_url_externa_valida(candidata):
                        return candidata

            for nodo in sopa.find_all(attrs={"data-n-au": True}):
                candidata = str(nodo.get("data-n-au", "")).strip()
                if _es_url_externa_valida(candidata):
                    return candidata

            for a in sopa.find_all("a", href=True):
                href = a["href"].strip()
                if href.startswith("./articles/") or href.startswith("/articles/"):
                    candidata_rel = urllib.parse.urljoin(
                        "https://news.google.com", href
                    )
                    dec_rel = _decodificar_base64_url_google_news(candidata_rel)
                    if _es_url_externa_valida(dec_rel):
                        return dec_rel
                elif _es_url_externa_valida(href):
                    return href
    except Exception:
        pass

    return ""


def obtener_cuerpo_completo(entrada, url_objetivo: str, resumen_feed: str) -> list[str]:
    if hasattr(entrada, "content") and entrada.content:
        html_feed = entrada.content[0].get("value", "")
        parrafos_feed = extraer_parrafos_html(html_feed)
        if len(parrafos_feed) >= 2:
            return parrafos_feed[:10]

    if url_objetivo and _es_url_externa_valida(url_objetivo):
        try:
            resp = requests.get(url_objetivo, headers=HEADERS_WEB, timeout=18)
            if resp.status_code == 200:
                parrafos_web = extraer_parrafos_html(resp.text)
                if len(parrafos_web) >= 2:
                    return parrafos_web[:10]
        except Exception as e:
            print(f"[Aviso leyendo nota {url_objetivo}] {e}")

    resumen_limpio = re.sub(r"\.\.\.$", "", resumen_feed).strip()
    if resumen_limpio and "news.google.com" not in resumen_limpio.lower():
        return [resumen_limpio]
    return []


def detectar_query_deporte(titulo: str, resumen: str) -> str:
    contenido = f"{titulo} {resumen}".lower()
    if any(
        p in contenido
        for p in [
            "tenis",
            "atp",
            "wta",
            "roland garros",
            "wimbledon",
            "us open",
            "australian open",
        ]
    ):
        return "tennis court racket ball"
    if any(p in contenido for p in ["básquet", "nba", "basket", "liga nacional"]):
        return "basketball court"
    if any(
        p in contenido
        for p in [
            "fórmula 1",
            "f1",
            "colapinto",
            "tc",
            "turismo carretera",
            "automovilismo",
            "motogp",
        ]
    ):
        return "Formula 1 race track"
    if any(p in contenido for p in ["rugby", "pumas", "los pumas"]):
        return "rugby stadium ball"
    if any(p in contenido for p in ["boxeo", "pelea", "ufc"]):
        return "boxing gloves"
    if any(p in contenido for p in ["hockey", "leonas", "leones"]):
        return "field hockey match"
    return random.choice(CONSULTAS_FUTBOL)


def buscar_candidatas_imagen(consulta: str) -> list[str]:
    candidatas = []

    if UNSPLASH_ACCESS_KEY:
        try:
            resp = requests.get(
                "https://api.unsplash.com/search/photos",
                headers={"Authorization": f"Client-ID {UNSPLASH_ACCESS_KEY}"},
                params={
                    "query": consulta,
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
                    "q": consulta,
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


def obtener_imagen_estable(consulta: str, prefijo: str, huella: str) -> tuple[str, int]:
    os.makedirs(CARPETA_IMAGENES, exist_ok=True)
    nombre_archivo = f"{prefijo}_{huella[:16]}.jpg"
    ruta_local = os.path.join(CARPETA_IMAGENES, nombre_archivo)
    url_publica = f"{URL_BASE_IMAGENES}/{nombre_archivo}"

    if os.path.exists(ruta_local) and os.path.getsize(ruta_local) > 5000:
        return url_publica, os.path.getsize(ruta_local)

    for url_origen in buscar_candidatas_imagen(consulta):
        try:
            resp = requests.get(url_origen, headers=HEADERS_WEB, timeout=15)
            tipo_contenido = resp.headers.get("Content-Type", "").lower()
            if (
                resp.status_code == 200
                and "image" in tipo_contenido
                and len(resp.content) > 5000
            ):
                with open(ruta_local, "wb") as f:
                    f.write(resp.content)
                return url_publica, len(resp.content)
        except Exception as e:
            print(f"[Aviso descargando imagen {url_origen}] {e}")

    return IMAGENES_RESPALDO[0], 100000


def _es_modelo_texto_valido(nombre: str) -> bool:
    baja = nombre.lower()
    return not any(p in baja for p in EXCLUIR_PALABRAS_MODELO)


def obtener_modelos_gemini_disponibles() -> list[str]:
    global _MODELOS_GEMINI_RESUELTOS
    if _MODELOS_GEMINI_RESUELTOS is not None:
        return _MODELOS_GEMINI_RESUELTOS

    disponibles = []
    try:
        resp = requests.get(
            f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}",
            timeout=15,
        )
        if resp.status_code == 200:
            modelos_api = []
            for m in resp.json().get("models", []):
                nombre = m.get("name", "").replace("models/", "")
                metodos = m.get("supportedGenerationMethods", [])
                if nombre and "generateContent" in metodos and _es_modelo_texto_valido(
                    nombre
                ):
                    modelos_api.append(nombre)

            for preferido in MODELOS_GEMINI_CANDIDATOS:
                if preferido in modelos_api and preferido not in disponibles:
                    disponibles.append(preferido)

            for nombre in modelos_api:
                if "flash" in nombre and nombre not in disponibles:
                    disponibles.append(nombre)
                if len(disponibles) >= 3:
                    break
        else:
            print(f"[Aviso listando modelos Gemini] HTTP {resp.status_code}")
    except Exception as e:
        print(f"[Aviso consultando modelos Gemini] {e}")

    if not disponibles:
        disponibles = [m for m in MODELOS_GEMINI_CANDIDATOS if _es_modelo_texto_valido(m)]

    _MODELOS_GEMINI_RESUELTOS = disponibles
    return _MODELOS_GEMINI_RESUELTOS


def reescribir_con_gemini(
    titulo_original: str, parrafos_nota: list[str], medio: str
) -> tuple[str, list[str]]:
    titulo_limpio = limpiar_titulo(titulo_original, medio)
    texto_base = "\n".join(parrafos_nota)[:5500] if parrafos_nota else titulo_limpio

    prompt = f"""
Sos un periodista deportivo de una radio en Corrientes, Argentina (Sol FM 104.9).
Redactá un resumen informativo claro y redactado con tus propias palabras (entre 150 y 180 palabras) en español rioplatense a partir de esta información.

Reglas estrictas:
1. Usá únicamente los hechos, resultados, nombres, equipos, horarios y cifras presentes en el texto base; nunca inventes datos.
2. No copies frases ni oraciones literales del texto original; sintetizá lo esencial con redacción propia.
3. Estructurá el resumen en 2 o 3 párrafos breves y directos:
   - Párrafo 1: dato principal, protagonistas y competencia.
   - Párrafo 2: contexto o detalles clave de lo ocurrido.
   - Párrafo 3 (opcional): cierre breve con lo que viene o repercusiones.
4. No agregues líneas de "Fuente:" ni enlaces dentro del cuerpo.
5. Devolvé exactamente este formato:
TITULO: <titular deportivo claro y atractivo para SEO, máximo 85 caracteres>
CUERPO:
<Párrafo 1>

<Párrafo 2>
""".strip()

    if GEMINI_API_KEY:
        for modelo in obtener_modelos_gemini_disponibles():
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{modelo}:generateContent?key={GEMINI_API_KEY}"
            )
            payload = {
                "contents": [
                    {
                        "parts": [
                            {
                                "text": (
                                    f"{prompt}\n\nDatos base:\n"
                                    f"Título original: {titulo_limpio}\n"
                                    f"Texto base:\n{texto_base}"
                                )
                            }
                        ]
                    }
                ],
                "generationConfig": {"temperature": 0.5, "maxOutputTokens": 600},
            }
            try:
                resp = requests.post(url, json=payload, timeout=45)
                if resp.status_code == 200:
                    datos = resp.json()
                    texto = (
                        datos.get("candidates", [{}])[0]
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
                            limpiar_texto(p)
                            for p in cuerpo_nuevo.splitlines()
                            if limpiar_texto(p)
                            and "http://" not in p
                            and "https://" not in p
                        ]
                        if parrafos_limpios:
                            return titulo_nuevo, parrafos_limpios
                else:
                    print(f"[Gemini {modelo}] HTTP {resp.status_code}")
            except Exception as e:
                print(f"[Error Gemini {modelo}] {e}")
            time.sleep(1.5)

    if parrafos_nota:
        primer_bloque = limpiar_texto(parrafos_nota[0])
        if primer_bloque and primer_bloque.lower() != titulo_limpio.lower():
            return titulo_limpio, [primer_bloque]
    return titulo_limpio, []


def obtener_feed_valido(medio: str, urls: list[str]):
    for url_feed in urls:
        print(f"Leyendo feed deportivo de {medio}: {url_feed}")
        try:
            resp = requests.get(url_feed, headers=HEADERS_WEB, timeout=20)
            resp.raise_for_status()
            feed = feedparser.parse(resp.content)
            print(
                f"Entradas encontradas en {medio}: {len(feed.entries)} (HTTP {resp.status_code})"
            )
            if feed.entries:
                return feed
        except Exception as e:
            print(f"[Error leyendo {medio} en {url_feed}] {e}")
    return None


def generar_xml_de_medio(fuente: dict):
    medio = fuente["nombre"]
    urls = fuente["urls"]
    archivo_salida = fuente["archivo"]
    prefijo = fuente["prefijo_guid"]
    cupo = fuente["cantidad"]

    feed = obtener_feed_valido(medio, urls)
    if not feed or not feed.entries:
        print(
            f"[Aviso] Ninguna URL de {medio} devolvió entradas. No se sobrescribe {archivo_salida}."
        )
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
    ET.SubElement(channel, "description").text = f"Noticias deportivas de {medio}."
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(
        datetime.now(timezone.utc)
    )

    enlaces_vistos = set()
    procesadas = 0

    for entrada in feed.entries:
        if procesadas >= cupo:
            break

        titulo_original = limpiar_texto(getattr(entrada, "title", ""))
        enlace_rss = getattr(entrada, "link", "").strip()
        resumen_orig = limpiar_texto(
            getattr(entrada, "summary", "") or getattr(entrada, "description", "")
        )

        if not titulo_original or not enlace_rss:
            continue

        enlace_final = resolver_url_final(enlace_rss)
        if not enlace_final:
            print(
                f" -> Omitida ({medio}): no se pudo resolver URL limpia desde {enlace_rss[:65]}..."
            )
            continue

        if enlace_final in enlaces_vistos:
            continue
        enlaces_vistos.add(enlace_final)

        parrafos_nota = obtener_cuerpo_completo(entrada, enlace_final, resumen_orig)
        print(f" -> Párrafos extraídos de origen ({medio}): {len(parrafos_nota)}")

        titulo_final, parrafos_finales = reescribir_con_gemini(
            titulo_original, parrafos_nota, medio
        )

        if parrafos_finales:
            descripcion_plana = "\n\n".join(parrafos_finales) + f"\n\nFuente: {medio}"
        else:
            descripcion_plana = f"Fuente: {medio}"

        partes_html = [f"<p>{html.escape(p)}</p>" for p in parrafos_finales]
        enlace_seguro = html.escape(enlace_final, quote=True)
        medio_seguro = html.escape(medio)
        partes_html.append(
            f'<p><strong>Fuente:</strong> {medio_seguro} — '
            f'<a href="{enlace_seguro}" target="_blank" rel="noopener noreferrer">'
            f"Ver nota original</a></p>"
        )
        contenido_html = "".join(partes_html)

        query_img = detectar_query_deporte(titulo_original, " ".join(parrafos_nota))
        huella = hashlib.md5(enlace_final.encode("utf-8")).hexdigest()
        url_imagen, tamano_bytes = obtener_imagen_estable(query_img, prefijo, huella)

        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = titulo_final
        ET.SubElement(item, "link").text = enlace_final
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = f"{prefijo}-{huella}"
        ET.SubElement(item, "pubDate").text = format_datetime(datetime.now(timezone.utc))
        ET.SubElement(item, "category").text = CATEGORIA_FIJA
        ET.SubElement(item, "description").text = descripcion_plana
        ET.SubElement(item, "content:encoded").text = contenido_html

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

    if procesadas == 0:
        print(
            f"[Aviso] No se procesaron noticias para {medio}. No se sobrescribe {archivo_salida}."
        )
        return

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    tree.write(archivo_salida, encoding="utf-8", xml_declaration=True)
    print(f"Archivo {archivo_salida} generado con {procesadas} noticias de {medio}.")


def generar_rss_deportes():
    for fuente in FUENTES_DEPORTES:
        generar_xml_de_medio(fuente)


if __name__ == "__main__":
    generar_rss_deportes()
