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
  el consumo extra hasta el viaje siguiente al próximo de su súper (`necesidades`, ver «Viajes») menos lo que hay, en
  envases. Así se añade (cesta, menú) y así se rehace la cantidad de cada artículo pendiente con producto cada vez que
  se lee (`ver`): baja al consumir, sube si el menú pide más y, si ya hay de sobra, la línea se queda marcada «ya no
  hace falta» (no se borra). Lo comprado no se toca; sin existencias o sin consumo no hay cuenta y la línea se queda
  como esté.
- Viajes (`plan_viajes`, regla voraz de docs/estudio-viajes-compra.md): cuándo se acaba cada cosa se mira toma a toma
  (`agotamientos`: el menú de cada día, o la plantilla, a su hora, y el extra según pasa el tiempo; no la media), y
  cada súper va el último día abierto en que llega a tiempo lo primero que solo se compra allí (comprado a mediodía,
  `HORA_COMPRA`; lo perecedero, el día antes de que se acabe salvo que ese día cierre y aguante hasta el siguiente
  abierto; lo online, con sus días de envío) o, si nada aprieta antes, por costumbre (`CADENCIA` desde la última
  compra allí, que se apunta al marcar algo comprado; sin compras, desde hoy). Lo que se puede comprar en varios
  (`supermercado` preferido + `alternativos`, o «donde sea») va al primer viaje que llegue a tiempo (si empatan, al
  preferido); si ninguno llega, aprieta el de su preferido (o el más cercano). En cada viaje se lleva lo que no aguanta
  hasta el siguiente (fecha + cadencia), para cubrir hasta ese siguiente con su margen (un ciclo: la cadencia de su
  súper, el Mas 14 días, y como mucho su vida útil; más el día de margen de lo perecedero y el envío): así lo comprado
  no hace adelantar el viaje siguiente. Solo lo marcado de acopio (`acopio_ciclos`, 1 por defecto: la despensa no es
  ilimitada) se compra para más ciclos. Lo agotado que nada gasta no fuerza viaje ni se lleva: sale en «revisar». La
  agenda no cuenta: valen todos los días salvo domingos y `CERRADO`.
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
          "envase_palabra", "existencias_g", "supermercado", "alternativos", "en_cesta", "consumo_extra_semanal",
          "ajuste", "envase", "envase_g", "vida_util_dias", "vida_util", "acopio_ciclos",
          "ultima_actualizacion", "existencias_motivo", "cesta_auto")

# --- viajes al súper (ver «Viajes» abajo) ---
FISICOS = ("Dia", "Mercadona", "Mas")   # a los que se va; lo «donde sea» se compra en cualquiera de ellos
CADENCIA = {"Dia": 7, "Mercadona": 7, "Mas": 14, "HSN": None}   # días entre viajes por costumbre (perfil: cadencia_compra)
ENVIO = {"HSN": 3}   # los online: días de envío, que se piden de antes (perfil: envio_dias)
HORIZONTE = 14       # lo que mira el plan: un pedido sin costumbre (HSN) que no hace falta en estos días no sale
VENTANA = 35         # días en que se mira, toma a toma, cuándo se acaba cada cosa (lo más lejos: el siguiente del Mas)
HORA_COMPRA = 12     # se compra a mediodía: llega a tiempo para lo que se acaba a partir de esa hora
# Días que aguanta un producto una vez comprado, si no tiene los suyos (`vida_util_dias`); nunca se compra para más.
# Por debajo de PERECEDERO días es perecedero: se va un día antes de que se acabe
VIDA_UTIL = {"fruta_verdura": 7, "lacteos": 7, "proteina": 7, "otros": 7, "cereales": 60, "salsas": 180,
             "snacks": 90, "bebidas": 90}
PERECEDERO = 30
CERRADO = {"01-01", "01-06", "05-01", "08-15", "10-12", "11-01", "12-06", "12-08", "12-25"}   # festivos nacionales
CIERRA_ANTES = {"12-24", "12-31"}
DIAS_SEMANA = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")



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
def tomas_del_menu(c, desde: datetime, hasta: datetime, productos: dict[int, dict]) -> list[tuple[datetime, dict[int, float]]]:
    """Las tomas del menú de después de `desde` y hasta `hasta`, por hora: cuándo y cuántos gramos gasta de cada
    producto (sin el ajuste)."""
    platos = {f["id"]: json.loads(f["ingredientes"]) for f in c.execute("SELECT id, ingredientes FROM platos")}
    por_semana, plantilla = {}, []
    for f in c.execute("SELECT semana, dias FROM menus ORDER BY id"):
        if f["semana"]:
            por_semana.setdefault(f["semana"], json.loads(f["dias"]))   # el primero, como en la pantalla del menú
        else:
            plantilla = json.loads(f["dias"])
    tomas = []
    for n in range((hasta.date() - desde.date()).days + 1):
        dia: date = desde.date() + timedelta(days=n)
        menu = por_semana.get((dia - timedelta(days=dia.weekday())).isoformat(), plantilla)
        for t in menu[dia.weekday()] if dia.weekday() < len(menu) else []:
            cuando = datetime.combine(dia, time(HORAS[t["momento"]]))
            if not desde < cuando <= hasta:
                continue
            gasta: dict[int, float] = {}
            for ing in platos.get(t.get("plato_id"), []):
                p = productos.get(ing.get("producto_id"))
                if p and ing.get("comprar") is not False:
                    gasta[p["id"]] = gasta.get(p["id"], 0) + (gramos_ingrediente(ing, p) or 0) * t.get("raciones", 1)
            tomas.append((cuando, gasta))
    return sorted(tomas, key=lambda x: x[0])


def uso_del_menu(c, desde: datetime, hasta: datetime, productos: dict[int, dict]) -> dict[int, float]:
    """Gramos de cada producto que el menú gasta en las tomas de después de `desde` y hasta `hasta`."""
    uso: dict[int, float] = {}
    for _, gasta in tomas_del_menu(c, desde, hasta, productos):
        for i, g in gasta.items():
            uso[i] = uso.get(i, 0) + g
    return uso


def agotamientos(c, ahora: datetime, productos: dict[int, dict]) -> dict[int, datetime | None]:
    """Cuándo se acaba cada producto, toma a toma: el menú de cada día (o la plantilla) a su hora y el consumo extra
    según pasa el tiempo, por su ajuste. Es la hora de la primera toma que ya no se cubre (o en la que el extra deja
    de tener), None si no se acaba en `VENTANA` días o no hay existencias."""
    fin = ahora + timedelta(days=VENTANA)
    tomas = [*tomas_del_menu(c, ahora, fin, productos), (fin, {})]
    agota: dict[int, datetime | None] = {}
    for p in productos.values():
        quedan, desde, agota[p["id"]] = p["existencias_g"], ahora, None
        if quedan is None:
            continue
        extra = p["consumo_extra_g"] / 7 * p["ajuste"]   # gramos al día
        for cuando, gasta in tomas:
            dias = (cuando - desde) / timedelta(days=1)
            if extra and quedan - extra * dias < -.5:
                agota[p["id"]] = desde + timedelta(days=max(0, quedan) / extra)
                break
            quedan, desde = quedan - extra * dias, cuando
            g = gasta.get(p["id"], 0) * p["ajuste"]
            if g and quedan - g < -.5:   # medio gramo: lo que se pierde redondeando
                agota[p["id"]] = cuando
                break
            quedan -= g
    return agota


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


# --- viajes ------------------------------------------------------------------------------------------------------
def migrar(c) -> None:
    """Acopio por producto (2026-12-22, encargo 47): la columna, 1 para todo y, en la BD de Eloy, 2 para la passata.
    Se borra desplegado."""
    columnas = {f["name"] for f in c.execute("PRAGMA table_info(productos)")}
    if "acopio_ciclos" in columnas:
        return
    c.execute("ALTER TABLE productos ADD COLUMN acopio_ciclos INTEGER NOT NULL DEFAULT 1")
    c.execute("UPDATE productos SET acopio_ciclos = 2 WHERE id = 7 AND nombre LIKE '%passata%'")
    c.commit()


def alternativos(p: dict) -> list[str]:
    """Los otros súper donde se puede comprar, además del suyo (`supermercado`, el preferido)."""
    return [s for s in json.loads(p.get("alternativos") or "[]") if s != p["supermercado"]]


def supers_de(p: dict) -> list[str]:
    """Dónde se compra, el preferido primero; «donde sea», en cualquiera de los físicos."""
    return [p["supermercado"], *alternativos(p)] if p["supermercado"] else alternativos(p) or list(FISICOS)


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


def fecha_corta(dia: date, hoy: date) -> str:
    n = (dia - hoy).days
    return "hoy" if n == 0 else "mañana" if n == 1 else f"{DIAS_SEMANA[dia.weekday()]} {dia.day}"


def _ajustes_compra(c) -> tuple[dict, dict, dict[str, date]]:
    """Cadencia y días de envío por súper (los del perfil sobre los de siempre) y la última compra en cada uno."""
    fila = c.execute("SELECT datos FROM perfil WHERE id = 1").fetchone()
    perfil = json.loads(fila[0]) if fila else {}
    ultimas = {s: date.fromisoformat(f) for s, f in c.execute("SELECT supermercado, fecha FROM ultimas_compras")}
    return {**CADENCIA, **perfil.get("cadencia_compra", {})}, {**ENVIO, **perfil.get("envio_dias", {})}, ultimas


def viaje_hecho(c, ahora: datetime, super_: str | None) -> None:
    """Apunta que hoy se ha comprado en ese súper: su costumbre cuenta desde aquí (sin commit)."""
    if super_:
        c.execute("INSERT INTO ultimas_compras (supermercado, fecha) VALUES (?, ?) ON CONFLICT(supermercado) DO UPDATE "
                  "SET fecha = max(fecha, excluded.fecha)", (super_, ahora.date().isoformat()))


def _planificar(c, ahora: datetime, productos: dict[int, dict], vistas: dict[int, dict],
                agota: dict[int, datetime | None]) -> dict[str, dict]:
    """El próximo viaje a cada súper y qué productos van en él (regla voraz, ver el docstring del módulo)."""
    hoy = ahora.date()
    cadencia, envio, ultimas = _ajustes_compra(c)
    supers = [*FISICOS, *(s for s in cadencia if s not in FISICOS)]

    def ultimo_abierto(dia: date, s: str) -> date:
        while dia > hoy and not abierto(dia, s):
            dia -= timedelta(days=1)
        return dia

    def tope(p: dict, s: str) -> date | None:
        """El último día en que comprarlo en `s` llega a tiempo: comprado a mediodía (y con su envío, si es online)
        antes de que se acabe."""
        if not agota[p["id"]]:
            return None
        cuando = agota[p["id"]] - timedelta(days=envio.get(s, 0))
        return max(hoy, cuando.date() - timedelta(days=cuando.time() < time(HORA_COMPRA)))

    def limite(p: dict, s: str) -> date | None:
        """El día en que hay que ir a por él: lo perecedero, el día antes de que se acabe; si ese día `s` cierra, el
        último en que llega a tiempo (que lo que aguanta hasta el sábado no adelante el viaje al jueves por el
        festivo del viernes)."""
        if not (dia := tope(p, s)):
            return None
        antes = max(hoy, (agota[p["id"]] - timedelta(days=envio.get(s, 0))).date() - timedelta(days=1)) \
            if perecedero(p) else dia
        return antes if abierto(antes, s) else ultimo_abierto(dia, s)

    def viaje(s: str, fijos: list[dict]) -> dict:
        aprietan = sorted((lim, p["nombre"], p["id"], p) for p in fijos if (lim := limite(p, s)))
        cad = cadencia.get(s)
        costumbre = max(hoy, (ultimas[s] if s in ultimas else hoy) + timedelta(days=cad)) if cad else None
        lim, causa = (aprietan[0][0], aprietan[0][3]) if aprietan else (None, None)
        por_limite = lim is not None and (costumbre is None or lim < costumbre)
        objetivo = tope(causa, s) if por_limite else costumbre
        if objetivo is None or objetivo > hoy + timedelta(days=HORIZONTE):
            return {"supermercado": s, "fecha": None, "online": s in ENVIO, "por": None, "adelantado": False,
                    "costumbre": costumbre, "siguiente": None, "motivo": f"sin prisa: nada se acaba en {HORIZONTE} días",
                    "nota": None}
        fecha = lim if por_limite else ultimo_abierto(objetivo, s)
        while not abierto(fecha, s):   # hoy cierra: el primero que abra
            fecha += timedelta(days=1)
        if por_limite:
            motivo = f"se acaba {causa['nombre']} {fecha_corta(agota[causa['id']].date(), hoy)}"
            if envio.get(s):
                motivo += f" (envío ~{envio[s]} días)"
        else:
            motivo = f"costumbre: cada {cad} días" + (
                f" (última compra {fecha_corta(ultimas[s], hoy)})" if s in ultimas and ultimas[s] < hoy else "")
        cierra = next((d for n in range(1, (objetivo - fecha).days + 1)
                       if not abierto(d := fecha + timedelta(days=n), s)), None)
        if cierra:
            motivo += f"; {fecha_corta(cierra, hoy)} cierra"
        return {"supermercado": s, "fecha": fecha, "online": s in ENVIO, "por": "se_acaba" if por_limite else "costumbre",
                "adelantado": por_limite and costumbre is not None, "costumbre": costumbre,
                "siguiente": fecha + timedelta(days=cad or HORIZONTE), "motivo": motivo,
                "nota": "horario reducido" if fecha.strftime("%m-%d") in CIERRA_ANTES and s not in ENVIO else None}

    fijos = {s: [p for p in productos.values() if supers_de(p) == [s]] for s in supers}
    viajes = {s: viaje(s, fijos[s]) for s in supers}
    # lo que se puede comprar en varios: al primer viaje que llegue a tiempo; si ninguno, aprieta el suyo
    asignado = {i: s for s in supers for i in (p["id"] for p in fijos[s])}
    for p in productos.values():
        if p["id"] in asignado:
            continue
        cands = [s for s in supers_de(p) if s in viajes]
        llegan = []
        for orden, s in enumerate(cands):
            fecha, lim = viajes[s]["fecha"], limite(p, s)
            if fecha and (lim is None or fecha <= lim):
                llegan.append((fecha, orden, s))
        llegan.sort()
        if llegan:
            asignado[p["id"]] = llegan[0][2]
            continue
        prefe = cands[0] if p["supermercado"] or alternativos(p) else min(
            cands, key=lambda s: (viajes[s]["fecha"] or date.max, cands.index(s)))
        asignado[p["id"]] = prefe
        fijos[prefe].append(p)
        viajes[prefe] = viaje(prefe, fijos[prefe])
    for v in viajes.values():
        s = v["supermercado"]
        v["productos"] = [i for i, x in asignado.items() if x == s]
        v["llevar"], v["revisar"] = [], []
        if not v["fecha"]:
            continue
        for i in v["productos"]:   # lo que no aguanta hasta el viaje siguiente
            p, vista = productos[i], vistas[i]
            if vista["estado"] == "sin_datos" or vista["estado"] == "agotado" and not agota[i]:
                v["revisar"].append(i)   # sin contar, o a cero sin que nada lo gaste: que lo mire, no fuerza nada
            elif (lim := limite(p, s)) and lim < v["siguiente"]:
                v["llevar"].append(i)
        v["llevar"].sort(key=lambda i: (agota[i], productos[i]["nombre"]))
        v["se_acaba"] = {i: agota[i] for i in v["llevar"]}
    return viajes


def _gasto_hasta(c, ahora: datetime, productos: dict[int, dict], hasta: dict[int, datetime]) -> dict[int, float]:
    """Gramos que gasta cada producto desde ahora hasta `hasta[id]`: menú y extra, por su ajuste."""
    gasto, usos = {}, {}
    for i, fin in hasta.items():
        if fin not in usos:
            usos[fin] = uso_del_menu(c, ahora, fin, productos)
        gasto[i] = _gasto(productos[i], usos[fin], (fin - ahora) / timedelta(days=1))
    return gasto


def _necesidades(c, ahora: datetime, productos: dict[int, dict], viajes: dict[str, dict]) -> dict[int, float]:
    """Gramos que hay que tener de cada producto: lo que se gasta hasta el viaje siguiente al próximo de su súper (un
    ciclo; `acopio_ciclos` si está marcado de acopio; como mucho su vida útil), y con su margen (un día lo perecedero
    y el envío lo online), comprado a mediodía. Así lo que se compra en un viaje no hace ir antes del siguiente."""
    hoy, envio, hasta = ahora.date(), _ajustes_compra(c)[1], {}
    for v in viajes.values():
        fecha = v["fecha"] or hoy
        ciclo = (v["siguiente"] - fecha).days if v["fecha"] else HORIZONTE
        for i in v["productos"]:
            p = productos[i]
            dias = min(p["acopio_ciclos"] * ciclo, vida_util(p)) + perecedero(p) + envio.get(v["supermercado"], 0)
            hasta[i] = max(ahora, datetime.combine(fecha + timedelta(days=dias), time(HORA_COMPRA)))
    return _gasto_hasta(c, ahora, productos, hasta)


def _calcular(c, ahora: datetime) -> tuple[dict[int, dict], dict[int, dict], dict[str, dict], dict[int, float]]:
    """Productos al día, sus vistas, el plan de viajes y lo que hace falta de cada uno (sin commit)."""
    productos = poner_al_dia(c, ahora)
    semana = uso_semana(c, ahora, productos)
    agota = agotamientos(c, ahora, productos)
    cesta = {f[0] for f in c.execute("SELECT producto_id FROM compra WHERE hecho = 0")}
    vistas = {i: _vista(p, semana[i], i in cesta) for i, p in productos.items()}
    viajes = _planificar(c, ahora, productos, vistas, agota)
    return productos, vistas, viajes, _necesidades(c, ahora, productos, viajes)


# --- lecturas ----------------------------------------------------------------------------------------------------
def _vista(p: dict, gasto_semana: float, en_cesta: bool) -> dict:
    """El producto con sus existencias en su unidad, lo que duran y su estado."""
    diario, quedan = gasto_semana / DIAS, p["existencias_g"]
    dias = quedan / diario if diario and quedan is not None else None
    estado = ("sin_datos" if quedan is None else "agotado" if not en_unidad(p, quedan)   # 0, tal como se enseña
              else "poco" if dias is not None and dias <= AVISO_DIAS else "ok")
    return {**{k: v for k, v in p.items() if k not in ("existencias_g", "consumo_extra_g")},
            "alternativos": alternativos(p), "vida_util": vida_util(p),
            "existencias": en_unidad(p, quedan), "unidad": unidad_de(p), "envase_palabra": envase_palabra(p),
            "existencias_g": None if quedan is None else round(quedan), "unidad_peso": "ml" if es_liquido(p) else "g",
            "consumo_extra_semanal": en_unidad(p, p["consumo_extra_g"]), "consumo_diario": en_unidad(p, diario),
            "dias_restantes": None if dias is None else round(dias, 1), "estado": estado, "en_cesta": en_cesta}


def ver(c, ahora: datetime) -> list[dict]:
    """Todos los productos, por nombre, con sus existencias al día. Lo que queda poco pasa a la compra, y la cantidad
    de lo pendiente en la compra se rehace con lo que hay y lo que se va a gastar hasta su viaje siguiente."""
    return _ver(c, ahora)[0]


def _ver(c, ahora: datetime) -> tuple[list[dict], dict[int, dict], dict[str, dict], dict[int, float]]:
    productos, por_id, viajes, necesita = _calcular(c, ahora)
    vistas = list(por_id.values())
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
    return vistas, productos, viajes, necesita


def plan_viajes(c, ahora: datetime) -> list[dict]:
    """El próximo viaje a cada súper, por fecha (los que no hacen falta, al final): cuándo, por qué y qué llevar.
    Contrato de `GET /api/compra/plan` (lo lee Jarvis para avisar por viaje): ver el README."""
    vistas, productos, viajes, necesita = _ver(c, ahora)
    vistas = {v["id"]: v for v in vistas}
    hoy = ahora.date()
    orden = sorted(viajes.values(), key=lambda v: (v["fecha"] or date.max, v["supermercado"] not in FISICOS))
    llevados = {i for v in orden for i in v["llevar"]}
    revisados = {i for v in orden for i in v["revisar"]}   # lo que la despensa añadió sola, ahí y no también aquí
    primero = next((v["supermercado"] for v in orden if v["fecha"] and v["supermercado"] in FISICOS), None)
    apuntados: dict[str, list] = {}
    for f in c.execute("SELECT * FROM compra WHERE hecho = 0 ORDER BY articulo"):
        if f["producto_id"] in llevados or (f["cantidad"] or "").startswith(YA_NO) or \
                f["producto_id"] in revisados and f["origen"] == "despensa":
            continue
        apuntados.setdefault(f["supermercado"] or primero, []).append(
            {"id": f["id"], "articulo": f["articulo"], "cantidad": f["cantidad"]})

    def fecha(d: date | None) -> str | None:
        return d.isoformat() if d else None

    def lleva(i: int, viaje: dict) -> dict:
        p, v = productos[i], vistas[i]
        return {"producto_id": i, "nombre": p["nombre"], "cantidad": _a_comprar(p, necesita[i]),
                "estado": v["estado"], "dias_restantes": v["dias_restantes"], "en_cesta": v["en_cesta"],
                "se_acaba": fecha(viaje["se_acaba"][i].date()),
                "acopio_ciclos": p["acopio_ciclos"], "movil": len(supers_de(p)) > 1}
    return [{"supermercado": v["supermercado"], "fecha": fecha(v["fecha"]),
             "cuando": fecha_corta(v["fecha"], hoy) if v["fecha"] else None,
             "dias": (v["fecha"] - hoy).days if v["fecha"] else None, "online": v["online"], "por": v["por"],
             "adelantado": v["adelantado"], "motivo": v["motivo"], "nota": v["nota"],
             "costumbre": fecha(v["costumbre"]), "siguiente": fecha(v["siguiente"]),
             "llevar": [lleva(i, v) for i in v["llevar"]],
             "revisar": [{"producto_id": i, "nombre": productos[i]["nombre"]} for i in v["revisar"]],
             "apuntados": apuntados.get(v["supermercado"], []) if v["fecha"] else []}
            for v in orden]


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
    """supermercado, alternativos, unidad, consumo_extra_semanal (en la unidad del producto), ajuste, vida_util_dias y
    acopio_ciclos: lo que se mande.
    Lo gastado hasta ahora se descuenta antes, con los valores de antes."""
    p = poner_al_dia(c, ahora).get(id)
    if not p:
        raise HTTPException(404, "Ese producto no está en la despensa")
    if cambios.get("unidad") == "ud" and not gramos_unidad(p):
        raise HTTPException(400, f"«{p['nombre']}» no tiene ración guardada: sin ella no se sabe cuánto pesa una unidad")
    if cambios.get("unidad") == "envase" and not por_envase(p):
        raise HTTPException(400, f"«{p['nombre']}» no tiene envase de peso fijo (envase y envase_g)")
    campos = dict(cambios)
    if "alternativos" in campos:
        campos["alternativos"] = json.dumps(campos["alternativos"]) if campos["alternativos"] else None
    if "consumo_extra_semanal" in campos:
        campos["consumo_extra_g"] = campos.pop("consumo_extra_semanal") * factor({**p, **cambios})
    c.execute(f"UPDATE productos SET {', '.join(f'{k} = ?' for k in campos)} WHERE id = ?", (*campos.values(), id))
    c.commit()
    return ver_uno(c, ahora, id)


def a_la_cesta(c, ahora: datetime, id: int) -> dict:
    """Añade el producto a la compra con lo que falta hasta su viaje siguiente (`necesidades`), en envases. Si ya está
    pendiente, devuelve ese artículo (`ya_estaba`)."""
    productos, _, _, necesita = _calcular(c, ahora)
    p = productos.get(id)
    if not p:
        c.rollback()
        raise HTTPException(404, "Ese producto no está en la despensa")
    fila = c.execute("SELECT * FROM compra WHERE producto_id = ? AND hecho = 0", (id,)).fetchone()
    ya_estaba = fila is not None
    if not ya_estaba:
        fila = _anadir(c, ahora, p, necesita[id])
    c.commit()
    return {**articulo(fila, {id: p}), "ya_estaba": ya_estaba}


def necesidades(c, ahora: datetime) -> tuple[dict[int, dict], dict[int, float]]:
    """Los productos al día y lo que hace falta de cada uno hasta su viaje siguiente, en gramos (la base de
    `cantidad`). Abre la transacción, como `poner_al_dia`: quien llama hace el commit."""
    productos, _, _, necesita = _calcular(c, ahora)
    return productos, necesita


def _a_comprar(p: dict, necesita: float) -> str | None:
    """La cantidad con que entra en la compra: la calculada o, sin consumo, un envase."""
    return cantidad(p, necesita) or (f"1 × {p['envase']}" if p["envase"] else None)


def _anadir(c, ahora: datetime, p: dict, necesita: float):
    """Pone el producto en la compra con lo que falta hasta su viaje siguiente (`necesita`, en gramos), en envases; sin
    consumo, un envase (sin commit)."""
    cant = _a_comprar(p, necesita)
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
