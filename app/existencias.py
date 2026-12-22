"""Existencias de la despensa: cuánto queda de cada producto, cuánto va a durar y qué hay que comprar.

- Se guardan en gramos (o ml); `unidad` (envase, ud, g, ml) es cómo se enseñan y se mandan. Sin elegirla, lo que se
  compra en un envase de peso fijo (paquete de 225 g, bolsa de 200 g, brick de 1 l) va en envases (`envase_palabra`:
  «paquete»); lo que se cuenta (yogures, plátanos, panes), en unidades, salvo lonchas y rebanadas; el resto, en g o ml.
- Se gastan solas: lo que usa el menú de la semana (o, si esa semana no tiene, la plantilla más reciente) más
  `consumo_extra_semanal`, por `ajuste`. Cada toma se descuenta a su hora y el extra según pasa el tiempo. El cálculo
  es perezoso: al leerlas o cambiarlas se descuenta lo transcurrido desde `ultima_actualizacion`.
- Del menú solo cuentan los ingredientes con `producto_id` y sin `comprar: false` (lo de fuera de casa no gasta).
- Estado: sin existencias (nadie las ha contado ni se ha comprado) es «sin_datos»; a cero, «agotado», lo gaste el menú
  o no; con existencias, «poco» si quedan `AVISO_DIAS` o menos (pasa a la compra) y si no, «ok». Sin consumo no hay
  días (`dias_restantes` null): «ok». La app enseña lo que dura sobre una semana: se compra a una semana vista.
- Cuando queda poco (o se acaba) pasa solo a la compra, una vez por aviso: `cesta_auto` guarda cuándo, y se borra
  cuando vuelve a haber (si se quita de la lista, no se vuelve a añadir hasta el próximo aviso).
- Lo que hay que comprar de un producto con existencias se calcula siempre igual (`cantidad`): lo que gastan el menú y
  el consumo extra en los próximos 7 días menos lo que hay, en envases. Así se añade (cesta, menú) y así se rehace la
  cantidad de cada artículo pendiente con producto cada vez que se lee (`ver`): baja al consumir, sube si el menú pide
  más y, si ya hay de sobra, la línea se queda marcada «ya no hace falta» (no se borra). Lo comprado no se toca; sin
  existencias o sin consumo no hay cuenta y la línea se queda como esté.
"""
import json
from datetime import date, datetime, time, timedelta

from fastapi import HTTPException

from .cantidades import (DICE_ENVASE, contable, clave, cuanto, es_liquido, gramos_comprados, gramos_en,
                         gramos_ingrediente, gramos_unidad, para_comprar)

HORAS = {"desayuno": 9, "media_manana": 11, "comida": 15, "merienda": 18, "cena": 22, "picoteo": 23}
DIAS = 7   # la previsión (consumo medio) y lo que cubre la cesta
AVISO_DIAS = 3   # con esto o menos queda «poco» y pasa a la compra
YA_NO = "ya no hace falta"   # la cantidad de un artículo cuando lo que hay cubre los 7 días
PRIMERA = "primera compra"   # existencias_motivo de lo que empezó sin datos, con una compra
URGENCIA = {"agotado": 0, "poco": 1, "ok": 2, "sin_datos": 3}
CAMPOS = ("id", "nombre", "marca", "categoria", "existencias", "unidad", "consumo_diario", "dias_restantes", "estado",
          "envase_palabra", "existencias_g", "supermercado", "en_cesta", "consumo_extra_semanal", "ajuste", "envase",
          "envase_g",
          "ultima_actualizacion", "existencias_motivo", "cesta_auto")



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


def factor(p: dict) -> float:
    """Gramos que hay en una unidad del producto."""
    u = unidad_de(p)
    return gramos_unidad(p) if u == "ud" else p["envase_g"] if u == "envase" else 1


def en_unidad(p: dict, gramos: float | None) -> float | None:
    return None if gramos is None else round(gramos / factor(p), 2 if unidad_de(p) in ("ud", "envase") else 1)


# --- consumo -----------------------------------------------------------------------------------------------------
def uso_del_menu(c, desde: datetime, hasta: datetime, productos: dict[int, dict]) -> dict[int, float]:
    """Gramos de cada producto que el menú gasta en las tomas de después de `desde` y hasta `hasta`."""
    platos = {f["id"]: json.loads(f["ingredientes"]) for f in c.execute("SELECT id, ingredientes FROM platos")}
    por_semana, plantilla = {}, []
    for f in c.execute("SELECT semana, dias FROM menus ORDER BY id"):
        if f["semana"]:
            por_semana.setdefault(f["semana"], json.loads(f["dias"]))   # el primero, como en la pantalla del menú
        else:
            plantilla = json.loads(f["dias"])
    uso: dict[int, float] = {}
    for n in range((hasta.date() - desde.date()).days + 1):
        dia: date = desde.date() + timedelta(days=n)
        menu = por_semana.get((dia - timedelta(days=dia.weekday())).isoformat(), plantilla)
        for t in menu[dia.weekday()] if dia.weekday() < len(menu) else []:
            if not desde < datetime.combine(dia, time(HORAS[t["momento"]])) <= hasta:
                continue
            for ing in platos.get(t.get("plato_id"), []):
                p = productos.get(ing.get("producto_id"))
                if p and ing.get("comprar") is not False:
                    uso[p["id"]] = uso.get(p["id"], 0) + (gramos_ingrediente(ing, p) or 0) * t.get("raciones", 1)
    return uso


def _gasto(p: dict, uso: dict[int, float], dias: float) -> float:
    return (uso.get(p["id"], 0) + p["consumo_extra_g"] / 7 * dias) * p["ajuste"]


def uso_semana(c, ahora: datetime, productos: dict[int, dict]) -> dict[int, float]:
    """Gramos que gasta cada producto en los próximos 7 días: menú y consumo extra, por su ajuste."""
    uso = uso_del_menu(c, ahora, ahora + timedelta(days=DIAS), productos)
    return {i: _gasto(p, uso, DIAS) for i, p in productos.items()}


def cantidad(p: dict, necesita: float) -> str | None:
    """Lo que hay que comprar para cubrir `necesita` gramos con lo que hay, en envases y diciendo cuánto hace falta y
    cuánto hay («2 × pack de 4 · necesitas 11 yogures, tienes 3 yogures»); si lo que hay llega, «ya no hace falta · …».
    None si no se puede saber: sin existencias o sin consumo."""
    hay = p["existencias_g"]
    if hay is None or necesita < .5:
        return None
    if necesita - hay < .5:
        return f"{YA_NO} · necesitas {cuanto(necesita, p)}, tienes {cuanto(hay, p)}"
    return para_comprar(p["nombre"], necesita, p, hay)


def _rehacer_compra(c, productos: dict[int, dict], necesita: dict[int, float]) -> None:
    """Pone al día la cantidad de cada artículo pendiente con producto (sin commit)."""
    pendientes = c.execute("SELECT id, cantidad, producto_id FROM compra WHERE hecho = 0 AND producto_id IS NOT NULL")
    for f in pendientes.fetchall():
        p = productos.get(f["producto_id"])
        nueva = cantidad(p, necesita[p["id"]]) if p else None
        if nueva and nueva != f["cantidad"]:
            c.execute("UPDATE compra SET cantidad = ? WHERE id = ?", (nueva, f["id"]))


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
        p["existencias_g"] = max(0, p["existencias_g"] - _gasto(p, usos[ultima], (ahora - desde) / timedelta(days=1)))
        p["ultima_actualizacion"] = ahora.isoformat(timespec="seconds")
        c.execute("UPDATE productos SET existencias_g = ?, ultima_actualizacion = ? WHERE id = ?",
                  (p["existencias_g"], p["ultima_actualizacion"], p["id"]))
    return productos


# --- lecturas ----------------------------------------------------------------------------------------------------
def _vista(p: dict, gasto_semana: float, en_cesta: bool) -> dict:
    """El producto con sus existencias en su unidad, lo que duran y su estado."""
    diario, quedan = gasto_semana / DIAS, p["existencias_g"]
    dias = quedan / diario if diario and quedan is not None else None
    estado = ("sin_datos" if quedan is None else "agotado" if not en_unidad(p, quedan)   # 0, tal como se enseña
              else "poco" if dias is not None and dias <= AVISO_DIAS else "ok")
    return {**{k: v for k, v in p.items() if k not in ("existencias_g", "consumo_extra_g")},
            "existencias": en_unidad(p, quedan), "unidad": unidad_de(p), "envase_palabra": envase_palabra(p),
            "existencias_g": None if quedan is None else round(quedan), "unidad_peso": "ml" if es_liquido(p) else "g",
            "consumo_extra_semanal": en_unidad(p, p["consumo_extra_g"]), "consumo_diario": en_unidad(p, diario),
            "dias_restantes": None if dias is None else round(dias, 1), "estado": estado, "en_cesta": en_cesta}


def ver(c, ahora: datetime) -> list[dict]:
    """Todos los productos, por nombre, con sus existencias al día. Lo que queda poco pasa a la compra, y la cantidad
    de lo pendiente en la compra se rehace con lo que hay y lo que se va a gastar."""
    productos = poner_al_dia(c, ahora)
    necesita = uso_semana(c, ahora, productos)
    cesta = {f[0] for f in c.execute("SELECT producto_id FROM compra WHERE hecho = 0")}
    vistas = [_vista(p, necesita[p["id"]], p["id"] in cesta) for p in productos.values()]
    _rehacer_compra(c, productos, necesita)
    for v in vistas:
        p = productos[v["id"]]
        if v["estado"] in ("poco", "agotado") and not p["cesta_auto"]:
            if not v["en_cesta"]:
                _anadir(c, ahora, p, necesita[p["id"]])
                v["en_cesta"] = True
            v["cesta_auto"] = p["cesta_auto"] = ahora.isoformat(timespec="seconds")
        elif v["estado"] in ("ok", "sin_datos") and p["cesta_auto"]:
            v["cesta_auto"] = p["cesta_auto"] = None
        else:
            continue
        c.execute("UPDATE productos SET cesta_auto = ? WHERE id = ?", (p["cesta_auto"], p["id"]))
    c.commit()
    return vistas


def ver_uno(c, ahora: datetime, id: int) -> dict:
    p = next((p for p in ver(c, ahora) if p["id"] == id), None)
    if not p:
        raise HTTPException(404, "Ese producto no está en la despensa")
    return p


def por_urgencia(c, ahora: datetime) -> list[dict]:
    """Solo lo de las existencias, con lo que antes se acaba primero."""
    filas = sorted(ver(c, ahora), key=lambda p: (URGENCIA[p["estado"]], p["dias_restantes"] is None, p["dias_restantes"] or 0))
    return [{k: p[k] for k in CAMPOS} for p in filas]


# --- cambios -----------------------------------------------------------------------------------------------------
def poner(c, ahora: datetime, id: int, existencias: float | None, delta: float | None, motivo: str | None) -> dict:
    """Un recuento («quedan 450 g», 0 si se ha acabado) o lo que entra o sale (delta)."""
    p = poner_al_dia(c, ahora).get(id)
    if not p:
        raise HTTPException(404, "Ese producto no está en la despensa")
    if existencias is None and p["existencias_g"] is None:
        raise HTTPException(400, "Sin existencias de partida: manda antes cuánto queda (existencias)")
    gramos = existencias * factor(p) if existencias is not None else max(0, p["existencias_g"] + delta * factor(p))
    c.execute("UPDATE productos SET existencias_g = ?, ultima_actualizacion = ?, existencias_motivo = ? WHERE id = ?",
              (gramos, ahora.isoformat(timespec="seconds"), motivo, id))
    c.commit()
    return ver_uno(c, ahora, id)


def configurar(c, ahora: datetime, id: int, cambios: dict) -> dict:
    """supermercado, unidad, consumo_extra_semanal (en la unidad del producto) y ajuste: lo que se mande.
    Lo gastado hasta ahora se descuenta antes, con los valores de antes."""
    p = poner_al_dia(c, ahora).get(id)
    if not p:
        raise HTTPException(404, "Ese producto no está en la despensa")
    if cambios.get("unidad") == "ud" and not gramos_unidad(p):
        raise HTTPException(400, f"«{p['nombre']}» no tiene ración guardada: sin ella no se sabe cuánto pesa una unidad")
    if cambios.get("unidad") == "envase" and not por_envase(p):
        raise HTTPException(400, f"«{p['nombre']}» no tiene envase de peso fijo (envase y envase_g)")
    campos = dict(cambios)
    if "consumo_extra_semanal" in campos:
        campos["consumo_extra_g"] = campos.pop("consumo_extra_semanal") * factor({**p, **cambios})
    c.execute(f"UPDATE productos SET {', '.join(f'{k} = ?' for k in campos)} WHERE id = ?", (*campos.values(), id))
    c.commit()
    return ver_uno(c, ahora, id)


def a_la_cesta(c, ahora: datetime, id: int) -> dict:
    """Añade el producto a la compra con lo que falta para los próximos 7 días, en envases. Si ya está pendiente,
    devuelve ese artículo (`ya_estaba`)."""
    p = poner_al_dia(c, ahora).get(id)
    if not p:
        raise HTTPException(404, "Ese producto no está en la despensa")
    fila = c.execute("SELECT * FROM compra WHERE producto_id = ? AND hecho = 0", (id,)).fetchone()
    ya_estaba = fila is not None
    if not ya_estaba:
        fila = _anadir(c, ahora, p, uso_semana(c, ahora, {id: p})[id])
    c.commit()
    return {**articulo(fila, {id: p}), "ya_estaba": ya_estaba}


def _anadir(c, ahora: datetime, p: dict, necesita: float):
    """Pone el producto en la compra con lo que falta para los próximos 7 días (`necesita`, en gramos), en envases; sin
    consumo, un envase (sin commit)."""
    cant = cantidad(p, necesita) or (f"1 × {p['envase']}" if p["envase"] else None)
    cur = c.execute("INSERT INTO compra (articulo, cantidad, origen, supermercado, producto_id) "
                    "VALUES (?, ?, 'despensa', ?, ?)", (p["nombre"], cant, p["supermercado"], p["id"]))
    return c.execute("SELECT * FROM compra WHERE id = ?", (cur.lastrowid,)).fetchone()


# --- compra ------------------------------------------------------------------------------------------------------
def articulo(fila, productos: dict[int, dict]) -> dict:
    """Un artículo de la compra con lo que sumó a la despensa al comprarlo (`sumado`, en `unidad`). `unidad` es null
    si no tiene producto."""
    d = dict(fila)
    p = productos.get(d["producto_id"])
    gramos = d.pop("sumado_g")
    return {**d, "sumado": en_unidad(p, gramos) if p else None, "unidad": unidad_de(p) if p else None,
            "envase_palabra": envase_palabra(p) if p else None,
            "hace_falta": not (d["cantidad"] or "").startswith(YA_NO)}


def comprado(c, ahora: datetime, id: int, hecho: bool, cantidad: float | None) -> str:
    """Al marcar un artículo, suma lo comprado a su producto; al desmarcarlo o corregir la cantidad (en la unidad del
    producto), deshace lo que sumó. Si no había existencias puestas, empiezan con lo comprado (y al desmarcarlo vuelve a
    estar sin datos). Sin commit. Devuelve qué ha pasado: sumado, iniciado (no había datos), restado, sin_cantidad (no
    se sabe cuánto es), sin_producto o sin_cambios."""
    productos = poner_al_dia(c, ahora)
    fila = c.execute("SELECT * FROM compra WHERE id = ?", (id,)).fetchone()   # ya dentro de la transacción
    p = productos.get(fila["producto_id"]) if fila else None
    if not p:
        return "sin_producto"
    antes, habia = fila["sumado_g"], p["existencias_g"]
    if not hecho:
        suma = None
    elif cantidad is not None:
        suma = cantidad * factor(p)
    else:
        suma = antes if fila["hecho"] else gramos_comprados(fila["cantidad"], p)
    if hecho and (suma is None or habia is None and not suma):
        return "sin_cantidad"
    if suma == antes:
        return "sin_cambios"
    quedan = max(0, (habia or 0) + (suma or 0) - (antes or 0))
    # PRIMERA: todo lo que hay viene de compras, sin ningún recuento; si se deshacen, no es que se haya agotado
    motivo = PRIMERA if habia is None or habia > 0 and p["existencias_motivo"] == PRIMERA else "compra"
    if not hecho and not quedan and motivo == PRIMERA:
        quedan = motivo = None
    c.execute("UPDATE productos SET existencias_g = ?, ultima_actualizacion = ?, existencias_motivo = ? WHERE id = ?",
              (quedan, ahora.isoformat(timespec="seconds"), motivo, p["id"]))
    c.execute("UPDATE compra SET sumado_g = ? WHERE id = ?", (suma, id))
    return "restado" if not hecho else "iniciado" if habia is None else "sumado"
