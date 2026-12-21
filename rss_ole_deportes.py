import base64
import hashlib
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from urllib.parse import unquote, urlparse

import feedparser
import requests
from bs4 import BeautifulSoup

TIMEOUT_SEG = 15
MAX_NOTAS_POR_MEDIO = 5
SOLFM_BASE_URL = "https://solfmctes-rgb.github.io/Noticias-rss"
NS_CONTENT = "http://purl.org/rss/1.0/modules/content/"
ET.register_namespace("content", NS_CONTENT)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-AR,es;q=0.9",
}

FUENTES_DEPORTES = {
    "OLE": {
        "archivo": "rss_ole.xml",
        "fuente_nombre": "Olé",
        "urls": [
            "https://www.ole.com.ar/rss/ultimas-noticias/",
        ],
        "dominios": ("ole.com.ar",),
        "resumen_largo": True,
        "portales_directos": [
            "https://www.ole.com.ar/futbol-primera/",
            "https://www.ole.com.ar/",
        ],
    },
    "TYC_SPORTS": {
        "archivo": "rss_tyc.xml",
        "fuente_nombre": "TyC Sports",
        "urls": [
            "https://news.google.com/rss/search?q=site:tycsports.com+futbol&hl=es-419&gl=AR&ceid=AR:es-419",
            "https://news.google.com/rss/search?q=site:tycsports.com&hl=es-419&gl=AR&ceid=AR:es-419",
        ],
        "dominios": ("tycsports.com",),
        "resumen_largo": False,
        "portales_directos": [
            "https://www.tycsports.com/futbol.html",
        ],
    },
    "ESPN": {
        "archivo": "rss_espn.xml",
        "fuente_nombre": "ESPN",
        "urls": [
            "https://news.google.com/rss/search?q=site:espn.com.ar+futbol&hl=es-419&gl=AR&ceid=AR:es-419",
            "https://news.google.com/rss/search?q=site:espn.com.ar+deportes&hl=es-419&gl=AR&ceid=AR:es-419",
            "https://news.google.com/rss/search?q=site:espn.com+soccer&hl=es-419&gl=AR&ceid=AR:es-419",
        ],
        "dominios": ("espn.com.ar", "espn.com"),
        "resumen_largo": False,
        "portales_directos": [
            "https://www.espn.com.ar/futbol/",
            "https://www.espn.com.ar/deportes/",
        ],
    },
}


def es_url_google_news(url: str) -> bool:
    try:
        host = (urlparse(url).netloc or "").lower()
        return host == "news.google.com" or host.endswith(".news.google.com")
    except Exception:
        return False


def es_dominio_permitido(url: str, dominios: tuple[str, ...]) -> bool:
    try:
        host = (urlparse(url).netloc or "").lower()
        if not host or "google." in host:
            return False
        return any(host == d or host.endswith(f".{d}") for d in dominios)
    except Exception:
        return False


def decodificar_google_news_base64(url: str, dominios: tuple[str, ...]) -> str | None:
    m = re.search(r"/(?:rss/)?articles/([A-Za-z0-9_-]+)", url)
    if not m:
        return None
    token = m.group(1)
    token += "=" * (-len(token) % 4)
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii"))
        texto = raw.decode("latin-1", errors="ignore")
        for dominio in dominios:
            patron = rf"https?://[A-Za-z0-9._-]*{re.escape(dominio)}[^\s\"'<>\\x00-\x1f]+"
            match = re.search(patron, texto)
            if match:
                limpia = match.group(0).rstrip(").,]\"'")
                if es_dominio_permitido(limpia, dominios):
                    return limpia
    except Exception:
        pass
    return None


def resolver_url_limpia(url: str, dominios: tuple[str, ...]) -> str | None:
    if not url:
        return None
    url = url.strip()

    if not es_url_google_news(url):
        return url if es_dominio_permitido(url, dominios) else None

    match_http = re.search(r"https?%3A%2F%2F[^\s&\"'<>]+", url)
    if match_http:
        candidata = unquote(match_http.group(0))
        if es_dominio_permitido(candidata, dominios):
            return candidata

    decodificada = decodificar_google_news_base64(url, dominios)
    if decodificada:
        return decodificada

    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SEG, allow_redirects=True)
        final_url = (resp.url or "").strip()
        if final_url and es_dominio_permitido(final_url, dominios):
            return final_url

        if resp.text:
            resp.encoding = resp.apparent_encoding or "utf-8"
            soup = BeautifulSoup(resp.text, "html.parser")
            canon = soup.find("link", rel="canonical")
            if canon and canon.get("href") and es_dominio_permitido(canon["href"], dominios):
                return canon["href"].strip()

            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                if es_dominio_permitido(href, dominios):
                    return href
    except Exception:
        pass

    return None


def raspar_portal_directo(
    portales: list[str],
    dominios: tuple[str, ...],
    limite: int,
) -> list[dict]:
    encontradas = []
    vistas = set()

    for portal in portales:
        if len(encontradas) >= limite:
            break
        try:
            resp = requests.get(portal, headers=HEADERS, timeout=TIMEOUT_SEG)
            resp.raise_for_status()
            resp.encoding = resp.apparent_encoding or "utf-8"
            soup = BeautifulSoup(resp.text, "html.parser")
            for a in soup.find_all("a", href=True):
                if len(encontradas) >= limite:
                    break
                href = a["href"].strip()
                if href.startswith("//"):
                    href = "https:" + href
                elif href.startswith("/"):
                    base = f"{urlparse(portal).scheme}://{urlparse(portal).netloc}"
                    href = base + href

                if not es_dominio_permitido(href, dominios):
                    continue
                if href in vistas:
                    continue
                if not re.search(
                    r"/(nota|articulo|article|noticia|futbol|deportes|story|soccer)/",
                    href,
                    re.I,
                ):
                    continue

                titulo = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
                if len(titulo) < 28:
                    continue

                vistas.add(href)
                encontradas.append({"titulo": titulo, "link": href})
        except Exception as e:
            print(f"[Aviso portal directo] {portal}: {e}")

    return encontradas


def obtener_html_y_imagen(url: str, max_parrafos: int = 14) -> tuple[list[str], str | None]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SEG)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")

        img_url = None
        for attr_name, attr_val in (("property", "og:image"), ("name", "twitter:image")):
            meta = soup.find("meta", attrs={attr_name: attr_val})
            if meta and meta.get("content", "").startswith("http"):
                img_url = meta["content"].strip()
                break

        for tag in soup(
            ["script", "style", "noscript", "iframe", "svg", "nav", "footer", "aside"]
        ):
            tag.decompose()

        parrafos = [
            re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
            for p in soup.find_all("p")
        ]
        parrafos = [
            t for t in parrafos if len(t) >= 45 and "cookies" not in t.lower()
        ][:max_parrafos]
        return parrafos, img_url
    except Exception as e:
        print(f"[Aviso nota] {url}: {e}")
        return [], None


def reescribir_con_gemini(
    titulo: str,
    parrafos: list[str],
    fuente_nombre: str,
    resumen_largo: bool = False,
) -> str:
    if resumen_largo:
        base_texto = "\n\n".join(parrafos[:6]).strip() if parrafos else titulo
        min_chars = 220
        prompt = (
            f"Redactá una crónica informativa en español rioplatense neutral a partir de esta nota de {fuente_nombre}, "
            f"con el estilo extenso y claro de un resumen tipo Infobae: entre 4 y 6 párrafos bien desarrollados "
            f"(aproximadamente 220 a 320 palabras), sin inventar datos ni usar HTML.\n"
            f"Título: {titulo}\n"
            f"Texto base: {' '.join(parrafos[:10])}"
        )
    else:
        base_texto = " ".join(parrafos[:2]).strip() if parrafos else titulo
        min_chars = 60
        prompt = (
            f"Reescribí en español rioplatense neutral, claro y directo esta noticia deportiva de {fuente_nombre} "
            f"en 2 o 3 párrafos breves (sin inventar datos ni poner HTML):\n"
            f"Título: {titulo}\n"
            f"Texto base: {' '.join(parrafos[:6])}"
        )

    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key or not parrafos:
        return base_texto

    try:
        from gemini_helper import generar_texto_gemini  # type: ignore

        texto_ia = generar_texto_gemini(prompt, api_key=api_key)
        if texto_ia and len(texto_ia) >= min_chars:
            return texto_ia
    except Exception:
        pass

    return base_texto


def descargar_imagen_local(img_url: str, prefijo: str, slug: str) -> str | None:
    if not img_url:
        return None
    os.makedirs("imagenes", exist_ok=True)
    nombre_archivo = f"{prefijo.lower()}_{slug}.jpg"
    ruta_local = os.path.join("imagenes", nombre_archivo)
    try:
        resp = requests.get(img_url, headers=HEADERS, timeout=TIMEOUT_SEG)
        resp.raise_for_status()
        if len(resp.content) < 3000:
            return None
        with open(ruta_local, "wb") as f:
            f.write(resp.content)
        return f"{SOLFM_BASE_URL}/imagenes/{nombre_archivo}"
    except Exception:
        return None


def formatear_parrafos_html(texto: str) -> str:
    bloques = [b.strip() for b in re.split(r"\n\s*\n+", texto or "") if b.strip()]
    if not bloques and texto:
        bloques = [texto.strip()]
    return "".join(f"<p>{b}</p>" for b in bloques)


def xml_previo_tiene_items(archivo: str) -> bool:
    if not os.path.exists(archivo):
        return False
    try:
        root = ET.parse(archivo).getroot()
        return len(root.findall(".//item")) > 0
    except Exception:
        return False


def escribir_rss(
    archivo: str,
    titulo_canal: str,
    fuente_nombre: str,
    notas: list[dict],
    resumen_largo: bool = False,
) -> None:
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    # Solo el nombre del medio para que solfm.ar no imprima "Sol FM 104.9 - ..."
    ET.SubElement(channel, "title").text = fuente_nombre
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = (
        f"Noticias deportivas de {fuente_nombre} para Sol FM 104.9."
    )
    ET.SubElement(channel, "language").text = "es-AR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(datetime.now(timezone.utc))

    for n in notas:
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = n["titulo"]
        ET.SubElement(item, "link").text = n["link"]
        guid = ET.SubElement(item, "guid", {"isPermaLink": "false"})
        guid.text = n["guid"]
        ET.SubElement(item, "pubDate").text = format_datetime(datetime.now(timezone.utc))
        src = ET.SubElement(item, "source", {"url": n["link"]})
        src.text = fuente_nombre

        cuerpo_html = formatear_parrafos_html(n["resumen"])
        if n.get("img_url"):
            ET.SubElement(
                item,
                "enclosure",
                {"url": n["img_url"], "type": "image/jpeg", "length": "100000"},
            )
            cuerpo_html = (
                f'<p><img src="{n["img_url"]}" alt="{n["titulo"]}" /></p>'
                f"{cuerpo_html}"
            )

        firma_html = (
            f'<p><strong>Ver nota original:</strong> '
            f'<a href="{n["link"]}" target="_blank" rel="noopener noreferrer">{n["link"]}</a></p>'
        )
        cuerpo_html = f"{cuerpo_html}\n{firma_html}"

        resumen_plano = re.sub(r"\s+", " ", n["resumen"]).strip()
        # Formato explícito tipo Infobae para que se vea el enlace aunque el PHP no lea <link>
        ET.SubElement(item, "description").text = (
            f"{resumen_plano}\n\nVer nota original: {n['link']}"
        )
        content_el = ET.SubElement(item, f"{{{NS_CONTENT}}}encoded")
        content_el.text = (
            cuerpo_html
            if resumen_largo
            else f"<p>{resumen_plano}</p>\n{firma_html}"
        )

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    with open(archivo, "wb") as f:
        f.write(ET.tostring(rss, encoding="utf-8", xml_declaration=True))
    print(f"Archivo {archivo} generado con {len(notas)} noticias de {fuente_nombre}.")


def armar_nota(
    clave: str,
    fuente_nombre: str,
    titulo: str,
    link_limpio: str,
    resumen_largo: bool,
    max_parrafos: int,
) -> dict:
    parrafos, img_origen = obtener_html_y_imagen(link_limpio, max_parrafos=max_parrafos)
    resumen = reescribir_con_gemini(
        titulo,
        parrafos,
        fuente_nombre,
        resumen_largo=resumen_largo,
    )
    slug = hashlib.md5(link_limpio.encode("utf-8")).hexdigest()[:12]
    img_publica = descargar_imagen_local(img_origen or "", clave, slug)
    return {
        "titulo": titulo,
        "link": link_limpio,
        "guid": f"solfm-{clave.lower()}-{slug}",
        "resumen": resumen,
        "img_url": img_publica,
    }


def procesar_medio(clave: str, cfg: dict) -> None:
    archivo = cfg["archivo"]
    fuente_nombre = cfg["fuente_nombre"]
    dominios = cfg["dominios"]
    resumen_largo = bool(cfg.get("resumen_largo", False))
    max_parrafos = 14 if resumen_largo else 10

    entradas_vistas = set()
    notas_listas = []

    for feed_url in cfg["urls"]:
        if len(notas_listas) >= MAX_NOTAS_POR_MEDIO:
            break
        print(f"Leyendo feed deportivo de {fuente_nombre}: {feed_url}")
        try:
            resp_feed = requests.get(feed_url, headers=HEADERS, timeout=TIMEOUT_SEG)
            print(f"HTTP {resp_feed.status_code} en {fuente_nombre} ({feed_url})")
            parsed = feedparser.parse(resp_feed.content)
        except Exception as e:
            print(f"[Aviso feed] {fuente_nombre}: {e}")
            parsed = feedparser.parse(feed_url, agent=HEADERS["User-Agent"])

        entries = getattr(parsed, "entries", []) or []
        print(f"Entradas encontradas en {fuente_nombre}: {len(entries)}")

        for entry in entries:
            if len(notas_listas) >= MAX_NOTAS_POR_MEDIO:
                break

            titulo = re.sub(r"\s+", " ", (entry.get("title") or "").strip())
            link_crudo = (entry.get("link") or "").strip()
            if not titulo or not link_crudo:
                continue

            link_limpio = resolver_url_limpia(link_crudo, dominios)
            if not link_limpio:
                continue

            if link_limpio in entradas_vistas:
                continue
            entradas_vistas.add(link_limpio)

            nota = armar_nota(
                clave,
                fuente_nombre,
                titulo,
                link_limpio,
                resumen_largo,
                max_parrafos,
            )
            notas_listas.append(nota)
            print(f"[{len(notas_listas)}/{MAX_NOTAS_POR_MEDIO}] ({fuente_nombre}) OK -> {titulo}")

    if not notas_listas and cfg.get("portales_directos"):
        print(f"[Respaldo directo] Buscando notas en portales de {fuente_nombre}...")
        directas = raspar_portal_directo(
            cfg["portales_directos"], dominios, MAX_NOTAS_POR_MEDIO
        )
        for item in directas:
            if item["link"] in entradas_vistas:
                continue
            entradas_vistas.add(item["link"])
            nota = armar_nota(
                clave,
                fuente_nombre,
                item["titulo"],
                item["link"],
                resumen_largo,
                max_parrafos,
            )
            notas_listas.append(nota)
            print(
                f"[{len(notas_listas)}/{MAX_NOTAS_POR_MEDIO}] "
                f"({fuente_nombre} directo) OK -> {item['titulo']}"
            )

    if not notas_listas and clave == "ESPN":
        print("[Respaldo ESPN] Sin notas directas; tomando respaldo deportivo de Olé...")
        feed_respaldo = feedparser.parse(
            "https://www.ole.com.ar/rss/ultimas-noticias/",
            agent=HEADERS["User-Agent"],
        )
        for entry in (feed_respaldo.entries or [])[:MAX_NOTAS_POR_MEDIO]:
            titulo = re.sub(r"\s+", " ", (entry.get("title") or "").strip())
            link_respaldo = (entry.get("link") or "").strip()
            if not titulo or not link_respaldo or link_respaldo in entradas_vistas:
                continue
            entradas_vistas.add(link_respaldo)
            notas_listas.append(
                armar_nota(
                    clave,
                    fuente_nombre,
                    titulo,
                    link_respaldo,
                    resumen_largo,
                    max_parrafos,
                )
            )
            print(
                f"[{len(notas_listas)}/{MAX_NOTAS_POR_MEDIO}] "
                f"(ESPN respaldo Olé) OK -> {titulo}"
            )

    if not notas_listas and xml_previo_tiene_items(archivo):
        print(
            f"[Conservado] Sin notas nuevas para {fuente_nombre}; "
            f"se mantiene {archivo} previo."
        )
        return

    escribir_rss(
        archivo,
        fuente_nombre,
        fuente_nombre,
        notas_listas,
        resumen_largo=resumen_largo,
    )


def main() -> None:
    for clave, cfg in FUENTES_DEPORTES.items():
        try:
            procesar_medio(clave, cfg)
        except Exception as e:
            print(f"[Error medio] {clave}: {e}")


if __name__ == "__main__":
    main()
