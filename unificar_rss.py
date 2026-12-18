import hashlib
import html
import re
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import feedparser
import requests

ARCHIVO_SALIDA = "rss_general.xml"
MAX_NOTICIAS_TOTAL = 30
TIMEOUT_SEG = 20

FUENTES_RSS = [
    ("La Nación", "Actualidad", "https://www.lanacion.com.ar/arc/outboundfeeds/rss/?outputType=xml", 6),
    ("Policiales", "Policía", "https://solfmctes-rgb.github.io/Noticias-rss/rss_policiales.xml", 5),
    ("Política", "Política", "https://solfmctes-rgb.github.io/Noticias-rss/rss_politica.xml", 5),
    ("Olé", "Deportes", "https://solfmctes-rgb.github.io/Noticias-rss/rss_ole.xml", 4),
    ("TyC Sports", "Deportes", "https://solfmctes-rgb.github.io/Noticias-rss/rss_tyc.xml", 4),
    ("ESPN", "Deportes", "https://solfmctes-rgb.github.io/Noticias-rss/rss_espn.xml", 4),
    ("Infobae", "Actualidad", "https://solfmctes-rgb.github.io/Noticias-rss/rss_infobae.xml", 5),
    ("Clarín - Espectáculos", "Espectáculos", "https://solfmctes-rgb.github.io/Noticias-rss/rss_clarin_espectaculos.xml", 4),
    ("Clarín - Tecnología", "Tecnología", "https://solfmctes-rgb.github.io/Noticias-rss/rss_clarin_tecnologia.xml", 4),
    ("Actualidad y Tec", "Tecnología", "https://solfmctes-rgb.github.io/Noticias-rss/rss_actualidad_tec.xml", 4),
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml, */*;q=0.8",
    "Accept-Language": "es-AR,es;q=0.9",
}


def es_url_valida(url: str) -> bool:
    if not url:
        return False
    try:
        p = urlparse(url.strip())
        return p.scheme in ("http", "https") and bool(p.netloc)
    except Exception:
        return False


def limpiar_texto(texto: str, max_len: int = 600) -> str:
    if not texto:
        return ""
    sin_tags = re.sub(r"<[^>]+>", " ", str(texto))
    limpio = html.unescape(sin_tags)
    # Quita caracteres de control inválidos en XML 1.0
    limpio = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", limpio)
    limpio = re.sub(r"\s+", " ", limpio).strip()
    if max_len and len(limpio) > max_len:
        limpio = limpio[: max_len - 1].rsplit(" ", 1)[0].strip() + "…"
    return limpio


def parsear_fecha(valor: str) -> datetime:
    if valor:
        try:
            dt = parsedate_to_datetime(str(valor).strip())
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            pass
    return datetime.now(timezone.utc)


def extraer_imagen(entrada: dict) -> str:
    for enc in entrada.get("enclosures") or []:
        href = (enc.get("href") or enc.get("url") or "").strip()
        if es_url_valida(href):
            return href
    for mc in entrada.get("media_content") or []:
        url = (mc.get("url") or "").strip()
        if es_url_valida(url):
            return url
    for mt in entrada.get("media_thumbnail") or []:
        url = (mt.get("url") or "").strip()
        if es_url_valida(url):
            return url
    return ""


def descargar_fuente(nombre: str, categoria: str, url: str, cupo: int) -> list[dict]:
    items = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SEG)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.content)

        if getattr(parsed, "bozo", 0) and not parsed.entries:
            print(f"[Aviso] {nombre}: XML no legible ({getattr(parsed, 'bozo_exception', '')})")
            return items

        tomados = 0
        for entrada in parsed.entries:
            titulo = limpiar_texto(entrada.get("title", ""), max_len=220)
            link = (entrada.get("link") or "").strip()
            if not titulo or not es_url_valida(link):
                continue

            resumen = limpiar_texto(
                entrada.get("summary") or entrada.get("description") or titulo,
                max_len=550,
            )
            fecha_raw = entrada.get("published") or entrada.get("updated") or ""
            dt_pub = parsear_fecha(fecha_raw)
            img = extraer_imagen(entrada)

            items.append(
                {
                    "fuente": nombre,
                    "categoria": categoria,
                    "titulo": titulo,
                    "link": link,
                    "resumen": resumen,
                    "dt": dt_pub,
                    "pubDate": format_datetime(dt_pub),
                    "img": img,
                }
            )
            tomados += 1
            if tomados >= cupo:
                break

        print(f"[OK] {nombre}: {tomados} noticias")
    except Exception as e:
        print(f"[Error] {nombre} ({url}): {e}")
    return items


def construir_rss_unificado() -> None:
    recolectadas = []
    for nombre, categoria, url, cupo in FUENTES_RSS:
        recolectadas.extend(descargar_fuente(nombre, categoria, url, cupo))

    if not recolectadas:
        print("[Abortado] No se pudo obtener ninguna noticia; se conserva el XML anterior.")
        return

    # Deduplicar por enlace y título normalizado
    vistos_link = set()
    vistos_titulo = set()
    unicas = []
    for it in sorted(recolectadas, key=lambda x: x["dt"], reverse=True):
        key_link = it["link"].lower()
        key_tit = re.sub(r"\W+", "", it["titulo"].lower())
        if key_link in vistos_link or (key_tit and key_tit in vistos_titulo):
            continue
        vistos_link.add(key_link)
        if key_tit:
            vistos_titulo.add(key_tit)
        unicas.append(it)

    # Balancear categorías primero y luego completar por fecha
    finales = []
    cats_vistas = set()
    for it in unicas:
        if it["categoria"] not in cats_vistas:
            cats_vistas.add(it["categoria"])
            finales.append(it)
            if len(finales) >= MAX_NOTICIAS_TOTAL:
                break

    if len(finales) < MAX_NOTICIAS_TOTAL:
        ids_ya = {x["link"].lower() for x in finales}
        for it in unicas:
            if it["link"].lower() in ids_ya:
                continue
            finales.append(it)
            ids_ya.add(it["link"].lower())
            if len(finales) >= MAX_NOTICIAS_TOTAL:
                break

    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "Sol FM 104.9 - Noticias Unificadas"
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = "Feed unificado de Sol FM 104.9."
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    for it in finales:
        guid_hash = hashlib.md5(it["link"].encode("utf-8")).hexdigest()[:16]
        item_el = ET.SubElement(channel, "item")
        ET.SubElement(item_el, "title").text = it["titulo"]
        ET.SubElement(item_el, "link").text = it["link"]
        guid_el = ET.SubElement(item_el, "guid", {"isPermaLink": "false"})
        guid_el.text = f"solfm-{guid_hash}"
        ET.SubElement(item_el, "pubDate").text = it["pubDate"]
        ET.SubElement(item_el, "category").text = it["categoria"]
        ET.SubElement(item_el, "description").text = f"{it['resumen']} — Fuente: {it['fuente']}"
        if it["img"]:
            ET.SubElement(
                item_el,
                "enclosure",
                {"url": it["img"], "type": "image/jpeg", "length": "100000"},
            )

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)

    # Validar parseo XML antes de escribir en disco
    xml_bytes = ET.tostring(rss, encoding="utf-8", xml_declaration=True)
    ET.fromstring(xml_bytes)

    with open(ARCHIVO_SALIDA, "wb") as f:
        f.write(xml_bytes)

    print(f"[Listo] {ARCHIVO_SALIDA} generado y validado con {len(finales)} noticias.")


if __name__ == "__main__":
    construir_rss_unificado()
