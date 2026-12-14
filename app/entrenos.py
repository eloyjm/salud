"""Entrenos: las sesiones de openGym (el registro del Apple Watch), leídas con un token de solo lectura.

openGym es el dueño de los entrenos; salud solo los lee (GET /api/token/data con un token «Workouts: See» que Eloy
crea en openGym → Ajustes → Integraciones → API tokens, en ~/.config/salud/salud.env como SALUD_OPENGYM_TOKEN). Con
ellos, los días de entreno son los reales (no los planeados del perfil) y la pestaña Entreno enseña cada sesión,
sus series y el volumen por músculo. Los nombres de los ejercicios salen del catálogo de openGym instalado
(~/opengym/catalogue), en español.
"""
import json
import os
import time
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

import httpx

URL = os.environ.get("SALUD_OPENGYM_URL", "http://127.0.0.1:8500")
TOKEN = os.environ.get("SALUD_OPENGYM_TOKEN", "")
CATALOGO = Path(os.environ.get("SALUD_OPENGYM_CATALOGO", Path.home() / "opengym" / "catalogue"))
CACHE_S = 60
TRANSPORTE = None   # los tests ponen aquí un httpx.MockTransport
MUSCULOS = {"pectorals": "pecho", "lats": "dorsales", "upper back": "espalda alta", "traps": "trapecios",
            "delts": "hombros", "front delts": "hombro frontal", "side delts": "hombro lateral",
            "rear delts": "hombro posterior", "obliques": "oblicuos", "shins": "tibiales", "hip flexors": "flexores de cadera",
            "biceps": "bíceps", "triceps": "tríceps", "forearms": "antebrazos",
            "quads": "cuádriceps", "hamstrings": "isquios", "glutes": "glúteos", "calves": "gemelos",
            "abs": "abdominales", "abductors": "abductores", "adductors": "aductores", "spine": "lumbares",
            "serratus anterior": "serrato", "levator scapulae": "cuello", "cardiovascular system": "cardio"}

_cache: dict = {"t": 0.0, "estado": None, "error": None}


@lru_cache(maxsize=1)
def _nombres_es() -> dict:
    try:
        return {k: v.get("name") for k, v in json.loads((CATALOGO / "i18n" / "es.json").read_text()).items()}
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=4096)
def _ejercicio(id_: str) -> tuple[str, str | None]:
    """(nombre en español, músculo principal) de un ejercicio del catálogo."""
    nombre, musculo = _nombres_es().get(id_), None
    try:
        datos = json.loads((CATALOGO / "exercises" / f"{id_}.json").read_text())
        nombre = nombre or datos.get("name")
        musculo = MUSCULOS.get(datos.get("target"), datos.get("target"))
    except (OSError, ValueError):
        pass
    return (nombre or id_), musculo


def conectado() -> bool:
    return bool(TOKEN)


def estado() -> dict | None:
    """El documento de openGym que deja ver el token (con caché de CACHE_S). None si no hay token o no responde."""
    if not TOKEN:
        return None
    if time.monotonic() - _cache["t"] < CACHE_S:
        return _cache["estado"]
    try:
        with httpx.Client(base_url=URL, timeout=10, transport=TRANSPORTE,
                          headers={"Authorization": f"Bearer {TOKEN}"}) as c:
            r = c.get("/api/token/data")
        r.raise_for_status()
        datos = r.json()
        _cache.update(estado=datos.get("state", datos) if isinstance(datos, dict) else None, error=None)
    except (httpx.HTTPError, ValueError) as e:
        _cache.update(estado=None, error=f"{type(e).__name__}: {e}"[:200])
    _cache["t"] = time.monotonic()
    return _cache["estado"]


def error() -> str | None:
    return _cache["error"]


def _hecha(s: dict) -> bool:
    if isinstance(s.get("sides"), dict):
        return any((s["sides"].get(l) or {}).get("done") for l in ("L", "R"))
    return bool(s.get("done"))


def _sesion(w: dict, custom: dict) -> dict:
    ejercicios, series_total = [], 0
    for e in w.get("entries") or []:
        nombre, musculo = (custom[e.get("id")], None) if e.get("id") in custom else _ejercicio(str(e.get("id")))
        series = [{"kg": s.get("w"), "reps": s.get("r")} for s in (e.get("sets") or [])
                  if _hecha(s) and not s.get("warmup") and s.get("type") != "warmup"]
        if series:
            ejercicios.append({"nombre": nombre, "musculo": musculo, "series": series})
            series_total += len(series)
    duracion = None
    if isinstance(w.get("start"), (int, float)) and isinstance(w.get("end"), (int, float)):
        duracion = round((w["end"] - w["start"]) / 60000)
    return {"id": w.get("id"), "fecha": w.get("d"), "nombre": w.get("name") or "Entreno", "duracion_min": duracion,
            "series": series_total, "volumen": round(w["vol"]) if isinstance(w.get("vol"), (int, float)) else None,
            "ejercicios": ejercicios}


def sesiones(desde: date, hasta: date) -> list[dict]:
    S = estado()
    if not S:
        return []
    custom = {c.get("id"): c.get("n") or c.get("name") for c in (S.get("customEx") or []) if isinstance(c, dict)}
    salida = [_sesion(w, custom) for w in (S.get("workouts") or [])
              if isinstance(w, dict) and w.get("d") and desde.isoformat() <= w["d"] <= hasta.isoformat()]
    return sorted(salida, key=lambda s: s["fecha"], reverse=True)


def dias_con_entreno() -> set[str] | None:
    """Las fechas con alguna sesión; None si openGym no está conectado (entonces mandan los días del perfil)."""
    S = estado()
    if S is None:
        return None
    return {w["d"] for w in (S.get("workouts") or []) if isinstance(w, dict) and w.get("d")}


def resumen(dias: int, hoy: date) -> dict:
    desde = hoy - timedelta(days=dias - 1)
    ses = sesiones(desde, hoy)
    semana = hoy - timedelta(days=6)
    por_musculo: dict[str, int] = {}
    for s in ses:
        if s["fecha"] >= semana.isoformat():
            for e in s["ejercicios"]:
                clave = e["musculo"] or "otros"
                por_musculo[clave] = por_musculo.get(clave, 0) + len(e["series"])
    return {"conectado": conectado(), "responde": estado() is not None, "error": error(),
            "sesiones": ses, "series_por_musculo_7d": dict(sorted(por_musculo.items(), key=lambda x: -x[1]))}
