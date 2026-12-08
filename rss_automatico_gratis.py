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
        "etiqueta_busqueda": "policia operativo seguridad noticia",
    },
    "transito": {
        "palabras": {"accidente", "choque", "siniestro", "ruta", "transito", "auto", "moto", "camion", "avenida", "puente", "vial"},
        "etiqueta_busqueda": "transito ruta calle vehiculo noticia",
    },
    "salud": {
        "palabras": {"salud", "hospital", "medico", "medica", "paciente", "enfermedad", "dengue", "vacuna", "atencion", "clinica", "emergencia"},
        "etiqueta_busqueda": "hospital salud medicina atencion",
    },
    "clima": {
        "palabras": {"lluvia", "tormenta", "clima", "alerta", "rio", "creciente", "inundacion", "calor", "viento", "pronostico"},
        "etiqueta_busqueda": "clima lluvia tormenta rio",
    },
    "politica_gestion": {
        "palabras": {"gobierno", "municipalidad", "intendente", "gobernador", "legislatura", "senado", "diputados", "obra", "obras", "gestion", "decreto", "presupuesto"},
        "etiqueta_busqueda": "gobierno obras publicas institucional",
    },
    "economia": {
        "palabras": {"economia", "precio", "precios", "comercio", "empleo", "trabajo", "salario", "sueldo", "banco", "inflacion", "mercado", "turismo"},
        "etiqueta_busqueda": "comercio economia trabajo ciudad",
    },
    "deportes": {
        "palabras": {"futbol", "deporte", "deportes", "seleccion", "mundial", "liga", "torneo", "partido", "club", "basquet", "tenis"},
        "etiqueta_busqueda": "deporte futbol estadio partido",
    },
    "educacion_comunidad": {
        "palabras": {"escuela", "escuelas", "docente", "docentes", "universidad", "alumno", "alumnos", "barrio", "vecinos", "familia", "festival", "cultura"},
        "etiqueta_busqueda": "escuela comunidad vecinos actividad",
    },
}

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
    return {
        p for p in limpio.split()
        if len(p) > 3 and p not in PALABRAS_VACIAS
    }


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
    return True


def puntuar_candidata_imagen(url: str, alt_o_epigrafe: str, palabras_clave: set[str], tokens_tema: set[str]) -> int:
    puntaje = 0
    contexto_norm = normalizar_sin_acentos(f"{url} {alt_o_epigrafe}")
    tokens_ctx = set(contexto_norm.split())

    coinc_kw = len(palabras_clave.intersection(tokens_ctx))
    coinc_tema = len(tokens_tema.intersection(tokens_ctx))
    puntaje += coinc_kw * 15
    puntaje += coinc_tema * 10

    if re.search(r"(foto|nota|noticia|articulo|article|upload|uploads|images|img|media)", url.lower()):
        puntaje += 5
    if any(b in contexto_norm for b in ("logo", "escudo", "icono", "perfil", "firma")):
        puntaje -= 30
    return puntaje


def buscar_imagen_en_wikimedia_por_tema(titulo: str, tema: str) -> str:
    palabras = [p for p in extraer_palabras_clave(titulo) if p not in {"corrientes", "argentina"}]
    if tema != "general" and tema in TEMAS_NOTICIA:
        consulta = f"{TEMAS_NOTICIA[tema]['etiqueta_busqueda']} {' '.join(palabras[:2])}".strip()
    else:
        consulta = f"{' '.join(palabras[:3])} noticia".strip() or "noticia ciudad"

    params = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": consulta,
        "gsrnamespace": "6",
        "gsrlimit": "6",
        "prop": "imageinfo",
        "iiprop": "url|mime|width|height",
    })
    url_api = f"https://commons.wikimedia.org/w/api.php?{params}"
    try:
        req = urllib.request.Request(
            url_api,
            headers={"User-Agent": "SolFMRSSBot/1.0 (https://solfm.ar)"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        paginas = data.get("query", {}).get("pages", {})
        for info_pag in paginas.values():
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
    return ""


def obtener_imagen_relacionada(entry, link: str, titulo: str, resumen: str) -> str:
    palabras_clave = extraer_palabras_clave(titulo)
    tema, tokens_tema = detectar_tema_noticia(titulo, resumen)
    candidatas: list[tuple[int, str]] = []

    for media in getattr(entry, "media_content", []) or []:
        url = urljoin(link, media.get("url", "").strip())
        if es_url_imagen_valida(url):
            alt = limpiar_texto(media.get("description", "") or media.get("title", ""))
            candidatas.append((puntuar_candidata_imagen(url, alt, palabras_clave, tokens_tema) + 8, url))

    for enc in getattr(entry, "enclosures", []) or []:
        url = urljoin(link, (enc.get("href") or enc.get("url", "")).strip())
        tipo = enc.get("type", "")
        if es_url_imagen_valida(url) and ("image" in tipo or re.search(r"\.(jpg|jpeg|png|webp)(\?|$)", url, re.I)):
            candidatas.append((puntuar_candidata_imagen(url, "", palabras_clave, tokens_tema) + 6, url))

    try:
        req = urllib.request.Request(
            link,
            headers={"User-Agent": "Mozilla/5.0 (compatible; SolFMRSSBot/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            pagina = resp.read().decode("utf-8", errors="ignore")
        soup = BeautifulSoup(pagina, "html.parser")

        for attr, val in [("property", "og:image"), ("name", "twitter:image"), ("property", "twitter:image")]:
            meta = soup.find("meta", attrs={attr: val})
            if meta and meta.get("content"):
                url_meta = urljoin(link, meta["content"].strip())
                if es_url_imagen_valida(url_meta):
                    candidatas.append((puntuar_candidata_imagen(url_meta, titulo, palabras_clave, tokens_tema) + 10, url_meta))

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
            puntaje = puntuar_candidata_imagen(src, alt_texto, palabras_clave, tokens_tema)
            candidatas.append((puntaje, src))
    except Exception:
        pass

    if candidatas:
        candidatas.sort(key=lambda x: x[0], reverse=True)
        mejor_puntaje, mejor_url = candidatas[0]
        if mejor_puntaje >= 5:
            return mejor_url

    img_tematica = buscar_imagen_en_wikimedia_por_tema(titulo, tema)
    if img_tematica:
        return img_tematica

    return candidatas[0][1] if candidatas else ""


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

            imagen_url = obtener_imagen_relacionada(entry, link, titulo_limpio, resumen_limpio)
            bloque_img = f'<p><img src="{imagen_url}" alt="{titulo_limpio}" style="max-width:100%;height:auto;"/></p>' if imagen_url else ""

            keywords_str = ",".join(sorted(extraer_palabras_clave(titulo_orig)))
            fecha_ahora = datetime.now(timezone.utc).isoformat()
            cuerpo_final = (
                f"{bloque_img}"
                f"<p>{resumen_limpio}</p>"
                f"<hr/>"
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
            print(f"[Publicada] ({nombre_medio}) {titulo_limpio} | Img: {imagen_url or 'Sin imagen'}")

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
            tipo_mime = "image/png" if imagen_url.lower().endswith(".png") else "image/webp" if imagen_url.lower().endswith(".webp") else "image/jpeg"
            fe.enclosure(imagen_url, "0", tipo_mime)
        fe.pubDate(datetime.fromisoformat(fecha_iso))

    fg.rss_file(ARCHIVO_XML, pretty=True)


if __name__ == "__main__":
    ejecutar_actualizacion()
