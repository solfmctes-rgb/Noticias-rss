import os
import time
import requests

MODELO_POR_DEFECTO = os.getenv("GEMINI_MODEL", "gemini-3.5-lite").strip() or "gemini-3.5-lite"
ENDPOINT_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


def generar_texto_gemini(
    prompt: str,
    api_key: str | None = None,
    modelo: str | None = None,
) -> str | None:
    key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
    if not key:
        return None

    model_id = (modelo or MODELO_POR_DEFECTO).strip()
    url = f"{ENDPOINT_BASE}/{model_id}:generateContent?key={key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.35, "maxOutputTokens": 1200},
    }

    esperas = [2, 6, 15]
    for intento, espera in enumerate(esperas, start=1):
        try:
            resp = requests.post(url, json=payload, timeout=40)
            if resp.status_code == 200:
                data = resp.json()
                partes = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [])
                )
                texto = "".join(
                    p.get("text", "") for p in partes if isinstance(p, dict)
                ).strip()
                time.sleep(1.0)
                return texto or None

            if resp.status_code in (429, 500, 502, 503, 504):
                print(f"[Gemini {model_id}] HTTP {resp.status_code} (reintento {intento}/{len(esperas)})")
                time.sleep(espera)
                continue

            print(f"[Gemini {model_id}] HTTP {resp.status_code}: {resp.text[:180]}")
            return None
        except requests.RequestException as exc:
            print(f"[Gemini {model_id}] Error de red (reintento {intento}/{len(esperas)}): {exc}")
            time.sleep(espera)

    return None
