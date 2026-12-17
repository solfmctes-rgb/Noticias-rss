import hashlib
import re
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
import feedparser
import requests

ARCHIVO_SALIDA = "rss_general.xml"
MAX_NOTICIAS_TOTAL = 15

# XML locales generados por tus otros scripts (en orden de prioridad si hay duplicados)
FEEDS_LOCALES = [
    ("rss_politica.xml", "Política"),
    ("rss_policiales.xml", "Policía"),
    ("rss_ole.xml", "Deportes"),
    ("rss_tyc.xml", "Deportes"),
    ("rss_espn.xml", "Deportes"),
    ("rss_infobae.xml", "Actualidad"),
    ("rss_clarin_espectaculos.xml", "Espectáculos"),
    ("rss_clarin_tecnologia.xml", "Tecnología"),
]

# Feed externo directo (La Nación)
FEED_LA_NACION = "https://www.lanacion.com.ar/arc/outboundfeeds/rss/?outputType=xml"

HEADERS_WEB = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "es-AR,es;q=0.9",
}


def limpiar_texto(texto: str) -> str:
    if not texto:
        return ""
    limpio = BeautifulSoup(texto, "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", limpio).strip()


def parsear_fecha(fecha_str: str) -> datetime:
    if fecha_str:
        try:
            dt = parsedate_to_datetime(fecha_str)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            pass
    return datetime.now(timezone.utc)


def extraer_items_archivo_xml(ruta_xml: str, categoria_defecto: str) -> list[dict]:
    items = []
    try:
        tree = ET.parse(ruta_xml)
        root = tree.getroot()
    except FileNotFoundError:
        print(f"[Aviso] No existe {ruta_xml}, se omite.")
        return items
    except Exception as e:
        print(f"[Aviso leyendo {ruta_xml}] {e}")
        return items

    ns = {
        "content": "http://purl.org/rss/1.0/modules/content/",
        "media": "http://search.yahoo.com/mrss/",
    }

    for item in root.findall("./channel/item"):
        titulo = limpiar_texto(item.findtext("title") or "")
        enlace = (item.findtext("link") or "").strip()
        if not titulo or not enlace:
            continue

        cat = limpiar_texto(item.findtext("category") or "") or categoria_defecto
        desc = item.findtext("description") or ""
        content_enc = item.findtext("content:encoded", namespaces=ns) or ""
        pub_date_raw = (item.findtext("pubDate") or "").strip()
        dt_pub = parsear_fecha(pub_date_raw)

        enclosure = item.find("enclosure")
        img_url = (
            enclosure.attrib.get("url", "").strip()
            if enclosure is not None and enclosure.attrib.get("url")
            else ""
        )
        img_len = (
            enclosure.attrib.get("length", "100000").strip()
            if enclosure is not None and enclosure.attrib.get("length")
            else "100000"
        )

        items.append(
            {
                "title": titulo,
                "link": enlace,
                "category": cat,
                "description": desc,
                "content_encoded": content_enc,
                "dt": dt_pub,
                "pubDate": format_datetime(dt_pub),
                "img_url": img_url,
                "img_len": img_len,
            }
        )

    return items


def extraer_items_la_nacion(url_feed: str, limite: int = 10) -> list[dict]:
    items = []
    try:
        resp = requests.get(url_feed, headers=HEADERS_WEB, timeout=20)
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)
        for entrada in feed.entries[:limite]:
            titulo = limpiar_texto(getattr(entrada, "title", ""))
            enlace = (getattr(entrada, "link", "") or "").strip()
            if not titulo or not enlace:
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

            items.append(
                {
                    "title": titulo,
                    "link": enlace,
                    "category": "General",
                    "description": f"{resumen}\n\nFuente: La Nación".strip(),
                    "content_encoded": (
                        f"<p>{resumen}</p>"
                        f'<p><strong>Fuente:</strong> La Nación — '
                        f'<a href="{enlace}" target="_blank" rel="noopener noreferrer">'
                        f"Ver nota original</a></p>"
                    ),
                    "dt": dt_pub,
                    "pubDate": format_datetime(dt_pub),
                    "img_url": img_url,
                    "img_len": "100000",
                }
            )
    except Exception as e:
        print(f"[Aviso leyendo La Nación] {e}")
    return items


def construir_rss_unificado():
    recolectados = []

    for archivo, categoria in FEEDS_LOCALES:
        recolectados.extend(extraer_items_archivo_xml(archivo, categoria))

    recolectados.extend(extraer_items_la_nacion(FEED_LA_NACION, limite=10))

    vistos = set()
    unicos = []
    for it in recolectados:
        clave_link = it["link"].lower().strip()
        clave_tit = it["title"].lower().strip()
        if clave_link in vistos or clave_tit in vistos:
            continue
        vistos.add(clave_link)
        vistos.add(clave_tit)
        unicos.append(it)

    unicos.sort(key=lambda x: x["dt"], reverse=True)
    finales = unicos[:MAX_NOTICIAS_TOTAL]

    if not finales:
        print("[Aviso] No hay ítems para generar rss_general.xml.")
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
    ET.SubElement(channel, "title").text = "Sol FM 104.9 - Noticias General"
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(
        channel, "description"
    ).text = "Feed unificado de noticias de Sol FM 104.9."
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(
        datetime.now(timezone.utc)
    )

    for it in finales:
        huella = hashlib.md5(it["link"].encode("utf-8")).hexdigest()[:16]
        item_el = ET.SubElement(channel, "item")
        ET.SubElement(item_el, "title").text = it["title"]
        ET.SubElement(item_el, "link").text = it["link"]
        ET.SubElement(item_el, "guid", {"isPermaLink": "false"}).text = f"solfm-{huella}"
        ET.SubElement(item_el, "pubDate").text = it["pubDate"]
        ET.SubElement(item_el, "category").text = it["category"]
        ET.SubElement(item_el, "description").text = it["description"]
        if it["content_encoded"]:
            ET.SubElement(item_el, "content:encoded").text = it["content_encoded"]
        if it["img_url"]:
            ET.SubElement(
                item_el,
                "enclosure",
                {
                    "url": it["img_url"],
                    "type": "image/jpeg",
                    "length": it["img_len"],
                },
            )
            ET.SubElement(
                item_el,
                "media:content",
                {"url": it["img_url"], "medium": "image", "type": "image/jpeg"},
            )

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    tree.write(ARCHIVO_SALIDA, encoding="utf-8", xml_declaration=True)
    print(f"Archivo {ARCHIVO_SALIDA} generado con {len(finales)} noticias unificadas.")


if __name__ == "__main__":
    construir_rss_unificado()
