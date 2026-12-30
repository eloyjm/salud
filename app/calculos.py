"""Las cuentas de la dieta: gasto, objetivos del día y tendencia de peso. Funciones puras, sin BD.

- Gasto del día (estimado): Mifflin-St Jeor × factor de la vida diaria SIN el gimnasio (sedentario 1,2) + las kcal
  activas del entreno de ese día: las del reloj (kcal_ejercicio del día) o, si no hay, la estimación de su tipo de
  sesión (gym, Hyrox): la media de las últimas medidas por el reloj. Un día de descanso es solo BMR × factor.
- Gasto real (adaptativo): con al menos MIN_DIAS_COMIDA días apuntados y pesos al principio y al final de una ventana
  de VENTANA días, gasto medio = media de lo comido − variación de peso × KCAL_KG / días. Corrige a la fórmula y al
  reloj: si comes 2.300 y tu peso no se mueve, gastas 2.300. El de cada día conserva la diferencia entre entreno y
  descanso: media real − media de los entrenos de la semana + el entreno de ese día. Cada tramo de 7 días de los
  extremos necesita MIN_PESOS_TRAMO pesajes: con uno solo, un pesaje raro movía el gasto 400 kcal (29-30/12/2026).
- Gasto medio que se usa (gasto_medio): arranca en el de la fórmula DIAS_SUAVIZADO días atrás y cada día se acerca al
  adaptativo (o a la fórmula, sin él) como mucho MAX_CAMBIO_DIA kcal: el objetivo no salta de un día a otro.
- Objetivo: gasto del día + ritmo (kg/semana) × KCAL_KG / 7: superávit en volumen, déficit en definir, nada en mantener.
- Macros: proteína 2 g/kg, grasa 1 g/kg (nunca menos de 0,8) y los hidratos, lo que queda.
- Planeado frente a objetivo: diferencia (planeado − objetivo) y ajuste por macro (ok, falta, sobra) con TOLERANCIA.
- Lo que falta: objetivo − lo apuntado − lo que se supone (comer fuera); y combinar() busca las porciones de platos que
  mejor lo cuadran (kcal y proteína primero; pasarse de kcal pesa el doble que quedarse corto).
"""
import heapq
from collections.abc import Callable
from datetime import date, timedelta
from itertools import combinations, product
from statistics import mean, median

KCAL_KG = 7700          # kcal por kg de peso corporal (aprox.)
VENTANA = 21            # días para el gasto adaptativo
MIN_DIAS_COMIDA = 14    # días con comidas apuntadas dentro de la ventana para fiarse
MIN_PESOS_TRAMO = 3     # pesajes en cada tramo de 7 días de los extremos de la ventana
MAX_CAMBIO_DIA = 100    # lo que puede moverse el gasto medio de un día al siguiente
DIAS_SUAVIZADO = 45     # desde cuándo se sigue el gasto medio día a día
# Vida diaria sin el gimnasio (los entrenos se suman aparte): 1,2 es teletrabajo y poco más
FACTORES = {"sedentario": 1.2, "ligero": 1.375, "moderado": 1.55, "muy_activo": 1.725}
# kcal activas de una sesión sin dato del reloj mientras no haya MIN_SESIONES medidas de su tipo
KCAL_SESION = {"gym": 320, "hyrox": 490}
ULTIMAS_SESIONES, MIN_SESIONES = 8, 3
# Fuera de esta franja alrededor de la mediana no cuenta: el reloj a medias, o un partido sumado al entreno
SESION_NORMAL = (0.6, 1.5)
PROTEINA_G_KG = 2.0
GRASA_G_KG, GRASA_MIN_G_KG = 1.0, 0.8
# Ritmo por defecto, en fracción del peso por semana
RITMOS = {"definir": -0.005, "mantener": 0.0, "recomposicion": -0.0025, "volumen": 0.0025}


def edad(nacimiento: str | None, hoy: date) -> int | None:
    if not nacimiento:
        return None
    n = date.fromisoformat(nacimiento)
    return hoy.year - n.year - ((hoy.month, hoy.day) < (n.month, n.day))


def peso_tendencia(pesos: list[tuple[str, float]], hasta: date, dias: int = 7) -> float | None:
    """Media de los pesos de los últimos `dias` hasta `hasta`; si no hay ninguno en ese tramo, el último anterior."""
    anteriores = [(date.fromisoformat(f), kg) for f, kg in pesos if date.fromisoformat(f) <= hasta]
    if not anteriores:
        return None
    tramo = [kg for f, kg in anteriores if (hasta - f).days < dias]
    return round(sum(tramo) / len(tramo), 2) if tramo else anteriores[-1][1]


def gasto_base(perfil: dict, peso: float | None, hoy: date) -> float | None:
    """Gasto de un día sin entreno: Mifflin-St Jeor × factor de la vida diaria."""
    anos, altura = edad(perfil.get("nacimiento"), hoy), perfil.get("altura_cm")
    if not (anos and altura and peso):
        return None
    bmr = 10 * peso + 6.25 * altura - 5 * anos + (-161 if perfil.get("sexo") == "mujer" else 5)
    return bmr * FACTORES[perfil.get("actividad") or "ligero"]


def tipo_sesion(perfil: dict, fecha: date, hoy: date, dias_gym: set[str] | None) -> str:
    """gym o hyrox. Con sesión en openGym (dias_gym; None si no se sabe), gym; un entreno ya pasado sin ella, Hyrox.
    Hoy sin sesión todavía y los días futuros, lo que diga el perfil (dias_hyrox)."""
    if dias_gym is not None:
        if fecha.isoformat() in dias_gym:
            return "gym"
        if fecha < hoy:
            return "hyrox"
    return _tipo_perfil(perfil, fecha.weekday())


def _tipo_perfil(perfil: dict, dia_semana: int) -> str:
    return "hyrox" if dia_semana in (perfil.get("dias_hyrox") or []) else "gym"


def kcal_por_sesion(perfil: dict, medidas: list[tuple[date, str, float]], antes_de: date) -> dict[str, float]:
    """{tipo: kcal activas estimadas de una sesión}: lo fijado en el perfil (kcal_gym, kcal_hyrox); si no, la media de
    las últimas medidas por el reloj antes de esa fecha, sin las que se salen de lo normal; si hay pocas, KCAL_SESION.
    medidas: (fecha, tipo, kcal), por fecha."""
    salida = {}
    for tipo, por_defecto in KCAL_SESION.items():
        kcal = [k for f, t, k in medidas if t == tipo and f < antes_de][-ULTIMAS_SESIONES:]
        if perfil.get(f"kcal_{tipo}") is not None:
            salida[tipo] = perfil[f"kcal_{tipo}"]
        elif len(kcal) < MIN_SESIONES:
            salida[tipo] = por_defecto
        else:
            minimo, maximo = (x * median(kcal) for x in SESION_NORMAL)
            salida[tipo] = mean([k for k in kcal if minimo <= k <= maximo] or [median(kcal)])
    return salida


def kcal_entreno(entreno: bool, kcal_reloj: float | None, tipo: str,
                 por_sesion: dict[str, float]) -> tuple[float, str | None]:
    """(kcal activas del ejercicio del día, de dónde salen): las del reloj si las hay (también un partido en un día
    de descanso); si no, en un día de entreno, la estimación de su tipo de sesión; si no, 0."""
    if kcal_reloj:
        return kcal_reloj, "reloj"
    return (por_sesion[tipo], tipo) if entreno else (0.0, None)


def entreno_medio(perfil: dict, por_sesion: dict[str, float]) -> float:
    """kcal de entreno por día de media en una semana del perfil (sus días de entreno con su estimación)."""
    return sum(por_sesion[_tipo_perfil(perfil, d)] for d in set(perfil.get("dias_entreno") or [])) / 7


def gasto_adaptativo(kcal_por_dia: dict[str, float], pesos: list[tuple[str, float]], hoy: date) -> float | None:
    """Gasto real de los últimos VENTANA días (sin contar hoy, que va a medias), o None si faltan datos."""
    fin = date.fromordinal(hoy.toordinal() - 1)
    ini = date.fromordinal(fin.toordinal() - VENTANA + 1)
    comidos = [k for f, k in kcal_por_dia.items() if ini <= date.fromisoformat(f) <= fin and k > 0]
    en_ventana = [(date.fromisoformat(f), kg) for f, kg in pesos if ini <= date.fromisoformat(f) <= fin]
    if len(comidos) < MIN_DIAS_COMIDA or len(en_ventana) < 2:
        return None
    primero = [(f.toordinal(), kg) for f, kg in en_ventana if (f - ini).days < 7]
    ultimo = [(f.toordinal(), kg) for f, kg in en_ventana if (fin - f).days < 7]
    if len(primero) < MIN_PESOS_TRAMO or len(ultimo) < MIN_PESOS_TRAMO:
        return None
    # De media a media: los días que las separan son los que hay entre sus fechas medias, no entre los extremos
    (dia_a, kg_a), (dia_b, kg_b) = ([sum(x) / len(x) for x in zip(*tramo)] for tramo in (primero, ultimo))
    dias, variacion = dia_b - dia_a, kg_b - kg_a
    return sum(comidos) / len(comidos) - variacion * KCAL_KG / dias


def gasto_medio(kcal_por_dia: dict[str, float], pesos: list[tuple[str, float]], hoy: date,
                formula: Callable[[date], float | None]) -> tuple[float | None, bool]:
    """(gasto medio de `hoy`, si sale del adaptativo). Desde DIAS_SUAVIZADO días atrás, cada día va hacia el adaptativo
    de ese día (o hacia la fórmula, sin él) moviéndose como mucho MAX_CAMBIO_DIA desde el del día anterior."""
    valor, adaptativo = None, None
    for n in range(DIAS_SUAVIZADO, -1, -1):
        dia = hoy - timedelta(days=n)
        adaptativo = gasto_adaptativo(kcal_por_dia, pesos, dia)
        meta = adaptativo or formula(dia)
        if meta is None:
            continue
        valor = meta if valor is None else min(max(meta, valor - MAX_CAMBIO_DIA), valor + MAX_CAMBIO_DIA)
    return valor, adaptativo is not None


def objetivos(perfil: dict, peso: float | None, gasto: float | None) -> dict | None:
    """kcal y macros del día a partir del gasto de ese día. None si falta el perfil o el peso."""
    if not (peso and gasto):
        return None
    ritmo = perfil.get("ritmo_kg_semana")
    if ritmo is None:
        ritmo = RITMOS.get(perfil.get("objetivo") or "mantener", 0.0) * peso
    kcal = gasto + ritmo * KCAL_KG / 7
    proteina = (perfil.get("proteina_g_kg") or PROTEINA_G_KG) * peso
    grasa = max(perfil.get("grasa_g_kg") or GRASA_G_KG, GRASA_MIN_G_KG) * peso
    hidratos = max(kcal - proteina * 4 - grasa * 9, 0) / 4
    return {"kcal": round(kcal), "proteina": round(proteina), "hidratos": round(hidratos), "grasa": round(grasa),
            "ritmo_kg_semana": round(ritmo, 2)}


def imc(peso: float | None, altura_cm: float | None) -> dict | None:
    if not (peso and altura_cm):
        return None
    valor = peso / (altura_cm / 100) ** 2
    clase = ("bajo peso" if valor < 18.5 else "saludable" if valor < 25 else "sobrepeso" if valor < 30 else "obesidad")
    return {"valor": round(valor, 1), "clase": clase}


# --- planeado frente a objetivo y lo que falta ---------------------------------------------------------------------
MACROS = ("kcal", "proteina", "hidratos", "grasa")
# Lo que se da por bueno al comparar un día con su objetivo (o lo que queda por comer)
TOLERANCIA = {"kcal": 100, "proteina": 10, "hidratos": 25, "grasa": 10}
MAX_PLATOS = 3   # en una combinación para lo que falta


def restar(a: dict, *b: dict | None) -> dict:
    """a − b − … por macro, redondeado."""
    return {k: round(a[k] - sum((x or {}).get(k) or 0 for x in b)) for k in MACROS}


def sumar(*a: dict) -> dict:
    return {k: round(sum(x[k] for x in a)) for k in MACROS}


def ajuste(diferencia: dict) -> dict:
    """Por macro, con diferencia = planeado − objetivo: «ok» dentro de TOLERANCIA, «falta» o «sobra»."""
    return {k: "ok" if abs(v) <= TOLERANCIA[k] else "falta" if v < 0 else "sobra" for k, v in diferencia.items()}


def _error(falta: dict, suma: dict, n: int) -> float:
    """Lo lejos que deja una combinación de lo que falta; cada macro en unidades de su tolerancia."""
    d = {k: (falta[k] - suma[k]) / TOLERANCIA[k] for k in MACROS}   # > 0: aún falta; < 0: se pasa
    return (d["kcal"] ** 2 * (2 if d["kcal"] < 0 else 1) + d["proteina"] ** 2 * (1 if d["proteina"] > 0 else 0.3)
            + 0.5 * d["hidratos"] ** 2 + 0.5 * d["grasa"] ** 2 + 0.1 * n)


def combinar(falta: dict, opciones: list[dict], cuantas: int = 3) -> list[dict]:
    """Las `cuantas` combinaciones de hasta MAX_PLATOS platos (cada uno una vez, en una de sus porciones) que mejor
    cuadran lo que falta. `opciones`: {plato_id, raciones, kcal, proteina, hidratos, grasa, …} ya por esas raciones.
    Devuelve [{opciones, total, queda}] (queda = falta − total); nada si ya no falta nada."""
    if falta["kcal"] <= TOLERANCIA["kcal"] and falta["proteina"] <= TOLERANCIA["proteina"]:
        return []
    tope = falta["kcal"] + 2 * TOLERANCIA["kcal"]
    por_plato: dict = {}
    for o in opciones:
        if o["kcal"] <= tope:
            por_plato.setdefault(o["plato_id"], []).append(o)
    def todas():
        for n in range(1, MAX_PLATOS + 1):
            for grupo in combinations(por_plato.values(), n):
                for elegidas in product(*grupo):
                    suma = {k: sum(o[k] for o in elegidas) for k in MACROS}
                    if suma["kcal"] <= tope:
                        yield _error(falta, suma, n), elegidas, suma
    # De sobra para encontrar `cuantas` juegos de platos distintos
    mejores = heapq.nsmallest(cuantas * 50, todas(), key=lambda x: x[0])
    vistas, salida = set(), []
    for _, elegidas, suma in mejores:   # una por juego de platos: no tres veces lo mismo con otra porción
        platos = frozenset(o["plato_id"] for o in elegidas)
        if platos in vistas:
            continue
        vistas.add(platos)
        total = {k: round(v) for k, v in suma.items()}
        salida.append({"opciones": list(elegidas), "total": total, "queda": restar(falta, total)})
        if len(salida) == cuantas:
            break
    return salida
