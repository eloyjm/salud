"""La compra en una sola cuenta (docs/rediseno-compra.md, encargo 52).

- **El viaje es un dato** (tabla `viajes`): cada súper con cadencia tiene su viaje pendiente con fecha. Al comprar algo
  allí se cierra (`hecho_en`) y se crea el siguiente a hoy + cadencia (Dia y Mercadona 7, Mas 14; perfil:
  `cadencia_compra`), al último día abierto. Nunca se mueve solo: lo mueve Eloy o Jarvis (`mover`). El cerrado hoy
  sigue siendo el viaje de su súper hasta que acaba el día (para no saltar al siguiente a mitad de la compra). Lo online
  (HSN, sin cadencia) no tiene viaje salvo que se apunte a mano o algo de allí rompa antes de hoy + envío + 14 días:
  entonces sale uno calculado, «pedir antes del …».
- **La lista se calcula** (`calcular`): por producto, su viaje V es el primero de sus súper (preferido + alternativos;
  «donde sea», los físicos; si empatan, el preferido) y lo que hay que tener es lo que gastan el menú (o la plantilla:
  `estimado`) y el picoteo (`consumo_extra_g`) desde ahora hasta la siguiente vez que se podrá comprar (el viaje
  siguiente de su súper, o antes si otro de los suyos va antes; como mucho V + su vida útil; lo perecedero, un día de
  margen; lo online, su envío), comprado a mediodía. Lo que falta, en envases. En la tabla `compra` solo queda lo
  apuntado a mano. Lo que se acaba antes de su viaje es una **rotura**: se avisa, no se mueve nada.
- **Lo comprado** suma a existencias y queda en `movimientos` (tipo compra, con su viaje).
- **Recuento**: la víspera, hasta `MAX_RECUENTO` productos del viaje cuya línea cambiaría en un envase si hubiera un
  30 % más o menos; cada respuesta es un movimiento `recuento` con lo que la app creía (`previsto_g`).
- **Picoteo**: si en dos recuentos seguidos el consumo real se desvía de lo previsto (≥ 20 % y ≥ 20 g) en el mismo
  sentido, se aplica solo: `consumo_extra_g` + la media de la desviación por semana, y la respuesta lo dice.
"""
import json
import math
from datetime import date, datetime, time, timedelta

from fastapi import HTTPException

from . import existencias as ex
from .cantidades import cuanto, gramos_comprados, gramos_unidad

ESQUEMA = """
CREATE TABLE IF NOT EXISTS viajes (id INTEGER PRIMARY KEY, supermercado TEXT NOT NULL, fecha TEXT NOT NULL,
    hecho_en TEXT);
CREATE TABLE IF NOT EXISTS movimientos (id INTEGER PRIMARY KEY, producto_id INTEGER NOT NULL, cuando TEXT NOT NULL,
    tipo TEXT NOT NULL, gramos REAL NOT NULL, previsto_g REAL, viaje_id INTEGER);
CREATE INDEX IF NOT EXISTS movimientos_producto ON movimientos (producto_id, cuando);
"""

FISICOS = ("Dia", "Mercadona", "Mas")   # a los que se va; lo «donde sea» se compra en cualquiera de ellos
CADENCIA = {"Dia": 7, "Mercadona": 7, "Mas": 14, "HSN": None}   # días entre viajes (perfil: cadencia_compra)
ENVIO = {"HSN": 3}   # los online: días de envío (perfil: envio_dias)
CICLO_ONLINE = 14    # lo que cubre un pedido online, y cuánto antes se mira si algo de allí rompe
HORA_COMPRA = 12     # se compra a mediodía
# Días que aguanta un producto comprado, si no tiene los suyos (`vida_util_dias`); por debajo de PERECEDERO lleva un
# día de margen
VIDA_UTIL = {"fruta_verdura": 7, "lacteos": 7, "proteina": 7, "otros": 7, "cereales": 60, "salsas": 180,
             "snacks": 90, "bebidas": 90}
PERECEDERO = 30
CERRADO = {"01-01", "01-06", "05-01", "08-15", "10-12", "11-01", "12-06", "12-08", "12-25"}   # festivos nacionales
CIERRA_ANTES = {"12-24", "12-31"}
DIAS_SEMANA = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
MAX_RECUENTO = 8
DUDA = .3            # el recuento mira si la línea cambiaría con un 30 % más o menos de lo que se cree que hay
DERIVA, DERIVA_MIN_G = .2, 20


# --- súper y fechas ----------------------------------------------------------------------------------------------
def supers_de(p: dict) -> list[str]:
    """Dónde se compra, el preferido primero; «donde sea», en cualquiera de los físicos; lo que no se compra (lo
    casero), en ninguno: sin viaje, ni línea, ni rotura, ni recuento."""
    if p.get("no_se_compra"):
        return []
    alt = ex.alternativos(p)
    return [p["supermercado"], *alt] if p["supermercado"] else alt or list(FISICOS)


def vida_util(p: dict) -> int:
    return p.get("vida_util_dias") or VIDA_UTIL.get(p["categoria"], 7)


def perecedero(p: dict) -> bool:
    return vida_util(p) < PERECEDERO


def _pascua(año: int) -> date:
    a, b, c = año % 19, año // 100, año % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 19 * l) // 433
    mes = (h + l - 7 * m + 90) // 25
    return date(año, mes, (h + l - 7 * m + 33 * mes + 19) % 32)


def abierto(dia: date, super_: str) -> bool:
    """Los súper físicos cierran los domingos, los festivos nacionales y Jueves y Viernes Santo; lo online, nunca."""
    if super_ in ENVIO:
        return True
    pascua = _pascua(dia.year)
    return dia.weekday() != 6 and dia.strftime("%m-%d") not in CERRADO and dia not in (
        pascua - timedelta(days=3), pascua - timedelta(days=2))


def dia_de_viaje(dia: date, s: str, hoy: date) -> date:
    """El último día abierto hasta `dia` (no antes de hoy); si hoy cierra, el primero que abra."""
    while dia > hoy and not abierto(dia, s):
        dia -= timedelta(days=1)
    while not abierto(dia, s):
        dia += timedelta(days=1)
    return dia


def fecha_corta(dia: date, hoy: date) -> str:
    n = (dia - hoy).days
    return "hoy" if n == 0 else "mañana" if n == 1 else "ayer" if n == -1 else f"{DIAS_SEMANA[dia.weekday()]} {dia.day}"


def ajustes(c) -> tuple[dict, dict]:
    """Cadencia y días de envío por súper: los del perfil sobre los de siempre."""
    fila = c.execute("SELECT datos FROM perfil WHERE id = 1").fetchone()
    perfil = json.loads(fila[0]) if fila else {}
    return {**CADENCIA, **perfil.get("cadencia_compra", {})}, {**ENVIO, **perfil.get("envio_dias", {})}


def _con_cadencia(cadencia: dict) -> list[str]:
    return [s for s, d in cadencia.items() if d and s not in ENVIO]


# --- viajes ------------------------------------------------------------------------------------------------------
def _pendiente(c, s: str):
    return c.execute("SELECT * FROM viajes WHERE supermercado = ? AND hecho_en IS NULL ORDER BY fecha LIMIT 1",
                     (s,)).fetchone()


def _cerrado_hoy(c, s: str, hoy: date):
    return c.execute("SELECT * FROM viajes WHERE supermercado = ? AND substr(hecho_en, 1, 10) = ? ORDER BY id DESC "
                     "LIMIT 1", (s, hoy.isoformat())).fetchone()


def _asegurar_pendientes(c, hoy: date, cadencia: dict) -> None:
    """Cada súper con cadencia tiene su viaje pendiente; el que no lo tiene (BD nueva), el primer día abierto."""
    for s in _con_cadencia(cadencia):
        if not _pendiente(c, s):
            c.execute("INSERT INTO viajes (supermercado, fecha) VALUES (?, ?)", (s, dia_de_viaje(hoy, s, hoy).isoformat()))


def _viajes(c, hoy: date, cadencia: dict) -> dict[str, dict]:
    """El viaje actual de cada súper: el cerrado hoy o, si no, el pendiente. `efectiva` es su fecha, o hoy si ya ha
    pasado o se ha hecho hoy; `siguiente`, el viaje de después."""
    viajes = {}
    for s in dict.fromkeys([*FISICOS, *cadencia]):
        hecho, pendiente = _cerrado_hoy(c, s, hoy), _pendiente(c, s)
        v = hecho or pendiente
        if not v:
            continue
        fecha, cad = date.fromisoformat(v["fecha"]), cadencia.get(s)
        efectiva = hoy if hecho else max(fecha, hoy)
        if hecho:
            siguiente = date.fromisoformat(pendiente["fecha"]) if pendiente else hoy + timedelta(days=cad or CICLO_ONLINE)
        else:
            siguiente = dia_de_viaje(efectiva + timedelta(days=cad or CICLO_ONLINE), s, hoy)
        viajes[s] = {"id": v["id"], "supermercado": s, "fecha": fecha, "efectiva": efectiva, "siguiente": siguiente,
                     "hecho": bool(hecho), "online": s in ENVIO, "pendiente_id": pendiente["id"] if hecho and pendiente
                     else None}
    return viajes


def _online(viajes: dict, productos: dict, agota: dict, ahora: datetime, envio: dict, cadencia: dict) -> None:
    """Los online sin viaje apuntado: uno calculado si algo que solo se compra allí rompe antes de hoy + envío + 14
    días; se pide antes de `fecha` (comprado a mediodía, con su envío)."""
    hoy = ahora.date()
    for s in cadencia:
        if s in viajes or s not in ENVIO:
            continue
        limite = ahora + timedelta(days=envio.get(s, 0) + CICLO_ONLINE)
        rompen = [agota[p["id"]] for p in productos.values() if supers_de(p) == [s] and agota[p["id"]]
                  and agota[p["id"]] < limite]
        if not rompen:
            continue
        cuando = min(rompen) - timedelta(days=envio.get(s, 0))
        fecha = max(hoy, cuando.date() - timedelta(days=cuando.time() < time(HORA_COMPRA)))
        viajes[s] = {"id": None, "supermercado": s, "fecha": fecha, "efectiva": fecha, "hecho": False, "online": True,
                     "siguiente": fecha + timedelta(days=CICLO_ONLINE), "pendiente_id": None}


# --- la cuenta ---------------------------------------------------------------------------------------------------
def _envases(p: dict, falta: float) -> int | None:
    return max(1, math.ceil(falta / p["envase_g"] - .05)) if p.get("envase_g") else None


def _cantidad(p: dict, falta: float) -> str:
    """«2 × pack de 4» o, sin envase, «~300 g» o «8 plátanos»."""
    n = _envases(p, falta)
    return f"{n} × {p['envase'] or f'envase de {p['envase_g']:g} g'}" if n else cuanto(falta, p)


def unidad_recuento(p: dict) -> str:
    """Lo que dura se cuenta en envases cerrados («2 paquetes y uno empezado» = 2,5); lo perecedero, en su unidad."""
    return "envase" if ex.por_envase(p) and not perecedero(p) else ex.unidad_de(p)


def calcular(c, ahora: datetime) -> dict:
    """Todo lo de la compra de una vez (abre la transacción: quien llama hace el commit): productos al día, viajes,
    por producto su viaje, hasta cuándo, gasto y línea; roturas y recuento por viaje."""
    hoy = ahora.date()
    productos = ex.poner_al_dia(c, ahora)
    cadencia, envio = ajustes(c)
    _asegurar_pendientes(c, hoy, cadencia)
    viajes = _viajes(c, hoy, cadencia)
    agota = ex.agotamientos(c, ahora, productos)
    _online(viajes, productos, agota, ahora, envio, cadencia)
    usos: dict[datetime, tuple[dict, set]] = {}
    por_producto: dict[int, dict] = {}
    roturas = []
    for p in productos.values():
        mios = [s for s in supers_de(p) if s in viajes]
        if not mios:
            por_producto[p["id"]] = {"viaje": None, "linea": None, "gasto": 0, "hasta": None}
            continue
        v = min((viajes[s] for s in mios), key=lambda w: (w["efectiva"], mios.index(w["supermercado"])))
        otra = min(w["siguiente"] if w is v or w["efectiva"] <= v["efectiva"] else w["efectiva"]
                   for w in (viajes[s] for s in mios))
        dia = min(otra, v["efectiva"] + timedelta(days=vida_util(p))) + timedelta(
            days=perecedero(p) + (envio.get(v["supermercado"], 0) if v["online"] else 0))
        hasta = max(ahora, datetime.combine(dia, time(HORA_COMPRA)))
        if hasta not in usos:
            estimados: set[int] = set()
            usos[hasta] = (ex.uso_del_menu(c, ahora, hasta, productos, estimados), estimados)
        uso, estimados = usos[hasta]
        g, hay = ex.gasto(p, uso, (hasta - ahora) / timedelta(days=1)), p["existencias_g"]
        linea = None
        if g >= .5 and (falta := g - (hay or 0)) >= .5:
            linea = {"producto_id": p["id"], "nombre": p["nombre"], "envases": _envases(p, falta),
                     "cantidad": _cantidad(p, falta), "necesita": cuanto(g, p), "tiene": cuanto(hay, p) if hay else None,
                     "necesita_g": round(g), "tiene_g": None if hay is None else round(hay),
                     "falta_g": round(falta), "se_acaba": agota[p["id"]].date().isoformat() if agota[p["id"]] else None,
                     "estimado": p["id"] in estimados, "sin_recuento": hay is None, "a_mano": None}
        por_producto[p["id"]] = {"viaje": v, "linea": linea, "gasto": g, "hasta": hasta}
        llega = datetime.combine(v["efectiva"], time(HORA_COMPRA))
        if agota[p["id"]] and agota[p["id"]] < llega and not v["hecho"]:
            roturas.append(_rotura(p, agota[p["id"]], v, viajes, hoy))
    roturas.sort(key=lambda r: (r["se_acaba"], r["nombre"]))
    return {"ahora": ahora, "productos": productos, "viajes": viajes, "por_producto": por_producto, "agota": agota,
            "roturas": roturas, "recuento": _recuentos(c, productos, por_producto)}


def _rotura(p: dict, se_acaba: datetime, v: dict, viajes: dict, hoy: date) -> dict:
    """«Faltará Queso fresco el mié 23 (el Mercadona es el sáb 26)», con los otros súper que van antes."""
    opciones = [{"supermercado": w["supermercado"], "fecha": w["efectiva"].isoformat(),
                 "cuando": fecha_corta(w["efectiva"], hoy)}
                for w in sorted(viajes.values(), key=lambda w: w["efectiva"])
                if w["supermercado"] in FISICOS and w is not v and not w["hecho"]
                and datetime.combine(w["efectiva"], time(HORA_COMPRA)) <= se_acaba]
    texto = (f"Faltará {p['nombre']} {_el(fecha_corta(se_acaba.date(), hoy))} (el {v['supermercado']} es "
             f"{_el(fecha_corta(v['efectiva'], hoy))}): ¿adelantas el viaje"
             + "".join(f", lo compras en el {o['supermercado']} {_el(o['cuando'])}" for o in opciones)
             + " o cambias el menú?")
    return {"producto_id": p["id"], "nombre": p["nombre"], "se_acaba": se_acaba.date().isoformat(),
            "cuando": fecha_corta(se_acaba.date(), hoy),
            "viaje": {"supermercado": v["supermercado"], "fecha": v["efectiva"].isoformat()},
            "opciones": opciones, "texto": texto}


def _el(cuando: str) -> str:
    return cuando if cuando in ("hoy", "mañana", "ayer") else f"el {cuando}"


def _recuentos(c, productos: dict, por_producto: dict) -> dict[str, list[dict]]:
    """Por súper (su viaje actual), lo que conviene recontar: con existencias y gasto, cuya línea cambiaría en un
    envase (o unidad) si hubiera un 30 % más o menos; lo que lleva más sin recontar, primero."""
    ultimos = dict(c.execute("SELECT producto_id, max(cuando) FROM movimientos WHERE tipo = 'recuento' "
                             "GROUP BY producto_id").fetchall())
    por_viaje: dict[str, list] = {}
    for i, x in por_producto.items():
        p, hay = productos[i], productos[i]["existencias_g"]
        if not x["viaje"] or not hay or x["gasto"] < .5:
            continue
        paso = p["envase_g"] or gramos_unidad(p) or max(1.0, x["gasto"] * .1)

        def n(h: float) -> int:
            return max(0, math.ceil((x["gasto"] - h) / paso - .05))
        if max(abs(n(hay * (1 - DUDA)) - n(hay)), abs(n(hay * (1 + DUDA)) - n(hay))) < 1:
            continue
        unidad = unidad_recuento(p)
        nombre_ud = (ex.envase_palabra(p) + "s") if unidad == "envase" else unidad
        previsto = ex.en_unidad(p, hay, unidad)
        por_viaje.setdefault(x["viaje"]["supermercado"], []).append(
            {"producto_id": i, "nombre": p["nombre"], "unidad": unidad, "previsto": previsto,
             "ultimo_recuento": ultimos.get(i),
             "pregunta": f"{p['nombre']}: ¿cuántos {nombre_ud} quedan? (creo que {previsto:g})"})
    for lista in por_viaje.values():
        lista.sort(key=lambda r: (r["ultimo_recuento"] or "", r["nombre"]))
        del lista[MAX_RECUENTO:]
    return por_viaje


# --- lecturas ----------------------------------------------------------------------------------------------------
def _comprados(c, viaje_ids: list[int], productos: dict) -> dict[int, list[dict]]:
    if not viaje_ids:
        return {}
    filas = c.execute(f"SELECT * FROM movimientos WHERE tipo = 'compra' AND viaje_id IN ({', '.join('?' * len(viaje_ids))}) "
                      "ORDER BY id", viaje_ids)
    por_viaje: dict[int, list] = {}
    for m in filas:
        p = productos.get(m["producto_id"])
        if p:
            por_viaje.setdefault(m["viaje_id"], []).append(
                {"movimiento_id": m["id"], "producto_id": p["id"], "nombre": p["nombre"],
                 "sumado": ex.en_unidad(p, m["gramos"]), "unidad": ex.unidad_de(p),
                 "envase_palabra": ex.envase_palabra(p)})
    return por_viaje


def lista(c, ahora: datetime) -> dict:
    """GET /api/compra/viajes: los viajes por fecha con sus líneas calculadas, lo apuntado a mano, lo comprado, el
    recuento y los días estimados; arriba, las roturas. Contrato en el README («La compra»)."""
    cu = calcular(c, ahora)
    hoy, productos, viajes, por_producto = ahora.date(), cu["productos"], cu["viajes"], cu["por_producto"]
    orden = sorted(viajes.values(), key=lambda v: (v["efectiva"], v["online"], _orden(v["supermercado"])))
    bloques: dict[str, dict] = {}
    for v in orden:
        bloques[v["supermercado"]] = _bloque(v, hoy)
    # el pendiente de después del que se ha hecho hoy, también (vacío: lo de su súper va en el de hoy)
    siguientes = []
    for v in orden:
        if v["hecho"] and v["pendiente_id"]:
            siguientes.append(_bloque({**v, "id": v["pendiente_id"], "fecha": v["siguiente"], "efectiva": v["siguiente"],
                                       "hecho": False, "siguiente": None}, hoy))
    for i, x in por_producto.items():
        if x["linea"]:
            bloques[x["viaje"]["supermercado"]]["lineas"].append(x["linea"])
    for b in bloques.values():
        b["lineas"].sort(key=lambda l: l["nombre"])
        b["recuento"] = cu["recuento"].get(b["supermercado"], []) if not b["hecho"] else []
        fines = [x["hasta"] for x in por_producto.values() if x["viaje"] and x["viaje"]["supermercado"] ==
                 b["supermercado"] and x["gasto"] >= .5]
        b["estimado"] = [d.isoformat() for d in ex.dias_sin_menu(c, ahora, max(fines))] if fines else []
    primero = next((b for b in bloques.values() if b["supermercado"] in FISICOS), None)
    sueltos = []
    for f in c.execute("SELECT * FROM compra WHERE hecho = 0 ORDER BY articulo"):
        x = por_producto.get(f["producto_id"])
        s = f["supermercado"] or (x["viaje"]["supermercado"] if x and x["viaje"] else None)
        b = bloques.get(s) or (primero if not f["supermercado"] else None)
        fila = {"id": f["id"], "articulo": f["articulo"], "cantidad": f["cantidad"], "producto_id": f["producto_id"],
                "supermercado": f["supermercado"]}
        linea = x["linea"] if x else None
        if linea and b is not None and linea in b["lineas"] and not linea["a_mano"]:
            linea["a_mano"] = fila
        elif b is not None:
            b["a_mano"].append(fila)
        else:
            sueltos.append(fila)
    comprados = _comprados(c, [b["id"] for b in bloques.values() if b["id"]], productos)
    for b in bloques.values():
        b["comprado"] = comprados.get(b["id"], [])
    c.commit()
    todos = sorted([*bloques.values(), *siguientes], key=lambda b: (b["fecha"], b["online"], _orden(b["supermercado"])))
    return {"viajes": todos, "roturas": cu["roturas"], "sin_viaje": sueltos, "plantilla": ex.hay_plantilla(c),
            "por_comprar": sum(len(b["lineas"]) + len(b["a_mano"]) for b in todos) + len(sueltos)}


def _orden(s: str) -> tuple:
    return (FISICOS.index(s) if s in FISICOS else len(FISICOS), s)


def _bloque(v: dict, hoy: date) -> dict:
    return {"id": v["id"], "supermercado": v["supermercado"], "fecha": v["efectiva"].isoformat(),
            "cuando": fecha_corta(v["efectiva"], hoy), "dias": (v["efectiva"] - hoy).days, "online": v["online"],
            "hecho": v["hecho"], "atrasado": not v["hecho"] and v["fecha"] < hoy,
            "nota": "horario reducido" if v["efectiva"].strftime("%m-%d") in CIERRA_ANTES and not v["online"] else None,
            "siguiente": v["siguiente"].isoformat() if v.get("siguiente") else None,
            "lineas": [], "a_mano": [], "comprado": [], "recuento": [], "estimado": []}


def ver(c, ahora: datetime) -> list[dict]:
    """Todos los productos, por nombre, con sus existencias al día, cuándo se acaban (`se_acaba`, toma a toma) y en
    qué viaje se compran (`va_en`)."""
    cu = calcular(c, ahora)
    semana = ex.uso_semana(c, ahora, cu["productos"])
    pendientes = {f[0] for f in c.execute("SELECT producto_id FROM compra WHERE hecho = 0")}
    c.commit()
    vistas = []
    for i, p in cu["productos"].items():
        x, agota = cu["por_producto"][i], cu["agota"][i]
        vistas.append({**ex.vista(p, semana[i], vida_util(p)),
                       "se_acaba": agota.date().isoformat() if agota else None,
                       "va_en": {"supermercado": x["viaje"]["supermercado"], "fecha": x["viaje"]["efectiva"].isoformat()}
                       if x["viaje"] else None,
                       "en_cesta": bool(x["linea"]) or i in pendientes})
    return vistas


def ver_uno(c, ahora: datetime, id: int) -> dict:
    p = next((p for p in ver(c, ahora) if p["id"] == id), None)
    if not p:
        raise HTTPException(404, "Ese producto no está en la despensa")
    return p


def por_urgencia(c, ahora: datetime) -> list[dict]:
    """Lo que antes se acaba, primero."""
    return sorted(ver(c, ahora), key=lambda p: (ex.URGENCIA[p["estado"]], p["se_acaba"] is None, p["se_acaba"] or "",
                                                p["nombre"]))


# --- comprar -----------------------------------------------------------------------------------------------------
def _viaje_de_compra(c, ahora: datetime, s: str) -> int:
    """El viaje en que se está comprando en `s`: el cerrado hoy o el pendiente, que se cierra ahora (y se crea el
    siguiente a hoy + cadencia, al último día abierto). Sin pendiente (lo online), uno hecho hoy."""
    hoy = ahora.date()
    if f := _cerrado_hoy(c, s, hoy):
        return f["id"]
    cuando = ahora.isoformat(timespec="seconds")
    if f := _pendiente(c, s):
        c.execute("UPDATE viajes SET hecho_en = ? WHERE id = ?", (cuando, f["id"]))
        vid = f["id"]
    else:
        vid = c.execute("INSERT INTO viajes (supermercado, fecha, hecho_en) VALUES (?, ?, ?)",
                        (s, hoy.isoformat(), cuando)).lastrowid
    cad = ajustes(c)[0].get(s)
    if cad and s not in ENVIO:
        c.execute("INSERT INTO viajes (supermercado, fecha) VALUES (?, ?)",
                  (s, dia_de_viaje(hoy + timedelta(days=cad), s, hoy).isoformat()))
    return vid


def _sumar(c, ahora: datetime, p: dict, gramos: float, viaje_id: int | None) -> tuple[int, str]:
    """Suma lo comprado a las existencias y lo apunta (sin commit). Sin existencias, empiezan con lo comprado."""
    habia = p["existencias_g"]
    p["existencias_g"] = (habia or 0) + gramos
    c.execute("UPDATE productos SET existencias_g = ?, ultima_actualizacion = ? WHERE id = ?",
              (p["existencias_g"], ahora.isoformat(timespec="seconds"), p["id"]))
    mid = c.execute("INSERT INTO movimientos (producto_id, cuando, tipo, gramos, previsto_g, viaje_id) VALUES "
                    "(?, ?, 'compra', ?, ?, ?)", (p["id"], ahora.isoformat(timespec="seconds"), gramos, habia,
                                                  viaje_id)).lastrowid
    return mid, "iniciado" if habia is None else "sumado"


def comprar_linea(c, ahora: datetime, producto_id: int, envases: float | None, cantidad: float | None,
                  supermercado: str | None) -> dict:
    """Marca comprada una línea calculada: `envases`, `cantidad` (en la unidad del producto) o, sin ninguna, lo que
    dice la línea. Suma a existencias, cierra el viaje de ese súper (el de la línea si no se dice) y quita lo apuntado a
    mano de ese producto."""
    cu = calcular(c, ahora)
    p = cu["productos"].get(producto_id)
    if not p:
        c.rollback()
        raise HTTPException(404, "Ese producto no está en la despensa")
    x = cu["por_producto"][producto_id]
    if envases is not None:
        if not p["envase_g"]:
            c.rollback()
            raise HTTPException(400, f"«{p['nombre']}» no tiene envase: manda cantidad, en {ex.unidad_de(p)}")
        gramos = envases * p["envase_g"]
    elif cantidad is not None:
        gramos = cantidad * ex.factor(p)
    elif x["linea"]:
        gramos = x["linea"]["envases"] * p["envase_g"] if x["linea"]["envases"] else x["linea"]["falta_g"]
    else:
        c.rollback()
        raise HTTPException(400, f"«{p['nombre']}» no tiene línea en la lista: manda envases o cantidad")
    s = supermercado or (x["viaje"]["supermercado"] if x["viaje"] else p["supermercado"])
    vid = _viaje_de_compra(c, ahora, s) if s else None
    mid, despensa = _sumar(c, ahora, p, gramos, vid)
    c.execute("DELETE FROM compra WHERE producto_id = ? AND hecho = 0", (producto_id,))
    c.commit()
    return {"movimiento_id": mid, "producto_id": p["id"], "nombre": p["nombre"], "supermercado": s,
            "sumado": ex.en_unidad(p, gramos), "unidad": ex.unidad_de(p), "envase_palabra": ex.envase_palabra(p),
            "despensa": despensa}


def comprar_fila(c, ahora: datetime, id: int, supermercado: str | None, cantidad: float | None) -> dict:
    """Marca comprado algo apuntado a mano: con producto, suma (`cantidad` en su unidad o lo que diga el texto) y
    apunta el movimiento; la fila se quita. Cierra el viaje de su súper. Si no se sabe cuánto es, la fila se queda y
    `despensa` es «sin_cantidad»."""
    productos = ex.poner_al_dia(c, ahora)
    fila = c.execute("SELECT * FROM compra WHERE id = ?", (id,)).fetchone()
    if not fila:
        c.rollback()
        raise HTTPException(404, "Ese artículo no está en la lista")
    p = productos.get(fila["producto_id"])
    s = supermercado or fila["supermercado"] or (p and p["supermercado"])
    respuesta = {**articulo(fila, productos), "supermercado": s, "hecho": 1, "movimiento_id": None}
    if p:
        gramos = cantidad * ex.factor(p) if cantidad is not None else gramos_comprados(fila["cantidad"], p)
        if not gramos:
            c.rollback()
            return {**respuesta, "hecho": 0, "despensa": "sin_cantidad"}
        vid = _viaje_de_compra(c, ahora, s) if s else None
        respuesta["movimiento_id"], respuesta["despensa"] = _sumar(c, ahora, p, gramos, vid)
        respuesta["sumado"] = ex.en_unidad(p, gramos)
    else:
        if s:
            _viaje_de_compra(c, ahora, s)
        respuesta["despensa"] = "sin_producto"
    c.execute("DELETE FROM compra WHERE id = ?", (id,))
    c.commit()
    return respuesta


def _movimiento(c, id: int):
    m = c.execute("SELECT * FROM movimientos WHERE id = ? AND tipo = 'compra'", (id,)).fetchone()
    if not m:
        c.rollback()
        raise HTTPException(404, "Esa compra no existe")
    return m


def corregir(c, ahora: datetime, id: int, cantidad: float) -> dict:
    """Corrige lo que sumó una compra (`cantidad` en la unidad del producto)."""
    productos = ex.poner_al_dia(c, ahora)
    m = _movimiento(c, id)
    p = productos[m["producto_id"]]
    gramos = cantidad * ex.factor(p)
    quedan = max(0, (p["existencias_g"] or 0) + gramos - m["gramos"])
    c.execute("UPDATE productos SET existencias_g = ?, ultima_actualizacion = ? WHERE id = ?",
              (quedan, ahora.isoformat(timespec="seconds"), p["id"]))
    c.execute("UPDATE movimientos SET gramos = ? WHERE id = ?", (gramos, id))
    c.commit()
    return {"movimiento_id": id, "producto_id": p["id"], "sumado": ex.en_unidad(p, gramos), "unidad": ex.unidad_de(p),
            "despensa": "sumado"}


def deshacer(c, ahora: datetime, id: int) -> dict:
    """Deshace una compra: resta lo que sumó. Si con ella empezaron las existencias y nadie ha recontado después,
    vuelven a estar sin datos. El viaje se queda hecho."""
    productos = ex.poner_al_dia(c, ahora)
    m = _movimiento(c, id)
    p = productos[m["producto_id"]]
    quedan = max(0, (p["existencias_g"] or 0) - m["gramos"])
    recontado = c.execute("SELECT 1 FROM movimientos WHERE producto_id = ? AND tipo = 'recuento' AND id > ?",
                          (p["id"], id)).fetchone()
    if m["previsto_g"] is None and not recontado:
        quedan = None
    c.execute("UPDATE productos SET existencias_g = ?, ultima_actualizacion = ? WHERE id = ?",
              (quedan, ahora.isoformat(timespec="seconds") if quedan is not None else None, p["id"]))
    c.execute("DELETE FROM movimientos WHERE id = ?", (id,))
    c.commit()
    return {"producto_id": p["id"], "despensa": "restado"}


def mover(c, ahora: datetime, s: str, fecha: date) -> dict:
    """Pone el viaje pendiente de `s` en otra fecha (lo crea si no había, como los online). No se mueve solo nunca."""
    cadencia, _ = ajustes(c)
    if s not in cadencia:
        raise HTTPException(404, f"Súper desconocido: {s}")
    hoy = ahora.date()
    if fecha < hoy:
        raise HTTPException(400, "La fecha ya ha pasado")
    if not abierto(fecha, s):
        raise HTTPException(400, f"El {s} cierra el {fecha_corta(fecha, hoy)}")
    if f := _pendiente(c, s):
        c.execute("UPDATE viajes SET fecha = ? WHERE id = ?", (fecha.isoformat(), f["id"]))
    else:
        c.execute("INSERT INTO viajes (supermercado, fecha) VALUES (?, ?)", (s, fecha.isoformat()))
    c.commit()
    return {"supermercado": s, "fecha": fecha.isoformat(), "cuando": fecha_corta(fecha, hoy),
            "nota": "horario reducido" if fecha.strftime("%m-%d") in CIERRA_ANTES and s not in ENVIO else None}


# --- recuento y picoteo ------------------------------------------------------------------------------------------
def recuento(c, ahora: datetime, viaje_id: int | None) -> dict:
    """Lo que conviene recontar antes de un viaje (por defecto, el próximo pendiente que tenga algo que recontar)."""
    cu = calcular(c, ahora)
    c.commit()
    pendientes = sorted((v for v in cu["viajes"].values() if not v["hecho"] and v["id"]),
                        key=lambda v: (v["efectiva"], v["online"], _orden(v["supermercado"])))
    con_algo = [v for v in pendientes if cu["recuento"].get(v["supermercado"])]
    v = next((v for v in pendientes if v["id"] == viaje_id), None) if viaje_id else (con_algo or pendientes or [None])[0]
    if viaje_id and not v:
        raise HTTPException(404, "Ese viaje no está pendiente")
    if not v:
        return {"viaje": None, "productos": []}
    return {"viaje": {"id": v["id"], "supermercado": v["supermercado"], "fecha": v["efectiva"].isoformat(),
                      "cuando": fecha_corta(v["efectiva"], ahora.date())},
            "productos": cu["recuento"].get(v["supermercado"], [])}


def _recontar(c, ahora: datetime, p: dict, gramos: float) -> dict | None:
    """Apunta un recuento (sin commit) y, si toca, aplica el picoteo."""
    c.execute("INSERT INTO movimientos (producto_id, cuando, tipo, gramos, previsto_g) VALUES (?, ?, 'recuento', ?, ?)",
              (p["id"], ahora.isoformat(timespec="seconds"), gramos, p["existencias_g"]))
    p["existencias_g"] = gramos
    c.execute("UPDATE productos SET existencias_g = ?, ultima_actualizacion = ? WHERE id = ?",
              (gramos, ahora.isoformat(timespec="seconds"), p["id"]))
    return _picoteo(c, p)


def _picoteo(c, p: dict) -> dict | None:
    """Si los dos últimos recuentos se desvían de lo previsto en el mismo sentido (≥ 20 % del consumo previsto y
    ≥ 20 g), cambia `consumo_extra_g` por la media de esa desviación por semana (sin commit)."""
    movs = [dict(m) for m in c.execute("SELECT * FROM movimientos WHERE producto_id = ? ORDER BY cuando, id", (p["id"],))]
    ultimo = max((n for n, m in enumerate(movs) if m["tipo"] == "picoteo"), default=None)
    if ultimo is not None:   # lo de antes del último cambio ya no vale; el recuento que lo provocó es la base
        base = max((n for n, m in enumerate(movs[:ultimo]) if m["tipo"] == "recuento"), default=ultimo)
        movs = movs[base:]
    recuentos = [n for n, m in enumerate(movs) if m["tipo"] == "recuento"]
    desvios = []
    for a, b in zip(recuentos, recuentos[1:]):
        antes, ahora = movs[a], movs[b]
        entra = sum(m["gramos"] for m in movs[a + 1:b] if m["tipo"] in ("compra", "ajuste"))
        base = antes["gramos"] + entra
        previsto, real = base - (ahora["previsto_g"] or 0), base - ahora["gramos"]
        dias = (datetime.fromisoformat(ahora["cuando"]) - datetime.fromisoformat(antes["cuando"])) / timedelta(days=1)
        d = real - previsto
        desvios.append(d / dias * 7 if dias >= 1 and abs(d) >= max(DERIVA * previsto, DERIVA_MIN_G) else 0)
    if len(desvios) < 2 or not desvios[-1] or not desvios[-2] or (desvios[-1] > 0) != (desvios[-2] > 0):
        return None
    antes = p["consumo_extra_g"]
    nuevo = round(max(0, antes + (desvios[-1] + desvios[-2]) / 2))
    if nuevo == round(antes):
        return None
    p["consumo_extra_g"] = nuevo
    c.execute("UPDATE productos SET consumo_extra_g = ? WHERE id = ?", (nuevo, p["id"]))
    c.execute("INSERT INTO movimientos (producto_id, cuando, tipo, gramos, previsto_g) VALUES (?, ?, 'picoteo', ?, ?)",
              (p["id"], movs[-1]["cuando"], nuevo, antes))
    u = ex.unidad_de(p)
    texto = (f"{p['nombre']}: en los dos últimos recuentos se ha {'gastado más' if nuevo > antes else 'gastado menos'} "
             f"de lo previsto; el consumo fuera del menú pasa de {cuanto(antes, p)} a {cuanto(nuevo, p)} a la semana")
    return {"producto_id": p["id"], "nombre": p["nombre"], "antes": ex.en_unidad(p, antes),
            "ahora": ex.en_unidad(p, nuevo), "unidad": u, "semanal_g": nuevo, "texto": texto}


def recontar(c, ahora: datetime, respuestas: list[dict]) -> dict:
    """Varias respuestas del recuento ({producto_id, existencias, unidad}; sin unidad, la del recuento). Devuelve cómo
    quedan y el picoteo aplicado (`picoteo`, para que Jarvis lo cuente)."""
    productos = ex.poner_al_dia(c, ahora)
    hechos, picoteo = [], []
    for r in respuestas:
        p = productos.get(r["producto_id"])
        if not p:
            c.rollback()
            raise HTTPException(404, f"El producto {r['producto_id']} no está en la despensa")
        unidad = r.get("unidad") or unidad_recuento(p)
        if (unidad == "ud" and not gramos_unidad(p)) or (unidad == "envase" and not p["envase_g"]):
            c.rollback()
            raise HTTPException(400, f"«{p['nombre']}» no se puede contar en {unidad}")
        if cambio := _recontar(c, ahora, p, r["existencias"] * ex.factor_de(p, unidad)):
            picoteo.append(cambio)
        hechos.append({"producto_id": p["id"], "nombre": p["nombre"], "existencias": ex.en_unidad(p, p["existencias_g"]),
                       "unidad": ex.unidad_de(p)})
    c.commit()
    return {"productos": hechos, "picoteo": picoteo}


def poner(c, ahora: datetime, id: int, existencias: float | None, delta: float | None) -> dict:
    """Un recuento («quedan 450 g», 0 si se ha acabado) o lo que entra o sale (delta), en la unidad del producto.
    Devuelve el producto y, si el recuento lo ha cambiado, el picoteo."""
    p = ex.poner_al_dia(c, ahora).get(id)
    if not p:
        c.rollback()
        raise HTTPException(404, "Ese producto no está en la despensa")
    if existencias is None and p["existencias_g"] is None:
        c.rollback()
        raise HTTPException(400, "Sin existencias de partida: manda antes cuánto queda (existencias)")
    picoteo = None
    if existencias is not None:
        picoteo = _recontar(c, ahora, p, existencias * ex.factor(p))
    else:
        gramos = max(0, p["existencias_g"] + delta * ex.factor(p))
        c.execute("INSERT INTO movimientos (producto_id, cuando, tipo, gramos) VALUES (?, ?, 'ajuste', ?)",
                  (id, ahora.isoformat(timespec="seconds"), gramos - p["existencias_g"]))
        c.execute("UPDATE productos SET existencias_g = ?, ultima_actualizacion = ? WHERE id = ?",
                  (gramos, ahora.isoformat(timespec="seconds"), id))
    c.commit()
    return {**ver_uno(c, ahora, id), "picoteo": picoteo}


def configurar(c, ahora: datetime, id: int, cambios: dict) -> dict:
    """supermercado, alternativos, unidad, consumo_extra_semanal (en la unidad del producto) y vida_util_dias: lo que
    se mande. Lo gastado hasta ahora se descuenta antes, con los valores de antes."""
    p = ex.poner_al_dia(c, ahora).get(id)
    if not p:
        c.rollback()
        raise HTTPException(404, "Ese producto no está en la despensa")
    if cambios.get("unidad") == "ud" and not gramos_unidad(p):
        c.rollback()
        raise HTTPException(400, f"«{p['nombre']}» no tiene ración guardada: sin ella no se sabe cuánto pesa una unidad")
    if cambios.get("unidad") == "envase" and not ex.por_envase(p):
        c.rollback()
        raise HTTPException(400, f"«{p['nombre']}» no tiene envase de peso fijo (envase y envase_g)")
    campos = dict(cambios)
    if "alternativos" in campos:
        campos["alternativos"] = json.dumps(campos["alternativos"]) if campos["alternativos"] else None
    if "consumo_extra_semanal" in campos:
        campos["consumo_extra_g"] = campos.pop("consumo_extra_semanal") * ex.factor({**p, **cambios})
    c.execute(f"UPDATE productos SET {', '.join(f'{k} = ?' for k in campos)} WHERE id = ?", (*campos.values(), id))
    c.commit()
    return ver_uno(c, ahora, id)


def articulo(fila, productos: dict[int, dict]) -> dict:
    """Algo apuntado a mano, con la `unidad` de su producto (null si no tiene)."""
    d = {k: fila[k] for k in fila.keys() if k != "sumado_g"}
    p = productos.get(d["producto_id"])
    return {**d, "sumado": None, "unidad": ex.unidad_de(p) if p else None,
            "envase_palabra": ex.envase_palabra(p) if p else None}


# --- contrato viejo de Jarvis (se borra cuando el encargo 53 esté integrado) -----------------------------------
def plan_viejo(c, ahora: datetime) -> list[dict]:
    """GET /api/compra/plan como lo lee hoy jarvis/viajes.py, sacado de la cuenta nueva: los viajes pendientes con
    lo que hay que llevar y lo apuntado. Nunca hay adelantos: las fechas son datos."""
    l = lista(c, ahora)
    vistas = {v["id"]: v for v in ver(c, ahora)}
    productos = {f["id"]: dict(f) for f in c.execute("SELECT * FROM productos")}
    return [{"supermercado": b["supermercado"], "fecha": b["fecha"], "cuando": b["cuando"], "dias": b["dias"],
             "online": b["online"], "por": "costumbre", "adelantado": False, "motivo": "viaje apuntado",
             "nota": b["nota"], "costumbre": b["fecha"], "siguiente": b["siguiente"],
             "llevar": [{"producto_id": x["producto_id"], "nombre": x["nombre"], "cantidad": x["cantidad"],
                         "estado": vistas[x["producto_id"]]["estado"],
                         "dias_restantes": vistas[x["producto_id"]]["dias_restantes"], "se_acaba": x["se_acaba"],
                         "en_cesta": True, "acopio_ciclos": 1,
                         "movil": len(supers_de(productos[x["producto_id"]])) > 1}
                        for x in b["lineas"]],
             "revisar": [], "apuntados": [{"id": a["id"], "articulo": a["articulo"], "cantidad": a["cantidad"]}
                                          for a in b["a_mano"]]}
            for b in l["viajes"] if not b["hecho"]]


def a_la_cesta(c, ahora: datetime, id: int) -> dict:
    """POST /api/productos/<id>/cesta como lo usa hoy Jarvis: lo apunta a mano (con la cantidad de su línea, o un
    envase); si ya estaba apuntado, ese (`ya_estaba`)."""
    cu = calcular(c, ahora)
    p = cu["productos"].get(id)
    if not p:
        c.rollback()
        raise HTTPException(404, "Ese producto no está en la despensa")
    fila = c.execute("SELECT * FROM compra WHERE producto_id = ? AND hecho = 0", (id,)).fetchone()
    ya_estaba = fila is not None
    if not ya_estaba:
        linea = cu["por_producto"][id]["linea"]
        cantidad = linea["cantidad"] if linea else f"1 × {p['envase']}" if p["envase"] else None
        rid = c.execute("INSERT INTO compra (articulo, cantidad, origen, supermercado, producto_id) VALUES "
                        "(?, ?, 'a mano', ?, ?)", (p["nombre"], cantidad, p["supermercado"], id)).lastrowid
        fila = c.execute("SELECT * FROM compra WHERE id = ?", (rid,)).fetchone()
    c.commit()
    return {**articulo(fila, {id: p}), "ya_estaba": ya_estaba}


# --- migración (2026-12-22, encargo 52): se ejecuta una vez al arrancar y se borra en el siguiente cambio ---------
def migrar(c, ahora: datetime) -> list[str]:
    """De la compra guardada a la calculada, sin perder existencias: descuenta hasta ahora con el código de antes
    (con `ajuste`) y apunta un recuento inicial por producto con existencias; `ajuste` ≠ 1 pasa al extra;
    `ultimas_compras` → viajes hechos y uno pendiente por súper (última + cadencia); de `compra` se va lo calculado
    (de la despensa, de un menú o «ya no hace falta») y lo comprado (a movimientos); se quitan `cesta_auto`,
    `existencias_motivo`, `ajuste`, `acopio_ciclos` y `ultimas_compras`. Devuelve los avisos.

    Todo va en una sola transacción (en SQLite el ALTER/DROP también): si algo falla a medias no queda nada hecho y
    el siguiente arranque la repite entera; ya hecha (sin `cesta_auto`), no hace nada."""
    columnas = {f["name"] for f in c.execute("PRAGMA table_info(productos)")}
    if "cesta_auto" not in columnas:
        return []
    avisos = []
    cuando = ahora.isoformat(timespec="seconds")
    c.execute("BEGIN IMMEDIATE")
    try:
        productos = {f["id"]: dict(f) for f in c.execute("SELECT * FROM productos")}
        usos: dict[str, dict] = {}
        for p in productos.values():
            if p["existencias_g"] is None:
                continue
            desde = datetime.fromisoformat(p["ultima_actualizacion"] or cuando)
            if desde < ahora:
                if p["ultima_actualizacion"] not in usos:
                    usos[p["ultima_actualizacion"]] = ex.uso_del_menu(c, desde, ahora, productos)
                g = ex.gasto(p, usos[p["ultima_actualizacion"]], (ahora - desde) / timedelta(days=1)) * p["ajuste"]
                p["existencias_g"] = max(0, p["existencias_g"] - g)
                c.execute("UPDATE productos SET existencias_g = ?, ultima_actualizacion = ? WHERE id = ?",
                          (p["existencias_g"], cuando, p["id"]))
            c.execute("INSERT INTO movimientos (producto_id, cuando, tipo, gramos, previsto_g) VALUES "
                      "(?, ?, 'recuento', ?, ?)", (p["id"], cuando, p["existencias_g"], p["existencias_g"]))
        semana = ex.uso_del_menu(c, ahora, ahora + timedelta(days=7), productos)
        for p in productos.values():
            if p["ajuste"] != 1:
                extra = max(0, p["consumo_extra_g"] * p["ajuste"] + (p["ajuste"] - 1) * semana.get(p["id"], 0))
                c.execute("UPDATE productos SET consumo_extra_g = ? WHERE id = ?", (extra, p["id"]))
                avisos.append(f"{p['nombre']}: ajuste ×{p['ajuste']:g} pasa al consumo extra ({extra:.0f} g/semana)")
        hoy = ahora.date()
        cadencia, _ = ajustes(c)
        hay_ultimas = c.execute("SELECT 1 FROM sqlite_master WHERE name = 'ultimas_compras'").fetchone()
        ultimas = {s: date.fromisoformat(f) for s, f in c.execute("SELECT supermercado, fecha FROM ultimas_compras")
                   } if hay_ultimas else {}
        hechos = {s: c.execute("INSERT INTO viajes (supermercado, fecha, hecho_en) VALUES (?, ?, ?)",
                               (s, f.isoformat(), f.isoformat())).lastrowid for s, f in ultimas.items()}
        for s in _con_cadencia(cadencia):
            base = max(hoy, ultimas[s] + timedelta(days=cadencia[s])) if s in ultimas else hoy
            c.execute("INSERT INTO viajes (supermercado, fecha) VALUES (?, ?)", (s, dia_de_viaje(base, s, hoy).isoformat()))
        c.execute("DELETE FROM compra WHERE hecho = 0 AND producto_id IS NOT NULL AND (origen = 'despensa' OR "
                  "origen LIKE 'menú%' OR cantidad LIKE 'ya no hace falta%')")
        for f in c.execute("SELECT * FROM compra WHERE hecho = 1 AND producto_id IS NOT NULL AND sumado_g IS NOT NULL "
                           "AND producto_id IN (SELECT id FROM productos)").fetchall():
            s = f["supermercado"] or productos[f["producto_id"]]["supermercado"]
            c.execute("INSERT INTO movimientos (producto_id, cuando, tipo, gramos, viaje_id) VALUES (?, ?, 'compra', ?, ?)",
                      (f["producto_id"], ultimas[s].isoformat() if s in ultimas else cuando, f["sumado_g"],
                       hechos.get(s)))
        c.execute("DELETE FROM compra WHERE hecho = 1")
        for col in ("cesta_auto", "existencias_motivo", "ajuste", "acopio_ciclos"):
            c.execute(f"ALTER TABLE productos DROP COLUMN {col}")
        c.execute("DROP TABLE IF EXISTS ultimas_compras")
        c.commit()
    except Exception:
        c.rollback()
        raise
    return avisos
