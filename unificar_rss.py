import copy
import hashlib
import re
from datetime import datetime, timezone
from email.utils import format_datetime
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import requests

TIMEOUT_SEG = 25

FUENTES_FEED_1 = [
    ("La Nación", "https://www.lanacion.com.ar/arc/outboundfeeds/rss/?outputType=xml"),
    ("Policiales", "https://solfmctes-rgb.github.io/Noticias-rss/rss_policiales.xml"),
    ("Política", "https://solfmctes-rgb.github.io/Noticias-rss/rss_politica.xml"),
    ("Olé", "https://solfmctes-rgb.github.io/Noticias-rss/rss_ole.xml"),
    ("TyC Sports", "https://solfmctes-rgb.github.io/Noticias-rss/rss_tyc.xml"),
    ("ESPN", "https://solfmctes-rgb.github.io/Noticias-rss/rss_espn.xml"),
]

FUENTES_FEED_2 = [
    ("Infobae", "https://solfmctes-rgb.github.io/Noticias-rss/rss_infobae.xml"),
    ("Clarín - Espectáculos", "https://solfmctes-rgb.github.io/Noticias-rss/rss_clarin_espectaculos.xml"),
    ("Clarín - Tecnología", "https://solfmctes-rgb.github.io/Noticias-rss/rss_clarin_tecnologia.xml"),
    ("Actualidad y Tec", "https://solfmctes-rgb.github.io/Noticias-rss/rss_actualidad_tec.xml"),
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
    limpio = re.sub(
        r"<blockquote[^>]*class=[\"'][^\"']*instagram-media[^\"']*[\"'][^>]*>.*?</blockquote>",
        "",
        texto,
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
    return limpio.strip()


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


def asegurar_fuente_y_enlace(item: ET.Element, nombre_fuente: str, link: str) -> None:
    source_el = item.find("source")
    if source_el is None:
        source_el = ET.SubElement(item, "source")
    source_el.text = nombre_fuente
    source_el.attrib["url"] = link

    firma_texto = f"Fuente: {nombre_fuente}"
    firma_html = (
        f'<p><strong>Fuente:</strong> {nombre_fuente} — '
        f'<a href="{link}" target="_blank" rel="noopener noreferrer">Ver nota original</a></p>'
    )

    desc_el = item.find("description")
    if desc_el is None:
        desc_el = ET.SubElement(item, "description")
    desc_actual = (desc_el.text or "").strip()
    if firma_texto.lower() not in desc_actual.lower():
        sep = " — " if desc_actual else ""
        cierre_link = f" ({link})" if link.lower() not in desc_actual.lower() else ""
        desc_el.text = f"{desc_actual}{sep}{firma_texto}{cierre_link}".strip()

    content_el = item.find(f"{{{NS_CONTENT}}}encoded")
    if content_el is None:
        content_el = ET.SubElement(item, f"{{{NS_CONTENT}}}encoded")
    content_actual = (content_el.text or "").strip() or f"<p>{desc_el.text}</p>"
    if firma_texto.lower() not in content_actual.lower():
        content_el.text = f"{content_actual}\n{firma_html}".strip()


def preparar_item(item_orig: ET.Element, nombre_fuente: str) -> ET.Element:
    item = copy.deepcopy(item_orig)
    limpiar_xmlns_en_nodo(item)
    link = (item.findtext("link") or "").strip()

    guid_el = item.find("guid")
    if guid_el is None or not (guid_el.text or "").strip():
        huella = hashlib.md5(f"{nombre_fuente}|{link}".encode("utf-8")).hexdigest()[:16]
        guid_el = ET.SubElement(item, "guid", {"isPermaLink": "false"})
        guid_el.text = f"solfm-{huella}"

    content_el = item.find(f"{{{NS_CONTENT}}}encoded")
    if content_el is not None and content_el.text:
        content_el.text = limpiar_html_pesado(content_el.text)

    desc_el = item.find("description")
    if desc_el is not None and desc_el.text:
        desc_el.text = limpiar_html_pesado(desc_el.text)

    asegurar_fuente_y_enlace(item, nombre_fuente, link)

    for enc in item.findall("enclosure"):
        length_val = (enc.attrib.get("length") or "").strip()
        if not length_val or not length_val.isdigit() or int(length_val) <= 0:
            enc.attrib["length"] = "100000"
        if not (enc.attrib.get("type") or "").strip():
            enc.attrib["type"] = "image/jpeg"

    return item


def obtener_items(nombre: str, url: str) -> list[ET.Element]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SEG)
        resp.raise_for_status()
        root = ET.fromstring(normalizar_xml(resp.content))
        items_raw = root.findall("./channel/item") or root.findall(".//item")
        items = [
            preparar_item(item, nombre)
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
) -> None:
    colas = [c for c in (obtener_items(n, u) for n, u in fuentes) if c]
    if not colas:
        print(f"[Abortado] Sin ítems para {archivo_salida}.")
        return

    items_finales = intercalar_alternado(colas, limite)

    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = titulo_feed
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = descripcion_feed
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    for item in items_finales:
        channel.append(item)

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)

    xml_bytes = quitar_xmlns_duplicados(
        ET.tostring(rss, encoding="utf-8", xml_declaration=True)
    )
    ET.fromstring(xml_bytes)

    with open(archivo_salida, "wb") as f:
        f.write(xml_bytes)

    print(f"[OK] {archivo_salida} generado con {len(items_finales)} noticias.")


def construir_feeds() -> None:
    generar_feed(
        "rss_general_1.xml",
        "Sol FM 104.9 - Generales, Política, Policiales y Deportes",
        "Feed 1 alternado de Sol FM 104.9.",
        FUENTES_FEED_1,
        12,
    )
    generar_feed(
        "rss_general_2.xml",
        "Sol FM 104.9 - Actualidad, Espectáculos y Tecnología",
        "Feed 2 alternado de Sol FM 104.9.",
        FUENTES_FEED_2,
        12,
    )


if __name__ == "__main__":
    construir_feeds()
