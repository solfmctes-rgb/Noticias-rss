
import copy
import hashlib
import html
import re
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
import xml.etree.ElementTree as ET

import feedparser
import requests

ARCHIVO_SALIDA = "rss_general.xml"
MAX_NOTICIAS_TOTAL = 40
ARCHIVO_BASE = "rss_policiales.xml"

# (archivo_xml, categoria_normalizada, cupo_maximo_por_fuente)
FUENTES_LOCALES = [
    ("rss_infobae.xml", "Actualidad", 10),
    ("rss_politica.xml", "Política", 8),
    ("rss_policiales.xml", "Policía", 8),
    ("rss_ole.xml", "Deportes", 6),
    ("rss_tyc.xml", "Deportes", 6),
    ("rss_espn.xml", "Deportes", 6),
    ("rss_clarin_espectaculos.xml", "Espectáculos", 6),
    ("rss_clarin_tecnologia.xml", "Tecnología", 6),
    ("rss_actualidad_tec.xml", "Actualidad", 6),
]

FEED_LA_NACION = "https://www.lanacion.com.ar/arc/outboundfeeds/rss/?outputType=xml"
INCLUIR_LA_NACION = True
LIMITE_LA_NACION = 8

HEADERS_WEB = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "es-AR,es;q=0.9",
}

ET.register_namespace("media", "http://search.yahoo.com/mrss/")
ET.register_namespace("content", "http://purl.org/rss/1.0/modules/content/")


def limpiar_texto(texto: str) -> str:
    if not texto:
        return ""
    limpio = html.unescape(texto)
    limpio = re.sub(r"<[^>]+>", " ", limpio)
    limpio = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", limpio)
    return re.sub(r"\s+", " ", limpio).strip()


def parsear_fecha(fecha_str: str) -> datetime:
    if fecha_str:
        try:
            dt = parsedate_to_datetime(fecha_str.strip())
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            pass
    return datetime.now(timezone.utc)


def normalizar_item_xml(nodo_item: ET.Element, categoria: str, fuente_tag: str) -> tuple[datetime, str, ET.Element] | None:
    titulo = limpiar_texto(nodo_item.findtext("title") or "")
    enlace = (nodo_item.findtext("link") or "").strip()
    if not titulo or not enlace.startswith(("http://", "https://")):
        return None

    dt_pub = parsear_fecha((nodo_item.findtext("pubDate") or "").strip())
    desc = limpiar_texto(nodo_item.findtext("description") or "")
    if not desc:
        desc = titulo

    ns = {
        "content": "http://purl.org/rss/1.0/modules/content/",
        "media": "http://search.yahoo.com/mrss/",
    }
    content_enc = (nodo_item.findtext("content:encoded", namespaces=ns) or "").strip()

    enclosure = nodo_item.find("enclosure")
    img_url = ""
    img_len = "100000"
    if enclosure is not None:
        posible_url = (enclosure.attrib.get("url") or "").strip()
        if posible_url.startswith(("http://", "https://")):
            img_url = posible_url
            img_len = (enclosure.attrib.get("length") or "100000").strip()

    if not img_url:
        media_c = nodo_item.find("media:content", namespaces=ns)
        if media_c is not None:
            posible_url = (media_c.attrib.get("url") or "").strip()
            if posible_url.startswith(("http://", "https://")):
                img_url = posible_url

    huella = hashlib.md5(f"{fuente_tag}|{enlace}".encode("utf-8")).hexdigest()[:16]

    nuevo = ET.Element("item")
    ET.SubElement(nuevo, "title").text = titulo
    ET.SubElement(nuevo, "link").text = enlace
    guid_el = ET.SubElement(nuevo, "guid", {"isPermaLink": "false"})
    guid_el.text = f"solfm-{huella}"
    ET.SubElement(nuevo, "pubDate").text = format_datetime(dt_pub)
    ET.SubElement(nuevo, "category").text = categoria
    ET.SubElement(nuevo, "description").text = desc[:1200]

    if content_enc:
        ET.SubElement(nuevo, "{http://purl.org/rss/1.0/modules/content/}encoded").text = content_enc

    if img_url:
        ET.SubElement(
            nuevo,
            "enclosure",
            {"url": img_url, "type": "image/jpeg", "length": img_len},
        )
        ET.SubElement(
            nuevo,
            "{http://search.yahoo.com/mrss/}content",
            {"url": img_url, "medium": "image", "type": "image/jpeg"},
        )

    return dt_pub, enlace.lower(), nuevo


def recolectar_locales() -> list[tuple[datetime, str, ET.Element]]:
    candidatos = []
    for ruta, categoria, cupo in FUENTES_LOCALES:
        try:
            tree = ET.parse(ruta)
            root = tree.getroot()
        except FileNotFoundError:
            print(f"[Aviso] No existe {ruta}, se omite.")
            continue
        except Exception as e:
            print(f"[Aviso leyendo {ruta}] {e}")
            continue

        tomados = 0
        for item in root.findall("./channel/item"):
            normalizado = normalizar_item_xml(copy.deepcopy(item), categoria, ruta)
            if normalizado is None:
                continue
            candidatos.append(normalizado)
            tomados += 1
            if tomados >= cupo:
                break
        print(f"[OK] {ruta}: {tomados} ítems tomados.")
    return candidatos


def recolectar_la_nacion() -> list[tuple[datetime, str, ET.Element]]:
    if not INCLUIR_LA_NACION:
        return []

    candidatos = []
    try:
        resp = requests.get(FEED_LA_NACION, headers=HEADERS_WEB, timeout=20)
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)

        for entrada in feed.entries[:LIMITE_LA_NACION]:
            titulo = limpiar_texto(getattr(entrada, "title", ""))
            enlace = (getattr(entrada, "link", "") or "").strip()
            if not titulo or not enlace.startswith(("http://", "https://")):
                continue

            resumen = limpiar_texto(
                getattr(entrada, "summary", "") or getattr(entrada, "description", "")
            )
            dt_pub = parsear_fecha(getattr(entrada, "published", ""))

            img_url = ""
            if getattr(entrada, "enclosures", None):
                img_url = (entrada.enclosures[0].get("href") or "").strip()
            elif getattr(entrada, "media_content", None):
                img_url = (entrada.media_content[0].get("url") or "").strip()

            huella = hashlib.md5(f"lanacion|{enlace}".encode("utf-8")).hexdigest()[:16]
            item_el = ET.Element("item")
            ET.SubElement(item_el, "title").text = titulo
            ET.SubElement(item_el, "link").text = enlace
            guid_el = ET.SubElement(item_el, "guid", {"isPermaLink": "false"})
            guid_el.text = f"solfm-{huella}"
            ET.SubElement(item_el, "pubDate").text = format_datetime(dt_pub)
            ET.SubElement(item_el, "category").text = "Actualidad"
            ET.SubElement(item_el, "description").text = (resumen or titulo)[:1200]

            enlace_seg = html.escape(enlace, quote=True)
            resumen_seg = html.escape(resumen or titulo)
            ET.SubElement(
                item_el, "{http://purl.org/rss/1.0/modules/content/}encoded"
            ).text = (
                f"<p>{resumen_seg}</p>"
                f'<p><strong>Fuente:</strong> La Nación — '
                f'<a href="{enlace_seg}" target="_blank" rel="noopener noreferrer">'
                f"Ver nota original</a></p>"
            )

            if img_url.startswith(("http://", "https://")):
                ET.SubElement(
                    item_el,
                    "enclosure",
                    {"url": img_url, "type": "image/jpeg", "length": "100000"},
                )
                ET.SubElement(
                    item_el,
                    "{http://search.yahoo.com/mrss/}content",
                    {"url": img_url, "medium": "image", "type": "image/jpeg"},
                )

            candidatos.append((dt_pub, enlace.lower(), item_el))

        print(f"[OK] La Nación: {len(candidatos)} ítems tomados.")
    except Exception as e:
        print(f"[Aviso leyendo La Nación] {e}")
    return candidatos


def construir_rss_unificado():
    try:
        tree_base = ET.parse(ARCHIVO_BASE)
        root_base = tree_base.getroot()
        channel_base = root_base.find("./channel")
        if channel_base is None:
            print(f"[Error] No se encontró <channel> en {ARCHIVO_BASE}.")
            return
    except Exception as e:
        print(f"[Error abriendo {ARCHIVO_BASE}] {e}")
        return

    todos = recolectar_locales() + recolectar_la_nacion()
    if not todos:
        print("[Aviso] No hay ítems para generar rss_general.xml.")
        return

    # Garantizar presencia balanceada: primero 1 por fuente/categoría y luego por fecha
    vistos_link = set()
    vistos_titulo = set()
    seleccionados = []

    todos_ordenados = sorted(todos, key=lambda x: x[0], reverse=True)

    # Primera pasada: priorizar diversidad por categoría
    categorias_vistas = set()
    for dt_pub, clave_link, nodo in todos_ordenados:
        cat = (nodo.findtext("category") or "").strip()
        titulo_clave = (nodo.findtext("title") or "").strip().lower()
        if clave_link in vistos_link or titulo_clave in vistos_titulo:
            continue
        if cat not in categorias_vistas:
            categorias_vistas.add(cat)
            vistos_link.add(clave_link)
            vistos_titulo.add(titulo_clave)
            seleccionados.append(nodo)
            if len(seleccionados) >= MAX_NOTICIAS_TOTAL:
                break

    # Segunda pasada: completar hasta MAX_NOTICIAS_TOTAL
    if len(seleccionados) < MAX_NOTICIAS_TOTAL:
        for dt_pub, clave_link, nodo in todos_ordenados:
            titulo_clave = (nodo.findtext("title") or "").strip().lower()
            if clave_link in vistos_link or titulo_clave in vistos_titulo:
                continue
            vistos_link.add(clave_link)
            vistos_titulo.add(titulo_clave)
            seleccionados.append(nodo)
            if len(seleccionados) >= MAX_NOTICIAS_TOTAL:
                break

    for viejo in list(channel_base.findall("item")):
        channel_base.remove(viejo)

    title_el = channel_base.find("title")
    if title_el is not None:
        title_el.text = "Sol FM 104.9 - Noticias General"

    desc_el = channel_base.find("description")
    if desc_el is not None:
        desc_el.text = "Feed unificado de noticias de Sol FM 104.9."

    last_build = channel_base.find("lastBuildDate")
    if last_build is not None:
        last_build.text = format_datetime(datetime.now(timezone.utc))

    for nodo in seleccionados:
        channel_base.append(nodo)

    ET.indent(tree_base, space="  ", level=0)
    tree_base.write(ARCHIVO_SALIDA, encoding="utf-8", xml_declaration=True)
    print(f"Archivo {ARCHIVO_SALIDA} generado con {len(seleccionados)} noticias.")


if __name__ == "__main__":
    construir_rss_unificado()
