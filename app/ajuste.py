"""El menú cuadra solo con el objetivo de cada día (30/12/2026, Eloy: «si el objetivo de hoy cambiaba también debería
haber cambiado el menú de hoy»).

Jarvis hace el menú con el objetivo del momento, pero el objetivo se mueve (el gasto medio, el entreno del día, el
peso). Cada vez que se abre la BD, los días desde hoy se cuadran en kcal moviendo las raciones de sus platos de
hidratos (al menos HIDRATOS_MIN de sus kcal) entre sus porciones guardadas: «200 g de pasta» en vez de «250 g»,
«4 galletas» en vez de «6». Proteína y grasa van por kg de peso y no cambian con el gasto; los hidratos son lo que se
mueve, así que se toca solo eso. Sin porciones o sin una que encaje con lo planeado, el plato no se toca.

No se toca: los días pasados; de hoy, los momentos cuya hora ya ha pasado (se dan por comidos), los que tienen una
excepción y los platos ya apuntados; y los días con tomas sin macros («Fuera: …»), porque no se sabe cuánto falta.
"""
from .calculos import TOLERANCIA

HIDRATOS_MIN = 0.6   # parte de las kcal del plato que son hidratos para poder moverlo


def ajustable(plato: dict | None) -> bool:
    return bool(plato and plato["kcal"] > 0 and len(plato.get("porciones") or []) >= 2
                and plato["hidratos"] * 4 >= HIDRATOS_MIN * plato["kcal"])


def ajustar_dia(tomas: list[dict], platos: dict[int, dict], objetivo_kcal: float,
                fijas: set[int] = frozenset()) -> list[dict] | None:
    """Las tomas del día con las raciones cuadradas al objetivo, o None si no hace falta o no se puede. `fijas`: los
    índices de las tomas que no se tocan. Paso a paso, la porción vecina (de un plato ajustable) que más acerca el día
    al objetivo, hasta quedar dentro de la tolerancia o no poder acercarse más."""
    if any(not platos.get(t.get("plato_id")) for t in tomas):
        return None
    tomas = [dict(t) for t in tomas]
    diferencia = sum(platos[t["plato_id"]]["kcal"] * (t.get("raciones") or 1) for t in tomas) - objetivo_kcal
    if abs(diferencia) <= TOLERANCIA["kcal"]:
        return None
    escalas = {}
    for i, t in enumerate(tomas):
        p = platos[t["plato_id"]]
        valores = sorted({x["raciones"] for x in p["porciones"]})
        actual = next((j for j, v in enumerate(valores) if abs(v - (t.get("raciones") or 1)) < 0.02), None)
        if i not in fijas and ajustable(p) and actual is not None:
            escalas[i] = (valores, actual)
    cambiado = False
    while abs(diferencia) > TOLERANCIA["kcal"]:
        paso = -1 if diferencia > 0 else 1
        opciones = []
        for i, (valores, j) in escalas.items():
            if 0 <= j + paso < len(valores):
                delta = platos[tomas[i]["plato_id"]]["kcal"] * (valores[j + paso] - valores[j])
                opciones.append((abs(diferencia + delta), i, delta))
        if not opciones:
            break
        queda, i, delta = min(opciones)
        if queda >= abs(diferencia):
            break
        valores, j = escalas[i]
        escalas[i] = (valores, j + paso)
        tomas[i]["raciones"] = valores[j + paso]
        diferencia += delta
        cambiado = True
    return tomas if cambiado else None
