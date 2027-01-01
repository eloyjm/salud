"""Salud: dieta, peso y días de entreno de Eloy, con su dashboard y la API que usa Jarvis.

Esta app es la dueña de esos datos (`datos/salud.db`). Jarvis apunta aquí las comidas que Eloy le cuenta y lee los
resúmenes; los entrenos detallados vivirán en openGym, y aquí solo se marca si un día hubo entreno. Solo escucha en
127.0.0.1 y se publica en la tailnet con `tailscale serve` (scripts/instalar.sh), como pelucos.
"""
import json
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from typing import Literal

from pydantic import BaseModel, Field

from . import ajuste, calculos, cocina, compra, entrenos, existencias, menu_comido, suplementos

RAIZ = Path(__file__).resolve().parent.parent
ESTATICOS = RAIZ / "static"
DATOS = Path(os.environ.get("SALUD_DATOS", RAIZ / "datos"))
ZONA = ZoneInfo("Europe/Madrid")
PERFIL_CAMPOS = {"nacimiento", "sexo", "altura_cm", "actividad", "objetivo", "ritmo_kg_semana", "dias_entreno",
                 "dias_hyrox", "kcal_gym", "kcal_hyrox", "proteina_g_kg", "grasa_g_kg", "notas", "cadencia_compra",
                 "envio_dias"}

app = FastAPI(title="Salud", docs_url=None, redoc_url=None, openapi_url=None)

ESQUEMA = """
CREATE TABLE IF NOT EXISTS perfil (id INTEGER PRIMARY KEY CHECK (id = 1), datos TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS comidas (
    id INTEGER PRIMARY KEY, cuando TEXT NOT NULL, descripcion TEXT NOT NULL,
    kcal REAL NOT NULL, proteina REAL NOT NULL, hidratos REAL NOT NULL, grasa REAL NOT NULL, nota TEXT,
    cantidad TEXT, momento TEXT, plato_id INTEGER, origen TEXT);   -- origen: 'menu' si se apuntó solo (menu_comido)
CREATE INDEX IF NOT EXISTS comidas_cuando ON comidas (cuando);
CREATE TABLE IF NOT EXISTS pesos (fecha TEXT PRIMARY KEY, kg REAL NOT NULL, grasa_pct REAL);
CREATE TABLE IF NOT EXISTS dias (fecha TEXT PRIMARY KEY, entreno INTEGER, pasos INTEGER, kcal_ejercicio REAL,
    sueno_h REAL, nota TEXT);
"""


def _bd(ajustar: bool = True) -> sqlite3.Connection:
    DATOS.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DATOS / "salud.db")
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode = WAL")
    c.executescript(ESQUEMA + cocina.ESQUEMA + compra.ESQUEMA + suplementos.ESQUEMA + menu_comido.ESQUEMA)
    menu_comido.dar_por_comido(c, _ahora())   # lo del menú cuya hora ha pasado, apuntado solo
    if ajustar:
        _ajustar_menus(c)                      # y lo que queda, cuadrado con el objetivo de cada día
    return c


def _ajustar_menus(c) -> None:
    """Cuadra con su objetivo los días del menú desde hoy (ajuste.py); de hoy, solo lo que aún no se ha comido."""
    ahora, hoy = _ahora(), _hoy()
    lunes = hoy - timedelta(days=hoy.weekday())
    menus = [cocina._fila(f) for f in c.execute(
        "SELECT * FROM menus WHERE id IN (SELECT MIN(id) FROM menus WHERE semana >= ? GROUP BY semana)",
        (lunes.isoformat(),))]
    if not menus:
        return
    perfil, pesos, kcal_dia = _perfil(c), _pesos(c), _kcal_por_dia(c)
    medidas = _sesiones_medidas(c, perfil)
    platos, _ = cocina.platos_y_productos(c)
    excepciones = {m for (m,) in c.execute("SELECT momento FROM menu_excepciones WHERE fecha = ?", (hoy.isoformat(),))}
    apuntados = {tuple(f) for f in c.execute("SELECT momento, plato_id FROM comidas WHERE cuando >= ? AND cuando < ?",
                                             (hoy.isoformat(), (hoy + timedelta(days=1)).isoformat()))}
    for menu in menus:
        cambiado = False
        for n, tomas in enumerate(menu["dias"]):
            fecha = date.fromisoformat(menu["semana"]) + timedelta(days=n)
            if fecha < hoy or not tomas:
                continue
            objetivo = _calculo(perfil, pesos, kcal_dia, medidas, fecha, _dia(c, fecha))["objetivo"]
            if not objetivo:
                return
            fijas = {i for i, t in enumerate(tomas) if fecha == hoy and (
                datetime.combine(hoy, menu_comido.HORA_MOMENTO[t["momento"]]) <= ahora
                or t["momento"] in excepciones or (t["momento"], t.get("plato_id")) in apuntados)}
            nuevas = ajuste.ajustar_dia(tomas, platos, objetivo["kcal"], fijas)
            if nuevas:
                menu["dias"][n], cambiado = nuevas, True
        if cambiado:
            c.execute("UPDATE menus SET dias = ? WHERE id = ?", (json.dumps(menu["dias"], ensure_ascii=False), menu["id"]))
            c.commit()


def _ahora() -> datetime:
    """La hora de Madrid, sin zona (para las existencias)."""
    return datetime.now(ZONA).replace(tzinfo=None, microsecond=0)


def _migrar_origen() -> None:
    """(23/12/2026) `comidas.origen` en la BD que ya existía. Se borra en el siguiente cambio."""
    DATOS.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATOS / "salud.db")) as c:
        columnas = {f[1] for f in c.execute("PRAGMA table_info(comidas)")}
        if columnas and "origen" not in columnas:
            c.execute("ALTER TABLE comidas ADD COLUMN origen TEXT")
            c.commit()


def _migrar_no_se_compra() -> None:
    """(29/12/2026, encargo 57) `productos.no_se_compra` en la BD que ya existía. Se borra en el siguiente cambio."""
    DATOS.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATOS / "salud.db")) as c:
        columnas = {f[1] for f in c.execute("PRAGMA table_info(productos)")}
        if columnas and "no_se_compra" not in columnas:
            c.execute("ALTER TABLE productos ADD COLUMN no_se_compra INTEGER NOT NULL DEFAULT 0")
            c.commit()


_migrar_origen()
_migrar_no_se_compra()
with closing(_bd(ajustar=False)) as _c:   # aquí aún no están las cuentas del día
    for _aviso in compra.migrar(_c, _ahora()):   # encargo 52: se borra en el siguiente cambio
        print("migración de la compra:", _aviso, flush=True)


def _hoy() -> date:
    return datetime.now(ZONA).date()


def _fecha(texto: str) -> date:
    try:
        return date.fromisoformat(texto)
    except ValueError:
        raise HTTPException(400, f"Fecha no válida: {texto} (AAAA-MM-DD)")


Momento = Literal[cocina.MOMENTOS]

# --- modelos -----------------------------------------------------------------------------------------------------
class Comida(BaseModel):
    """Con macros estimados, o con un producto de la despensa (gramos o unidades de su ración) o un plato guardado
    (raciones), y entonces las cuentas las hace la app."""
    descripcion: str | None = Field(None, min_length=1, max_length=500)
    kcal: float | None = Field(None, ge=0, le=10000)
    proteina: float | None = Field(None, ge=0, le=1000)
    hidratos: float | None = Field(None, ge=0, le=2000)
    grasa: float | None = Field(None, ge=0, le=1000)
    producto_id: int | None = None
    gramos: float | None = Field(None, gt=0, le=5000)
    unidades: float | None = Field(None, gt=0, le=50)
    plato_id: int | None = None
    raciones: float | None = Field(None, gt=0, le=10)
    cantidad: str | None = Field(None, max_length=60)   # «175 g de pasta», «2 huevos»; con plato o producto, sola
    cuando: datetime | None = None      # por defecto, ahora (hora de Madrid)
    momento: Momento | None = None      # sin él, por la hora y el menú del día (cocina.momento_de)
    nota: str | None = Field(None, max_length=500)
    en_lugar_del_menu: bool = False     # comió esto EN VEZ de lo del menú de ese momento (menu_comido)


class Excepcion(BaseModel):
    """Una comida del menú que no se da por comida: la cambió por otra cosa o se la saltó."""
    fecha: date | None = None           # por defecto, hoy
    momento: Momento
    tipo: Literal[menu_comido.TIPOS] = "saltada"


class CambioComida(BaseModel):
    descripcion: str | None = Field(None, min_length=1, max_length=500)
    kcal: float | None = Field(None, ge=0, le=10000)
    proteina: float | None = Field(None, ge=0, le=1000)
    hidratos: float | None = Field(None, ge=0, le=2000)
    grasa: float | None = Field(None, ge=0, le=1000)
    cantidad: str | None = Field(None, max_length=60)
    cuando: datetime | None = None
    momento: Momento | None = None
    nota: str | None = Field(None, max_length=500)


class Peso(BaseModel):
    kg: float = Field(gt=20, lt=400)
    grasa_pct: float | None = Field(None, gt=2, lt=70)   # % de grasa corporal de la báscula (opcional)


class Dia(BaseModel):
    entreno: bool | None = None
    pasos: int | None = Field(None, ge=0, le=200_000)
    kcal_ejercicio: float | None = Field(None, ge=0, le=10000)
    sueno_h: float | None = Field(None, ge=0, le=24)
    nota: str | None = Field(None, max_length=500)


def _local(cuando: datetime | None) -> str:
    cuando = cuando or datetime.now(ZONA)
    if cuando.tzinfo is None:
        cuando = cuando.replace(tzinfo=ZONA)
    return cuando.astimezone(ZONA).isoformat(timespec="minutes")


# --- lecturas comunes --------------------------------------------------------------------------------------------
def _perfil(c) -> dict:
    fila = c.execute("SELECT datos FROM perfil WHERE id = 1").fetchone()
    return json.loads(fila[0]) if fila else {}


def _pesos(c) -> list[tuple[str, float]]:
    return [(f, kg) for f, kg in c.execute("SELECT fecha, kg FROM pesos ORDER BY fecha")]


def _kcal_por_dia(c) -> dict[str, float]:
    return {f: k for f, k in c.execute("SELECT substr(cuando, 1, 10), SUM(kcal) FROM comidas GROUP BY 1")}


def _es_entreno(perfil: dict, dia: dict | None, fecha: date) -> bool:
    """Lo que diga a mano el día; si no, openGym (si está conectado, para hoy y antes: si hubo sesión); si no, los
    días de entreno del perfil."""
    if dia and dia.get("entreno") is not None:
        return bool(dia["entreno"])
    reales = entrenos.dias_con_entreno()
    if reales is not None and fecha <= _hoy():
        return fecha.isoformat() in reales or (fecha == _hoy() and fecha.weekday() in (perfil.get("dias_entreno") or []))
    return fecha.weekday() in (perfil.get("dias_entreno") or [])


def _sesiones_medidas(c, perfil: dict) -> list[tuple[date, str, float]]:
    """(fecha, tipo, kcal) de los entrenos pasados con kcal del reloj. Sin openGym no se sabe de qué tipo fue cada
    uno: ninguno (y valen las estimaciones fijas)."""
    dias_gym, hoy = entrenos.dias_con_entreno(), _hoy()
    if dias_gym is None:
        return []
    filas = [(date.fromisoformat(d["fecha"]), dict(d)) for d in
             c.execute("SELECT * FROM dias WHERE kcal_ejercicio > 0 AND fecha < ? ORDER BY fecha", (hoy.isoformat(),))]
    return [(f, calculos.tipo_sesion(perfil, f, hoy, dias_gym), d["kcal_ejercicio"])
            for f, d in filas if _es_entreno(perfil, d, f)]


def _gasto_medio(perfil, pesos, kcal_dia, hasta: date, entreno_medio: float) -> tuple[float | None, bool]:
    """El gasto medio suavizado (calculos.gasto_medio). Se repite para cada día de una semana con los mismos datos:
    se guarda el último."""
    clave = (json.dumps(perfil, sort_keys=True, default=str), tuple(pesos), tuple(sorted(kcal_dia.items())),
             hasta, entreno_medio)
    if _GASTO_MEDIO.get("clave") != clave:
        def formula(d: date) -> float | None:
            base = calculos.gasto_base(perfil, calculos.peso_tendencia(pesos, d), d)
            return base + entreno_medio if base else None
        _GASTO_MEDIO.update(clave=clave, valor=calculos.gasto_medio(kcal_dia, pesos, hasta, formula))
    return _GASTO_MEDIO["valor"]


_GASTO_MEDIO: dict = {}


def _calculo(perfil, pesos, kcal_dia, medidas, fecha: date, dia: dict | None) -> dict:
    """Gasto y objetivo de un día. `gasto.kcal` es el del día; `gasto.media`, el medio de la semana; `gasto.detalle`,
    de qué sale el del día (base sin entreno + kcal del entreno y su fuente: reloj, gym o hyrox)."""
    peso = calculos.peso_tendencia(pesos, fecha)
    # Un día futuro (el menú) va con el gasto de hoy: su ventana tendría días aún sin apuntar
    hasta = min(fecha, _hoy())
    entreno = _es_entreno(perfil, dia, fecha)
    por_sesion = calculos.kcal_por_sesion(perfil, medidas, hasta)
    entreno_medio = calculos.entreno_medio(perfil, por_sesion)
    media, adaptativo = _gasto_medio(perfil, pesos, kcal_dia, hasta, entreno_medio)
    gasto = detalle = None
    if media:   # la media, con la misma diferencia entre entreno y descanso que la fórmula
        base = media - entreno_medio
        tipo = calculos.tipo_sesion(perfil, fecha, _hoy(), entrenos.dias_con_entreno())
        extra, fuente = calculos.kcal_entreno(entreno, (dia or {}).get("kcal_ejercicio"), tipo, por_sesion)
        gasto = base + extra
        detalle = {"base": round(base), "entreno": round(extra), "entreno_fuente": fuente}
    return {"peso_tendencia": peso, "entreno": entreno,
            "gasto": {"kcal": round(gasto) if gasto else None, "media": round(media) if media else None,
                      "fuente": "adaptativo" if adaptativo else ("formula" if gasto else None),
                      "detalle": detalle},
            "objetivo": calculos.objetivos(perfil, peso, gasto)}


def _comidas(c, desde: date, hasta: date) -> list[dict]:
    filas = c.execute("SELECT * FROM comidas WHERE cuando >= ? AND cuando < ? ORDER BY cuando",
                      (desde.isoformat(), (hasta + timedelta(days=1)).isoformat()))
    return [dict(f) for f in filas]


def _dia(c, fecha: date) -> dict | None:
    fila = c.execute("SELECT * FROM dias WHERE fecha = ?", (fecha.isoformat(),)).fetchone()
    return dict(fila) if fila else None


def _sumar(comidas: list[dict]) -> dict:
    return {k: round(sum(x[k] for x in comidas)) for k in ("kcal", "proteina", "hidratos", "grasa")}


# --- páginas -----------------------------------------------------------------------------------------------------
@app.get("/")
def pagina():
    return FileResponse(ESTATICOS / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/salud")
def comprobar():
    with closing(_bd()) as c:
        c.execute("SELECT 1").fetchone()
    return {"ok": True}


# --- perfil ------------------------------------------------------------------------------------------------------
@app.get("/api/perfil")
def ver_perfil():
    with closing(_bd()) as c:
        perfil, pesos = _perfil(c), _pesos(c)
    hoy = _hoy()
    peso = calculos.peso_tendencia(pesos, hoy)
    return {**perfil, "edad": calculos.edad(perfil.get("nacimiento"), hoy), "peso_tendencia": peso,
            "imc": calculos.imc(peso, perfil.get("altura_cm"))}


@app.patch("/api/perfil")
def cambiar_perfil(cambios: dict):
    raros = set(cambios) - PERFIL_CAMPOS
    if raros:
        raise HTTPException(400, f"Campos que no existen: {', '.join(sorted(raros))}")
    if cambios.get("nacimiento"):
        _fecha(cambios["nacimiento"])
    for campo in ("dias_entreno", "dias_hyrox"):
        if campo in cambios and not all(isinstance(d, int) and 0 <= d <= 6 for d in cambios[campo] or []):
            raise HTTPException(400, f"{campo}: lista de 0 (lunes) a 6 (domingo)")
    for campo in ("kcal_gym", "kcal_hyrox"):
        if cambios.get(campo) is not None and not (isinstance(cambios[campo], (int, float)) and 0 <= cambios[campo] <= 2000):
            raise HTTPException(400, f"{campo}: kcal activas de una sesión, de 0 a 2000")
    for campo, maximo in (("cadencia_compra", 60), ("envio_dias", 30)):   # {súper: días}; null, el de siempre
        if campo in cambios and not (isinstance(cambios[campo], dict) and all(
                s in compra.CADENCIA and (d is None or isinstance(d, int) and 1 <= d <= maximo)
                for s, d in cambios[campo].items())):
            raise HTTPException(400, f"{campo}: {{súper: días de 1 a {maximo}}}, súper de {', '.join(compra.CADENCIA)}")
    if cambios.get("actividad") and cambios["actividad"] not in calculos.FACTORES:
        raise HTTPException(400, f"actividad: {', '.join(calculos.FACTORES)}")
    if cambios.get("objetivo") and cambios["objetivo"] not in calculos.RITMOS:
        raise HTTPException(400, f"objetivo: {', '.join(calculos.RITMOS)}")
    with closing(_bd()) as c:
        perfil = {k: v for k, v in {**_perfil(c), **cambios}.items() if v is not None}
        c.execute("INSERT INTO perfil (id, datos) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET datos = excluded.datos",
                  (json.dumps(perfil, ensure_ascii=False),))
        c.commit()
    return ver_perfil()


# --- comidas -----------------------------------------------------------------------------------------------------
@app.post("/api/comidas", status_code=201)
def apuntar_comida(comida: Comida):
    with closing(_bd()) as c:
        if comida.producto_id is not None or comida.plato_id is not None:
            macros, descripcion, cantidad = cocina.macros_de(c, comida.producto_id, comida.gramos, comida.unidades,
                                                             comida.plato_id, comida.raciones)
            descripcion = comida.descripcion or descripcion
        elif comida.descripcion and None not in (comida.kcal, comida.proteina, comida.hidratos, comida.grasa):
            macros, descripcion, cantidad = {k: getattr(comida, k) for k in cocina.MACROS}, comida.descripcion, None
        else:
            raise HTTPException(400, "Hace falta descripción y macros, o un producto_id o plato_id")
        cuando = _local(comida.cuando)
        momento = comida.momento or cocina.momento_de(c, cuando, comida.plato_id)
        if comida.en_lugar_del_menu:
            menu_comido.anotar_excepcion(c, date.fromisoformat(cuando[:10]), momento, "cambiada")
        cur = c.execute("INSERT INTO comidas (cuando, descripcion, kcal, proteina, hidratos, grasa, nota, cantidad, "
                        "momento, plato_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (cuando, descripcion.strip(), macros["kcal"], macros["proteina"], macros["hidratos"],
                         macros["grasa"], comida.nota, comida.cantidad or cantidad, momento, comida.plato_id))
        c.commit()
        return dict(c.execute("SELECT * FROM comidas WHERE id = ?", (cur.lastrowid,)).fetchone())


@app.post("/api/menu/excepciones", status_code=201)
def anotar_excepcion(e: Excepcion):
    """Esa comida del menú no cuenta (se la saltó, o la cambió y lo que comió se apunta aparte): quita lo apuntado
    solo y que no se apunte después."""
    dia = e.fecha or _hoy()
    with closing(_bd()) as c:
        quitadas = menu_comido.anotar_excepcion(c, dia, e.momento, e.tipo)
        c.commit()
    return {"fecha": dia.isoformat(), "momento": e.momento, "tipo": e.tipo, "quitadas": quitadas}


@app.delete("/api/menu/excepciones/{fecha}/{momento}")
def quitar_excepcion(fecha: str, momento: Momento):
    """Deshace la excepción: vuelve a contar lo del menú (si su hora ya pasó, se apunta ahora)."""
    dia = _fecha(fecha)
    with closing(_bd()) as c:
        apuntadas = menu_comido.quitar_excepcion(c, dia, momento, _ahora())
        if apuntadas < 0:
            raise HTTPException(404, "Esa comida no tenía excepción")
        c.commit()
    return {"fecha": dia.isoformat(), "momento": momento, "apuntadas": apuntadas}


@app.get("/api/comidas")
def listar_comidas(desde: str | None = None, hasta: str | None = None):
    hasta_f = _fecha(hasta) if hasta else _hoy()
    desde_f = _fecha(desde) if desde else hasta_f
    with closing(_bd()) as c:
        return _comidas(c, desde_f, hasta_f)


@app.patch("/api/comidas/{id}")
def cambiar_comida(id: int, cambio: CambioComida):
    datos = cambio.model_dump(exclude_unset=True)
    if "cuando" in datos:
        datos["cuando"] = _local(datos["cuando"])
    with closing(_bd()) as c:
        fila = c.execute("SELECT plato_id FROM comidas WHERE id = ?", (id,)).fetchone()
        if not fila:
            raise HTTPException(404, "Esa comida no existe")
        if "cuando" in datos and not datos.get("momento"):   # cambiada de hora: su momento, de nuevo
            datos["momento"] = cocina.momento_de(c, datos["cuando"], fila["plato_id"])
        if datos:
            c.execute(f"UPDATE comidas SET {', '.join(f'{k} = ?' for k in datos)} WHERE id = ?",
                      (*datos.values(), id))
            c.commit()
        return dict(c.execute("SELECT * FROM comidas WHERE id = ?", (id,)).fetchone())


@app.delete("/api/comidas/{id}")
def borrar_comida(id: int):
    with closing(_bd()) as c:
        if not c.execute("DELETE FROM comidas WHERE id = ?", (id,)).rowcount:
            raise HTTPException(404, "Esa comida no existe")
        c.commit()
    return Response(status_code=204)


# --- peso y días -------------------------------------------------------------------------------------------------
@app.put("/api/pesos/{fecha}")
def apuntar_peso(fecha: str, peso: Peso):
    f = _fecha(fecha).isoformat()
    with closing(_bd()) as c:
        c.execute("INSERT INTO pesos (fecha, kg, grasa_pct) VALUES (?, ?, ?) ON CONFLICT(fecha) DO UPDATE SET "
                  "kg = excluded.kg, grasa_pct = COALESCE(excluded.grasa_pct, pesos.grasa_pct)",
                  (f, peso.kg, peso.grasa_pct))
        c.commit()
        fila = c.execute("SELECT kg, grasa_pct FROM pesos WHERE fecha = ?", (f,)).fetchone()
    return {"fecha": f, "kg": fila["kg"], "grasa_pct": fila["grasa_pct"]}


@app.delete("/api/pesos/{fecha}")
def borrar_peso(fecha: str):
    with closing(_bd()) as c:
        c.execute("DELETE FROM pesos WHERE fecha = ?", (_fecha(fecha).isoformat(),))
        c.commit()
    return Response(status_code=204)


@app.patch("/api/dias/{fecha}")
def cambiar_dia(fecha: str, dia: Dia):
    """Lo que se sabe de un día aparte de las comidas: si hubo entreno, pasos, kcal de ejercicio, sueño."""
    f = _fecha(fecha).isoformat()
    datos = dia.model_dump(exclude_unset=True)
    with closing(_bd()) as c:
        c.execute("INSERT OR IGNORE INTO dias (fecha) VALUES (?)", (f,))
        if datos:
            c.execute(f"UPDATE dias SET {', '.join(f'{k} = ?' for k in datos)} WHERE fecha = ?", (*datos.values(), f))
        c.commit()
        return _dia(c, date.fromisoformat(f))


app.include_router(cocina.crear_router(lambda: _bd(), DATOS / "fotos", lambda: _ahora()))
app.include_router(suplementos.crear_router(lambda: _bd(), _fecha,
                                            lambda c, d: _es_entreno(_perfil(c), _dia(c, d), d)))


@app.get("/api/entrenos")
def ver_entrenos(dias: int = Query(30, ge=1, le=365)):
    """Las sesiones de openGym de los últimos N días y las series por músculo de la última semana."""
    return entrenos.resumen(dias, _hoy())


# --- resúmenes ---------------------------------------------------------------------------------------------------
CAMBIO_DIAS = 7   # el cambio del mantenimiento que se enseña, desde hace estos días


@app.get("/api/resumen")
def resumen(fecha: str | None = None):
    """Un día: lo comido frente al objetivo, lo que falta, las comidas y el resto de datos del día. `gasto.media_antes`
    es el mantenimiento de CAMBIO_DIAS días antes, para ver cuánto se ha movido."""
    f = _fecha(fecha) if fecha else _hoy()
    with closing(_bd()) as c:
        perfil, pesos, kcal_dia = _perfil(c), _pesos(c), _kcal_por_dia(c)
        medidas = _sesiones_medidas(c, perfil)
        comidas, dia = _comidas(c, f, f), _dia(c, f)
        peso_dia = c.execute("SELECT kg, grasa_pct FROM pesos WHERE fecha = ?", (f.isoformat(),)).fetchone()
        supl = suplementos.del_dia(c, f, _es_entreno(perfil, dia, f))
        antes = f - timedelta(days=CAMBIO_DIAS)
        media_antes = _calculo(perfil, pesos, kcal_dia, medidas, antes, _dia(c, antes))["gasto"]["media"]
    total = _sumar(comidas)
    calc = _calculo(perfil, pesos, kcal_dia, medidas, f, dia)
    # Cuánto se ha movido el mantenimiento (gasto medio) en CAMBIO_DIAS días: se ajusta solo con la báscula
    calc["gasto"]["media_antes"] = media_antes
    falta = ({k: calc["objetivo"][k] - total[k] for k in total} if calc["objetivo"] else None)
    return {"fecha": f.isoformat(), "perfil_completo": bool(calc["objetivo"]), "total": total, "falta": falta,
            "comidas": comidas, "dia": dia, "peso": peso_dia["kg"] if peso_dia else None,
            "grasa_pct": peso_dia["grasa_pct"] if peso_dia else None, "suplementos": supl, **calc}


DIAS_SEMANA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


@app.get("/api/menus/comparar")
def comparar_menu(semana: str | None = None):
    """El menú de una semana (la de hoy si no se dice; cualquier día vale, cuenta su lunes) frente a los objetivos de
    cada día, con su marca de entreno o descanso (la de cada fecha manda sobre los días del perfil, también en días
    futuros). Por día: objetivo, planeado, diferencia (planeado − objetivo), ajuste por macro (ok, falta, sobra) y lo
    comido. Solo lee: para cambiar un entreno de día, PATCH /api/dias/<fecha> y volver a comparar."""
    f = _fecha(semana) if semana else _hoy()
    lunes = f - timedelta(days=f.weekday())
    with closing(_bd()) as c:
        perfil, pesos, kcal_dia = _perfil(c), _pesos(c), _kcal_por_dia(c)
        medidas = _sesiones_medidas(c, perfil)
        menu, _ = cocina.menu_de(c, lunes)
        platos, productos = cocina.platos_y_productos(c)
        dias = []
        for n in range(7):
            fecha = lunes + timedelta(days=n)
            calc = _calculo(perfil, pesos, kcal_dia, medidas, fecha, _dia(c, fecha))
            tomas = menu["dias"][n] if menu and n < len(menu["dias"]) else []
            planeado = cocina.completar_tomas(tomas, platos, productos) if tomas else None
            obj = calc["objetivo"]
            objetivo = {k: obj[k] for k in calculos.MACROS} if obj else None
            diferencia = calculos.restar({k: planeado[k] for k in calculos.MACROS}, objetivo) if objetivo and planeado else None
            dias.append({"fecha": fecha.isoformat(), "dia": DIAS_SEMANA[n], "entreno": calc["entreno"],
                         "entreno_kcal": (calc["gasto"]["detalle"] or {}).get("entreno"),
                         "entreno_fuente": (calc["gasto"]["detalle"] or {}).get("entreno_fuente"),
                         "objetivo": objetivo,
                         "planeado": {k: planeado[k] for k in calculos.MACROS} if planeado else None,
                         "tomas_sin_macros": planeado["sin_macros"] if planeado else 0,
                         "diferencia": diferencia, "ajuste": calculos.ajuste(diferencia) if diferencia else None,
                         "comido": _sumar(_comidas(c, fecha, fecha)), "tomas": tomas})
    con_todo = [d for d in dias if d["diferencia"]]
    semana_total = ({"objetivo": calculos.sumar(*(d["objetivo"] for d in con_todo)),
                     "planeado": calculos.sumar(*(d["planeado"] for d in con_todo)),
                     "diferencia": calculos.sumar(*(d["diferencia"] for d in con_todo)),
                     "dias": len(con_todo)} if con_todo else None)
    return {"semana": lunes.isoformat(), "menu": {"id": menu["id"], "nombre": menu["nombre"]} if menu else None,
            "perfil_completo": any(d["objetivo"] for d in dias), "tolerancia": calculos.TOLERANCIA,
            "dias": dias, "total": semana_total}


@app.get("/api/falta")
def lo_que_falta(fecha: str | None = None, kcal: float = Query(0, ge=0, le=10000),
                 proteina: float = Query(0, ge=0, le=1000), hidratos: float = Query(0, ge=0, le=2000),
                 grasa: float = Query(0, ge=0, le=1000)):
    """Lo que queda del día (hoy si no se dice) con lo apuntado más un supuesto aún sin apuntar (kcal y macros de lo
    que va a comer fuera), y hasta 3 combinaciones de sus platos, en las porciones que tiene guardadas, que lo cuadran:
    con lo que hay en casa y sin nada que no le guste. Solo lee: lo que coma se apunta después con POST /api/comidas."""
    f = _fecha(fecha) if fecha else _hoy()
    supuesto = {"kcal": kcal, "proteina": proteina, "hidratos": hidratos, "grasa": grasa}
    with closing(_bd()) as c:
        perfil, pesos, kcal_dia, dia = _perfil(c), _pesos(c), _kcal_por_dia(c), _dia(c, f)
        medidas = _sesiones_medidas(c, perfil)
        apuntado = _sumar(_comidas(c, f, f))
        productos = existencias.poner_al_dia(c, _ahora())
        c.commit()
        opciones = cocina.opciones_para_completar(c, productos)
    calc = _calculo(perfil, pesos, kcal_dia, medidas, f, dia)
    if not calc["objetivo"]:
        raise HTTPException(409, "Faltan datos del perfil o un pesaje para tener objetivos")
    objetivo = {k: calc["objetivo"][k] for k in calculos.MACROS}
    falta = calculos.restar(objetivo, apuntado, supuesto)
    return {"fecha": f.isoformat(), "entreno": calc["entreno"], "objetivo": objetivo, "apuntado": apuntado,
            "supuesto": {k: round(v) for k, v in supuesto.items()}, "falta": falta,
            "ajuste": calculos.ajuste({k: -v for k, v in falta.items()}),
            "propuestas": calculos.combinar(falta, opciones)}


@app.get("/api/tendencia")
def tendencia(dias: int = Query(30, ge=7, le=365), hasta: str | None = None):
    """Día a día: comido, objetivo, peso y su media; más las medias del periodo."""
    fin = _fecha(hasta) if hasta else _hoy()
    ini = fin - timedelta(days=dias - 1)
    with closing(_bd()) as c:
        perfil, pesos, kcal_dia = _perfil(c), _pesos(c), _kcal_por_dia(c)
        medidas = _sesiones_medidas(c, perfil)
        comidas = _comidas(c, ini, fin)
        info = {r["fecha"]: dict(r) for r in c.execute("SELECT * FROM dias WHERE fecha BETWEEN ? AND ?",
                                                       (ini.isoformat(), fin.isoformat()))}
    peso_de = dict(pesos)
    with closing(_bd()) as c:
        grasa_de = dict(c.execute("SELECT fecha, grasa_pct FROM pesos WHERE grasa_pct IS NOT NULL"))
    serie = []
    for n in range(dias):
        f = ini + timedelta(days=n)
        clave = f.isoformat()
        del_dia = [x for x in comidas if x["cuando"].startswith(clave)]
        calc = _calculo(perfil, pesos, kcal_dia, medidas, f, info.get(clave))
        serie.append({"fecha": clave, "comidas": len(del_dia), **_sumar(del_dia), "peso": peso_de.get(clave),
                      "grasa_pct": grasa_de.get(clave),
                      "peso_tendencia": calc["peso_tendencia"], "entreno": calc["entreno"],
                      "objetivo_kcal": calc["objetivo"]["kcal"] if calc["objetivo"] else None,
                      "objetivo_proteina": calc["objetivo"]["proteina"] if calc["objetivo"] else None,
                      **{k: (info.get(clave) or {}).get(k) for k in ("pasos", "kcal_ejercicio", "sueno_h")}})
    apuntados = [d for d in serie if d["comidas"]]
    medias = ({k: round(sum(d[k] for d in apuntados) / len(apuntados)) for k in ("kcal", "proteina", "hidratos",
                                                                              "grasa")} if apuntados else None)
    con_peso = [d["peso_tendencia"] for d in serie if d["peso_tendencia"]]
    gasto = _calculo(perfil, pesos, kcal_dia, medidas, fin, None)["gasto"]
    return {"desde": ini.isoformat(), "hasta": fin.isoformat(), "dias_apuntados": len(apuntados),
            "medias_dias_apuntados": medias,
            "variacion_peso": round(con_peso[-1] - con_peso[0], 2) if len(con_peso) > 1 else None,
            "gasto": {"kcal": gasto["media"], "fuente": gasto["fuente"]}, "serie": serie}


# Al final: no tiene que tapar /salud ni ninguna otra ruta de un solo tramo
ESTATICOS_PUBLICOS = {"manifest.webmanifest": "application/manifest+json", "icono.svg": "image/svg+xml",
                      "icono-180.png": "image/png", "icono-512.png": "image/png"}


@app.get("/{nombre}", include_in_schema=False)
def estatico(nombre: str):
    """El manifest y los iconos, para añadirla a la pantalla de inicio del iPhone como una app."""
    if nombre not in ESTATICOS_PUBLICOS:
        raise HTTPException(404, "No existe")
    return FileResponse(ESTATICOS / nombre, media_type=ESTATICOS_PUBLICOS[nombre],
                        headers={"Cache-Control": "public, max-age=86400"})
