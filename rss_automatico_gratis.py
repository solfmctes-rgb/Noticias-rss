import json
import os
import re
import sqlite3
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import feedparser
from bs4 import BeautifulSoup
from feedgen.feed import FeedGenerator

FUENTES_MEDIOS = [
    {"nombre": "Radio Sudamericana", "url": "https://www.radiosudamericana.com/rss"},
    {"nombre": "Diario Época", "url": "https://www.diarioepoca.com/rss/"},
    {"nombre": "El Litoral", "url": "https://www.ellitoral.com.ar/rss/"},
    {"nombre": "Radio Dos", "url": "https://www.radiodos.com.ar/rss/"},
    {"nombre": "LT7 Noticias", "url": "https://www.lt7noticias.com/feed/"},
]

SITIO_URL = "https://solfm.ar"
FEED_PUBLICO_URL = "https://solfmctes-rgb.github.io/Noticias-rss/rss.xml"
ARCHIVO_XML = "rss.xml"
DB_FILE = "noticias_corrientes.db"
VENTANA_DUPLICADOS_HORAS = 36

IMAGEN_RESPALDO = "https://upload.wikimedia.org/wikipedia/commons/thumb/6/6d/Costanera_de_Corrientes.jpg/640px-Costanera_de_Corrientes.jpg"

PALABRAS_VACIAS = {
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "al",
    "en", "por", "para", "con", "sin", "sobre", "entre", "hasta", "desde",
    "y", "e", "o", "u", "que", "se", "su", "sus", "a", "ante", "bajo", "tras",
    "como", "mas", "más", "ya", "hoy", "ayer", "nuevo", "nueva",
    "corrientes", "provincia", "local", "locales", "nota", "informe"
}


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


def ordenar_busqueda_imagen_con_gemini(titulo: str, resumen: str) -> str:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return ""

    endpoint = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={urllib.parse.quote(api_key)}"
    )
    prompt = (
        "Sos editor gráfico de noticias. Leé este título y resumen y devolvé "
        "ÚNICAMENTE una frase corta de 2 a 4 palabras que describa la foto o escena "
        "más relacionada con la noticia (sin nombres de diarios, sin comillas ni explicaciones).\n"
        f"Título: {titulo}\n"
        f"Resumen: {resumen}"
    )
    cuerpo = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 25},
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(cuerpo).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            datos = json.loads(resp.read().decode("utf-8", errors="ignore"))
        partes = datos.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        if partes:
            texto = partes[0].get("text", "").strip().strip('"').strip("'")
            return re.sub(r"\s+", " ", texto)
    except Exception as e:
        print(f"[Aviso IA] No se pudo consultar Gemini: {e}")
    return ""


def buscar_imagen_por_consulta(consulta: str, titulo_fallback: str) -> str:
    busqueda = consulta.strip() or " ".join(list(extraer_palabras_clave(titulo_fallback))[:2]) or "corrientes argentina"
    params = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": busqueda,
        "gsrnamespace": "6",
        "gsrlimit": "6",
        "prop": "imageinfo",
        "iiprop": "url|mime|width",
    })
    url_api = f"https://commons.wikimedia.org/w/api.php?{params}"
    try:
        req = urllib.request.Request(
            url_api,
            headers={"User-Agent": "SolFMRSSBot/1.0 (https://solfm.ar)"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        for info_pag in data.get("query", {}).get("pages", {}).values():
            infos = info_pag.get("imageinfo", [])
            if not infos:
                continue
            item = infos[0]
            mime = item.get("mime", "")
            img_url = item.get("url", "")
            ancho = int(item.get("width") or 0)
            baja = img_url.lower()
            if (
                mime in ("image/jpeg", "image/png", "image/webp")
                and ancho >= 300
                and not any(x in baja for x in ("logo", "icon", "flag", "map", "coat_of_arms"))
            ):
                return img_url
    except Exception:
        pass
    return IMAGEN_RESPALDO


def armar_cuerpo_html(titulo: str, resumen: str, fuente: str, imagen_url: str) -> str:
    bloque_img = (
        f'<p><img src="{imagen_url}" alt="{titulo}" width="160" style="width:160px;max-width:100%;height:auto;float:left;margin:0 12px 8px 0;"/></p>'
        if imagen_url else ""
    )
    return (
        f"{bloque_img}"
        f"<p>{resumen}</p>"
        f"<p><strong>Fuente:</strong> {fuente}</p>"
    )


def ejecutar_actualizacion():
    conn = init_db()
    cur = conn.cursor()
    agregadas = 0

    for medio in FUENTES_MEDIOS:
        nombre_medio = medio["nombre"]
        url_feed = medio["url"]
        try:
            feed = feedparser.parse(url_feed)
        except Exception as e:
            print(f"[Aviso] No se pudo leer {nombre_medio}: {e}")
            continue

        for entry in getattr(feed, "entries", [])[:6]:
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

            consulta_ia = ordenar_busqueda_imagen_con_gemini(titulo_limpio, resumen_limpio)
            imagen_url = buscar_imagen_por_consulta(consulta_ia, titulo_limpio)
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
            print(f"[Publicada] ({nombre_medio}) {titulo_limpio} | IA: '{consulta_ia}' -> {imagen_url}")

    generar_rss(cur)
    conn.close()
    print(f"Proceso terminado. Noticias nuevas: {agregadas}")


def generar_rss(cur):
    fg = FeedGenerator()
    fg.id(FEED_PUBLICO_URL)
    fg.title("Noticias de Corrientes")
    fg.link(href=SITIO_URL, rel="alternate")
    fg.link(href=FEED_PUBLICO_URL, rel="self")
    fg.description("Noticias de Radio Sudamericana, Diario Época, El Litoral, Radio Dos y LT7 Noticias, sin duplicados entre medios y con la fuente al final.")
    fg.language("es-ar")

    cur.execute("""
        SELECT link_original, titulo_final, contenido_final, imagen_url, fecha_iso
        FROM noticias
        ORDER BY id DESC
        LIMIT 30
    """)
    for link_orig, titulo, cuerpo, imagen_url, fecha_iso in cur.fetchall():
        img_final = imagen_url or IMAGEN_RESPALDO
        fe = fg.add_entry()
        fe.id(link_orig)
        fe.title(titulo)
        fe.link(href=link_orig)
        fe.description(cuerpo)
        fe.enclosure(img_final, "102400", "image/jpeg")
        fe.pubDate(datetime.fromisoformat(fecha_iso))

    fg.rss_file(ARCHIVO_XML, pretty=True)


if __name__ == "__main__":
    ejecutar_actualizacion()
