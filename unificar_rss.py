import copy
import hashlib
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from urllib.parse import urlparse

import requests

TIMEOUT_SEG = 25

FUENTES_FEED_1 = [
    ("La Nación", "https://www.lanacion.com.ar/arc/outboundfeeds/rss/?outputType=xml"),
    ("Policiales", "https://solfmctes-rgb.github.io/Noticias-rss/rss_policiales.xml"),
    ("Política", "https://solfmctes-rgb.github.io/Noticias-rss/rss_politica.xml"),
]

FUENTES_FEED_2 = [
    ("Infobae", "https://solfmctes-rgb.github.io/Noticias-rss/rss_infobae.xml"),
    ("Clarín - Espectáculos", "https://solfmctes-rgb.github.io/Noticias-rss/rss_clarin_espectaculos.xml"),
    ("Clarín - Tecnología", "https://solfmctes-rgb.github.io/Noticias-rss/rss_clarin_tecnologia.xml"),
    ("Actualidad y Tec", "https://solfmctes-rgb.github.io/Noticias-rss/rss_actualidad_tec.xml"),
]

FUENTES_DEPORTES = [
    ("Olé", "https://solfmctes-rgb.github.io/Noticias-rss/rss_ole.xml"),
    ("TyC Sports", "https://solfmctes-rgb.github.io/Noticias-rss/rss_tyc.xml"),
    ("ESPN", "https://solfmctes-rgb.github.io/Noticias-rss/rss_espn.xml"),
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml, */*;q=0.8",
    "Accept-Language": "es-AR,es;q=0.9",
}

NS_CONTENT = "http://purl.org/rss/1.0/modules/content/"
NS_MEDIA = "http://search.yahoo.com/mrss/"
NS_DC = "http://purl.org/dc/elements/1.1/"

ET.register_namespace("content", NS_CONTENT)
ET.register_namespace("media", NS_MEDIA)
ET.register_namespace("dc", NS_DC)

FRASE_CLARIN_JS = "Para disfrutar los contenidos de Clarín es necesario que actives JavaScript en tu navegador."


def es_url_valida(url: str) -> bool:
    if not url:
        return False
    try:
        p = urlparse(url.strip())
        host = (p.netloc or "").lower()
        if p.scheme not in ("http", "https") or not host:
            return False
        if host == "news.google.com" or (host in ("www.google.com", "google.com") and p.path in ("", "/")):
            return False
        return True
    except Exception:
        return False


def normalizar_xml(raw: bytes) -> bytes:
    texto = raw.decode("utf-8", errors="replace")
    texto = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", texto)
    texto = re.sub(
        r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)",
        "&amp;",
        texto,
    )
    return texto.encode("utf-8")


def limpiar_html_pesado(texto: str) -> str:
    if not texto:
        return ""
    limpio = texto.replace(FRASE_CLARIN_JS, "")
    limpio = re.sub(
        r"<blockquote[^>]*class=[\"'][^\"']*instagram-media[^\"']*[\"'][^>]*>.*?</blockquote>",
        "",
        limpio,
        flags=re.IGNORECASE | re.DOTALL,
    )
    limpio = re.sub(
        r"<(?:iframe|script|style|svg|path|noscript)\b[^>]*>.*?</(?:iframe|script|style|svg|path|noscript)>",
        "",
        limpio,
        flags=re.IGNORECASE | re.DOTALL,
    )
    limpio = re.sub(
        r"<(?:iframe|script|style|svg|path|noscript)\b[^>]*/?>",
        "",
        limpio,
        flags=re.IGNORECASE,
    )
    limpio = re.sub(r'\s+style="[^"]*"', "", limpio, flags=re.IGNORECASE)
    limpio = re.sub(r"\s+style='[^']*'", "", limpio, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", limpio).strip()


def limpiar_xmlns_en_nodo(nodo: ET.Element) -> None:
    for elem in nodo.iter():
        for key in list(elem.attrib.keys()):
            if key == "xmlns" or key.startswith("xmlns:"):
                del elem.attrib[key]


def quitar_xmlns_duplicados(xml_bytes: bytes) -> bytes:
    texto = xml_bytes.decode("utf-8", errors="replace")

    def _limpiar_tag(match: re.Match) -> str:
        tag = match.group(0)
        vistos = set()

        def _dedup_ns(m: re.Match) -> str:
            attr = m.group(1)
            if attr in vistos:
                return ""
            vistos.add(attr)
            return m.group(0)

        return re.sub(r'\s+(xmlns(?::[A-Za-z0-9_-]+)?)="[^"]*"', _dedup_ns, tag)

    texto = re.sub(r"<[A-Za-z0-9:_-]+(?:\s+[^<>]+)?>", _limpiar_tag, texto)
    return texto.encode("utf-8")


def preparar_item(item_orig: ET.Element, nombre_fuente: str, categoria_fija: str | None = None) -> ET.Element:
    item = copy.deepcopy(item_orig)
    limpiar_xmlns_en_nodo(item)
    link = (item.findtext("link") or "").strip()

    content_el = item.find(f"{{{NS_CONTENT}}}encoded")
    if content_el is not None:
        item.remove(content_el)

    guid_el = item.find("guid")
    if guid_el is None or not (guid_el.text or "").strip():
        huella = hashlib.md5(f"{nombre_fuente}|{link}".encode("utf-8")).hexdigest()[:16]
        guid_el = ET.SubElement(item, "guid", {"isPermaLink": "false"})
        guid_el.text = f"solfm-{huella}"

    source_el = item.find("source")
    if source_el is None:
        source_el = ET.SubElement(item, "source")
    source_el.text = nombre_fuente
    if link:
        source_el.attrib["url"] = link

    if categoria_fija:
        cats = [(c.text or "").strip() for c in item.findall("category")]
        if categoria_fija not in cats:
            cat_el = ET.SubElement(item, "category")
            cat_el.text = categoria_fija

    desc_el = item.find("description")
    if desc_el is None:
        desc_el = ET.SubElement(item, "description")
    desc_txt = limpiar_html_pesado(desc_el.text or "")
    firma = f"Fuente: {nombre_fuente}"
    if firma.lower() not in desc_txt.lower():
        sep = " — " if desc_txt else ""
        cierre = f" ({link})" if link and link.lower() not in desc_txt.lower() else ""
        desc_txt = f"{desc_txt}{sep}{firma}{cierre}".strip()
    desc_el.text = desc_txt

    for enc in item.findall("enclosure"):
        length_val = (enc.attrib.get("length") or "").strip()
        if not length_val or not length_val.isdigit() or int(length_val) <= 0:
            enc.attrib["length"] = "100000"
        if not (enc.attrib.get("type") or "").strip():
            enc.attrib["type"] = "image/jpeg"

    return item


def obtener_items(nombre: str, url: str, categoria_fija: str | None = None) -> list[ET.Element]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SEG)
        resp.raise_for_status()
        root = ET.fromstring(normalizar_xml(resp.content))
        items_raw = root.findall("./channel/item") or root.findall(".//item")
        items = [
            preparar_item(item, nombre, categoria_fija=categoria_fija)
            for item in items_raw
            if (item.findtext("title") or "").strip()
            and es_url_valida((item.findtext("link") or "").strip())
        ]
        print(f"[OK] {nombre}: {len(items)} ítems")
        return items
    except Exception as e:
        print(f"[Aviso] {nombre}: {e}")
        return []


def intercalar_alternado(colas: list[list[ET.Element]], limite: int) -> list[ET.Element]:
    vistos_link = set()
    vistos_titulo = set()
    salida = []

    max_len = max((len(c) for c in colas), default=0)
    for i in range(max_len):
        for cola in colas:
            if i >= len(cola):
                continue
            item = cola[i]
            link = (item.findtext("link") or "").strip().lower()
            titulo = re.sub(r"\W+", "", (item.findtext("title") or "").strip().lower())
            if (link and link in vistos_link) or (titulo and titulo in vistos_titulo):
                continue
            if link:
                vistos_link.add(link)
            if titulo:
                vistos_titulo.add(titulo)
            salida.append(item)
            if len(salida) >= limite:
                return salida
    return salida


def generar_feed(
    archivo_salida: str,
    titulo_feed: str,
    descripcion_feed: str,
    fuentes: list[tuple[str, str]],
    limite: int,
    categoria_canal: str | None = None,
) -> None:
    colas = [
        c
        for c in (obtener_items(n, u, categoria_fija=categoria_canal) for n, u in fuentes)
        if c
    ]
    if not colas:
        print(f"[Abortado] Sin ítems para {archivo_salida}; se conserva el archivo previo.")
        return

    items_finales = intercalar_alternado(colas, limite)
    if not items_finales:
        print(f"[Abortado] Lista vacía para {archivo_salida}; se conserva el archivo previo.")
        return

    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = titulo_feed
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = descripcion_feed
    ET.SubElement(channel, "language").text = "es-AR"
    if categoria_canal:
        ET.SubElement(channel, "category").text = categoria_canal
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    for item in items_finales:
        channel.append(item)

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)

    xml_bytes = quitar_xmlns_duplicados(
        ET.tostring(rss, encoding="utf-8", xml_declaration=True)
    )
    ET.fromstring(xml_bytes)

    tmp_path = f"{archivo_salida}.tmp"
    with open(tmp_path, "wb") as f:
        f.write(xml_bytes)
    os.replace(tmp_path, archivo_salida)

    print(f"[OK] {archivo_salida} generado con {len(items_finales)} noticias.")


def construir_feeds() -> None:
    generar_feed(
        "rss_general_1.xml",
        "Sol FM 104.9 - Generales, Política y Policiales",
        "Feed 1 alternado de Sol FM 104.9.",
        FUENTES_FEED_1,
        6,
    )
    generar_feed(
        "rss_general_2.xml",
        "Sol FM 104.9 - Actualidad, Espectáculos y Tecnología",
        "Feed 2 alternado de Sol FM 104.9.",
        FUENTES_FEED_2,
        6,
    )
    generar_feed(
        "rss_deportes.xml",
        "Sol FM 104.9 - Deportes",
        "Sección Deportes de Sol FM 104.9 (Olé, TyC Sports y ESPN).",
        FUENTES_DEPORTES,
        12,
        categoria_canal="Deportes",
    )


if __name__ == "__main__":
    construir_feeds()
