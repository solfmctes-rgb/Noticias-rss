import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urljoin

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
    return re.sub(r"\s+", " ", limpio).strip()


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


def extraer_nota_html(url: str, fallback_titulo: str = "") -> tuple[str, str, str]:
    """Devuelve (titulo, resumen_limpio, imagen_url)."""
    titulo = reparar_mojibake(fallback_titulo)
    imagen_url = ""
    parrafos: list[str] = []

    try:
        html_doc = fetch_texto_utf8(url, timeout=20)
        soup = BeautifulSoup(html_doc, "html.parser")

        og_title = soup.find("meta", property="og:title")
        if og_title and og_title.get("content"):
            titulo = reparar_mojibake(og_title["content"])

        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content"):
            imagen_url = urljoin(url, og_img["content"].strip())

        articulo = soup.find("article") or soup
        for p in articulo.find_all("p"):
            txt = reparar_mojibake(p.get_text(" ", strip=True))
            if len(txt) >= 40:
                parrafos.append(txt)
            if len(" ".join(parrafos)) >= 900:
                break
    except Exception as exc:
        print(f"[WARN] No se pudo ampliar nota {url}: {exc}")

    resumen = " ".join(parrafos)[:1100].strip()
    if not resumen:
        resumen = titulo
    return titulo, resumen, imagen_url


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
            BeautifulSoup(entry.get("summary") or "", "html.parser").get_text(" ", strip=True)
        )
        titulo, cuerpo, img_url = extraer_nota_html(link, titulo_base)
        resumen = cuerpo if len(cuerpo) > len(desc_base) else desc_base

        if not img_url:
            for enc in entry.get("enclosures") or []:
                if enc.get("href"):
                    img_url = enc["href"].strip()
                    break

        items.append(
            {
                "fuente": "Olé",
                "prefijo": "ole",
                "titulo": titulo or titulo_base,
                "link": link,
                "pubDate": normalizar_fecha_rfc2822(entry.get("published")),
                "descripcion": f"{resumen} Ver nota original: {link} — Fuente: Olé",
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

        titulo_base = reparar_mojibake(title_el.text if title_el is not None and title_el.text else "")
        pub_date = normalizar_fecha_rfc2822(date_el.text if date_el is not None else None)

        titulo, cuerpo, img_url = extraer_nota_html(link, titulo_base)

        items.append(
            {
                "fuente": "TyC Sports",
                "prefijo": "tyc",
                "titulo": titulo or titulo_base,
                "link": link,
                "pubDate": pub_date,
                "descripcion": f"{cuerpo} Ver nota original: {link} — Fuente: TyC Sports",
                "imagen_url": img_url,
            }
        )
        if len(items) >= MAX_ITEMS_POR_FUENTE:
            break

    return items


def asegurar_enclosure_local(item: dict, idx: int) -> tuple[str, int] | None:
    """Devuelve (url_publica, bytes_len) si está disponible; no crea archivos vacíos."""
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

        ET.SubElement(el_item, "description").text = reparar_mojibake(item["descripcion"])
        ET.SubElement(el_item, "category").text = "Deportes"

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ")
    return tree


def main() -> None:
    items = obtener_items_ole() + obtener_items_tyc()
    if not items:
        raise RuntimeError("No se obtuvieron ítems válidos; se conserva rss_ole.xml intacto.")

    vistos: set[str] = set()
    unicos: list[dict] = []
    for it in items:
        if it["link"] not in vistos:
            vistos.add(it["link"])
            unicos.append(it)

    tree = construir_rss(unicos)
    tmp_path = SALIDA_XML.with_suffix(".xml.tmp")
    tree.write(tmp_path, encoding="utf-8", xml_declaration=True)

    ET.parse(tmp_path)
    tmp_path.replace(SALIDA_XML)
    print(f"OK: {SALIDA_XML} generado con {min(len(unicos), MAX_ITEMS_TOTAL)} ítems.")


if __name__ == "__main__":
    main()
