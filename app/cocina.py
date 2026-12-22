"""Cocina: gustos (lo que come y lo que no), despensa (productos con sus macros), platos, menús, lista de la compra y
lo que ha probado. Es la parte que hace que las propuestas sean comida que Eloy se va a comer.

- Gustos: un alimento por fila con su nivel (no, a_veces, me_gusta) y un matiz («solo si no se nota»).
- Despensa: productos con macros por 100 g y su ración (de la etiqueta, de Open Food Facts o estimados). Con ellos,
  una comida se apunta con gramos o unidades y las cuentas son exactas. Cada uno con su categoría (de Open Food Facts
  o por el nombre) y, si tiene código de barras, la foto de Open Food Facts guardada en datos/fotos (se baja una vez;
  es una caché: POST /api/productos/fotos la rehace).
- Existencias: lo que queda de cada producto y lo que dura (app/existencias.py).
- Platos: comidas de siempre, con macros por ración e ingredientes (para la lista de la compra) y su tipo
  (desayuno, primero, principal, acompañamiento, postre, merienda); si no se da, se deduce del nombre. Sus
  porciones son las cantidades que tienen sentido al apuntarlo, en su unidad («4 croquetas» = 0,67 raciones,
  «1 yogur», «½ pizza»): la ración es a lo que van los macros.
- Menús: semanas (o plantillas) de platos por día y momento; su lista de la compra suma los ingredientes. Cada toma
  sale con su cantidad y los gramos reales de cada ingrediente por sus raciones (0,83 de una pasta de 150 g → 125 g).
- Compra: cada artículo con su supermercado (Dia, Mercadona, Mas, HSN o ninguno: «Donde sea»); los que salen de un menú
  heredan el de su producto de la despensa.
- Probados: lo que ha probado y qué tal; al valorarlo, pasa a sus gustos.
"""
import hashlib
import json
import re
import time
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from . import existencias
from .cantidades import (clave, contable, cuanto, envase_de, gramos_ingrediente, gramos_unidad, para_comprar,
                         sumar_cantidades)

ESQUEMA = """
CREATE TABLE IF NOT EXISTS gustos (clave TEXT PRIMARY KEY, alimento TEXT NOT NULL, nivel TEXT NOT NULL,
    matiz TEXT, actualizado TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS productos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, marca TEXT,
    codigo TEXT UNIQUE, kcal REAL NOT NULL, proteina REAL NOT NULL, hidratos REAL NOT NULL, grasa REAL NOT NULL,
    azucares REAL, fibra REAL, sal REAL, racion_g REAL, racion TEXT, fuente TEXT NOT NULL, nota TEXT,
    categoria TEXT, foto TEXT, envase TEXT, envase_g REAL, supermercado TEXT,
    existencias_g REAL, unidad TEXT, consumo_extra_g REAL NOT NULL DEFAULT 0,
    ajuste REAL NOT NULL DEFAULT 1, ultima_actualizacion TEXT, existencias_motivo TEXT, cesta_auto TEXT,
    vida_util_dias INTEGER, alternativos TEXT, acopio_ciclos INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS platos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL UNIQUE, kcal REAL NOT NULL,
    proteina REAL NOT NULL, hidratos REAL NOT NULL, grasa REAL NOT NULL, ingredientes TEXT NOT NULL DEFAULT '[]',
    preparacion TEXT, nota TEXT, tipo TEXT, porciones TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS menus (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, semana TEXT, dias TEXT NOT NULL,
    autor TEXT NOT NULL DEFAULT 'eloy');
CREATE TABLE IF NOT EXISTS compra (id INTEGER PRIMARY KEY, articulo TEXT NOT NULL, cantidad TEXT,
    hecho INTEGER NOT NULL DEFAULT 0, origen TEXT, supermercado TEXT, producto_id INTEGER,
    sumado_g REAL);
CREATE TABLE IF NOT EXISTS ultimas_compras (supermercado TEXT PRIMARY KEY, fecha TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS probados (id INTEGER PRIMARY KEY, alimento TEXT NOT NULL, fecha TEXT NOT NULL,
    valoracion TEXT, nota TEXT, propuesto INTEGER NOT NULL DEFAULT 0, parecido_a TEXT);
"""
Supermercado = Literal["Dia", "Mercadona", "Mas", "HSN"]   # sin él (None), «Donde sea»
NIVELES = ("no", "a_veces", "me_gusta")
DE_VALORACION = {"me_gusta": "me_gusta", "normal": "a_veces", "no": "no"}
MOMENTOS = ("desayuno", "media_manana", "comida", "merienda", "cena", "picoteo")
TRANSPORTE_OFF = None   # los tests ponen aquí un httpx.MockTransport
OFF = "https://world.openfoodfacts.org/api/v2/product/{codigo}.json"
OFF_BUSCAR = "https://es.openfoodfacts.org/cgi/search.pl"
OFF_CAMPOS = "product_name,brands,nutriments,serving_size,serving_quantity,image_front_url,categories_tags,quantity"
FOTOS_OFF = re.compile(r"^https://images\.openfoodfacts\.org/[\w./-]+\.(jpg|jpeg|png|webp)$")
CATEGORIAS = ("proteina", "lacteos", "cereales", "fruta_verdura", "snacks", "bebidas", "salsas", "otros")
# Por las categorías de Open Food Facts (en:…) y, si no hay, por palabras del nombre. La primera que encaje.
_POR_OFF = [("bebidas", ("beverages", "waters", "drinks", "sodas")), ("lacteos", ("dair", "milk", "yogurt", "cheese")),
            ("proteina", ("meats", "fishes", "seafood", "eggs", "legumes", "poultries", "tofu")),
            ("snacks", ("snack", "sweet", "chocolate", "biscuit", "confectioner", "dessert", "cocoa")),
            ("cereales", ("cereals", "breads", "pastas", "rices", "breakfast-cereals")),
            ("fruta_verdura", ("fruits", "vegetables", "plant-based-foods-and-beverages")),
            ("salsas", ("sauces", "condiments", "fats", "oils", "spreads"))]
_POR_NOMBRE = [("bebidas", "agua refresco zumo cerveza bebida cafe te isotonica"),
               ("lacteos", "leche yogur yogurt queso kefir skyr cuajada nata requeson batido"),
               ("proteina", "pollo pavo ternera cerdo jamon lomo atun salmon merluza huevo claras gamba proteina whey "
                            "garbanzo lenteja alubia tofu seitan bacalao sardina caballa"),
               ("snacks", "chocolate galleta barrita patatas fritas snack chuche helado bolleria crema cacahuete"),
               ("cereales", "pan arroz pasta macarron espagueti avena cereal tortita harina quinoa cuscus wrap tortilla "
                          "pizza masa piadina fideo estrellita galleta-salada biscote"),
               ("fruta_verdura", "platano manzana fruta verdura ensalada tomate lechuga espinaca brocoli patata "
                                 "zanahoria pimiento cebolla naranja fresa arandano aguacate"),
               ("salsas", "salsa aceite mayonesa ketchup mostaza vinagre caldo pure passata tomate-frito")]


TIPOS = ("desayuno", "primero", "principal", "acompanamiento", "postre", "merienda")
_TIPO_POR_NOMBRE = [("desayuno", "desayuno tostada tostadas avena porridge cereales"),
                    ("merienda", "merienda batido snack tentempie picoteo"),
                    ("postre", "postre flan natillas helado tarta bizcocho fruta"),
                    ("primero", "sopa crema caldo ensalada gazpacho salmorejo pure consome menestra"),
                    ("acompanamiento", "patatas patata guarnicion acompanamiento verduras pimientos champinones")]


def tipo_de(nombre: str) -> str:
    """El tipo de un plato por su nombre: si lo dice («… de postre», «Desayuno: …») ese; si no, por lo que va antes
    de «con», «y» o «+» («Burger con patatas» es un principal, «Patatas al horno» un acompañamiento); si nada encaja,
    plato principal."""
    palabras = re.findall(r"[a-z0-9]+", clave(nombre))
    for tipo in ("desayuno", "merienda", "postre"):
        if tipo in palabras:
            return tipo
    cabeza = re.split(r"\b(?:con|y)\b|\+", clave(nombre))[0]
    for p in re.findall(r"[a-z0-9]+", cabeza):
        for tipo, claves in _TIPO_POR_NOMBRE:
            if p in claves.split():
                return tipo
    return "principal"


def categoria_de(nombre: str, etiquetas: list[str] | None = None) -> str:
    """Primero el nombre (en español, lo que mejor dice qué es: «skyr» es un lácteo aunque Open Food Facts lo tenga
    entre los postres) y, si no dice nada, las categorías de Open Food Facts."""
    palabras = re.findall(r"[a-z0-9]+", clave(nombre))
    for p in palabras:   # la primera palabra que diga algo: en español va primero lo que es («pizza de jamón y queso»)
        for cat, claves in _POR_NOMBRE:
            if {p, p.rstrip("s"), p.removesuffix("es")} & set(claves.split()):
                return cat
    etiquetas = [e.split(":", 1)[-1] for e in (etiquetas or [])]
    for cat, claves in _POR_OFF:
        if any(k in e for e in etiquetas for k in claves):
            return cat
    return "otros"
MACROS = ("kcal", "proteina", "hidratos", "grasa")


# --- modelos -----------------------------------------------------------------------------------------------------
class Gusto(BaseModel):
    alimento: str = Field(min_length=1, max_length=100)
    nivel: Literal["no", "a_veces", "me_gusta"]
    matiz: str | None = Field(None, max_length=300)


class Producto(BaseModel):
    nombre: str = Field(min_length=1, max_length=150)
    marca: str | None = Field(None, max_length=100)
    codigo: str | None = Field(None, pattern=r"^\d{6,14}$")
    kcal: float = Field(ge=0, le=900)            # todo por 100 g (o 100 ml)
    proteina: float = Field(ge=0, le=100)
    hidratos: float = Field(ge=0, le=100)
    grasa: float = Field(ge=0, le=100)
    azucares: float | None = Field(None, ge=0, le=100)
    fibra: float | None = Field(None, ge=0, le=100)
    sal: float | None = Field(None, ge=0, le=100)
    racion_g: float | None = Field(None, gt=0, le=2000)
    racion: str | None = Field(None, max_length=100)   # «1 yogur», «2 rebanadas»
    fuente: Literal["etiqueta", "openfoodfacts", "estimado"] = "etiqueta"
    nota: str | None = Field(None, max_length=300)
    categoria: Literal["proteina", "lacteos", "cereales", "fruta_verdura", "snacks", "bebidas", "salsas",
                       "otros"] | None = None   # sin ella, se deduce del nombre
    envase: str | None = Field(None, max_length=60)        # cómo se compra: «paquete de 225 g», «pack de 4», «1 l»
    envase_g: float | None = Field(None, gt=0, le=50000)   # cuánto trae (g o ml), para la lista de la compra
    supermercado: Supermercado | None = None   # dónde se compra; si no se manda al cambiarlo, se conserva
    acopio_ciclos: int | None = Field(None, ge=1, le=3)   # para cuántos viajes se compra (sin él: 1, o se conserva)


class AjustesProducto(BaseModel):
    """Solo se cambia lo que se manda; supermercado null lo deja «Donde sea», unidad null, la que le toque, y
    vida_util_dias null, la de su categoría. acopio_ciclos: para cuántos viajes se compra (1, hasta el siguiente)."""
    supermercado: Supermercado | None = None
    alternativos: list[Supermercado] | None = Field(None, max_length=3)   # otros súper donde se puede comprar
    vida_util_dias: int | None = Field(None, ge=1, le=3650)   # lo que aguanta comprado (sin él, por la categoría)
    acopio_ciclos: int = Field(1, ge=1, le=3)   # para cuántos viajes se compra: 1, hasta el siguiente; más, acopio
    unidad: Literal["envase", "ud", "g", "ml"] | None = None
    consumo_extra_semanal: float = Field(0, ge=0, le=100000)   # lo que gasta fuera del menú, en su unidad
    ajuste: float = Field(1, gt=0, le=10)                      # factor sobre el consumo estimado


class Existencias(BaseModel):
    """Una de las dos, en la unidad del producto."""
    existencias: float | None = Field(None, ge=0, le=100000)   # lo que queda (0: se ha acabado)
    delta: float | None = Field(None, ge=-100000, le=100000)   # lo que entra o sale
    motivo: str | None = Field(None, max_length=200)


class Ingrediente(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    cantidad: str | None = Field(None, max_length=60)   # por ración: «120 g», «1 lata»
    producto_id: int | None = None
    gramos: float | None = Field(None, gt=0, le=5000)   # por ración, en g o ml (para sumar en la compra)
    comprar: bool = True                                # False: no va a la lista (casero, lo hace otro…)


class Porcion(BaseModel):
    texto: str = Field(min_length=1, max_length=40)     # «4 croquetas», «½ pizza», «150 g»
    raciones: float = Field(gt=0, le=10)                 # cuántas raciones del plato son


# El nombre de un plato dice qué es, no cuánto ni cuándo: la cantidad va en las porciones (y las raciones del menú) y
# la comida en el `tipo` o en el momento del menú. «Tortilla francesa (2 huevos)» con 2 raciones salía «· 4 huevos», y
# «Yogur proteico de postre» salía igual en la comida y en la cena.
_COMIDAS = r"desayuno|almuerzo|comida|merienda|cena|picoteo|postre|media ma[nñ]ana"
_NOMBRE_CON_CUANDO = re.compile(rf"^\s*(?:{_COMIDAS})\b[^:]{{0,30}}:|\((?:{_COMIDAS})\)|\b(?:de|para|en el|en la) (?:{_COMIDAS})\b",
                                re.IGNORECASE)
_NOMBRE_CON_CUANTO = re.compile(r"^\s*\d|\(\s*\d")


def nombre_de_plato(nombre: str) -> str:
    """El nombre limpio, o ValueError con lo que sobra y dónde va."""
    nombre = " ".join(nombre.split())
    if _NOMBRE_CON_CUANDO.search(nombre):
        raise ValueError("el nombre no lleva la comida («Desayuno:», «de postre», «(almuerzo)»): va en `tipo` y en el "
                         "momento del menú")
    if _NOMBRE_CON_CUANTO.search(nombre):
        raise ValueError("el nombre no lleva cantidades («3 minipizzas», «(2 huevos)»): van en `porciones` y en las "
                         "raciones del menú")
    return nombre


class Plato(BaseModel):
    nombre: str = Field(min_length=1, max_length=120)
    kcal: float = Field(ge=0, le=5000)                  # por ración
    proteina: float = Field(ge=0, le=500)
    hidratos: float = Field(ge=0, le=1000)
    grasa: float = Field(ge=0, le=500)
    ingredientes: list[Ingrediente] = []
    preparacion: str | None = Field(None, max_length=2000)
    nota: str | None = Field(None, max_length=300)
    tipo: Literal["desayuno", "primero", "principal", "acompanamiento", "postre", "merienda"] | None = None
    porciones: list[Porcion] = Field([], max_length=8)   # sin ellas, «1 ración»

    @field_validator("nombre")
    @classmethod
    def _nombre(cls, v: str) -> str:
        return nombre_de_plato(v)


class Toma(BaseModel):
    momento: Literal["desayuno", "media_manana", "comida", "merienda", "cena", "picoteo"]
    plato_id: int | None = None
    descripcion: str | None = Field(None, max_length=200)   # si no es un plato guardado
    raciones: float = Field(1, gt=0, le=10)


class Menu(BaseModel):
    nombre: str = Field(min_length=1, max_length=120)
    semana: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")   # el lunes; sin semana, es una plantilla
    dias: list[list[Toma]] = Field(min_length=1, max_length=7)            # [lunes, martes, …]
    autor: Literal["eloy", "jarvis"] = "eloy"


class Articulo(BaseModel):
    articulo: str = Field(min_length=1, max_length=120)
    cantidad: str | None = Field(None, max_length=60)
    supermercado: Supermercado | None = None
    producto_id: int | None = None   # de la despensa; si no se manda, se busca por el nombre


class CambioArticulo(BaseModel):
    """Solo se cambia lo que se manda; supermercado null lo deja «Donde sea»."""
    hecho: bool = False
    supermercado: Supermercado | None = None
    cantidad_comprada: float | None = Field(None, ge=0, le=100000)   # en la unidad del producto; sin ella, la de la lista


class Probado(BaseModel):
    alimento: str = Field(min_length=1, max_length=100)
    fecha: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    valoracion: Literal["me_gusta", "normal", "no"] | None = None   # None: propuesto, sin probar aún
    nota: str | None = Field(None, max_length=300)
    propuesto: bool = False
    parecido_a: str | None = Field(None, max_length=100)   # el alimento que ya le gusta del que se parte


# --- el momento de cada comida -----------------------------------------------------------------------------------
def menu_de(c, dia: date) -> tuple[dict | None, list[dict]]:
    """El menú de la semana de un día (el primero, si hay varios) y lo planeado para ese día."""
    lunes = dia - timedelta(days=dia.weekday())
    f = c.execute("SELECT * FROM menus WHERE semana = ? ORDER BY id LIMIT 1", (lunes.isoformat(),)).fetchone()
    m = _fila(f) if f else None
    return m, (m["dias"][dia.weekday()] if m and dia.weekday() < len(m["dias"]) else [])


def momento_de(c, cuando: str, plato_id: int | None = None) -> str:
    """El momento de una comida que se apunta sin decirlo. Por la hora (antes de las 11, desayuno; de 13, media
    mañana; de 17, comida; de 20, merienda; luego, cena), pero si ese día hay menú, uno de sus momentos: el del plato
    si está en él y, si no, el más cercano a esa hora (a igual distancia, el de antes: el desayuno de las 11:15 sigue
    siendo el desayuno si el menú no tiene media mañana)."""
    h = int(cuando[11:13])
    base = MOMENTOS.index("desayuno" if h < 11 else "media_manana" if h < 13 else "comida" if h < 17 else
                          "merienda" if h < 20 else "cena")
    _, tomas = menu_de(c, date.fromisoformat(cuando[:10]))
    tomas = [t for t in tomas if t.get("momento") in MOMENTOS]
    del_plato = [t["momento"] for t in tomas if plato_id is not None and t.get("plato_id") == plato_id]
    posibles = del_plato or [t["momento"] for t in tomas if t["momento"] != "picoteo"]
    if not posibles:
        return MOMENTOS[base]
    return min(posibles, key=lambda m: (abs(MOMENTOS.index(m) - base), MOMENTOS.index(m)))


# --- comidas desde la despensa o los platos ----------------------------------------------------------------------
def macros_de(c, producto_id: int | None, gramos: float | None, unidades: float | None,
              plato_id: int | None, raciones: float | None) -> tuple[dict, str, str | None]:
    """Macros, descripción y cantidad de una comida hecha con un producto de la despensa o un plato guardado."""
    if plato_id is not None:
        p = c.execute("SELECT * FROM platos WHERE id = ?", (plato_id,)).fetchone()
        if not p:
            raise HTTPException(404, "Ese plato no existe")
        r = raciones or 1
        return {k: round(p[k] * r, 1) for k in MACROS}, p["nombre"], cantidad_plato(json.loads(p["porciones"]), r)
    p = c.execute("SELECT * FROM productos WHERE id = ?", (producto_id,)).fetchone()
    if not p:
        raise HTTPException(404, "Ese producto no está en la despensa")
    if gramos is None:
        if not p["racion_g"]:
            raise HTTPException(400, f"«{p['nombre']}» no tiene ración guardada: di los gramos")
        gramos = p["racion_g"] * (unidades or 1)
    nombre = p["nombre"] + (f" ({p['marca']})" if p["marca"] else "")
    return {k: round(p[k] * gramos / 100, 1) for k in MACROS}, nombre, f"{gramos:g} g"


def cantidad_plato(porciones: list[dict], raciones: float) -> str:
    """Lo comido en la unidad del plato («150 g», «2 yogures»); sin porción que encaje, «×1,5» o «1 ración»."""
    x = next((x for x in porciones if abs(x["raciones"] - raciones) < 0.02), None)
    return x["texto"] if x else "1 ración" if raciones == 1 else f"×{raciones:g}".replace(".", ",")


def ingredientes_en(plato: dict, raciones: float, productos: dict[int, dict]) -> list[dict]:
    """Los ingredientes de `raciones` del plato en gramos reales (redondeados) y, si su producto se cuenta (huevos,
    yogures), en unidades; sin gramos conocidos, gramos None y la cantidad de una ración tal cual."""
    salida = []
    for ing in plato["ingredientes"]:
        prod = productos.get(ing.get("producto_id"))
        g = gramos_ingrediente(ing, prod)
        x = {"nombre": ing["nombre"], "producto_id": ing.get("producto_id"),
             "gramos": int(g * raciones + 0.5) if g else None}
        if g and prod and contable(prod):
            x["unidades"] = round(g * raciones / gramos_unidad(prod), 1)
        if not g:
            x["cantidad_racion"] = ing.get("cantidad")
        salida.append(x)
    return salida


def completar_tomas(tomas: list[dict], platos: dict[int, dict], productos: dict[int, dict]) -> dict:
    """Pone a cada toma su plato, cantidad e ingredientes en gramos, y devuelve lo que suman. Las tomas sin plato
    (una descripción, «fuera») no tienen macros: van en `sin_macros`."""
    suma = dict.fromkeys(MACROS, 0.0)
    sin_macros = 0
    for t in tomas:
        p, raciones = platos.get(t.get("plato_id")), t.get("raciones") or 1
        t["plato"] = p["nombre"] if p else None
        if not p:
            sin_macros += 1
            continue
        t["cantidad"] = cantidad_plato(p["porciones"], raciones)
        t["ingredientes"] = ingredientes_en(p, raciones, productos)
        for k in MACROS:
            suma[k] += p[k] * raciones
    return {**{k: round(v) for k, v in suma.items()}, "sin_macros": sin_macros}


def platos_y_productos(c) -> tuple[dict[int, dict], dict[int, dict]]:
    return ({f["id"]: _fila(f) for f in c.execute("SELECT * FROM platos")},
            {f["id"]: dict(f) for f in c.execute("SELECT * FROM productos")})


def _fila(f) -> dict:
    d = dict(f)
    for k in ("ingredientes", "dias", "porciones"):
        if k in d and isinstance(d[k], str):
            d[k] = json.loads(d[k])
    return d


RELLENO = {"para", "o", "y", "de", "del", "con", "sin", "la", "el", "los", "las", "en", "a", "al", "e", "x"}
# Para casar la lista de la compra con productos e ingredientes: sin marcas ni súper, singular a lo bruto
NO_CUENTAN = RELLENO | {"dia", "mercadona", "mas", "hsn", "hacendado", "molino", "crudo", "normal", "normales",
                        "las", "que", "haya"}


def palabras(texto: str) -> set[str]:
    """«Queso en lonchas cuadradas (Dia)» → {queso, loncha, cuadrada}."""
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in re.findall(r"[a-zñ]+", clave(texto)) if w not in NO_CUENTAN and len(w) > 2}


def producto_del_articulo(articulo: str, productos: list[dict]) -> int | None:
    """El producto de la despensa que nombra el artículo («Picos de pan El Molino (normales)» → Picos de pan): el
    más concreto cuyas palabras están todas en el artículo."""
    p = palabras(articulo)
    hay = [x for x in productos if palabras(x["nombre"]) and palabras(x["nombre"]) <= p]
    return max(hay, key=lambda x: len(palabras(x["nombre"])))["id"] if hay else None


def contiene(a: set, b: set) -> bool:
    """Uno de los dos nombres dice todo lo del otro (y algo dice)."""
    return bool(a and b) and (a <= b or b <= a)


def en_la_lista(ing: dict, p: dict | None, pendientes: list[dict], productos: dict[int, dict]) -> bool:
    """El ingrediente está pendiente en la compra. Con producto en los dos lados, por producto; si el artículo es de
    un producto y el ingrediente no, solo si el ingrediente es al menos igual de concreto («Pan» no es el pan de
    hamburguesa); si no, por el nombre (el del producto, si el ingrediente lo tiene)."""
    w = palabras(ing["nombre"]) | (palabras(p["nombre"]) if p else set())
    for a in pendientes:
        pa = productos.get(a["producto_id"])
        if pa and p:
            if pa["id"] == p["id"]:
                return True
        elif pa:
            if palabras(pa["nombre"]) and palabras(pa["nombre"]) <= w:
                return True
        elif contiene(palabras(a["articulo"]), palabras(p["nombre"] if p else ing["nombre"])):
            return True
    return False


def faltan_en(plato: dict, productos: dict[int, dict], pendientes: list[dict], raciones: float = 1) -> list[str]:
    """Los ingredientes del plato que no hay en casa. Si se sabe cuánto queda de su producto (existencias), falta
    cuando se ha acabado o no llega a esas raciones; si no se sabe, cuando está pendiente en la lista de la compra."""
    por_nombre = {clave(p["nombre"]): p for p in productos.values()}
    faltan = []
    for ing in plato["ingredientes"]:
        if ing.get("comprar") is False:
            continue
        p = productos.get(ing.get("producto_id")) or por_nombre.get(clave(ing["nombre"]))
        if p and p["existencias_g"] is not None:
            falta = p["existencias_g"] <= 0 or p["existencias_g"] < (gramos_ingrediente(ing, p) or 0) * raciones
        else:
            falta = en_la_lista(ing, p, pendientes, productos)
        if falta:
            faltan.append(ing["nombre"])
    return faltan


def no_le_gusta(plato: dict, gustos_no: list[str]) -> bool:
    """El plato lleva algo que no come: todas las palabras de un gusto «no» están en su nombre o sus ingredientes."""
    w = palabras(plato["nombre"]).union(*(palabras(i["nombre"]) for i in plato["ingredientes"]))
    return any(palabras(g) and palabras(g) <= w for g in gustos_no)


def opciones_para_completar(c, productos: dict[int, dict]) -> list[dict]:
    """Lo que se puede comer en casa para completar el día: cada porción guardada de cada plato (o 1 ración si no
    tiene) que no sea un desayuno, no lleve nada que no le guste y cuyos ingredientes haya en casa para esa porción.
    Cada una con sus macros, su cantidad y los gramos de sus ingredientes."""
    pendientes = [dict(a) for a in c.execute("SELECT articulo, producto_id FROM compra WHERE hecho = 0")]
    gustos_no = [f["alimento"] for f in c.execute("SELECT alimento FROM gustos WHERE nivel = 'no'")]
    opciones = []
    for f in c.execute("SELECT * FROM platos ORDER BY nombre"):
        p = _fila(f)
        if p["tipo"] == "desayuno" or no_le_gusta(p, gustos_no):
            continue
        for x in p["porciones"] or [{"texto": "1 ración", "raciones": 1}]:
            r = x["raciones"]
            if faltan_en(p, productos, pendientes, r):
                continue
            opciones.append({"plato_id": p["id"], "nombre": p["nombre"], "tipo": p["tipo"], "cantidad": x["texto"],
                             "raciones": r, **{k: round(p[k] * r, 1) for k in MACROS},
                             "ingredientes": ingredientes_en(p, r, productos)})
    return opciones


def _off(codigo: str) -> dict | None:
    """El producto de Open Food Facts con ese código (solo sale del servidor el código), o None."""
    with httpx.Client(timeout=10, transport=TRANSPORTE_OFF, headers={"User-Agent": "salud-casero/1.0"}) as cli:
        resp = cli.get(OFF.format(codigo=codigo), params={"fields": OFF_CAMPOS})
    datos = resp.json() if resp.status_code == 200 else {}
    return datos.get("product") or None


def _off_buscar(texto: str) -> list[dict]:
    """Productos de Open Food Facts con foto que encajan con un texto (nombre y marca; solo sale eso)."""
    with httpx.Client(timeout=20, transport=TRANSPORTE_OFF, headers={"User-Agent": "salud-casero/1.0"}) as cli:
        for intento in range(3):   # su búsqueda da 503 a ratos: se reintenta un par de veces
            resp = cli.get(OFF_BUSCAR, params={"search_terms": texto, "json": 1, "page_size": 12,
                                               "fields": "code,product_name,brands,image_front_url"})
            if resp.status_code != 503:
                break
            time.sleep(1.5 * (intento + 1) * (TRANSPORTE_OFF is None))
    if resp.status_code >= 500:
        resp.raise_for_status()
    if resp.status_code != 200:
        return []
    return [{"codigo": x.get("code"), "nombre": x.get("product_name") or "", "marca": x.get("brands") or "",
             "url": x["image_front_url"]}
            for x in resp.json().get("products", []) if FOTOS_OFF.match(x.get("image_front_url") or "")]


def _guardar_foto(c, fotos: Path, id: int, datos: bytes, ext: str) -> None:
    """Guarda la foto de un producto con un nombre nuevo (para que el móvil no enseñe la vieja de caché)."""
    destino = fotos / "productos"
    destino.mkdir(parents=True, exist_ok=True)
    viejo = c.execute("SELECT foto FROM productos WHERE id = ?", (id,)).fetchone()
    nombre = f"{id}-{hashlib.sha1(datos).hexdigest()[:8]}.{ext}"
    (destino / nombre).write_bytes(datos)
    if viejo and viejo["foto"] and viejo["foto"] != nombre:
        (destino / viejo["foto"]).unlink(missing_ok=True)
    c.execute("UPDATE productos SET foto = ? WHERE id = ?", (nombre, id))
    c.commit()


def crear_router(bd, fotos: Path, ahora) -> APIRouter:
    r = APIRouter(prefix="/api")

    def _bajar_foto(c, id: int, codigo: str | None, url: str | None = None) -> None:
        """Baja la foto de Open Food Facts a datos/fotos/productos/<id>.<ext>. Si falla, el producto sigue sin foto."""
        try:
            if not url and codigo:
                url = (_off(codigo) or {}).get("image_front_url")
            if not url or not FOTOS_OFF.match(url):
                return
            with httpx.Client(timeout=15, transport=TRANSPORTE_OFF, follow_redirects=False) as cli:
                resp = cli.get(url)
            if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("image/") \
                    or len(resp.content) > 3_000_000:
                return
        except httpx.HTTPError:
            return
        _guardar_foto(c, fotos, id, resp.content, url.rsplit(".", 1)[-1])

    # --- gustos ----------------------------------------------------------------------------------------------------
    @r.get("/gustos")
    def ver_gustos():
        with closing(bd()) as c:
            filas = [dict(f) for f in c.execute("SELECT alimento, nivel, matiz FROM gustos ORDER BY clave")]
        return {n: [{k: f[k] for k in ("alimento", "matiz")} for f in filas if f["nivel"] == n] for n in NIVELES}

    @r.put("/gustos")
    def poner_gusto(g: Gusto):
        with closing(bd()) as c:
            c.execute("INSERT INTO gustos (clave, alimento, nivel, matiz) VALUES (?, ?, ?, ?) ON CONFLICT(clave) DO "
                      "UPDATE SET alimento = excluded.alimento, nivel = excluded.nivel, matiz = excluded.matiz, "
                      "actualizado = datetime('now')", (clave(g.alimento), g.alimento.strip(), g.nivel, g.matiz))
            c.commit()
        return g

    @r.delete("/gustos/{alimento}")
    def quitar_gusto(alimento: str):
        with closing(bd()) as c:
            if not c.execute("DELETE FROM gustos WHERE clave = ?", (clave(alimento),)).rowcount:
                raise HTTPException(404, "Ese alimento no está en sus gustos")
            c.commit()
        return Response(status_code=204)

    # --- despensa --------------------------------------------------------------------------------------------------
    def _campos(p: Producto) -> dict:
        """Las columnas de un producto mandado entero; sin acopio_ciclos, el de la tabla (1, o el que ya tenía)."""
        campos = {**p.model_dump(), "categoria": p.categoria or categoria_de(p.nombre)}
        if campos["acopio_ciclos"] is None:
            del campos["acopio_ciclos"]
        return campos

    @r.get("/productos")
    def buscar_productos(q: str | None = None):
        with closing(bd()) as c:
            filas = existencias.ver(c, ahora())
        if q:
            palabras = clave(q).split()
            filas = [f for f in filas if all(p in clave(f"{f['nombre']} {f['marca'] or ''} {f['codigo'] or ''}")
                                             for p in palabras)]
        return filas

    @r.post("/productos", status_code=201)
    def guardar_producto(p: Producto):
        with closing(bd()) as c:
            if p.codigo:
                previo = c.execute("SELECT id FROM productos WHERE codigo = ?", (p.codigo,)).fetchone()
                if previo:   # el mismo código de barras: se actualiza
                    return cambiar_producto(previo["id"], p)
            campos = _campos(p)
            cur = c.execute(f"INSERT INTO productos ({', '.join(campos)}) VALUES ({', '.join('?' * len(campos))})",
                            tuple(campos.values()))
            c.commit()
            if p.codigo:
                _bajar_foto(c, cur.lastrowid, p.codigo)
            return existencias.ver_uno(c, ahora(), cur.lastrowid)

    @r.put("/productos/{id}")
    def cambiar_producto(id: int, p: Producto):
        campos = _campos(p)
        if "supermercado" not in p.model_fields_set:   # p. ej. al volver a leer la etiqueta
            del campos["supermercado"]
        with closing(bd()) as c:
            if not c.execute(f"UPDATE productos SET {', '.join(f'{k} = ?' for k in campos)} WHERE id = ?",
                             (*campos.values(), id)).rowcount:
                raise HTTPException(404, "Ese producto no está en la despensa")
            c.commit()
            f = c.execute("SELECT * FROM productos WHERE id = ?", (id,)).fetchone()
            if p.codigo and not f["foto"]:
                _bajar_foto(c, id, p.codigo)
            return existencias.ver_uno(c, ahora(), id)

    @r.patch("/productos/{id}")
    def ajustar_producto(id: int, d: AjustesProducto):
        cambios = d.model_dump(exclude_unset=True)
        if not cambios:
            raise HTTPException(400, f"Nada que cambiar: manda {', '.join(AjustesProducto.model_fields)}")
        with closing(bd()) as c:
            return existencias.configurar(c, ahora(), id, cambios)

    @r.put("/productos/{id}/existencias")
    def poner_existencias(id: int, e: Existencias):
        if (e.existencias is None) == (e.delta is None):
            raise HTTPException(400, "Manda existencias (lo que queda) o delta (lo que entra o sale)")
        with closing(bd()) as c:
            return existencias.poner(c, ahora(), id, e.existencias, e.delta, e.motivo)

    @r.post("/productos/{id}/cesta")
    def anadir_a_la_cesta(id: int):
        with closing(bd()) as c:
            return existencias.a_la_cesta(c, ahora(), id)

    @r.get("/despensa/existencias")
    def ver_existencias():
        with closing(bd()) as c:
            return existencias.por_urgencia(c, ahora())

    @r.get("/despensa/alertas")
    def ver_alertas():
        """Lo que se ha acabado o le quedan 3 días o menos."""
        with closing(bd()) as c:
            return [p for p in existencias.por_urgencia(c, ahora()) if p["estado"] in ("agotado", "poco")]

    @r.delete("/productos/{id}")
    def borrar_producto(id: int):
        with closing(bd()) as c:
            f = c.execute("SELECT foto FROM productos WHERE id = ?", (id,)).fetchone()
            if not f:
                raise HTTPException(404, "Ese producto no está en la despensa")
            c.execute("DELETE FROM productos WHERE id = ?", (id,))
            c.commit()
        if f["foto"]:
            (fotos / "productos" / f["foto"]).unlink(missing_ok=True)
        return Response(status_code=204)

    @r.get("/productos/{id}/foto")
    def foto_producto(id: int):
        with closing(bd()) as c:
            f = c.execute("SELECT foto FROM productos WHERE id = ?", (id,)).fetchone()
        ruta = fotos / "productos" / f["foto"] if f and f["foto"] else None
        if not ruta or not ruta.is_file():
            raise HTTPException(404, "Sin foto")
        return FileResponse(ruta, headers={"Cache-Control": "public, max-age=604800"})

    def _producto(c, id: int) -> dict:
        return existencias.ver_uno(c, ahora(), id)

    @r.get("/productos/{id}/fotos-candidatas")
    def fotos_candidatas(id: int):
        """Fotos de Open Food Facts que pueden ser de este producto (por nombre y marca, y si no, solo nombre)."""
        with closing(bd()) as c:
            p = _producto(c, id)
        # Open Food Facts exige todas las palabras: de más concreta a más general, sin palabras de relleno
        palabras = [w for w in re.sub(r"\(.*?\)|[^\w\s]", " ", p["nombre"]).split()
                    if clave(w) not in RELLENO and not w.isdigit()]
        marca = (re.sub(r"\(.*?\)", "", p["marca"] or "").split() or [""])[0]
        busquedas = [" ".join(palabras[:n] + [marca]).strip() for n in (3, 2, 1) if marca and len(palabras) >= n]
        busquedas += [" ".join(palabras[:2])]
        vistos, salen, respondio = set(), [], False
        for texto in dict.fromkeys(b for b in busquedas if b):
            try:
                for x in _off_buscar(texto):
                    if x["url"] not in vistos:
                        vistos.add(x["url"])
                        salen.append(x)
            except httpx.HTTPError:
                continue
            respondio = True
            if len(salen) >= 3:
                break
        if not respondio:
            raise HTTPException(503, "Open Food Facts no responde ahora")
        return salen[:12]

    class FotoUrl(BaseModel):
        url: str

    @r.put("/productos/{id}/foto")
    def elegir_foto(id: int, f: FotoUrl):
        """Pone como foto una de Open Food Facts (solo de images.openfoodfacts.org)."""
        if not FOTOS_OFF.match(f.url):
            raise HTTPException(400, "Solo fotos de Open Food Facts")
        with closing(bd()) as c:
            _producto(c, id)
            _bajar_foto(c, id, None, f.url)
            p = _producto(c, id)
        if not p["foto"]:
            raise HTTPException(502, "No se ha podido bajar esa foto")
        return p

    @r.post("/productos/{id}/foto")
    async def subir_foto(id: int, request: Request):
        """Una foto hecha por Eloy (el cuerpo es la imagen: image/jpeg, png o webp; hasta 3 MB)."""
        tipo = request.headers.get("content-type", "")
        ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}.get(tipo)
        if not ext:
            raise HTTPException(415, "Tiene que ser una imagen JPEG, PNG o WebP")
        datos = await request.body()
        if not datos or len(datos) > 3_000_000:
            raise HTTPException(413, "La foto tiene que pesar menos de 3 MB")
        with closing(bd()) as c:
            _producto(c, id)
            _guardar_foto(c, fotos, id, datos, ext)
            return _producto(c, id)

    @r.post("/productos/fotos")
    def rehacer_fotos():
        """Baja las fotos que faltan (productos con código de barras sin foto, o cuya foto se ha perdido)."""
        with closing(bd()) as c:
            filas = [dict(f) for f in c.execute("SELECT id, codigo, foto FROM productos WHERE codigo IS NOT NULL")]
            for f in filas:
                if not f["foto"] or not (fotos / "productos" / f["foto"]).is_file():
                    _bajar_foto(c, f["id"], f["codigo"])
            return {"con_foto": c.execute("SELECT COUNT(*) FROM productos WHERE foto IS NOT NULL").fetchone()[0],
                    "productos": len(filas)}

    @r.get("/productos/codigo/{codigo}")
    def por_codigo(codigo: str):
        """El producto de la despensa con ese código de barras o, si no está, lo que diga Open Food Facts (sin
        guardarlo: se guarda con POST /productos, revisado). Solo sale del servidor el código de barras."""
        with closing(bd()) as c:
            f = c.execute("SELECT id FROM productos WHERE codigo = ?", (codigo,)).fetchone()
            if f:
                return {"en_despensa": True, "producto": existencias.ver_uno(c, ahora(), f["id"])}
        try:
            p = _off(codigo)
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Open Food Facts no responde ({type(e).__name__})")
        if not p:
            raise HTTPException(404, "Ese código no está en Open Food Facts: hace falta la foto de la etiqueta")
        n = p.get("nutriments") or {}

        def v(k):
            x = n.get(f"{k}_100g")
            return round(float(x), 1) if x not in (None, "") else None
        return {"en_despensa": False, "producto": {
            "nombre": p.get("product_name") or "", "marca": (p.get("brands") or "").split(",")[0] or None,
            "codigo": codigo, "kcal": v("energy-kcal"), "proteina": v("proteins"), "hidratos": v("carbohydrates"),
            "grasa": v("fat"), "azucares": v("sugars"), "fibra": v("fiber"), "sal": v("salt"),
            "racion_g": float(p["serving_quantity"]) if p.get("serving_quantity") else None,
            "racion": p.get("serving_size"), "fuente": "openfoodfacts", **envase_de(p.get("quantity")),
            "categoria": categoria_de(p.get("product_name") or "", p.get("categories_tags"))}}

    # --- platos ----------------------------------------------------------------------------------------------------
    @r.get("/platos")
    def ver_platos():
        """Cada plato con `faltan`: sus ingredientes que no hay en casa (por las existencias o, sin ellas, porque
        están pendientes en la compra)."""
        with closing(bd()) as c:
            productos = existencias.poner_al_dia(c, ahora())
            c.commit()
            pendientes = [dict(a) for a in c.execute("SELECT articulo, producto_id FROM compra WHERE hecho = 0")]
            platos = [_fila(f) for f in c.execute("SELECT * FROM platos ORDER BY nombre")]
        return [{**p, "faltan": faltan_en(p, productos, pendientes)} for p in platos]

    @r.post("/platos", status_code=201)
    def guardar_plato(p: Plato):
        datos = {**p.model_dump(), "tipo": p.tipo or tipo_de(p.nombre),
                 "ingredientes": json.dumps([i.model_dump() for i in p.ingredientes], ensure_ascii=False),
                 "porciones": json.dumps([x.model_dump() for x in p.porciones], ensure_ascii=False)}
        with closing(bd()) as c:
            c.execute(f"INSERT INTO platos ({', '.join(datos)}) VALUES ({', '.join('?' * len(datos))}) "
                      f"ON CONFLICT(nombre) DO UPDATE SET {', '.join(f'{k} = excluded.{k}' for k in datos)}",
                      tuple(datos.values()))
            c.commit()
            return _fila(c.execute("SELECT * FROM platos WHERE nombre = ?", (p.nombre,)).fetchone())

    @r.put("/platos/{id}")
    def cambiar_plato(id: int, p: Plato):
        """Cambia un plato entero, nombre incluido, sin perder su id (los menús y las comidas apuntadas lo siguen)."""
        datos = {**p.model_dump(), "tipo": p.tipo or tipo_de(p.nombre),
                 "ingredientes": json.dumps([i.model_dump() for i in p.ingredientes], ensure_ascii=False),
                 "porciones": json.dumps([x.model_dump() for x in p.porciones], ensure_ascii=False)}
        with closing(bd()) as c:
            if c.execute("SELECT 1 FROM platos WHERE nombre = ? AND id != ?", (p.nombre, id)).fetchone():
                raise HTTPException(409, f"Ya hay otro plato que se llama «{p.nombre}»")
            if not c.execute(f"UPDATE platos SET {', '.join(f'{k} = ?' for k in datos)} WHERE id = ?",
                             (*datos.values(), id)).rowcount:
                raise HTTPException(404, "Ese plato no existe")
            c.commit()
            return _fila(c.execute("SELECT * FROM platos WHERE id = ?", (id,)).fetchone())

    @r.delete("/platos/{id}")
    def borrar_plato(id: int):
        with closing(bd()) as c:
            if not c.execute("DELETE FROM platos WHERE id = ?", (id,)).rowcount:
                raise HTTPException(404, "Ese plato no existe")
            c.commit()
        return Response(status_code=204)

    # --- menús -----------------------------------------------------------------------------------------------------
    def _menu_completo(c, f) -> dict:
        """El menú con cada toma completa (plato, cantidad, ingredientes en gramos) y lo que suma cada día."""
        m = _fila(f)
        platos, productos = platos_y_productos(c)
        m["totales_dia"] = [{k: v for k, v in completar_tomas(dia, platos, productos).items() if k in MACROS}
                            for dia in m["dias"]]
        return m

    @r.get("/menu/hoy")
    def menu_del_dia(fecha: str | None = None):
        """Lo planeado para un día (hoy si no se dice) frente a lo apuntado, en una sola llamada para el widget del
        iPhone. Va por momentos (desayuno, comida…): cada plato del plan con su cantidad, kcal y proteína, y comida_id si
        se apuntó ese plato en ese momento (para poder quitarlo); en «otras», lo apuntado en ese momento que no es del
        plan (lo que comió en su lugar, p. ej. lo que Jarvis apunta de una foto), y en «comido», lo que suma todo."""
        try:
            dia = date.fromisoformat(fecha) if fecha else ahora().date()
        except ValueError:
            raise HTTPException(400, "fecha: AAAA-MM-DD") from None
        with closing(bd()) as c:
            m, tomas = menu_de(c, dia)
            apuntadas = [dict(x) for x in c.execute(
                "SELECT id, descripcion, cantidad, kcal, proteina, momento, plato_id FROM comidas "
                "WHERE cuando >= ? AND cuando < ? ORDER BY cuando", (dia.isoformat(), (dia + timedelta(days=1)).isoformat()))]
            platos, productos = platos_y_productos(c)
        comidas = []
        for momento in MOMENTOS:
            libres = [x for x in apuntadas if x["momento"] == momento]
            suyas = []
            for t in (t for t in tomas if t.get("momento") == momento):
                p, raciones = platos.get(t.get("plato_id")), t.get("raciones") or 1
                hecha = next((x for x in libres if p and x["plato_id"] == p["id"]), None)
                if hecha:
                    libres.remove(hecha)
                suyas.append({"plato_id": p["id"] if p else None, "nombre": p["nombre"] if p else t.get("descripcion") or "",
                              "raciones": raciones,
                              "cantidad": cantidad_plato(p["porciones"], raciones) if p else None,
                              "ingredientes": ingredientes_en(p, raciones, productos) if p else [],
                              "kcal": round(p["kcal"] * raciones) if p else None,
                              "proteina": round(p["proteina"] * raciones) if p else None,
                              "comida_id": hecha["id"] if hecha else None})
            otras = [{"comida_id": x["id"], "nombre": x["descripcion"], "cantidad": x["cantidad"], "kcal": round(x["kcal"]),
                      "proteina": round(x["proteina"])} for x in libres]
            if suyas or otras:
                comido = [x for x in apuntadas if x["momento"] == momento]
                comidas.append({"momento": momento, "kcal": sum(x["kcal"] or 0 for x in suyas),
                                "comido": round(sum(x["kcal"] for x in comido)), "platos": suyas, "otras": otras})
        return {"fecha": dia.isoformat(), "menu": m["nombre"] if m else None, "comidas": comidas,
                "kcal": sum(x["kcal"] for x in comidas),
                "proteina": sum(p["proteina"] or 0 for x in comidas for p in x["platos"]),
                "comido": {"kcal": round(sum(x["kcal"] for x in apuntadas)),
                           "proteina": round(sum(x["proteina"] for x in apuntadas))}}

    @r.get("/menus")
    def ver_menus(semana: str | None = None):
        with closing(bd()) as c:
            filas = c.execute("SELECT * FROM menus WHERE semana = ? ORDER BY id" if semana else
                              "SELECT * FROM menus ORDER BY semana IS NULL, semana DESC, id", (semana,) if semana else ())
            return [_menu_completo(c, f) for f in filas.fetchall()]

    def _comprobar_platos(c, menu: Menu):
        ids = {t.plato_id for dia in menu.dias for t in dia if t.plato_id is not None}
        existen = {f[0] for f in c.execute("SELECT id FROM platos")}
        if ids - existen:
            raise HTTPException(400, f"Platos que no existen: {sorted(ids - existen)}")
        if any(t.plato_id is None and not t.descripcion for dia in menu.dias for t in dia):
            raise HTTPException(400, "Cada toma necesita un plato_id o una descripción")

    @r.post("/menus", status_code=201)
    def guardar_menu(menu: Menu):
        with closing(bd()) as c:
            _comprobar_platos(c, menu)
            existencias.poner_al_dia(c, ahora())   # lo gastado hasta ahora, con el menú de antes
            cur = c.execute("INSERT INTO menus (nombre, semana, dias, autor) VALUES (?, ?, ?, ?)",
                            (menu.nombre, menu.semana, json.dumps([[t.model_dump() for t in d] for d in menu.dias],
                                                                  ensure_ascii=False), menu.autor))
            c.commit()
            return _menu_completo(c, c.execute("SELECT * FROM menus WHERE id = ?", (cur.lastrowid,)).fetchone())

    @r.put("/menus/{id}")
    def cambiar_menu(id: int, menu: Menu):
        with closing(bd()) as c:
            _comprobar_platos(c, menu)
            existencias.poner_al_dia(c, ahora())
            if not c.execute("UPDATE menus SET nombre = ?, semana = ?, dias = ?, autor = ? WHERE id = ?",
                             (menu.nombre, menu.semana, json.dumps([[t.model_dump() for t in d] for d in menu.dias],
                                                                   ensure_ascii=False), menu.autor, id)).rowcount:
                raise HTTPException(404, "Ese menú no existe")
            c.commit()
            return _menu_completo(c, c.execute("SELECT * FROM menus WHERE id = ?", (id,)).fetchone())

    @r.delete("/menus/{id}")
    def borrar_menu(id: int):
        with closing(bd()) as c:
            existencias.poner_al_dia(c, ahora())
            if not c.execute("DELETE FROM menus WHERE id = ?", (id,)).rowcount:
                raise HTTPException(404, "Ese menú no existe")
            c.commit()
        return Response(status_code=204)

    # --- lista de la compra ----------------------------------------------------------------------------------------
    @r.get("/compra")
    def ver_compra():
        """La lista, con lo que se acaba ya dentro (existencias.ver lo añade)."""
        with closing(bd()) as c:
            existencias.ver(c, ahora())
            productos = {x["id"]: dict(x) for x in c.execute("SELECT * FROM productos")}
            return [existencias.articulo(f, productos)
                    for f in c.execute("SELECT * FROM compra ORDER BY hecho, articulo")]

    @r.get("/compra/plan")
    def plan_de_compra():
        """Cuándo ir a cada súper y qué llevar (existencias.plan_viajes; el contrato, en el README)."""
        with closing(bd()) as c:
            return existencias.plan_viajes(c, ahora())

    @r.post("/compra", status_code=201)
    def anadir_compra(a: Articulo):
        """Con producto y existencias, la cantidad que se manda se cambia ya por la calculada (existencias.ver)."""
        with closing(bd()) as c:
            productos = [dict(x) for x in c.execute("SELECT * FROM productos")]
            pid = a.producto_id if a.producto_id in {x["id"] for x in productos} else \
                producto_del_articulo(a.articulo, productos)
            cur = c.execute("INSERT INTO compra (articulo, cantidad, origen, supermercado, producto_id) "
                            "VALUES (?, ?, 'a mano', ?, ?)", (a.articulo.strip(), a.cantidad, a.supermercado, pid))
            c.commit()
            existencias.ver(c, ahora())
            return existencias.articulo(c.execute("SELECT * FROM compra WHERE id = ?", (cur.lastrowid,)).fetchone(),
                                        {x["id"]: x for x in productos})

    @r.patch("/compra/{id}")
    def cambiar_compra(id: int, cambio: CambioArticulo):
        """Marcarlo suma lo comprado a las existencias de su producto (`cantidad_comprada` o lo que diga la lista);
        desmarcarlo lo resta. `cantidad_comprada` en uno ya marcado corrige lo sumado. `despensa` dice qué ha pasado con
        las existencias (existencias.comprado); null si no se ha tocado la compra."""
        campos = cambio.model_dump(exclude_unset=True)
        cantidad = campos.pop("cantidad_comprada", None)
        if not campos and cantidad is None:
            raise HTTPException(400, "Nada que cambiar: manda hecho, supermercado o cantidad_comprada")
        with closing(bd()) as c:
            fila = c.execute("SELECT * FROM compra WHERE id = ?", (id,)).fetchone()
            if not fila:
                raise HTTPException(404, "Ese artículo no está en la lista")
            hecho, despensa = campos.get("hecho", bool(fila["hecho"])), None
            if cantidad is not None and not hecho:
                raise HTTPException(400, "cantidad_comprada es para lo ya comprado (hecho: true)")
            if "hecho" in campos or cantidad is not None:
                despensa = existencias.comprado(c, ahora(), id, hecho, cantidad)
            if hecho and not fila["hecho"]:   # la costumbre de ese súper cuenta desde hoy
                existencias.viaje_hecho(c, ahora(), campos.get("supermercado", fila["supermercado"]))
            if campos:
                c.execute(f"UPDATE compra SET {', '.join(f'{k} = ?' for k in campos)} WHERE id = ?",
                          (*campos.values(), id))
            c.commit()
            productos = {x["id"]: dict(x) for x in c.execute("SELECT * FROM productos")}
            fila = c.execute("SELECT * FROM compra WHERE id = ?", (id,)).fetchone()
            return {**existencias.articulo(fila, productos), "despensa": despensa}

    @r.delete("/compra/{id}")
    def borrar_compra(id: int):
        with closing(bd()) as c:
            c.execute("DELETE FROM compra WHERE id = ?", (id,))
            c.commit()
        return Response(status_code=204)

    @r.post("/compra/limpiar")
    def limpiar_compra():
        """Quita lo ya comprado."""
        with closing(bd()) as c:
            n = c.execute("DELETE FROM compra WHERE hecho = 1").rowcount
            c.commit()
        return {"quitados": n}

    @r.post("/compra/desde-menu/{id}")
    def compra_de_menu(id: int):
        """Añade a la lista lo que hay que comprar para los platos del menú: por producto de la despensa (o por
        nombre), quitando lo que ya hay en casa y redondeando a envases («1 × paquete de 500 g · necesitas ~1,1 kg,
        tienes ~1 kg»). Con existencias, lo que hace falta es lo de siempre en la compra (existencias.cantidad: hasta
        el viaje siguiente al próximo de su súper, lo que se rehace al leer la lista); si en esos días no se gasta, lo
        de toda la semana de este menú. Lo que ya hay de sobra no se añade: va en `cubiertos` (cuánto hace falta y cuánto hay); lo que no tiene
        existencias apuntadas se compra entero y sale en `sin_datos`. Lo que no se sabe pesar va como texto («3 ×2»); lo que no
        se compra (comprar: false), fuera. Lo que ya estaba pendiente en la lista no se toca (`ya_estaban`) salvo
        para darle el supermercado de su producto si no tenía. Cada artículo nuevo hereda el de su producto."""
        with closing(bd()) as c:
            por_id, semana = existencias.necesidades(c, ahora())
            f = c.execute("SELECT * FROM menus WHERE id = ?", (id,)).fetchone()
            if not f:
                raise HTTPException(404, "Ese menú no existe")
            platos = {p["id"]: _fila(p) for p in c.execute("SELECT * FROM platos")}
            productos = list(por_id.values())
            menu = _fila(f)

            def producto_de(ing):
                if ing.get("producto_id") in por_id:
                    return por_id[ing["producto_id"]]
                k = clave(ing["nombre"])
                return next((x for x in productos if clave(x["nombre"]) == k), None)

            juntos: dict[str, dict] = {}
            for dia in menu["dias"]:
                for t in dia:
                    p = platos.get(t.get("plato_id"))
                    for ing in (p["ingredientes"] if p else []):
                        if ing.get("comprar") is False:
                            continue
                        prod = producto_de(ing)
                        k = f"p{prod['id']}" if prod else clave(ing["nombre"])
                        j = juntos.setdefault(k, {"nombre": prod["nombre"] if prod else ing["nombre"], "prod": prod,
                                                  "gramos": 0.0, "veces": {}})
                        g = gramos_ingrediente(ing, prod)
                        r = t.get("raciones", 1)
                        if g:
                            j["gramos"] += g * r
                        else:
                            cant = ing.get("cantidad") or "1 ración"
                            j["veces"][cant] = j["veces"].get(cant, 0) + r
            pendientes: dict[str, list[int]] = {}
            for a in c.execute("SELECT id, articulo FROM compra WHERE hecho = 0"):
                pendientes.setdefault(clave(a["articulo"]), []).append(a["id"])
            nuevos, cubiertos, sin_datos, ya_estaban = [], [], [], 0
            for j in juntos.values():
                prod = j["prod"]
                supermercado = prod["supermercado"] if prod else None
                if clave(j["nombre"]) in pendientes:
                    if supermercado:
                        c.executemany("UPDATE compra SET supermercado = ? WHERE id = ? AND supermercado IS NULL",
                                      [(supermercado, i) for i in pendientes[clave(j["nombre"])]])
                    ya_estaban += 1
                    continue
                tienes = prod["existencias_g"] if prod else None
                if prod and tienes is None:
                    sin_datos.append(j["nombre"])
                vivo = existencias.cantidad(prod, semana[prod["id"]]) if prod and j["gramos"] else None
                gramos = semana[prod["id"]] if vivo else j["gramos"]
                cubre = bool(gramos) and tienes is not None and gramos - tienes < .5
                if cubre and not j["veces"]:
                    cubiertos.append({"articulo": j["nombre"], "necesitas": cuanto(gramos, prod),
                                      "tienes": cuanto(tienes, prod), "necesitas_g": round(gramos),
                                      "existencias_g": round(tienes)})
                    continue
                partes = [] if cubre or not gramos else [vivo or para_comprar(j["nombre"], gramos, prod, tienes or 0)]
                if j["veces"]:
                    partes.append(sumar_cantidades(j["veces"]))
                cantidad = " + ".join(partes)
                c.execute("INSERT INTO compra (articulo, cantidad, origen, supermercado, producto_id) "
                          "VALUES (?, ?, ?, ?, ?)", (j["nombre"], cantidad, f"menú {menu['nombre']}", supermercado,
                                                     j["prod"]["id"] if j["prod"] else None))
                nuevos.append({"articulo": j["nombre"], "cantidad": cantidad, "supermercado": supermercado,
                               "sin_datos": bool(prod) and tienes is None})
            c.commit()
        return {"anadidos": nuevos, "ya_estaban": ya_estaban, "cubiertos": cubiertos, "sin_datos": sin_datos}

    # --- probados --------------------------------------------------------------------------------------------------
    @r.get("/probados")
    def ver_probados():
        with closing(bd()) as c:
            return [dict(f) for f in c.execute("SELECT * FROM probados ORDER BY fecha DESC, id DESC")]

    @r.post("/probados", status_code=201)
    def apuntar_probado(p: Probado):
        """Una propuesta (sin valoración) o lo que ha probado y qué tal. Con valoración pasa a sus gustos; si había
        una propuesta pendiente de ese alimento, se completa en vez de duplicarla."""
        with closing(bd()) as c:
            pendiente = c.execute("SELECT id FROM probados WHERE valoracion IS NULL AND alimento = ? COLLATE NOCASE",
                                  (p.alimento.strip(),)).fetchone() if p.valoracion else None
            if pendiente:
                c.execute("UPDATE probados SET valoracion = ?, fecha = ?, nota = COALESCE(?, nota) WHERE id = ?",
                          (p.valoracion, p.fecha, p.nota, pendiente["id"]))
                id_ = pendiente["id"]
            else:
                id_ = c.execute("INSERT INTO probados (alimento, fecha, valoracion, nota, propuesto, parecido_a) "
                                "VALUES (?, ?, ?, ?, ?, ?)", (p.alimento.strip(), p.fecha, p.valoracion, p.nota,
                                                              int(p.propuesto), p.parecido_a)).lastrowid
            if p.valoracion:
                c.execute("INSERT INTO gustos (clave, alimento, nivel, matiz) VALUES (?, ?, ?, ?) ON CONFLICT(clave) "
                          "DO UPDATE SET nivel = excluded.nivel, matiz = COALESCE(excluded.matiz, gustos.matiz), "
                          "actualizado = datetime('now')",
                          (clave(p.alimento), p.alimento.strip(), DE_VALORACION[p.valoracion], p.nota))
            c.commit()
            return dict(c.execute("SELECT * FROM probados WHERE id = ?", (id_,)).fetchone())

    return r
