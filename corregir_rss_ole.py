import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from html import unescape
from xml.sax.saxutils import escape

RUTA_RSS_OLE = "rss_ole.xml"
MAX_CARACTERES_RESUMEN = 360


def limpiar_texto_resumen(texto_crudo: str) -> str:
    if not texto_crudo:
        return ""
    # Decodifica entidades HTML y quita etiquetas
    texto = unescape(texto_crudo)
    texto = re.sub(r"<[^>]+>", " ", texto)
    # Quita cierres tipo "Ver nota original: https://..." y URLs sueltas
    texto = re.sub(r"Ver nota original\s*:?\s*https?://\S+", "", texto, flags=re.IGNORECASE)
    texto = re.sub(r"https?://\S+", "", texto)
    texto = re.sub(r"\s+", " ", texto).strip()

    if len(texto) <= MAX_CARACTERES_RESUMEN:
        return texto

    cortado = texto[:MAX_CARACTERES_RESUMEN].rsplit(" ", 1)[0].strip()
    return f"{cortado}..."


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
            print(f"[SKIP] {ruta_xml} no tiene <item>; se conserva el archivo actual.")
            return False

        # Título y categoría del canal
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

        # Limpia namespaces extra en <rss> para evitar xmlns duplicados
        root.attrib.clear()
        root.attrib["version"] = "2.0"

        ns_content = "{http://purl.org/rss/1.0/modules/content/}"

        for item in items:
            # Quitar <content:encoded> duplicado
            for el in list(item):
                if el.tag.endswith("encoded") or el.tag.startswith(ns_content):
                    item.remove(el)

            # Asegurar categoría Deportes en cada ítem
            cats = [(c.text or "").strip() for c in item.findall("category")]
            if "Deportes" not in cats:
                cat_item = ET.SubElement(item, "category")
                cat_item.text = "Deportes"

            # Limpiar y acortar <description>
            desc_el = item.find("description")
            if desc_el is None:
                desc_el = ET.SubElement(item, "description")
            resumen = limpiar_texto_resumen(desc_el.text or "")
            desc_el.text = resumen

            # Asegurar <source> limpio
            link_txt = (item.findtext("link") or "").strip()
            source_el = item.find("source")
            if source_el is None:
                source_el = ET.SubElement(item, "source")
            source_el.text = "Olé"
            if link_txt:
                source_el.attrib["url"] = link_txt

        tmp_path = f"{ruta_xml}.tmp"
        ET.indent(tree, space="  ", level=0)
        tree.write(tmp_path, encoding="utf-8", xml_declaration=True)

        # Re-valida que el XML resultante parsea bien
        ET.parse(tmp_path)
        os.replace(tmp_path, ruta_xml)
        print(f"[OK] {ruta_xml} corregido ({len(items)} ítems).")
        return True
    except Exception as e:
        print(f"[ERROR] No se pudo corregir {ruta_xml}: {e}")
        return False


if __name__ == "__main__":
    corregir_rss_ole()
