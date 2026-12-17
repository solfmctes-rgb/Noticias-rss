import base64
import html
import hashlib
import os
import random
import re
import time
import urllib.parse
from datetime import datetime, timezone
from email.utils import format_datetime
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
import feedparser
import requests

# =====================================
# CONFIGURACIÓN DE DEPORTES: UN XML POR MEDIO
# =====================================
FUENTES_DEPORTES = [
    {
        "nombre": "OLE",
        "urls": [
            "https://www.ole.com.ar/rss/ultimas-noticias/",
            "https://news.google.com/rss/search?q=site:ole.com.ar&hl=es-419&gl=AR&ceid=AR:es-419",
        ],
        "archivo": "rss_ole.xml",
        "prefijo_guid": "ole",
        "cantidad": 5,
    },
    {
        "nombre": "TYC SPORTS",
        "urls": [
            "https://www.tycsports.com/rss/futbol.xml",
            "https://www.tycsports.com/rss/ultimas-noticias.xml",
            "https://news.google.com/rss/search?q=site:tycsports.com+futbol&hl=es-419&gl=AR&ceid=AR:es-419",
        ],
        "archivo": "rss_tyc.xml",
        "prefijo_guid": "tyc",
        "cantidad": 5,
    },
    {
        "nombre": "ESPN",
        "urls": [
            "https://www.espn.com.ar/espn/rss/futbol/news",
            "https://www.espn.com.ar/espn/rss/news",
            "https://news.google.com/rss/search?q=site:espn.com.ar+futbol&hl=es-419&gl=AR&ceid=AR:es-419",
        ],
        "archivo": "rss_espn.xml",
        "prefijo_guid": "espn",
        "cantidad": 5,
    },
]

CARPETA_IMAGENES = "imagenes"
URL_BASE_IMAGENES = "https://solfmctes-rgb.github.io/Noticias-rss/imagenes"
CATEGORIA_FIJA = "Deportes"

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY", "").strip()
UNSPLASH_ACCESS_KEY = os.getenv("UNSPLASH_ACCESS_KEY", "").strip()

HEADERS_WEB = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "es-AR,es;q=0.9",
}

MODELOS_GEMINI_CANDIDATOS = [
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
    "gemini-flash-latest",
]

EXCLUIR_PALABRAS_MODELO = ("tts", "image", "audio", "embedding", "imagen", "veo")

_MODELOS_GEMINI_RESUELTOS = None

CONSULTAS_FUTBOL = [
    "football stadium night match",
    "soccer ball green pitch",
    "football players stadium grass",
    "stadium with soccer goal",
]

IMAGENES_RESPALDO = [
    "https://images.unsplash.com/photo-1579952363873-27f3bade9f55?w=1200&q=80",
    "https://images.unsplash.com/photo-1508098682722-e99c43a406b2?w=1200&q=80",
    "https://images.unsplash.com/photo-1522778119026-d647f0596c20?w=1200&q=80",
    "https://images.unsplash.com/photo-1431324155629-1a6deb1dec8d?w=1200&q=80",
]

FRASES_BASURA = [
    "suscribirse",
    "todos los derechos",
    "política de privacidad",
    "cookies",
    "inicia sesión",
    "seguí leyendo",
    "mira también",
    "te puede interesar",
    "descarga la app",
    "registrar",
    "más noticias",
]


def limpiar_texto(texto: str) -> str:
    if not texto:
        return ""
    limpio = BeautifulSoup(texto, "html.parser").get_text(" ", strip=True)
    limpio = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", limpio)
    return re.sub(r"\s+", " ", limpio).strip()


def limpiar_titulo(titulo: str, medio: str) -> str:
    titulo = limpiar_texto(titulo)
    if medio:
        medio_esc = re.escape(medio.strip())
        titulo = re.sub(rf"\s*[-–|]\s*{medio_esc}$", "", titulo, flags=re.IGNORECASE)
        titulo = re.sub(rf"\s+{medio_esc}$", "", titulo, flags=re.IGNORECASE)
    return titulo.strip()


def extraer_parrafos_html(html_crudo: str) -> list[str]:
    if not html_crudo:
        return []
    sopa = BeautifulSoup(html_crudo, "html.parser")
    parrafos = []
    for p in sopa.find_all("p"):
        txt = limpiar_texto(p.get_text(" "))
        if len(txt) >= 55 and not any(
