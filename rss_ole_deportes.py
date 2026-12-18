import hashlib
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from urllib.parse import unquote, urlparse

import feedparser
import requests
from bs4 import BeautifulSoup

TIMEOUT_SEG = 20
MAX_NOTAS_POR_MEDIO = 5
SOLFM_BASE_URL = "https://solfmctes-rgb.github.io/Noticias-rss"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "es-AR,es;q=0.9",
}

# Solo fuentes activas (se eliminaron tycsports.com/rss/futbol.xml y ultimas-noticias.xml por 404)
FUENTES_DEPORTES = {
    "OLE": {
        "archivo": "rss_ole.xml",
        "fuente_nombre": "Olé",
        "urls": [
            "https://www.ole.com.ar/rss/ultimas-noticias/",
        ],
        "dominios": ("ole.com.ar",),
    },
    "TYC_SPORTS": {
        "archivo": "rss_tyc.xml",
        "fuente_nombre": "TyC Sports",
        "urls": [
            "https://news.google.com/rss/search?q=site:tycsports.com+futbol&hl=es-419&gl=AR&ceid=AR:es-419",
            "https://news.google.com/rss/search?q=site:tycsports.com&hl=es-419&gl=AR&ceid=AR:es-419",
        ],
        "dominios": ("tycsports.com",),
    },
    "ESPN": {
        "archivo": "rss_espn.xml",
        "fuente_nombre": "ESPN",
        "urls": [
            "https://news.google.com/rss/search?q=site:espn.com.ar+futbol&hl=es-419&gl=AR&ceid=AR:es-419",
            "https://news.google.com/rss/search?q=site:espn.com+deportes&hl=es-419&gl=AR&ceid=AR:es-419",
        ],
        "dominios": ("espn.com.ar", "espn.com"),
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


def resolver_url_limpia(url: str, dominios: tuple[str, ...]) -> str | None:
    if not url:
        return None
    url = url.strip()

    if not es_url_google_news(url):
        return url if es_dominio_permitido(url, dominios) else None

    # Intento 1: extraer URL embebida si viene en query o fragmento
    match_http = re.search(r"https?%3A%2F%2F[^\s&\"'<>]+", url)
    if match_http:
        candidata = unquote(match_http.group(0))
        if es_dominio_permitido(candidata, dominios):
            return candidata

    # Intento 2: seguir redirecciones HTTP
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SEG, allow_redirects=True)
        final_url = (resp.url or "").strip()
        if final_url and es_dominio_permitido(final_url, dominios):
            return final_url

        # Intento 3: buscar enlace canónico o meta refresh en el HTML devuelto
        if resp.text:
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


def extraer_texto_nota(url: str) -> list[str]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SEG)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "iframe", "svg", "nav", "footer", "aside"]):
            tag.decompose()
        parrafos = []
        for p in soup.find_all("p"):
            txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
            if len(txt) >= 55:
                parrafos.append(txt)
        return parrafos[:10]
    except Exception:
        return []


def extraer_imagen_nota(url: str) -> str | None:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SEG)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for attr_name, attr_val in (("property", "og:image"), ("name", "twitter:image")):
            meta = soup.find("meta", attrs={attr_name: attr_val})
            if meta and meta.get("content", "").startswith("http"):
                return meta["content"].strip()
    except Exception:
        pass
    return None


def reescribir_con_gemini(titulo: str, parrafos: list[str], fuente_nombre: str) -> str | None:
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key or not parrafos:
        return None

    # Usa gemini_helper.py si existe en el repo; si no, llama directo a gemini-2.5-flash
    prompt = (
        f"Reescribí en español rioplatense neutral, claro y directo esta noticia deportiva de {fuente_nombre} "
        f"en 2 o 3 párrafos breves (sin inventar datos ni poner HTML):\n"
        f"Título: {titulo}\n"
        f"Texto base: {' '.join(parrafos[:6])}"
    )

    try:
        from gemini_helper import generar_texto_gemini  # type: ignore

        return generar_texto_gemini(prompt, api_key=api_key)
    except Exception:
        pass

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 600},
    }
    for espera in (2, 6):
        try:
            resp = requests.post(url, json=payload, timeout=35)
            if resp.status_code == 200:
                data = resp.json()
                partes = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [])
                )
                texto = "".join(p.get("text", "") for p in partes if isinstance(p, dict)).strip()
                time.sleep(1.0)
                return texto or None
            if resp.status_code in (429, 500, 503):
                time.sleep(espera)
                continue
            return None
        except Exception:
            time.sleep(espera)
    return None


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


def escribir_rss(archivo: str, titulo_canal: str, fuente_nombre: str, notas: list[dict]) -> None:
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = titulo_canal
    ET.SubElement(channel, "link").text = "https://solfm.ar"
    ET.SubElement(channel, "description").text = f"Noticias deportivas de {fuente_nombre} para Sol FM 104.9."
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
        cuerpo = n["resumen"]
        if n.get("img_url"):
            ET.SubElement(item, "enclosure", {"url": n["img_url"], "type": "image/jpeg", "length": "100000"})
            cuerpo = f'<p><img src="{n["img_url"]}" alt="{n["titulo"]}" /></p><p>{cuerpo}</p>'
        else:
            cuerpo = f"<p>{cuerpo}</p>"
        ET.SubElement(item, "description").text = f"{n['resumen']} — Fuente: {fuente_nombre}"
        ET.SubElement(item, "content").text = cuerpo

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ", level=0)
    with open(archivo, "wb") as f:
        f.write(ET.tostring(rss, encoding="utf-8", xml_declaration=True))
    print(f"Archivo {archivo} generado con {len(notas)} noticias de {fuente_nombre}.")


def procesar_medio(clave: str, cfg: dict) -> None:
    archivo = cfg["archivo"]
    fuente_nombre = cfg["fuente_nombre"]
    dominios = cfg["dominios"]

    entradas_vistas = set()
    notas_listas = []

    for feed_url in cfg["urls"]:
        print(f"Leyendo feed deportivo de {fuente_nombre}: {feed_url}")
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
                print(f" -> Omitida ({fuente_nombre}): no se pudo resolver URL limpia desde {link_crudo[:75]}...")
                continue

            if link_limpio in entradas_vistas:
                continue
            entradas_vistas.add(link_limpio)

            parrafos = extraer_texto_nota(link_limpio)
            resumen = reescribir_con_gemini(titulo, parrafos, fuente_nombre)
            if not resumen:
                resumen = " ".join(parrafos[:2]) if parrafos else titulo

            slug = hashlib.md5(link_limpio.encode("utf-8")).hexdigest()[:12]
            img_origen = extraer_imagen_nota(link_limpio)
            img_publica = descargar_imagen_local(img_origen or "", clave, slug)

            notas_listas.append(
                {
                    "titulo": titulo,
                    "link": link_limpio,
                    "guid": f"solfm-{clave.lower()}-{slug}",
                    "resumen": resumen,
                    "img_url": img_publica,
                }
            )
            print(f"[{len(notas_listas)}/{MAX_NOTAS_POR_MEDIO}] ({fuente_nombre}) OK -> {titulo}")

        if len(notas_listas) >= MAX_NOTAS_POR_MEDIO:
            break

    if not notas_listas:
        # Si no hubo notas limpias, escribimos un XML vacío válido (evita dejar enlaces rotos congelados)
        escribir_rss(archivo, f"Sol FM 104.9 - {fuente_nombre}", fuente_nombre, [])
        print(f"[Aviso] Sin notas limpias para {fuente_nombre}. Se publicó {archivo} limpio (0 ítems).")
        return

    escribir_rss(archivo, f"Sol FM 104.9 - {fuente_nombre}", fuente_nombre, notas_listas)


def main() -> None:
    for clave, cfg in FUENTES_DEPORTES.items():
        procesar_medio(clave, cfg)


if __name__ == "__main__":
    main()
