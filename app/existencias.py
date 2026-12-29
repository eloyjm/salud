"""Existencias de la despensa: cuánto queda de cada producto y cuándo se acaba. Lo que hay que comprar y cuándo, en
app/compra.py (docs/rediseno-compra.md).

- Se guardan en gramos (o ml); `unidad` (envase, ud, g, ml) es cómo se enseñan y se mandan. Sin elegirla, lo que se
  compra en un envase de peso fijo (paquete de 225 g, bolsa de 200 g, brick de 1 l) va en envases (`envase_palabra`:
  «paquete»); lo que se cuenta (yogures, plátanos, panes), en unidades, salvo lonchas y rebanadas; el resto, en g o ml.
- Se gastan solas: lo que usa el menú de la semana (o, si esa semana no tiene, la plantilla más reciente) más
  `consumo_extra_g` (el picoteo, por semana). Cada toma se descuenta a su hora y el extra según pasa el tiempo. El
  cálculo es perezoso: al leerlas o cambiarlas se descuenta lo transcurrido desde `ultima_actualizacion`.
- Del menú solo cuentan los ingredientes con `producto_id` y sin `comprar: false` (lo de fuera de casa no gasta).
- Cuándo se acaba cada cosa se mira toma a toma (`agotamientos`), no con la media.
- Estado (hasta que Jarvis deje de usarlo, encargo 53): sin existencias, «sin_datos»; a cero, «agotado»; con
  `AVISO_DIAS` o menos de la media de 7 días, «poco»; si no, «ok».
"""
import json
from datetime import date, datetime, time, timedelta

from .cantidades import DICE_ENVASE, contable, clave, es_liquido, gramos_en, gramos_ingrediente, gramos_unidad

HORAS = {"desayuno": 9, "media_manana": 11, "comida": 15, "merienda": 18, "cena": 22, "picoteo": 23}
VENTANA = 35   # días en que se mira, toma a toma, cuándo se acaba cada cosa (lo más lejos: el siguiente del Mas)
DIAS = 7       # la media de `consumo_diario` y `dias_restantes` (contrato viejo de Jarvis, se va con el encargo 53)
AVISO_DIAS = 3
URGENCIA = {"agotado": 0, "poco": 1, "ok": 2, "sin_datos": 3}


# --- unidades ----------------------------------------------------------------------------------------------------
def por_envase(p: dict) -> bool:
    """Se compra en un envase de peso fijo («paquete de 225 g», «brick de 1 l»; no «pack de 4»)."""
    return bool(p.get("envase_g") and p.get("envase") and gramos_en(p["envase"]))


def envase_palabra(p: dict) -> str | None:
    """«paquete» de «paquete de 225 g»; si el envase no lo dice («225 g»), «envase»."""
    if not por_envase(p):
        return None
    m = DICE_ENVASE.search(clave(p["envase"]))
    return m[1] if m else "envase"


def unidad_de(p: dict) -> str:
    if p["unidad"] and (p["unidad"] != "ud" or gramos_unidad(p)) and (p["unidad"] != "envase" or por_envase(p)):
        return p["unidad"]
    if por_envase(p):
        return "envase"
    cont = contable(p)
    if cont and not clave(cont[1]).startswith(("loncha", "rebanada")):
        return "ud"
    return "ml" if es_liquido(p) else "g"


def factor_de(p: dict, unidad: str) -> float:
    """Gramos que hay en una `unidad` (g, ml, ud o envase) del producto."""
    return gramos_unidad(p) if unidad == "ud" else p["envase_g"] if unidad == "envase" else 1


def factor(p: dict) -> float:
    """Gramos que hay en una unidad del producto (la suya)."""
    return factor_de(p, unidad_de(p))


def en_unidad(p: dict, gramos: float | None, unidad: str | None = None) -> float | None:
    unidad = unidad or unidad_de(p)
    return None if gramos is None else round(gramos / factor_de(p, unidad), 2 if unidad in ("ud", "envase") else 1)


# --- consumo -----------------------------------------------------------------------------------------------------
def _menus(c) -> tuple[dict[str, list], list | None]:
    """Los menús por semana (su lunes) y la plantilla más reciente (None si no hay)."""
    por_semana, plantilla = {}, None
    for f in c.execute("SELECT semana, dias FROM menus ORDER BY id"):
        if f["semana"]:
            por_semana.setdefault(f["semana"], json.loads(f["dias"]))   # el primero, como en la pantalla del menú
        else:
            plantilla = json.loads(f["dias"])
    return por_semana, plantilla


def lunes(dia: date) -> date:
    return dia - timedelta(days=dia.weekday())


def hay_plantilla(c) -> bool:
    return _menus(c)[1] is not None


def dias_sin_menu(c, desde: datetime, hasta: datetime) -> list[date]:
    """Los días de (desde, hasta] cuya semana no tiene menú: van con la plantilla (`estimado`)."""
    por_semana, _ = _menus(c)
    dias = (desde.date() + timedelta(days=n) for n in range(1, (hasta.date() - desde.date()).days + 1))
    return [d for d in dias if lunes(d).isoformat() not in por_semana]


def tomas_del_menu(c, desde: datetime, hasta: datetime,
                   productos: dict[int, dict]) -> list[tuple[datetime, dict[int, float], bool]]:
    """Las tomas del menú de después de `desde` y hasta `hasta`, por hora: cuándo, cuántos gramos gasta de cada
    producto y si son de la plantilla (la semana no tiene menú: estimado)."""
    platos = {f["id"]: json.loads(f["ingredientes"]) for f in c.execute("SELECT id, ingredientes FROM platos")}
    por_semana, plantilla = _menus(c)
    tomas = []
    for n in range((hasta.date() - desde.date()).days + 1):
        dia: date = desde.date() + timedelta(days=n)
        semana = por_semana.get(lunes(dia).isoformat())
        menu = semana if semana is not None else plantilla or []
        for t in menu[dia.weekday()] if dia.weekday() < len(menu) else []:
            cuando = datetime.combine(dia, time(HORAS[t["momento"]]))
            if not desde < cuando <= hasta:
                continue
            gasta: dict[int, float] = {}
            for ing in platos.get(t.get("plato_id"), []):
                p = productos.get(ing.get("producto_id"))
                if p and ing.get("comprar") is not False:
                    gasta[p["id"]] = gasta.get(p["id"], 0) + (gramos_ingrediente(ing, p) or 0) * t.get("raciones", 1)
            tomas.append((cuando, gasta, semana is None))
    return sorted(tomas, key=lambda x: x[0])


def uso_del_menu(c, desde: datetime, hasta: datetime, productos: dict[int, dict],
                 estimados: set[int] | None = None) -> dict[int, float]:
    """Gramos de cada producto que el menú gasta en las tomas de después de `desde` y hasta `hasta`. En `estimados`
    (si se pasa) apunta los productos que gastan algo en días de plantilla."""
    uso: dict[int, float] = {}
    for _, gasta, plantilla in tomas_del_menu(c, desde, hasta, productos):
        for i, g in gasta.items():
            uso[i] = uso.get(i, 0) + g
            if plantilla and g and estimados is not None:
                estimados.add(i)
    return uso


def gasto(p: dict, uso: dict[int, float], dias: float) -> float:
    """Lo que gasta el producto: lo del menú (`uso`) más su extra en esos días."""
    return uso.get(p["id"], 0) + p["consumo_extra_g"] / 7 * dias


def agotamientos(c, ahora: datetime, productos: dict[int, dict]) -> dict[int, datetime | None]:
    """Cuándo se acaba cada producto, toma a toma: el menú de cada día (o la plantilla) a su hora y el consumo extra
    según pasa el tiempo. Es la hora de la primera toma que ya no se cubre (o en la que el extra deja de tener), None
    si no se acaba en `VENTANA` días o no hay existencias."""
    fin = ahora + timedelta(days=VENTANA)
    tomas = [*tomas_del_menu(c, ahora, fin, productos), (fin, {}, False)]
    agota: dict[int, datetime | None] = {}
    for p in productos.values():
        quedan, desde, agota[p["id"]] = p["existencias_g"], ahora, None
        if quedan is None:
            continue
        extra = p["consumo_extra_g"] / 7   # gramos al día
        for cuando, gasta, _ in tomas:
            dias = (cuando - desde) / timedelta(days=1)
            if extra and quedan - extra * dias < -.5:
                agota[p["id"]] = desde + timedelta(days=max(0, quedan) / extra)
                break
            quedan, desde = quedan - extra * dias, cuando
            g = gasta.get(p["id"], 0)
            if g and quedan - g < -.5:   # medio gramo: lo que se pierde redondeando
                agota[p["id"]] = cuando
                break
            quedan -= g
    return agota


def poner_al_dia(c, ahora: datetime) -> dict[int, dict]:
    """Descuenta lo gastado desde la última vez y devuelve los productos. Abre la transacción de escritura, para que
    dos peticiones a la vez no se pisen: quien llama hace el commit."""
    c.execute("BEGIN IMMEDIATE")
    productos = {f["id"]: dict(f) for f in c.execute("SELECT * FROM productos ORDER BY nombre")}
    usos: dict[str, dict] = {}
    for p in productos.values():
        if p["existencias_g"] is None:
            continue
        ultima = p["ultima_actualizacion"]
        desde = datetime.fromisoformat(ultima)
        if desde >= ahora:
            continue
        if ultima not in usos:
            usos[ultima] = uso_del_menu(c, desde, ahora, productos)
        p["existencias_g"] = max(0, p["existencias_g"] - gasto(p, usos[ultima], (ahora - desde) / timedelta(days=1)))
        p["ultima_actualizacion"] = ahora.isoformat(timespec="seconds")
        c.execute("UPDATE productos SET existencias_g = ?, ultima_actualizacion = ? WHERE id = ?",
                  (p["existencias_g"], p["ultima_actualizacion"], p["id"]))
    return productos


# --- vista -------------------------------------------------------------------------------------------------------
def alternativos(p: dict) -> list[str]:
    """Los otros súper donde se puede comprar, además del suyo (`supermercado`, el preferido)."""
    return [s for s in json.loads(p.get("alternativos") or "[]") if s != p["supermercado"]]


def vista(p: dict, gasto_semana: float, vida_util: int) -> dict:
    """El producto con sus existencias en su unidad y su estado."""
    diario, quedan = gasto_semana / DIAS, p["existencias_g"]
    dias = quedan / diario if diario and quedan is not None else None
    estado = ("sin_datos" if quedan is None else "agotado" if not en_unidad(p, quedan)   # 0, tal como se enseña
              else "poco" if dias is not None and dias <= AVISO_DIAS else "ok")
    return {**{k: v for k, v in p.items() if k not in ("existencias_g", "consumo_extra_g")},
            "alternativos": alternativos(p), "vida_util": vida_util, "no_se_compra": bool(p.get("no_se_compra")),
            "existencias": en_unidad(p, quedan), "unidad": unidad_de(p), "envase_palabra": envase_palabra(p),
            "existencias_g": None if quedan is None else round(quedan), "unidad_peso": "ml" if es_liquido(p) else "g",
            "consumo_extra_semanal": en_unidad(p, p["consumo_extra_g"]), "consumo_diario": en_unidad(p, diario),
            "dias_restantes": None if dias is None else round(dias, 1), "estado": estado}


def uso_semana(c, ahora: datetime, productos: dict[int, dict]) -> dict[int, float]:
    """Gramos que gasta cada producto en los próximos 7 días: menú y consumo extra."""
    uso = uso_del_menu(c, ahora, ahora + timedelta(days=DIAS), productos)
    return {i: gasto(p, uso, DIAS) for i, p in productos.items()}
