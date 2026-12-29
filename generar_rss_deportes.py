import html
import importlib
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse

import feedparser
import requests
from bs4 import BeautifulSoup

# --- Configuración Sol FM 104.9 / Noticias-rss ---
BASE_DIR = Path(__file__).resolve().parent
SALIDA_XML = BASE_DIR / "rss_ole.xml"
IMAGENES_DIR = BASE_DIR / "imagenes"
PAGES_IMG_BASE = "https://solfmctes-rgb.github.io/Noticias-rss/imagenes/"

OLE_RSS_URL = "https://www.ole.com.ar/rss/ultimas-noticias/"
TYC_SITEMAP_URL = "https://www.tycsports.com/sitemap_news_48hs.xml"

EXCLUIR_RUTAS = (
    "/gaming/",
    "/esports/",
    "/juegos/",
    "/chicos/",
    "/interes-general/",
)

BASURA_PREFIJOS = (
    "ver nota original:",
    "fuente:",
    "leer más",
    "comentar las notas",
    "pic.twitter.com/",
    "https://t.co/",
    "http://t.co/",
    "fotobaires",
    "foto:",
    "reuters/",
    "efe/",
    "afp/",
    "ap/",
)

BASURA_SUBCADENAS = (
    "exclusivo para usuarios logueados",
    "pic.twitter.com/",
    "t.co/",
    "suscribite a",
    "seguinos en",
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-AR,es;q=0.9,en;q=0.8",
}

MAX_ITEMS_TOTAL = 24
MAX_ITEMS_POR_FUENTE = 12
MAX_CARACTERES_CUERPO = 1600
PARRAFOS_OBJETIVO = 4


def cargar_gemini_helper():
    if not os.environ.get("GEMINI_API_KEY"):
        return None
    try:
        return importlib.import_module("gemini_helper")
    except Exception as exc:
        print(f"[WARN] No se pudo importar gemini_helper: {exc}")
        return None


GEMINI_HELPER = cargar_gemini_helper()


def normalizar_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url.strip())
    return urlunparse(
        (parsed.scheme.lower(), parsed.netloc.lower(), parsed.path, "", "", "")
    )


def normalizar_titulo_clave(titulo: str) -> str:
    limpio = re.sub(r"[^a-z0-9áéíóúñü\s]", " ", (titulo or "").lower())
    return re.sub(r"\s+", " ", limpio).strip()


def quitar_emojis(texto: str) -> str:
    patron = re.compile(
        "["
        "\U0001F300-\U0001FAFF"
        "\U00002600-\U000027BF"
        "\U0001F1E6-\U0001F1FF"
        "]+",
        flags=re.UNICODE,
    )
    return patron.sub(" ", texto)


def es_parrafo_basura(texto: str) -> bool:
    t = (texto or "").strip().lower()
    if not t:
        return True
    if any(t.startswith(p) for p in BASURA_PREFIJOS):
        return True
    if any(sub in t for sub in BASURA_SUBCADENAS):
        return True
    # Tuits o líneas con @usuario y muchos símbolos/enlaces cortos
    if re.search(r"@\w+", t) and ("http" in t or "pic.twitter" in t or len(t) < 120):
        return True
    return False


def reparar_mojibake(texto: str) -> str:
    if not texto:
        return ""
    limpio = html.unescape(texto)
    if any(marca in limpio for marca in ("Ã", "â€", "Â")):
        for encoding in ("latin1", "cp1252"):
            try:
                reparado = limpio.encode(encoding).decode("utf-8")
                if reparado.count("\ufffd") <= limpio.count("\ufffd"):
                    limpio = reparado
                    break
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
    limpio = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", "", limpio)
    limpio = quitar_emojis(limpio)
    return re.sub(r"\s+", " ", limpio).strip()


def cortar_en_oracion(texto: str, limite: int = MAX_CARACTERES_CUERPO) -> str:
    texto = texto.strip()
    if len(texto) <= limite:
        return texto
    recorte = texto[:limite]
    for sep in (". ", "! ", "? ", ".\n"):
        idx = recorte.rfind(sep)
        if idx > int(limite * 0.6):
            return recorte[: idx + 1].strip()
    return recorte.rsplit(" ", 1)[0].strip() + "…"


def normalizar_fecha_rfc2822(valor: str | None) -> str:
    if valor:
        try:
            dt = datetime.fromisoformat(valor.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return format_datetime(dt.astimezone(timezone.utc))
        except ValueError:
            pass
    return format_datetime(datetime.now(timezone.utc))


def fetch_texto_utf8(url: str, timeout: int = 20) -> str:
    resp = requests.get(url, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    raw = resp.content
    for encoding in ("utf-8", "utf-8-sig", "latin1"):
        try:
            txt = raw.decode(encoding)
            if encoding != "utf-8" and resp.encoding and "utf-8" in resp.encoding.lower():
                continue
            return txt
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def es_url_excluida(url: str) -> bool:
    u = (url or "").lower()
    return any(ruta in u for ruta in EXCLUIR_RUTAS)


def deduplicar_parrafos(parrafos: list[str]) -> list[str]:
    salida: list[str] = []
    vistas: set[str] = set()
    for p in parrafos:
        limpio = reparar_mojibake(p)
        if es_parrafo_basura(limpio):
            continue
        clave = normalizar_titulo_clave(limpio)
        if not clave or clave in vistas:
            continue
        vistas.add(clave)
        salida.append(limpio)
    return salida


def resumir_en_parrafos(titulo: str, parrafos_base: list[str], fuente: str) -> list[str]:
    parrafos_limpios = deduplicar_parrafos(parrafos_base)
    texto_fuente = "\n\n".join(parrafos_limpios).strip()
    if not texto_fuente:
        return [titulo] if titulo else []

    if GEMINI_HELPER is not None:
        prompt = (
            f"Resume esta noticia deportiva de {fuente} en exactamente 3 o 4 párrafos "
            "breves, claros y en español rioplatense neutro, sin inventar datos ni "
            "agregar encabezados, tuits, créditos fotográficos ni enlaces:\n\n"
            f"Título: {titulo}\n\n{cortar_en_oracion(texto_fuente, 2400)}"
        )
        for nombre_fn in ("resumir_noticia", "generar_resumen", "resumir"):
            fn = getattr(GEMINI_HELPER, nombre_fn, None)
            if callable(fn):
                try:
                    salida = (
                        fn(titulo, texto_fuente, fuente)
                        if nombre_fn == "resumir_noticia"
                        else fn(prompt)
                    )
                    if isinstance(salida, list):
                        limpios = deduplicar_parrafos(salida)
                    else:
                        partes = re.split(r"\n\s*\n+", str(salida or ""))
                        limpios = deduplicar_parrafos(partes)
                    if 3 <= len(limpios) <= 4:
                        return limpios
                    if len(limpios) > 4:
                        return limpios[:4]
                except Exception as exc:
                    print(f"[WARN] Falló resumen con gemini_helper ({nombre_fn}): {exc}")
                    break

    if len(parrafos_limpios) <= 4:
        return [cortar_en_oracion(p, 420) for p in parrafos_limpios]

    tam = max(1, (len(parrafos_limpios) + PARRAFOS_OBJETIVO - 1) // PARRAFOS_OBJETIVO)
    agrupados: list[str] = []
    for i in range(0, len(parrafos_limpios), tam):
        bloque = " ".join(parrafos_limpios[i : i + tam])
        agrupados.append(cortar_en_oracion(bloque, 460))
        if len(agrupados) == PARRAFOS_OBJETIVO:
            break
    return deduplicar_parrafos(agrupados)


def extraer_nota_html(url: str, fallback_titulo: str = "") -> tuple[str, list[str], str]:
    titulo = reparar_mojibake(fallback_titulo)
    imagen_url = ""
    parrafos: list[str] = []

    try:
        html_doc = fetch_texto_utf8(url, timeout=20)
        soup = BeautifulSoup(html_doc, "html.parser")

        for etiqueta in soup(["script", "style", "aside", "footer", "nav", "figcaption"]):
            etiqueta.decompose()

        og_title = soup.find("meta", property="og:title")
        if og_title and og_title.get("content"):
            titulo = reparar_mojibake(og_title["content"])

        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content"):
            imagen_url = urljoin(url, og_img["content"].strip())

        articulo = soup.find("article") or soup
        total = 0
        for p in articulo.find_all("p"):
            txt = reparar_mojibake(p.get_text(" ", strip=True))
            if len(txt) < 35 or es_parrafo_basura(txt):
                continue
            parrafos.append(txt)
            total += len(txt)
            if total >= MAX_CARACTERES_CUERPO:
                break
    except Exception as exc:
        print(f"[WARN] No se pudo ampliar nota {url}: {exc}")

    parrafos = deduplicar_parrafos(parrafos)
    if not parrafos and titulo:
        parrafos = [titulo]

    return titulo, parrafos, imagen_url


def armar_descripcion_html(parrafos: list[str], link: str, fuente: str) -> str:
    partes: list[str] = []
    for p in deduplicar_parrafos(parrafos):
        partes.append(f"<p>{html.escape(p, quote=False)}</p>")
    link_esc = html.escape(link, quote=True)
    fuente_esc = html.escape(fuente, quote=False)
    partes.append(
        f'<p><strong>Ver nota original:</strong> <a href="{link_esc}">{link_esc}</a></p>'
    )
    partes.append(f"<p><em>Fuente: {fuente_esc} (extraído usando lector RSS).</em></p>")
    return "\n".join(partes)


def obtener_items_ole() -> list[dict]:
    items: list[dict] = []
    try:
        xml_txt = fetch_texto_utf8(OLE_RSS_URL, timeout=20)
        feed = feedparser.parse(xml_txt)
    except Exception as exc:
        print(f"[WARN] Error leyendo RSS de Olé: {exc}")
        return items

    for entry in feed.entries[:MAX_ITEMS_POR_FUENTE]:
        link = (entry.get("link") or "").strip()
        if not link or es_url_excluida(link):
            continue

        titulo_base = reparar_mojibake(entry.get("title") or "")
        desc_base = reparar_mojibake(
            BeautifulSoup(entry.get("summary") or "", "html.parser").get_text(
                " ", strip=True
            )
        )
        titulo, parrafos_raw, img_url = extraer_nota_html(link, titulo_base)
        if not parrafos_raw and desc_base and not es_parrafo_basura(desc_base):
            parrafos_raw = [desc_base]

        titulo_final = titulo or titulo_base
        parrafos = resumir_en_parrafos(titulo_final, parrafos_raw, "Olé")

        if not img_url:
            for enc in entry.get("enclosures") or []:
                if enc.get("href"):
                    img_url = enc["href"].strip()
                    break

        items.append(
            {
                "fuente": "Olé",
                "prefijo": "ole",
                "titulo": titulo_final,
                "link": link,
                "pubDate": normalizar_fecha_rfc2822(entry.get("published")),
                "parrafos": parrafos,
                "imagen_url": img_url,
            }
        )
    return items


def obtener_items_tyc() -> list[dict]:
    items: list[dict] = []
    ns = {
        "sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
        "news": "http://www.google.com/schemas/sitemap-news/0.9",
    }
    try:
        xml_txt = fetch_texto_utf8(TYC_SITEMAP_URL, timeout=20)
        root = ET.fromstring(xml_txt)
    except Exception as exc:
        print(f"[WARN] Error leyendo sitemap de TyC Sports: {exc}")
        return items

    for url_el in root.findall("sm:url", ns):
        loc_el = url_el.find("sm:loc", ns)
        if loc_el is None or not loc_el.text:
            continue
        link = loc_el.text.strip()
        if es_url_excluida(link):
            continue

        news_el = url_el.find("news:news", ns)
        title_el = news_el.find("news:title", ns) if news_el is not None else None
        date_el = news_el.find("news:publication_date", ns) if news_el is not None else None

        titulo_base = reparar_mojibake(
            title_el.text if title_el is not None and title_el.text else ""
        )
        pub_date = normalizar_fecha_rfc2822(date_el.text if date_el is not None else None)

        titulo, parrafos_raw, img_url = extraer_nota_html(link, titulo_base)
        titulo_final = titulo or titulo_base
        parrafos = resumir_en_parrafos(titulo_final, parrafos_raw, "TyC Sports")

        items.append(
            {
                "fuente": "TyC Sports",
                "prefijo": "tyc",
                "titulo": titulo_final,
                "link": link,
                "pubDate": pub_date,
                "parrafos": parrafos,
                "imagen_url": img_url,
            }
        )
        if len(items) >= MAX_ITEMS_POR_FUENTE:
            break

    return items


def asegurar_enclosure_local(item: dict, idx: int) -> tuple[str, int] | None:
    img_url = (item.get("imagen_url") or "").strip()
    if not img_url:
        return None
    IMAGENES_DIR.mkdir(parents=True, exist_ok=True)
    nombre = f"{item['prefijo']}_{idx:02d}.jpg"
    destino = IMAGENES_DIR / nombre
    try:
        resp = requests.get(img_url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        if resp.content and len(resp.content) > 1024:
            destino.write_bytes(resp.content)
            return f"{PAGES_IMG_BASE}{nombre}", len(resp.content)
    except Exception:
        pass
    return img_url, 100000


def construir_rss(items: list[dict]) -> ET.ElementTree:
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = "Sol FM 104.9 - Deportes"
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = (
        "Sección Deportes de Sol FM 104.9 (Olé y TyC Sports)."
    )
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "category").text = "Deportes"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(
        datetime.now(timezone.utc)
    )

    for idx, item in enumerate(items[:MAX_ITEMS_TOTAL], start=1):
        el_item = ET.SubElement(channel, "item")
        ET.SubElement(el_item, "title").text = reparar_mojibake(item["titulo"])
        ET.SubElement(el_item, "link").text = item["link"]
        ET.SubElement(el_item, "guid", {"isPermaLink": "false"}).text = (
            f"solfm-{item['prefijo']}-{idx:03d}"
        )
        ET.SubElement(el_item, "pubDate").text = item["pubDate"]

        source_el = ET.SubElement(el_item, "source", {"url": item["link"]})
        source_el.text = item["fuente"]

        enc = asegurar_enclosure_local(item, idx)
        if enc:
            enc_url, enc_len = enc
            ET.SubElement(
                el_item,
                "enclosure",
                {"url": enc_url, "type": "image/jpeg", "length": str(enc_len)},
            )

        desc_html = armar_descripcion_html(
            parrafos=item["parrafos"],
            link=item["link"],
            fuente=item["fuente"],
        )
        ET.SubElement(el_item, "description").text = desc_html
        ET.SubElement(el_item, "category").text = "Deportes"

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ")
    return tree


def main() -> None:
    items = obtener_items_ole() + obtener_items_tyc()
    if not items:
        raise RuntimeError(
            "No se obtuvieron ítems válidos; se conserva rss_ole.xml intacto."
        )

    urls_vistas: set[str] = set()
    titulos_vistos: set[str] = set()
    unicos: list[dict] = []
    for it in items:
        u_norm = normalizar_url(it["link"])
        t_norm = normalizar_titulo_clave(it["titulo"])
        if (u_norm and u_norm in urls_vistas) or (t_norm and t_norm in titulos_vistos):
            continue
        if u_norm:
            urls_vistas.add(u_norm)
        if t_norm:
            titulos_vistos.add(t_norm)
        unicos.append(it)

    tree = construir_rss(unicos)
    tmp_path = SALIDA_XML.with_suffix(".xml.tmp")
    tree.write(tmp_path, encoding="utf-8", xml_declaration=True)

    ET.parse(tmp_path)
    tmp_path.replace(SALIDA_XML)
    print(
        f"OK: {SALIDA_XML} generado con {min(len(unicos), MAX_ITEMS_TOTAL)} ítems."
    )


if __name__ == "__main__":
    main()
