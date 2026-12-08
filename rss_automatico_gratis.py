import json
import re
import sqlite3
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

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

HEADERS_NAVEGADOR = {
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
    "corrientes", "provincia", "local", "locales", "nota", "informe"
}

TEMAS_NOTICIA = {
    "policiales": {
        "palabras": {"policia", "policial", "robo", "delito", "detenido", "fiscalia", "justicia", "comisaria", "secuestro", "allanamiento", "homicidio", "estafa"},
        "consulta": "policia patrullero seguridad",
        "respaldo": "https://upload.wikimedia.org/wikipedia/commons/thumb/3/3a/Patrullero_Policia.jpg/640px-Patrullero_Policia.jpg",
    },
    "transito": {
        "palabras": {"accidente", "choque", "siniestro", "ruta", "transito", "auto", "moto", "camion", "avenida", "puente", "vial"},
        "consulta": "ruta puente transito",
        "respaldo": "https://upload.wikimedia.org/wikipedia/commons/thumb/5/59/Puente_General_Belgrano_Corrientes.jpg/640px-Puente_General_Belgrano_Corrientes.jpg",
    },
    "salud": {
        "palabras": {"salud", "hospital", "medico", "medica", "paciente", "enfermedad", "dengue", "vacuna", "atencion", "clinica", "emergencia"},
        "consulta": "hospital medicina salud",
        "respaldo": "https://upload.wikimedia.org/wikipedia/commons/thumb/8/88/Hospital_building_icon_or_photo.jpg/640px-Hospital_building_icon_or_photo.jpg",
    },
    "clima": {
        "palabras": {"lluvia", "tormenta", "clima", "alerta", "rio", "creciente", "inundacion", "calor", "viento", "pronostico"},
        "consulta": "tormenta lluvia rio parana",
        "respaldo": "https://upload.wikimedia.org/wikipedia/commons/thumb/6/6d/Costanera_de_Corrientes.jpg/640px-Costanera_de_Corrientes.jpg",
    },
    "politica_gestion": {
        "palabras": {"gobierno", "municipalidad", "intendente", "gobernador", "legislatura", "senado", "diputados", "obra", "obras", "gestion", "decreto", "presupuesto"},
        "consulta": "casa de gobierno corrientes",
        "respaldo": "https://upload.wikimedia.org/wikipedia/commons/thumb/4/44/Casa_de_Gobierno_de_Corrientes.jpg/640px-Casa_de_Gobierno_de_Corrientes.jpg",
    },
    "economia": {
        "palabras": {"economia", "precio", "precios", "comercio", "empleo", "trabajo", "salario", "sueldo", "banco", "inflacion", "mercado", "turismo"},
        "consulta": "peatonal junin corrientes comercio",
        "respaldo": "https://upload.wikimedia.org/wikipedia/commons/thumb/1/1e/Peatonal_Junin_Corrientes.jpg/640px-Peatonal_Junin_Corrientes.jpg",
    },
    "deportes": {
        "palabras": {"futbol", "deporte", "deportes", "seleccion", "mundial", "liga", "torneo", "partido", "club", "basquet", "tenis"},
        "consulta": "futbol estadio pelota",
        "respaldo": "https://upload.wikimedia.org/wikipedia/commons/thumb/b/b9/Football_iu_1996.jpg/640px-Football_iu_1996.jpg",
    },
    "educacion_comunidad": {
        "palabras": {"escuela", "escuelas", "docente", "docentes", "universidad", "alumno", "alumnos", "barrio", "vecinos", "familia", "festival", "cultura"},
        "consulta": "corrientes ciudad plaza",
        "respaldo": "https://upload.wikimedia.org/wikipedia/commons/thumb/6/6d/Costanera_de_Corrientes.jpg/640px-Costanera_de_Corrientes.jpg",
    },
}

IMAGEN_GENERAL_CORRIENTES = "https://upload.wikimedia.org/wikipedia/commons/thumb/6/6d/Costanera_de_Corrientes.jpg/640px-Costanera_de_Corrientes.jpg"

BLOQUEADAS_URL = (
    "logo", "avatar", "icon", "favicon", "sprite", "banner", "publicidad",
    "ads", "pixel", "tracking", "placeholder", "default", "autor", "author"
)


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


def detectar_tema_noticia(titulo: str, resumen: str) -> tuple[str, set[str]]:
    texto_norm = normalizar_sin_acentos(f"{titulo} {resumen}")
    tokens = set(texto_norm.split())
    mejor_tema = "general"
    mejor_coincidencias = set()

    for tema, datos in TEMAS_NOTICIA.items():
        coincidencias = tokens.intersection(datos["palabras"])
        if len(coincidencias) > len(mejor_coincidencias):
            mejor_tema = tema
            mejor_coincidencias = coincidencias

    return mejor_tema, mejor_coincidencias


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
    if baja.startswith("data:") or baja.endswith(".svg"):
        return False
    if any(b in baja for b in BLOQUEADAS_URL):
        return False
    return url.startswith("http://") or url.startswith("https://")


def puntuar_candidata_imagen(url: str, alt_o_epigrafe: str, palabras_clave: set[str], tokens_tema: set[str]) -> int:
    puntaje = 0
    contexto_norm = normalizar_sin_acentos(f"{url} {alt_o_epigrafe}")
    tokens_ctx = set(contexto_norm.split())

    puntaje += len(palabras_clave.intersection(tokens_ctx)) * 15
    puntaje += len(tokens_tema.intersection(tokens_ctx)) * 10

    if re.search(r"(foto|nota|noticia|articulo|article|upload|uploads|images|img|media)", url.lower()):
        puntaje += 5
    if any(b in contexto_norm for b in ("logo", "escudo", "icono", "perfil", "firma")):
        puntaje -= 30
    return puntaje


def buscar_imagen_tematica_wikimedia(titulo: str, tema: str) -> str:
    palabras = [p for p in extraer_palabras_clave(titulo) if p not in {"corrientes", "argentina"}]
    if tema in TEMAS_NOTICIA:
        consulta = f"{TEMAS_NOTICIA[tema]['consulta']} {' '.join(palabras[:1])}".strip()
        respaldo = TEMAS_NOTICIA[tema]["respaldo"]
    else:
        consulta = f"{' '.join(palabras[:2])} argentina".strip() or "corrientes argentina"
        respaldo = IMAGEN_GENERAL_CORRIENTES

    params = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": consulta,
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
            if mime in ("image/jpeg", "image/png", "image/webp") and ancho >= 400 and es_url_imagen_valida(img_url):
                return img_url
    except Exception:
        pass
    return respaldo


def obtener_imagen_relacionada(entry, link: str, titulo: str, resumen: str) -> str:
    palabras_clave = extraer_palabras_clave(titulo)
    tema, tokens_tema = detectar_tema_noticia(titulo, resumen)
    candidatas: list[tuple[int, str]] = []

    if entry is not None:
        for media in getattr(entry, "media_content", []) or []:
            url = urljoin(link, media.get("url", "").strip())
            if es_url_imagen_valida(url):
                alt = limpiar_texto(media.get("description", "") or media.get("title", ""))
                candidatas.append((puntuar_candidata_imagen(url, alt, palabras_clave, tokens_tema) + 8, url))

        for thumb in getattr(entry, "media_thumbnail", []) or []:
            url = urljoin(link, thumb.get("url", "").strip())
            if es_url_imagen_valida(url):
                candidatas.append((puntuar_candidata_imagen(url, "", palabras_clave, tokens_tema) + 6, url))

        for enc in getattr(entry, "enclosures", []) or []:
            url = urljoin(link, (enc.get("href") or enc.get("url", "")).strip())
            tipo = enc.get("type", "")
            if es_url_imagen_valida(url) and ("image" in tipo or re.search(r"\.(jpg|jpeg|png|webp)(\?|$)", url, re.I)):
                candidatas.append((puntuar_candidata_imagen(url, "", palabras_clave, tokens_tema) + 6, url))

    try:
        req = urllib.request.Request(link, headers=HEADERS_NAVEGADOR)
        with urllib.request.urlopen(req, timeout=8) as resp:
            pagina = resp.read().decode("utf-8", errors="ignore")
        soup = BeautifulSoup(pagina, "html.parser")

        for attr, val in [("property", "og:image"), ("name", "twitter:image"), ("property", "twitter:image")]:
            meta = soup.find("meta", attrs={attr: val})
            if meta and meta.get("content"):
                url_meta = urljoin(link, meta["content"].strip())
                if es_url_imagen_valida(url_meta):
                    candidatas.append((puntuar_candidata_imagen(url_meta, titulo, palabras_clave, tokens_tema) + 12, url_meta))

        for img in soup.find_all("img", limit=18):
            src = img.get("src") or img.get("data-src") or img.get("data-lazy-src") or ""
            src = urljoin(link, src.strip())
            if not es_url_imagen_valida(src):
                continue
            alt_texto = img.get("alt") or ""
            padre_fig = img.find_parent("figure")
            if padre_fig:
                epigrafe = padre_fig.find("figcaption")
                if epigrafe:
                    alt_texto = f"{alt_texto} {limpiar_texto(epigrafe.get_text())}"
            candidatas.append((puntuar_candidata_imagen(src, alt_texto, palabras_clave, tokens_tema), src))
    except Exception:
        pass

    if candidatas:
        candidatas.sort(key=lambda x: x[0], reverse=True)
        if candidatas[0][0] >= 5:
            return candidatas[0][1]

    img_tematica = buscar_imagen_tematica_wikimedia(titulo, tema)
    if img_tematica:
        return img_tematica

    return candidatas[0][1] if candidatas else IMAGEN_GENERAL_CORRIENTES


def armar_cuerpo_html(titulo: str, resumen: str, fuente: str, imagen_url: str) -> str:
    bloque_img = (
        f'<p><img src="{imagen_url}" alt="{titulo}" width="640" style="max-width:100%;height:auto;display:block;"/></p>'
        if imagen_url else ""
    )
    return (
        f"{bloque_img}"
        f"<p>{resumen}</p>"
        f"<hr/>"
        f"<p><strong>Fuente:</strong> {fuente}</p>"
    )


def completar_imagenes_faltantes(conn, cur):
    cur.execute("""
        SELECT id, link_original, fuente, titulo_final, contenido_final, imagen_url
        FROM noticias
        WHERE imagen_url IS NULL OR imagen_url = ''
    """)
    filas = cur.fetchall()
    for id_not, link, fuente, titulo, contenido, _ in filas:
        resumen_limpio = limpiar_texto(re.sub(r"Fuente:\s*.*$", "", contenido or ""))
        img_url = obtener_imagen_relacionada(None, link, titulo, resumen_limpio)
        nuevo_cuerpo = armar_cuerpo_html(titulo, resumen_limpio, fuente, img_url)
        cur.execute(
            "UPDATE noticias SET imagen_url = ?, contenido_final = ? WHERE id = ?",
            (img_url, nuevo_cuerpo, id_not),
        )
    if filas:
        conn.commit()
        print(f"[Imágenes completadas] Se agregaron miniaturas a {len(filas)} noticias existentes.")


def ejecutar_actualizacion():
    conn = init_db()
    cur = conn.cursor()
    completar_imagenes_faltantes(conn, cur)
    agregadas = 0

    for medio in FUENTES_MEDIOS:
        nombre_medio = medio["nombre"]
        url_feed = medio["url"]
        try:
            feed = feedparser.parse(url_feed, request_headers=HEADERS_NAVEGADOR)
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

            imagen_url = obtener_imagen_relacionada(entry, link, titulo_limpio, resumen_limpio)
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
    fg = FeedGenerator()
    fg.load_extension("media")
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
            tipo_mime = (
                "image/png" if imagen_url.lower().endswith(".png")
                else "image/webp" if imagen_url.lower().endswith(".webp")
                else "image/jpeg"
            )
            fe.enclosure(imagen_url, "102400", tipo_mime)
            fe.media.thumbnail({"url": imagen_url, "width": "640", "height": "360"})
            fe.media.content({"url": imagen_url, "type": tipo_mime, "medium": "image"})
        fe.pubDate(datetime.fromisoformat(fecha_iso))

    fg.rss_file(ARCHIVO_XML, pretty=True)


if __name__ == "__main__":
    ejecutar_actualizacion()
