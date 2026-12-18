import copy
import re
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
import xml.etree.ElementTree as ET

import feedparser
import requests

ARCHIVO_SALIDA = "rss_general.xml"
MAX_NOTICIAS_TOTAL = 15

# Empezamos probando con rss_policiales.xml; luego podés sumar los demás
FEEDS_LOCALES = [
    "rss_policiales.xml",
]

FEED_LA_NACION = "https://www.lanacion.com.ar/arc/outboundfeeds/rss/?outputType=xml"
INCLUIR_LA_NACION = False

HEADERS_WEB = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "es-AR,es;q=0.9",
}

ET.register_namespace("media", "http://search.yahoo.com/mrss/")
ET.register_namespace("content", "http://purl.org/rss/1.0/modules/content/")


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


def recolectar_items_locales(archivos: list[str]) -> list[tuple[datetime, str, ET.Element]]:
    salida = []
    for ruta in archivos:
        try:
            tree = ET.parse(ruta)
            root = tree.getroot()
        except Exception as e:
            print(f"[Aviso leyendo {ruta}] {e}")
            continue

        for item in root.findall("./channel/item"):
            enlace = (item.findtext("link") or "").strip()
            titulo = (item.findtext("title") or "").strip()
            if not enlace or not titulo:
                continue
            dt_pub = parsear_fecha((item.findtext("pubDate") or "").strip())
            salida.append((dt_pub, enlace.lower(), copy.deepcopy(item)))
    return salida


def construir_rss_unificado():
    candidatos = recolectar_items_locales(FEEDS_LOCALES)

    vistos = set()
    ordenados = sorted(candidatos, key=lambda x: x[0], reverse=True)
    items_finales = []

    for _, clave_link, item_nodo in ordenados:
        if clave_link in vistos:
            continue
        vistos.add(clave_link)
        items_finales.append(item_nodo)
        if len(items_finales) >= MAX_NOTICIAS_TOTAL:
            break

    if not items_finales:
        print("[Aviso] No se encontraron ítems para unificar.")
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

    for item_nodo in items_finales:
        channel.append(item_nodo)

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    tree.write(ARCHIVO_SALIDA, encoding="utf-8", xml_declaration=True)
    print(f"Archivo {ARCHIVO_SALIDA} generado con {len(items_finales)} noticias.")


if __name__ == "__main__":
    construir_rss_unificado()
