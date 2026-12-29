import hashlib
import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse

import feedparser
import requests
from bs4 import BeautifulSoup

# --- Configuración ---
BASE_DIR = Path(__file__).resolve().parent
SALIDA_XML = BASE_DIR / "rss_ole.xml"
IMAGENES_DIR = BASE_DIR / "imagenes"
PAGES_IMG_BASE = "https://solfmctes-rgb.github.io/Noticias-rss/imagenes/"

OLE_RSS_URL = "https://www.ole.com.ar/rss/ultimas-noticias/"

EXCLUIR_RUTAS = (
    "/gaming/",
    "/esports/",
    "/juegos/",
    "/chicos/",
    "/interes-general/",
)

BASURA_SUBCADENAS = (
    "pic.twitter.com",
    "t.co/",
    "exclusivo para usuarios logueados",
    "comentar las notas de olé",
    "fotobaires",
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

MAX_ITEMS = 20
MAX_PARRAFOS = 5

ET.register_namespace("media", "http://search.yahoo.com/mrss/")
ET.register_namespace("content", "http://purl.org/rss/1.0/modules/content/")


def normalizar_url(url: str) -> str:
    if not url:
        return ""
    p = urlparse(url.strip())
    return urlunparse((p.scheme.lower(), p.netloc.lower(), p.path, "", "", ""))


def hash_url(url: str) -> str:
    return hashlib.md5(normalizar_url(url).encode("utf-8")).hexdigest()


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


def limpiar_texto(txt: str) -> str:
    txt = html.unescape(txt or "")
    txt = quitar_emojis(txt)
    txt = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", "", txt)
    return re.sub(r"\s+", " ", txt).strip()


def es_excluida(url: str) -> bool:
    u = (url or "").lower()
    return any(r in u for r in EXCLUIR_RUTAS)


def es_basura(texto: str) -> bool:
    low = (texto or "").lower()
    if len(low) < 35:
        return True
    if any(b in low for b in BASURA_SUBCADENAS):
        return True
    if re.search(r"@\w+", low) and ("http" in low or len(low) < 120):
        return True
    return False


def extraer_cuerpo_ole(url: str, fallback: str) -> tuple[list[str], str]:
    imagen = ""
    parrafos: list[str] = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        for tag in soup(["script", "style", "aside", "footer", "nav", "figcaption"]):
            tag.decompose()

        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content"):
            imagen = urljoin(url, og_img["content"].strip())

        art = soup.find("article") or soup
        for p in art.find_all("p"):
            t = limpiar_texto(p.get_text(" ", strip=True))
            if es_basura(t):
                continue
            if t not in parrafos:
                parrafos.append(t)
            if len(parrafos) >= MAX_PARRAFOS:
                break
    except Exception:
        pass

    if not parrafos and fallback:
        limpio = limpiar_texto(fallback)
        if limpio:
            parrafos = [limpio]
    return parrafos[:MAX_PARRAFOS], imagen


def descargar_imagen(img_url: str, h_corto: str) -> tuple[str, int] | None:
    if not img_url:
        return None
    IMAGENES_DIR.mkdir(parents=True, exist_ok=True)
    nombre = f"ole_{h_corto}.jpg"
    destino = IMAGENES_DIR / nombre
    try:
        r = requests.get(img_url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        if r.content and len(r.content) > 1024:
            destino.write_bytes(r.content)
            return f"{PAGES_IMG_BASE}{nombre}", len(r.content)
    except Exception:
        pass
    return None


def construir_xml(entries: list[dict]) -> ET.ElementTree:
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = "OLÉ"
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = "Noticias deportivas de OLÉ."
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    for it in entries[:MAX_ITEMS]:
        h = hash_url(it["link"])
        h_corto = h[:16]

        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = it["titulo"]
        ET.SubElement(item, "link").text = it["link"]
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = f"ole-{h}"
        ET.SubElement(item, "pubDate").text = it["pubDate"]
        ET.SubElement(item, "category").text = "Deportes"

        # <description> en texto plano con saltos de línea (igual que rss_policiales.xml)
        pie_plano = f"Ver nota original: {it['link']}"
        desc_plana = "\n\n".join(it["parrafos"] + [pie_plano])
        ET.SubElement(item, "description").text = desc_plana

        # <content:encoded> en párrafos <p> (igual que rss_policiales.xml)
        content_html = (
            "".join(f"<p>{html.escape(p, quote=False)}</p>" for p in it["parrafos"])
            + f"<p>{html.escape(pie_plano, quote=False)}</p>"
        )
        ET.SubElement(
            item, "{http://purl.org/rss/1.0/modules/content/}encoded"
        ).text = content_html

        enc = descargar_imagen(it["imagen"], h_corto)
        if enc:
            img_final, img_len = enc
            ET.SubElement(
                item,
                "enclosure",
                {"url": img_final, "type": "image/jpeg", "length": str(img_len)},
            )
            ET.SubElement(
                item,
                "{http://search.yahoo.com/mrss/}content",
                {"url": img_final, "medium": "image", "type": "image/jpeg"},
            )

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ")
    return tree


def main() -> None:
    resp = requests.get(OLE_RSS_URL, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    feed = feedparser.parse(resp.text)

    vistas = set()
    items = []
    for e in feed.entries:
        link = (e.get("link") or "").strip()
        norm = normalizar_url(link)
        if not link or norm in vistas or es_excluida(link):
            continue
        vistas.add(norm)

        titulo = limpiar_texto(e.get("title") or "")
        resumen_base = limpiar_texto(
            BeautifulSoup(e.get("summary") or "", "html.parser").get_text(" ", strip=True)
        )
        parrafos, img = extraer_cuerpo_ole(link, resumen_base)
        if not img:
            for enc in e.get("enclosures") or []:
                if enc.get("href"):
                    img = enc["href"].strip()
                    break

        items.append(
            {
                "titulo": titulo,
                "link": link,
                "pubDate": e.get("published")
                or format_datetime(datetime.now(timezone.utc)),
                "parrafos": parrafos,
                "imagen": img,
            }
        )
        if len(items) >= MAX_ITEMS:
            break

    if not items:
        raise RuntimeError("No se obtuvieron ítems de Olé; se conserva rss_ole.xml.")

    tmp = SALIDA_XML.with_suffix(".xml.tmp")
    construir_xml(items).write(tmp, encoding="utf-8", xml_declaration=True)
    ET.parse(tmp)
    tmp.replace(SALIDA_XML)
    print(f"OK: {len(items)} notas de Olé guardadas en {SALIDA_XML}")


if __name__ == "__main__":
    main()
