import glob
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from html import unescape

RUTA_RSS_OLE = "rss_ole.xml"
CARPETA_IMAGENES = "imagenes"
BASE_URL_IMAGENES = "https://solfmctes-rgb.github.io/Noticias-rss/imagenes"
MAX_CARACTERES_RESUMEN = 360

NS_MEDIA = "http://search.yahoo.com/mrss/"
NS_CONTENT = "http://purl.org/rss/1.0/modules/content/"

ET.register_namespace("media", NS_MEDIA)
ET.register_namespace("content", NS_CONTENT)


def limpiar_texto_resumen(texto_crudo: str) -> str:
    if not texto_crudo:
        return ""
    texto = unescape(texto_crudo)
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = re.sub(
        r"Ver nota original\s*:?\s*https?://\S+", "", texto, flags=re.IGNORECASE
    )
    texto = re.sub(r"https?://\S+", "", texto)
    texto = re.sub(r"\s+", " ", texto).strip()

    if len(texto) <= MAX_CARACTERES_RESUMEN:
        return texto

    cortado = texto[:MAX_CARACTERES_RESUMEN].rsplit(" ", 1)[0].strip()
    return f"{cortado}..."


def buscar_imagen_local_ole(guid_texto: str) -> str | None:
    if not os.path.isdir(CARPETA_IMAGENES):
        return None

    limpio = re.sub(r"^ole-", "", (guid_texto or "").strip())
    candidatos = []
    if limpio:
        candidatos.extend(
            sorted(glob.glob(os.path.join(CARPETA_IMAGENES, f"ole_{limpio[:16]}*.*")))
        )
        candidatos.extend(
            sorted(glob.glob(os.path.join(CARPETA_IMAGENES, f"*{limpio[:12]}*.*")))
        )

    for ruta in candidatos:
        if os.path.isfile(ruta) and os.path.getsize(ruta) > 0:
            nombre = os.path.basename(ruta)
            return f"{BASE_URL_IMAGENES}/{nombre}"
    return None


def asegurar_imagenes_item(item: ET.Element) -> None:
    enclosure = item.find("enclosure")
    media_content = item.find(f"{{{NS_MEDIA}}}content")

    url_img = ""
    if enclosure is not None and enclosure.get("url"):
        url_img = enclosure.get("url").strip()
    elif media_content is not None and media_content.get("url"):
        url_img = media_content.get("url").strip()

    if not url_img:
        guid_txt = (item.findtext("guid") or "").strip()
        local_url = buscar_imagen_local_ole(guid_txt)
        if local_url:
            url_img = local_url

    if not url_img:
        return

    if enclosure is None:
        enclosure = ET.SubElement(item, "enclosure")
    enclosure.set("url", url_img)
    if not enclosure.get("type"):
        enclosure.set("type", "image/jpeg")
    if not enclosure.get("length"):
        enclosure.set("length", "0")

    if media_content is None:
        media_content = ET.SubElement(item, f"{{{NS_MEDIA}}}content")
    media_content.set("url", url_img)
    media_content.set("medium", "image")
    if not media_content.get("type"):
        media_content.set("type", "image/jpeg")


def corregir_rss_ole(ruta_xml: str = RUTA_RSS_OLE) -> bool:
    if not os.path.exists(ruta_xml):
        print(f"[SKIP] No existe {ruta_xml}.")
        return False

    try:
        tree = ET.parse(ruta_xml)
        root = tree.getroot()
        channel = root.find("channel")
        if channel is None:
            print("[SKIP] XML sin <channel>.")
            return False

        items = channel.findall("item")
        if not items:
            print(f"[SKIP] {ruta_xml} no tiene <item>; se conserva el archivo.")
            return False

        # Mantener versión y namespaces (sin root.attrib.clear())
        root.set("version", "2.0")
        root.set("xmlns:media", NS_MEDIA)
        root.set("xmlns:content", NS_CONTENT)

        title_el = channel.find("title")
        if title_el is None:
            title_el = ET.SubElement(channel, "title")
            title_el.text = "Deportes - Olé | Sol FM 104.9"

        if channel.find("category") is None:
            cat_ch = ET.SubElement(channel, "category")
            cat_ch.text = "Deportes"

        last_build = channel.find("lastBuildDate")
        if last_build is None:
            last_build = ET.SubElement(channel, "lastBuildDate")
        last_build.text = format_datetime(datetime.now(timezone.utc))

        for item in items:
            # Asegurar categoría Deportes sin borrar <content:encoded> ni imágenes
            cats = [(c.text or "").strip() for c in item.findall("category")]
            if "Deportes" not in cats:
                cat_item = ET.SubElement(item, "category")
                cat_item.text = "Deportes"

            desc_el = item.find("description")
            if desc_el is None:
                desc_el = ET.SubElement(item, "description")
            desc_el.text = limpiar_texto_resumen(desc_el.text or "")

            link_txt = (item.findtext("link") or "").strip()
            source_el = item.find("source")
            if source_el is None and link_txt:
                source_el = ET.SubElement(item, "source", {"url": link_txt})
                source_el.text = "Olé"

            asegurar_imagenes_item(item)

        ET.indent(tree, space="  ")
        tree.write(ruta_xml, encoding="utf-8", xml_declaration=True)
        return True
    except Exception as exc:
        print(f"[ERROR] {ruta_xml}: {exc}")
        return False


if __name__ == "__main__":
    ok = corregir_rss_ole(RUTA_RSS_OLE)
    print("OK" if ok else "SIN CAMBIOS")
