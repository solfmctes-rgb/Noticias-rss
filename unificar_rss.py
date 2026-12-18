import copy
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
import xml.etree.ElementTree as ET

ARCHIVO_SALIDA = "rss_general.xml"
MAX_NOTICIAS_TOTAL = 10
ARCHIVO_BASE = "rss_policiales.xml"

OTROS_FEEDS_LOCALES = [
    "rss_politica.xml",
    "rss_ole.xml",
    "rss_tyc.xml",
    "rss_espn.xml",
    "rss_infobae.xml",
    "rss_clarin_espectaculos.xml",
    "rss_clarin_tecnologia.xml",
]

ET.register_namespace("media", "http://search.yahoo.com/mrss/")
ET.register_namespace("content", "http://purl.org/rss/1.0/modules/content/")


def parsear_fecha(fecha_str: str) -> datetime:
    if fecha_str:
        try:
            dt = parsedate_to_datetime(fecha_str)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            pass
    return datetime.now(timezone.utc)


def construir_rss_unificado():
    try:
        tree_base = ET.parse(ARCHIVO_BASE)
        root_base = tree_base.getroot()
        channel_base = root_base.find("./channel")
        if channel_base is None:
            print(f"[Aviso] No se encontró <channel> en {ARCHIVO_BASE}.")
            return
    except Exception as e:
        print(f"[Error abriendo base {ARCHIVO_BASE}] {e}")
        return

    candidatos = []
    for ruta in [ARCHIVO_BASE] + OTROS_FEEDS_LOCALES:
        try:
            t = ET.parse(ruta)
            r = t.getroot()
            for item in r.findall("./channel/item"):
                enlace = (item.findtext("link") or "").strip()
                titulo = (item.findtext("title") or "").strip()
                if not enlace or not titulo:
                    continue
                dt_pub = parsear_fecha((item.findtext("pubDate") or "").strip())
                candidatos.append((dt_pub, enlace.lower(), copy.deepcopy(item)))
        except FileNotFoundError:
            continue
        except Exception as e:
            print(f"[Aviso leyendo {ruta}] {e}")

    if not candidatos:
        print("[Aviso] No hay ítems para unificar.")
        return

    # Quitar ítems viejos del canal base y reemplazar por los unificados ordenados
    for viejo in list(channel_base.findall("item")):
        channel_base.remove(viejo)

    last_build = channel_base.find("lastBuildDate")
    if last_build is not None:
        last_build.text = format_datetime(datetime.now(timezone.utc))

    vistos = set()
    ordenados = sorted(candidatos, key=lambda x: x[0], reverse=True)
    agregados = 0

    for _, clave_link, nodo_item in ordenados:
        if clave_link in vistos:
            continue
        vistos.add(clave_link)
        channel_base.append(nodo_item)
        agregados += 1
        if agregados >= MAX_NOTICIAS_TOTAL:
            break

    ET.indent(tree_base, space="  ", level=0)
    tree_base.write(ARCHIVO_SALIDA, encoding="utf-8", xml_declaration=True)
    print(f"Archivo {ARCHIVO_SALIDA} generado con {agregados} noticias sobre base {ARCHIVO_BASE}.")


if __name__ == "__main__":
    construir_rss_unificado()
