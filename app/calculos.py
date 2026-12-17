"""Las cuentas de la dieta: gasto, objetivos del día y tendencia de peso. Funciones puras, sin BD.

- Gasto del día (estimado): Mifflin-St Jeor × factor de la vida diaria SIN el gimnasio (sedentario 1,2) + las kcal
  activas del entreno de ese día: las del reloj (kcal_ejercicio del día) o, si no hay, la estimación por tipo de
  sesión del perfil (gym, Hyrox). Un día de descanso es solo BMR × factor.
- Gasto real (adaptativo): con al menos MIN_DIAS_COMIDA días apuntados y pesos al principio y al final de una ventana
  de VENTANA días, gasto medio = media de lo comido − variación de peso × KCAL_KG / días. Corrige a la fórmula y al
  reloj: si comes 2.300 y tu peso no se mueve, gastas 2.300. El de cada día conserva la diferencia entre entreno y
  descanso: media real − media de los entrenos de la semana + el entreno de ese día.
- Objetivo: gasto del día + ritmo (kg/semana) × KCAL_KG / 7: superávit en volumen, déficit en definir, nada en mantener.
- Macros: proteína 2 g/kg, grasa 1 g/kg (nunca menos de 0,8) y los hidratos, lo que queda.
"""
from datetime import date

KCAL_KG = 7700          # kcal por kg de peso corporal (aprox.)
VENTANA = 21            # días para el gasto adaptativo
MIN_DIAS_COMIDA = 14    # días con comidas apuntadas dentro de la ventana para fiarse
# Vida diaria sin el gimnasio (los entrenos se suman aparte): 1,2 es teletrabajo y poco más
FACTORES = {"sedentario": 1.2, "ligero": 1.375, "moderado": 1.55, "muy_activo": 1.725}
# kcal activas de una sesión cuando el reloj no ha apuntado nada; en el perfil, kcal_gym y kcal_hyrox
KCAL_SESION = {"gym": 400, "hyrox": 450}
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


def tipo_sesion(perfil: dict, dia_semana: int) -> str:
    return "hyrox" if dia_semana in (perfil.get("dias_hyrox") or []) else "gym"


def kcal_sesion(perfil: dict, tipo: str) -> float:
    valor = perfil.get(f"kcal_{tipo}")
    return KCAL_SESION[tipo] if valor is None else valor


def kcal_entreno(perfil: dict, fecha: date, entreno: bool, kcal_reloj: float | None) -> tuple[float, str | None]:
    """(kcal activas del ejercicio del día, de dónde salen): las del reloj si las hay (también un partido en un día
    de descanso); si no, en un día de entreno, la estimación de su tipo de sesión; si no, 0."""
    if kcal_reloj:
        return kcal_reloj, "reloj"
    if entreno:
        tipo = tipo_sesion(perfil, fecha.weekday())
        return kcal_sesion(perfil, tipo), tipo
    return 0.0, None


def entreno_medio(perfil: dict) -> float:
    """kcal de entreno por día de media en una semana del perfil (sus días de entreno con su estimación)."""
    return sum(kcal_sesion(perfil, tipo_sesion(perfil, d)) for d in set(perfil.get("dias_entreno") or [])) / 7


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
