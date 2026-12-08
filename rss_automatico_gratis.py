import re
import sqlite3
import unicodedata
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

IMAGEN_POR_TEMA = {
    "policiales": "https://upload.wikimedia.org/wikipedia/commons/thumb/3/3a/Patrullero_Policia.jpg/640px-Patrullero_Policia.jpg",
    "transito": "https://upload.wikimedia.org/wikipedia/commons/thumb/5/59/Puente_General_Belgrano_Corrientes.jpg/640px-Puente_General_Belgrano_Corrientes.jpg",
    "salud": "https://upload.wikimedia.org/wikipedia/commons/thumb/8/88/Hospital_building_icon_or_photo.jpg/640px-Hospital_building_icon_or_photo.jpg",
    "clima": "https://upload.wikimedia.org/wikipedia/commons/thumb/6/6d/Costanera_de_Corrientes.jpg/640px-Costanera_de_Corrientes.jpg",
    "politica": "https://upload.wikimedia.org/wikipedia/commons/thumb/4/44/Casa_de_Gobierno_de_Corrientes.jpg/640px-Casa_de_Gobierno_de_Corrientes.jpg",
    "economia": "https://upload.wikimedia.org/wikipedia/commons/thumb/1/1e/Peatonal_Junin_Corrientes.jpg/640px-Peatonal_Junin_Corrientes.jpg",
    "deportes": "https://upload.wikimedia.org/wikipedia/commons/thumb/b/b9/Football_iu_1996.jpg/640px-Football_iu_1996.jpg",
    "general": "https://upload.wikimedia.org/wikipedia/commons/thumb/6/6d/Costanera_de_Corrientes.jpg/640px-Costanera_de_Corrientes.jpg",
}

PALABRAS_TEMAS = {
    "policiales": {"policia", "policial", "robo", "delito", "detenido", "fiscalia", "justicia", "comisaria", "secuestro", "allanamiento"},
    "transito": {"accidente", "choque", "siniestro", "ruta", "transito", "auto", "moto", "camion", "avenida", "puente"},
    "salud": {"salud", "hospital", "medico", "medica", "paciente", "enfermedad", "dengue", "vacuna", "clinica"},
    "clima": {"lluvia", "tormenta", "clima", "alerta", "rio", "creciente", "inundacion", "calor", "viento"},
    "politica": {"gobierno", "municipalidad", "intendente", "gobernador", "legislatura", "senado", "diputados", "obra", "obras", "gestion"},
    "economia": {"economia", "precio", "precios", "comercio", "empleo", "trabajo", "salario", "sueldo", "banco", "inflacion", "turismo"},
    "deportes": {"futbol", "deporte", "deportes", "seleccion", "mundial", "liga", "torneo", "partido", "club", "basquet"},
}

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


def detectar_imagen_por_tema(titulo: str, resumen: str) -> str:
    tokens = set(normalizar_sin_acentos(f"{titulo} {resumen}").split())
    mejor_tema = "general"
    mejor_puntos = 0
    for tema, palabras in PALABRAS_TEMAS.items():
        puntos = len(tokens.intersection(palabras))
        if puntos > mejor_puntos:
            mejor_tema = tema
            mejor_puntos = puntos
    return IMAGEN_POR_TEMA.get(mejor_tema, IMAGEN_POR_TEMA["general"])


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

            imagen_url = detectar_imagen_por_tema(titulo_limpio, resumen_limpio)
            keywords_str = ",".join(sorted(extraer_palabras_clave(titulo_orig)))
            fecha_ahora = datetime.now(timezone.utc).isoformat()
            cuerpo_final = (
                f'<p><img src="{imagen_url}" alt="{titulo_limpio}" /></p>'
                f"<p>{resumen_limpio}</p>"
                f"<p><strong>Fuente:</strong> {nombre_medio}</p>"
            )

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
            print(f"[Publicada] ({nombre_medio}) {titulo_limpio}")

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
        fe = fg.add_entry()
        fe.id(link_orig)
        fe.title(titulo)
        fe.link(href=link_orig)
        fe.description(cuerpo)
        if imagen_url:
            fe.enclosure(imagen_url, "102400", "image/jpeg")
        fe.pubDate(datetime.fromisoformat(fecha_iso))

    fg.rss_file(ARCHIVO_XML, pretty=True)


if __name__ == "__main__":
    ejecutar_actualizacion()
