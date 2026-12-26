import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from xml.sax.saxutils import escape

import requests
from bs4 import BeautifulSoup

# ================= CONFIGURACIÓN =================
SITEMAP_URL = "https://www.tycsports.com/sitemap_news_48hs.xml"
ARCHIVO_SALIDA = "rss_tyc.xml"
MAX_NOTICIAS = 10
MINIMO_ITEMS_VALIDOS = 1

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = "gemini-2.5-flash"  # Podés cambiarlo si usás otro modelo

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-AR,es;q=0.9",
}


# ================= FUNCIONES =================
def leer_sitemap_tyc(url, limite=MAX_NOTICIAS):
    """Lee sitemap_news_48hs.xml y devuelve una lista de dicts con titulo, link y fecha."""
    noticias = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)

        # Namespaces estándar de sitemaps de Google News
        ns = {
            "sm": "http://www.sitemaps.org/schemas/sitemap/0.9",
            "news": "http://www.google.com/schemas/sitemap-news/0.9",
        }

        for url_el in root.findall("sm:url", ns):
            loc_el = url_el.find("sm:loc", ns)
            title_el = url_el.find("news:news/news:title", ns)
            date_el = url_el.find("news:news/news:publication_date", ns)

            if loc_el is None or not loc_el.text:
                continue

            link = loc_el.text.strip()
            titulo = title_el.text.strip() if (title_el is not None and title_el.text) else ""
            fecha_raw = date_el.text.strip() if (date_el is not None and date_el.text) else ""

            if not titulo:
                continue

            noticias.append(
                {
                    "titulo": titulo,
                    "link": link,
                    "fecha": formatear_fecha_rss(fecha_raw),
                }
            )

            if len(noticias) >= limite:
                break

        print(f"[INFO] Sitemap leído: {len(noticias)} noticia(s) encontrada(s).")
        return noticias
    except Exception as e:
        print(f"[ERROR] No se pudo leer el sitemap de TyC Sports: {e}")
        return []


def formatear_fecha_rss(fecha_iso):
    """Convierte fecha ISO a RFC 2822 para RSS. Si falla, usa la hora actual."""
    if fecha_iso:
        try:
            dt = datetime.fromisoformat(fecha_iso.replace("Z", "+00:00"))
            return format_datetime(dt)
        except Exception:
            pass
    return format_datetime(datetime.now(timezone.utc))


def extraer_cuerpo_e_imagen(url):
    """Entra a la nota de TyC Sports y extrae texto principal e imagen destacada (og:image)."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        # Imagen destacada
        imagen = ""
        og_img = soup.find("meta", property="og:image")
        if og_img and og_img.get("content"):
            imagen = og_img["content"].strip()

        # Párrafos del cuerpo
        contenedor = soup.find("article") or soup
        parrafos = []
        for p in contenedor.find_all("p"):
            texto = p.get_text(" ", strip=True)
            if len(texto) > 55 and not texto.lower().startswith("mirá también"):
                parrafos.append(texto)

        texto_completo = "\n\n".join(parrafos[:10])
        return texto_completo, imagen
    except Exception as e:
        print(f"[WARN] Error extrayendo {url}: {e}")
        return "", ""


def reescribir_con_gemini(titulo, texto_nota):
    """Reescribe la nota con Gemini en tono amigable (150-180 palabras). Si falla, usa fallback."""
    if not GEMINI_API_KEY or not texto_nota:
        return texto_nota[:900].strip()

    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
    )

    prompt = (
        "Actuá como redactor de un portal de noticias argentino (solfm.ar). "
        "Reescribí la siguiente noticia deportiva con tus propias palabras en un tono "
        "claro, cercano y periodístico. Extensión objetivo: entre 150 y 180 palabras, "
        "en 2 o 3 párrafos cortos. No inventes datos, no incluyas títulos ni enlaces, "
        "ni agregues la línea de fuente al final.\n\n"
        f"TÍTULO: {titulo}\n"
        f"TEXTO ORIGINAL:\n{texto_nota}"
    )

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4},
    }

    try:
        resp = requests.post(endpoint, json=payload, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        texto = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
            .strip()
        )
        # Limpia posibles asteriscos de Markdown
        texto = re.sub(r"\*+", "", texto)
        return texto if texto else texto_nota[:900].strip()
    except Exception as e:
        print(f"[WARN] Falló Gemini API ({e}). Se usa extracto directo.")
        return texto_nota[:900].strip()


def construir_rss(items):
    """Genera el string XML completo en formato RSS 2.0."""
    ahora = format_datetime(datetime.now(timezone.utc))
    partes = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0">',
        "  <channel>",
        "    <title>Deportes - TyC Sports | Sol FM 104.9</title>",
        "    <link>https://solfm.ar</link>",
        "    <description>Últimas noticias deportivas de TyC Sports adaptadas para solfm.ar</description>",
        "    <language>es-AR</language>",
        f"    <lastBuildDate>{ahora}</lastBuildDate>",
    ]

    for item in items:
        titulo_xml = escape(item["titulo"])
        link_xml = escape(item["link"])
        fecha_xml = escape(item["fecha"])

        # Arma HTML limpio dentro de CDATA sin enlaces crudos debajo de la fuente
        bloque_html = ""
        if item["imagen"]:
            bloque_html += f'<p><img src="{escape(item["imagen"])}" alt="{titulo_xml}" /></p>'

        for parrafo in item["resumen"].split("\n"):
            p = parrafo.strip()
            if p:
                bloque_html += f"<p>{escape(p)}</p>"

        bloque_html += "<p><em>Fuente: TYC SPORTS</em></p>"

        partes.extend(
            [
                "    <item>",
                f"      <title>{titulo_xml}</title>",
                f"      <link>{link_xml}</link>",
                f"      <guid isPermaLink=\"true\">{link_xml}</guid>",
                f"      <pubDate>{fecha_xml}</pubDate>",
                f"      <description><![CDATA[{bloque_html}]]></description>",
                "    </item>",
            ]
        )

    partes.extend(["  </channel>", "</rss>"])
    return "\n".join(partes)


def guardar_xml_seguro(ruta_archivo, contenido_xml, minimo_items=MINIMO_ITEMS_VALIDOS):
    """Valida el XML y lo escribe de forma atómica para no pisar un archivo válido."""
    if not contenido_xml or not contenido_xml.strip():
        print(f"[SKIP] {ruta_archivo}: contenido vacío, se conserva el archivo anterior.")
        return False

    try:
        root = ET.fromstring(contenido_xml.encode("utf-8"))
        items = root.findall(".//item")
        if len(items) < minimo_items:
            print(f"[SKIP] {ruta_archivo}: solo {len(items)} ítem(s), se conserva el anterior.")
            return False
    except ET.ParseError as e:
        print(f"[SKIP] {ruta_archivo}: XML inválido ({e}), no se sobrescribe.")
        return False

    tmp_path = f"{ruta_archivo}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(contenido_xml)

    os.replace(tmp_path, ruta_archivo)
    print(f"[OK] {ruta_archivo} actualizado con {len(items)} noticia(s).")
    return True


# ================= EJECUCIÓN PRINCIPAL =================
def main():
    noticias = leer_sitemap_tyc(SITEMAP_URL, limite=MAX_NOTICIAS)
    if not noticias:
        print("[SKIP] No se obtuvieron noticias de TyC Sports. Se mantiene el XML previo.")
        return

    items_procesados = []
    for n in noticias:
        texto, imagen = extraer_cuerpo_e_imagen(n["link"])
        if not texto:
            continue

        resumen = reescribir_con_gemini(n["titulo"], texto)
        items_procesados.append(
            {
                "titulo": n["titulo"],
                "link": n["link"],
                "fecha": n["fecha"],
                "imagen": imagen,
                "resumen": resumen,
            }
        )
        time.sleep(1.5)  # Pausa breve para no saturar TyC ni Gemini

    if not items_procesados:
        print("[SKIP] Ninguna nota pudo procesarse. Se conserva el XML previo.")
        return

    xml_final = construir_rss(items_procesados)
    guardar_xml_seguro(ARCHIVO_SALIDA, xml_final)


if __name__ == "__main__":
    main()
