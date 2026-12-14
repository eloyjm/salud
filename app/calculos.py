"""Las cuentas de la dieta: gasto, objetivos del día y tendencia de peso. Funciones puras, sin BD.

- Gasto de partida: Mifflin-St Jeor × factor de actividad (del perfil).
- Gasto real (adaptativo): con al menos MIN_DIAS_COMIDA días apuntados y pesos al principio y al final de una ventana
  de VENTANA días, gasto = media de lo comido − variación de peso × KCAL_KG / días. Es la cuenta que corrige al reloj
  y a la fórmula: si comes 2.300 y tu peso no se mueve, gastas 2.300.
- Objetivo: gasto + ritmo (kg/semana) × KCAL_KG / 7. Los días de entreno llevan más hidratos y los de descanso
  menos, con la misma media semanal.
- Macros: proteína y grasa por kg de peso; los hidratos, lo que queda.
"""
from datetime import date

KCAL_KG = 7700          # kcal por kg de peso corporal (aprox.)
VENTANA = 21            # días para el gasto adaptativo
MIN_DIAS_COMIDA = 14    # días con comidas apuntadas dentro de la ventana para fiarse
REPARTO_ENTRENO = 0.10  # +10 % de kcal los días de entreno (y lo que toque de menos los de descanso)
FACTORES = {"sedentario": 1.2, "ligero": 1.375, "moderado": 1.55, "muy_activo": 1.725}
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


def gasto_formula(perfil: dict, peso: float | None, hoy: date) -> float | None:
    anos, altura = edad(perfil.get("nacimiento"), hoy), perfil.get("altura_cm")
    if not (anos and altura and peso):
        return None
    bmr = 10 * peso + 6.25 * altura - 5 * anos + (-161 if perfil.get("sexo") == "mujer" else 5)
    return bmr * FACTORES.get(perfil.get("actividad") or "ligero", 1.375)


def gasto_adaptativo(kcal_por_dia: dict[str, float], pesos: list[tuple[str, float]], hoy: date) -> float | None:
    """Gasto real de los últimos VENTANA días (sin contar hoy, que va a medias), o None si faltan datos."""
    fin = date.fromordinal(hoy.toordinal() - 1)
    ini = date.fromordinal(fin.toordinal() - VENTANA + 1)
    comidos = [k for f, k in kcal_por_dia.items() if ini <= date.fromisoformat(f) <= fin and k > 0]
    en_ventana = [(date.fromisoformat(f), kg) for f, kg in pesos if ini <= date.fromisoformat(f) <= fin]
    if len(comidos) < MIN_DIAS_COMIDA or len(en_ventana) < 2:
        return None
    primero = [kg for f, kg in en_ventana if (f - ini).days < 7]
    ultimo = [kg for f, kg in en_ventana if (fin - f).days < 7]
    if not primero or not ultimo:
        return None
    dias = max((en_ventana[-1][0] - en_ventana[0][0]).days, 7)
    variacion = sum(ultimo) / len(ultimo) - sum(primero) / len(primero)
    return sum(comidos) / len(comidos) - variacion * KCAL_KG / dias


def objetivos(perfil: dict, peso: float | None, gasto: float | None, entreno: bool) -> dict | None:
    """kcal y macros del día. None si falta el perfil o el peso."""
    if not (peso and gasto):
        return None
    ritmo = perfil.get("ritmo_kg_semana")
    if ritmo is None:
        ritmo = RITMOS.get(perfil.get("objetivo") or "mantener", 0.0) * peso
    media = gasto + ritmo * KCAL_KG / 7
    dias_entreno = len(perfil.get("dias_entreno") or [])
    if entreno and dias_entreno:
        kcal = media * (1 + REPARTO_ENTRENO)
    elif dias_entreno and dias_entreno < 7:
        kcal = media * (1 - REPARTO_ENTRENO * dias_entreno / (7 - dias_entreno))
    else:
        kcal = media
    proteina = (perfil.get("proteina_g_kg") or 2.0) * peso
    grasa = (perfil.get("grasa_g_kg") or 0.8) * peso
    hidratos = max(kcal - proteina * 4 - grasa * 9, 0) / 4
    return {"kcal": round(kcal), "proteina": round(proteina), "hidratos": round(hidratos), "grasa": round(grasa),
            "ritmo_kg_semana": round(ritmo, 2)}


def imc(peso: float | None, altura_cm: float | None) -> dict | None:
    if not (peso and altura_cm):
        return None
    valor = peso / (altura_cm / 100) ** 2
    clase = ("bajo peso" if valor < 18.5 else "saludable" if valor < 25 else "sobrepeso" if valor < 30 else "obesidad")
    return {"valor": round(valor, 1), "clase": clase}
