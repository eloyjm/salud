"""Las cuentas de la dieta: gasto, objetivos del día y tendencia de peso. Funciones puras, sin BD.

- Gasto de partida: Mifflin-St Jeor × factor de actividad (del perfil, sin el gimnasio) + lo que gastan los entrenos.
- Gasto real (adaptativo): con al menos MIN_DIAS_COMIDA días apuntados y pesos al principio y al final de una ventana
  de VENTANA días, gasto = media de lo comido − variación de peso × KCAL_KG / días. Es la cuenta que corrige al reloj
  y a la fórmula: si comes 2.300 y tu peso no se mueve, gastas 2.300.
- Los dos son la media de la semana. El gasto de cada día sale de ella: los de entreno gastan KCAL_ENTRENO_KG × peso
  más que los de descanso, con la misma media semanal.
- Objetivo: gasto del día + ritmo (kg/semana) × KCAL_KG / 7. Con un ritmo positivo nunca queda por debajo del gasto.
- Macros: proteína y grasa por kg de peso (más grasa en descanso); los hidratos, lo que queda.
"""
from datetime import date

KCAL_KG = 7700          # kcal por kg de peso corporal (aprox.)
VENTANA = 21            # días para el gasto adaptativo
MIN_DIAS_COMIDA = 14    # días con comidas apuntadas dentro de la ventana para fiarse
KCAL_ENTRENO_KG = 5     # kcal por kg de peso que suma una sesión (pesas o cardio de ~1 h) a un día de descanso
GRASA_DESCANSO = 1.5    # en descanso, la grasa del perfil × 1,5 (y esas kcal menos de hidratos)
# Día a día sin el gimnasio, que se suma aparte. 1,2 es estar en cama o en silla de ruedas; una vida de oficina, ~1,4
FACTORES = {"sedentario": 1.4, "ligero": 1.5, "moderado": 1.6, "muy_activo": 1.8}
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


def _entrenos_dia(perfil: dict) -> float:
    """Entrenos por día de media, según los días de entreno del perfil."""
    return len(set(perfil.get("dias_entreno") or [])) / 7


def gasto_formula(perfil: dict, peso: float | None, hoy: date) -> float | None:
    """Gasto medio de la semana, entrenos incluidos."""
    anos, altura = edad(perfil.get("nacimiento"), hoy), perfil.get("altura_cm")
    if not (anos and altura and peso):
        return None
    bmr = 10 * peso + 6.25 * altura - 5 * anos + (-161 if perfil.get("sexo") == "mujer" else 5)
    return bmr * FACTORES[perfil.get("actividad") or "ligero"] + KCAL_ENTRENO_KG * peso * _entrenos_dia(perfil)


def gasto_del_dia(perfil: dict, peso: float, media: float, entreno: bool) -> float:
    """El gasto de un día de entreno o de descanso, a partir de la media de la semana."""
    return media + KCAL_ENTRENO_KG * peso * ((1 if entreno else 0) - _entrenos_dia(perfil))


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
    if not primero or not ultimo:
        return None
    # De media a media: los días que las separan son los que hay entre sus fechas medias, no entre los extremos
    (dia_a, kg_a), (dia_b, kg_b) = ([sum(x) / len(x) for x in zip(*tramo)] for tramo in (primero, ultimo))
    dias, variacion = dia_b - dia_a, kg_b - kg_a
    return sum(comidos) / len(comidos) - variacion * KCAL_KG / dias


def objetivos(perfil: dict, peso: float | None, gasto: float | None, entreno: bool) -> dict | None:
    """kcal y macros del día, con el gasto de ese día (gasto_del_dia). None si falta el perfil o el peso."""
    if not (peso and gasto):
        return None
    ritmo = perfil.get("ritmo_kg_semana")
    if ritmo is None:
        ritmo = RITMOS.get(perfil.get("objetivo") or "mantener", 0.0) * peso
    kcal = gasto + ritmo * KCAL_KG / 7
    proteina = (perfil.get("proteina_g_kg") or 2.0) * peso
    grasa = (perfil.get("grasa_g_kg") or 0.8) * peso * (1 if entreno else GRASA_DESCANSO)
    hidratos = max(kcal - proteina * 4 - grasa * 9, 0) / 4
    return {"kcal": round(kcal), "proteina": round(proteina), "hidratos": round(hidratos), "grasa": round(grasa),
            "ritmo_kg_semana": round(ritmo, 2)}


def imc(peso: float | None, altura_cm: float | None) -> dict | None:
    if not (peso and altura_cm):
        return None
    valor = peso / (altura_cm / 100) ** 2
    clase = ("bajo peso" if valor < 18.5 else "saludable" if valor < 25 else "sobrepeso" if valor < 30 else "obesidad")
    return {"valor": round(valor, 1), "clase": clase}
