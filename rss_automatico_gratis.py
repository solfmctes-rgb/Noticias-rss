import warnings
from bs4 import MarkupResemblesLocatorWarning

warnings.filterwarnings("ignore", category=MarkupResemblesLocatorWarning)
import warnings
from bs4 import MarkupResemblesLocatorWarning
warnings.filterwarnings("ignore", category=MarkupResemblesLocatorWarning)
import json
import os
import re
import sqlite3
import unicodedata
import urllib.parse
import urllib.request
import xml.sax.saxutils as saxutils
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

import feedparser
from bs4 import BeautifulSoup

FUENTES_MEDIOS = [
    {"nombre": "Radio Sudamericana", "url": "https://www.radiosudamericana.com/rss"},
    {"nombre": "Diario Época", "url": "https://www.diarioepoca.com/rss/"},
    {"nombre": "El Litoral", "url": "https://www.ellitoral.com.ar/rss/"},
    {"nombre": "Radio Dos", "url": "https://www.radiodos.com.ar/rss/"},
    {"nombre": "LT7 Noticias", "url": "https://www.lt7noticias.com/feed/"},
    {"nombre": "La Nación", "url": "https://www.lanacion.com.ar/arc/outboundfeeds/rss/?outputType=xml"},
    {"nombre": "Clarín", "url": "https://www.clarin.com/rss/lo-ultimo/"},
    {"nombre": "Perfil", "url": "https://www.perfil.com/feed"},
]

MODELOS_GEMINI_CANDIDATOS = [
    "gemini-2.5-flash",
    "gemini-3.5-flash-lite",
]

SITIO_URL = "https://solfm.ar"
FEED_PUBLICO_URL = "https://solfmctes-rgb.github.io/Noticias-rss/rss.xml"
ARCHIVO_XML = "rss.xml"
DB_FILE = "noticias_corrientes.db"
VENTANA_DUPLICADOS_HORAS = 36

HEADERS_WEB = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-AR,es;q=0.9",
}

PALABRAS_VACIAS = {
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "al",
    "en", "por", "para", "con", "sin", "sobre", "entre", "hasta", "desde",
    "y", "e", "o", "u", "que", "se", "su", "sus", "a", "ante", "bajo", "tras",
    "como", "mas", "más", "ya", "hoy", "ayer", "nuevo", "nueva",
    "corrientes", "provincia", "local", "locales", "nota", "informe",
}

BLOQUEADAS_URL = (
    "logo", "avatar", "icon", "favicon", "sprite", "banner", "publicidad",
    "ads", "pixel", "tracking", "placeholder", "default", "autor", "author",
    "wikimedia.org", "staticflickr.com",
)

_AVISO_GEMINI_MOSTRADO = False


def init_db():
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS noticias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            link_original TEXT UNIQUE,
            fuente TEXT,
            titulo_original TEXT,
            palabras_clave TEXT,
            titulo_final TEXT,
            contenido_final TEXT,
            imagen_url TEXT,
            fecha_iso TEXT
        )
    """)
    cur.execute("PRAGMA table_info(noticias)")
    columnas = {fila[1] for fila in cur.fetchall()}
    if "imagen_url" not in columnas:
        cur.execute("ALTER TABLE noticias ADD COLUMN imagen_url TEXT")
    conn.commit()
    return conn


def limpiar_texto(html_o_texto: str) -> str:
    texto = BeautifulSoup(html_o_texto or "", "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", texto).strip()


def normalizar_sin_acentos(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto.lower())
    sin_acentos = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9\s]", " ", sin_acentos)


def extraer_palabras_clave(titulo: str) -> set[str]:
    limpio = normalizar_sin_acentos(titulo)
    return {p for p in limpio.split() if len(p) > 3 and p not in PALABRAS_VACIAS}


def es_noticia_repetida_entre_medios(cur, titulo_nuevo: str) -> bool:
    nuevas_kw = extraer_palabras_clave(titulo_nuevo)
    if len(nuevas_kw) < 3:
        return False

    limite_fecha = (datetime.now(timezone.utc) - timedelta(hours=VENTANA_DUPLICADOS_HORAS)).isoformat()
    cur.execute("SELECT palabras_clave FROM noticias WHERE fecha_iso >= ?", (limite_fecha,))
    for (kw_guardadas,) in cur.fetchall():
        if not kw_guardadas:
            continue
        anteriores_kw = set(kw_guardadas.split(","))
        if not anteriores_kw:
            continue
        coincidencias = len(nuevas_kw.intersection(anteriores_kw))
        min_len = min(len(nuevas_kw), len(anteriores_kw))
        similitud = coincidencias / max(min_len, 1)
        if coincidencias >= 3 and similitud >= 0.55:
            return True
    return False


def limpiar_nombre_medio_del_texto(texto: str, nombre_medio: str) -> str:
    limpio = re.sub(rf"\b{re.escape(nombre_medio)}\b", "", texto, flags=re.IGNORECASE)
    limpio = re.sub(r"\s*[-–|•:]\s*$", "", limpio)
    limpio = re.sub(r"^\s*[-–|•:]\s*", "", limpio)
    return re.sub(r"\s+", " ", limpio).strip()


def es_url_imagen_valida(url: str) -> bool:
    if not url:
        return False
    baja = url.lower()
    if not baja.startswith("https://"):
        return False
    if baja.endswith(".svg") or baja.endswith(".gif"):
        return False
    if any(b in baja for b in BLOQUEADAS_URL):
        return False
    return True


def consulta_respaldo_desde_titulo(titulo: str) -> str:
    palabras = [
        p for p in normalizar_sin_acentos(titulo).split()
        if len(p) > 3 and p not in PALABRAS_VACIAS
    ]
    return " ".join(palabras[:3]) if palabras else "news city"


def pedir_consulta_imagen_gemini(titulo: str, resumen: str) -> str:
    global _AVISO_GEMINI_MOSTRADO
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return consulta_respaldo_desde_titulo(titulo)

    prompt = (
        "Sos editor gráfico de un portal de noticias. Devolvé ÚNICAMENTE 2 o 3 palabras "
        "en inglés para buscar una fotografía real acorde a esta noticia "
        "(sin nombres de diarios, sin comillas ni puntos).\n"
        f"Título: {titulo}\n"
        f"Resumen: {resumen}"
    )
    cuerpo = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 20},
    }

    for modelo in MODELOS_GEMINI_CANDIDATOS:
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{modelo}:generateContent?key={urllib.parse.quote(api_key)}"
        )
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(cuerpo).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                datos = json.loads(resp.read().decode("utf-8", errors="ignore"))
            partes = datos.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            if partes:
                texto = re.sub(r"\s+", " ", partes[0].get("text", "").strip().strip('"').strip("'"))
                if texto:
                    return texto
        except Exception as e:
            if not _AVISO_GEMINI_MOSTRADO:
                print(f"[Aviso Gemini ({modelo})] {e}")
                _AVISO_GEMINI_MOSTRADO = True

    return consulta_respaldo_desde_titulo(titulo)


def buscar_foto_pixabay(consulta: str) -> str:
    api_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not api_key or not consulta:
        return ""
    params = urllib.parse.urlencode({
        "key": api_key,
        "q": consulta,
        "image_type": "photo",
        "safesearch": "true",
        "per_page": "5",
    })
    url = f"https://pixabay.com/api/?{params}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SolFMRSSBot/1.0 (https://solfm.ar)"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        for hit in data.get("hits", []):
            img_url = (hit.get("webformatURL") or hit.get("largeImageURL") or "").strip()
            if es_url_imagen_valida(img_url):
                return img_url
    except Exception as e:
        print(f"[Aviso Pixabay] {e}")
    return ""


def buscar_foto_unsplash(consulta: str) -> str:
    access_key = os.environ.get("UNSPLASH_ACCESS_KEY", "").strip()
    if not access_key or not consulta:
        return ""
    params = urllib.parse.urlencode({
        "query": consulta,
        "per_page": "3",
        "orientation": "landscape",
    })
    url = f"https://api.unsplash.com/search/photos?{params}"
    try:
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Client-ID {access_key}",
                "User-Agent": "SolFMRSSBot/1.0 (https://solfm.ar)",
            },
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        for item in data.get("results", []):
            img_url = ((item.get("urls") or {}).get("regular") or "").strip()
            if es_url_imagen_valida(img_url):
                return img_url
    except Exception as e:
        print(f"[Aviso Unsplash] {e}")
    return ""


def obtener_imagen_noticia(entry, link: str, titulo: str, resumen: str) -> str:
    consulta_ia = pedir_consulta_imagen_gemini(titulo, resumen)
    for consulta in [consulta_ia, "news city", "argentina"]:
        if not consulta:
            continue
        foto = buscar_foto_pixabay(consulta) or buscar_foto_unsplash(consulta)
        if foto:
            return foto

    if entry is not None:
        for media in getattr(entry, "media_content", []) or []:
            url = urljoin(link, media.get("url", "").strip())
            if es_url_imagen_valida(url):
                return url

        for thumb in getattr(entry, "media_thumbnail", []) or []:
            url = urljoin(link, thumb.get("url", "").strip())
            if es_url_imagen_valida(url):
                return url

        for enc in getattr(entry, "enclosures", []) or []:
            url = urljoin(link, (enc.get("href") or enc.get("url", "")).strip())
            tipo = enc.get("type", "")
            if es_url_imagen_valida(url) and ("image" in tipo or re.search(r"\.(jpg|jpeg|png|webp)(\?|$)", url, re.I)):
                return url

    try:
        req = urllib.request.Request(link, headers=HEADERS_WEB)
        with urllib.request.urlopen(req, timeout=8) as resp:
            pagina = resp.read().decode("utf-8", errors="ignore")
        soup = BeautifulSoup(pagina, "html.parser")

        for attr, val in [("property", "og:image"), ("name", "twitter:image"), ("property", "twitter:image")]:
            meta = soup.find("meta", attrs={attr: val})
            if meta and meta.get("content"):
                url_meta = urljoin(link, meta["content"].strip())
                if es_url_imagen_valida(url_meta):
                    return url_meta
    except Exception:
        pass

    return ""


def armar_cuerpo_html(titulo: str, resumen: str, fuente: str, imagen_url: str) -> str:
    return (
        f"<p>{resumen}</p>"
        f"<p><strong>Fuente:</strong> {fuente}</p>"
    )


def reparar_noticias_sin_imagen(conn, cur):
    cur.execute("SELECT id, link_original, fuente, titulo_final, contenido_final, imagen_url FROM noticias")
    filas = cur.fetchall()
    reparadas = 0
    for id_not, link, fuente, titulo, contenido, img_actual in filas:
        if img_actual and es_url_imagen_valida(img_actual):
            continue
        resumen_limpio = limpiar_texto(re.sub(r"Fuente:\s*.*$", "", contenido or ""))
        nueva_img = obtener_imagen_noticia(None, link, titulo, resumen_limpio)
        if nueva_img:
            nuevo_cuerpo = armar_cuerpo_html(titulo, resumen_limpio, fuente, nueva_img)
            cur.execute(
                "UPDATE noticias SET imagen_url = ?, contenido_final = ? WHERE id = ?",
                (nueva_img, nuevo_cuerpo, id_not),
            )
            reparadas += 1
    if reparadas:
        conn.commit()
        print(f"[Imágenes reparadas] {reparadas} noticias existentes actualizadas con foto.")


def ejecutar_actualizacion():
    conn = init_db()
    cur = conn.cursor()
    reparar_noticias_sin_imagen(conn, cur)
    agregadas = 0

    for medio in FUENTES_MEDIOS:
        nombre_medio = medio["nombre"]
        url_feed = medio["url"]
        try:
            feed = feedparser.parse(url_feed, request_headers=HEADERS_WEB)
            entries = getattr(feed, "entries", []) or []
            print(f"[Feed] {nombre_medio} -> {len(entries)} entradas | bozo={bool(getattr(feed, 'bozo', False))}")
        except Exception as e:
            print(f"[Aviso] No se pudo leer {nombre_medio}: {e}")
            continue

        for entry in entries[:6]:
            link = limpiar_texto(getattr(entry, "link", ""))
            titulo_orig = limpiar_texto(getattr(entry, "title", ""))
            resumen_orig = limpiar_texto(
                getattr(entry, "summary", "") or getattr(entry, "description", "")
            )
            if not link or not titulo_orig:
                continue

            cur.execute("SELECT 1 FROM noticias WHERE link_original = ?", (link,))
            if cur.fetchone():
                continue

            if es_noticia_repetida_entre_medios(cur, titulo_orig):
                print(f"[Duplicada entre medios] ({nombre_medio}) {titulo_orig}")
                continue

            titulo_limpio = limpiar_nombre_medio_del_texto(titulo_orig, nombre_medio) or titulo_orig
            resumen_limpio = limpiar_nombre_medio_del_texto(resumen_orig, nombre_medio)
            if not resumen_limpio:
                resumen_limpio = f"Leé la nota completa en {link}"

            imagen_url = obtener_imagen_noticia(entry, link, titulo_limpio, resumen_limpio)
            cuerpo_final = armar_cuerpo_html(titulo_limpio, resumen_limpio, nombre_medio, imagen_url)

            keywords_str = ",".join(sorted(extraer_palabras_clave(titulo_orig)))
            fecha_ahora = datetime.now(timezone.utc).isoformat()

            cur.execute("""
                INSERT INTO noticias
                    (link_original, fuente, titulo_original, palabras_clave, titulo_final, contenido_final, imagen_url, fecha_iso)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                link, nombre_medio, titulo_orig, keywords_str,
                titulo_limpio, cuerpo_final, imagen_url, fecha_ahora,
            ))
            conn.commit()
            agregadas += 1
            print(f"[Publicada] ({nombre_medio}) {titulo_limpio} | Img: {imagen_url}")

    generar_rss(cur)
    conn.close()
    print(f"Proceso terminado. Noticias nuevas: {agregadas}")


def generar_rss(cur):
    cur.execute("""
        SELECT link_original, titulo_final, contenido_final, imagen_url, fecha_iso
        FROM noticias
        ORDER BY id DESC
        LIMIT 30
    """)
    filas = cur.fetchall()

    items_xml = []
    for link_orig, titulo, cuerpo, imagen_url, fecha_iso in filas:
        img_limpia = (imagen_url or "").strip()
        try:
            dt = datetime.fromisoformat(fecha_iso)
            pub_date_str = dt.strftime("%a, %d %b %Y %H:%M:%S +0000")
        except Exception:
            pub_date_str = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")

        cuerpo_sin_img = re.sub(r"<p>\s*<img[^>]*>\s*</p>", "", cuerpo or "", flags=re.I)
        cuerpo_sin_img = re.sub(r"<img[^>]*>", "", cuerpo_sin_img, flags=re.I).strip()
        desc_html = cuerpo_sin_img

        media_tags = ""
        enclosure_tag = ""
        if img_limpia:
            url_esc = saxutils.escape(img_limpia)
            mime = (
                "image/png" if ".png" in img_limpia.lower()
                else "image/webp" if ".webp" in img_limpia.lower()
                else "image/jpeg"
            )
            enclosure_tag = f'\n      <enclosure url="{url_esc}" length="102400" type="{mime}" />'
            media_tags = (
                f'\n      <media:thumbnail url="{url_esc}" />'
                f'\n      <media:content url="{url_esc}" type="{mime}" medium="image" />'
            )

        item_block = (
            "    <item>\n"
            f"      <title>{saxutils.escape(titulo)}</title>\n"
            f"      <link>{saxutils.escape(link_orig)}</link>\n"
            f'      <guid isPermaLink="false">{saxutils.escape(link_orig)}</guid>\n'
            f"      <description><![CDATA[{desc_html}]]></description>"
            f"{enclosure_tag}"
            f"{media_tags}\n"
            f"      <pubDate>{pub_date_str}</pubDate>\n"
            "    </item>"
        )
        items_xml.append(item_block)

    ahora_str = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")
    rss_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">\n'
        "  <channel>\n"
        "    <title>Noticias de Corrientes y Argentina</title>\n"
        f"    <link>{saxutils.escape(SITIO_URL)}</link>\n"
        "    <description>Noticias de Corrientes y nacionales sin duplicados entre medios y con la fuente al final.</description>\n"
        "    <language>es-ar</language>\n"
        f"    <lastBuildDate>{ahora_str}</lastBuildDate>\n"
        + "\n".join(items_xml)
        + "\n  </channel>\n"
        + "</rss>\n"
    )

    with open(ARCHIVO_XML, "w", encoding="utf-8") as f:
        f.write(rss_xml)


if __name__ == "__main__":
    ejecutar_actualizacion()
