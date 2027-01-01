"""El menú cuadra solo con el objetivo de cada día (30/12/2026, Eloy: «si el objetivo de hoy cambiaba también debería
haber cambiado el menú de hoy»).

Jarvis hace el menú con el objetivo del momento, pero el objetivo se mueve (el gasto medio, el entreno del día, el
peso). Cada vez que se abre la BD, los días desde hoy se cuadran en kcal moviendo las raciones de sus platos de
hidratos (al menos HIDRATOS_MIN de sus kcal) entre sus porciones guardadas: «200 g de pasta» en vez de «250 g»,
«4 galletas» en vez de «6». Proteína y grasa van por kg de peso y no cambian con el gasto; los hidratos son lo que se
mueve, así que se toca solo eso. Sin porciones o sin una que encaje con lo planeado, el plato no se toca.

No se toca: los días pasados; de hoy, los momentos cuya hora ya ha pasado (se dan por comidos), los que tienen una
excepción y los platos ya apuntados; y los días con tomas sin macros («Fuera: …»), porque no se sabe cuánto falta.

Normas de cantidad (MINIMOS_G): un plato con pasta lleva al menos 150 g en crudo (01/01/2027, Eloy: «mínimo 150 g»).
Si el menú trae menos, se sube a la primera porción que llega y el resto del día se cuadra con los demás platos; al
bajar, nunca por debajo. Vale también en los días con tomas «Fuera» (ahí solo se sube la pasta, sin cuadrar). La
pasta de sopa (estrellitas, fideos de sopa) no cuenta.
"""
import re

from .calculos import TOLERANCIA

HIDRATOS_MIN = 0.6   # parte de las kcal del plato que son hidratos para poder moverlo
# (patrón del nombre del ingrediente, gramos mínimos en la toma); se ignoran los que casen con SIN_NORMA
MINIMOS_G = [(re.compile(r"\bpasta\b|espagueti|macarr|tallar|penne|fusilli|radiatori|lasa[ñn]a", re.I), 150)]
SIN_NORMA = re.compile(r"sopa|estrellitas|fideo", re.I)


def raciones_minimas(plato: dict) -> float:
    """Las raciones mínimas del plato por las normas de cantidad (0 si no le toca ninguna)."""
    minimo = 0.0
    for ing in plato.get("ingredientes") or []:
        nombre, gramos = ing.get("nombre") or "", ing.get("gramos") or 0
        if gramos <= 0 or SIN_NORMA.search(nombre):
            continue
        for patron, g in MINIMOS_G:
            if patron.search(nombre):
                minimo = max(minimo, g / gramos)
    return minimo


def ajustable(plato: dict | None) -> bool:
    return bool(plato and plato["kcal"] > 0 and len(plato.get("porciones") or []) >= 2
                and plato["hidratos"] * 4 >= HIDRATOS_MIN * plato["kcal"])


def ajustar_dia(tomas: list[dict], platos: dict[int, dict], objetivo_kcal: float,
                fijas: set[int] = frozenset()) -> list[dict] | None:
    """Las tomas del día con las raciones cuadradas al objetivo, o None si no hace falta o no se puede. `fijas`: los
    índices de las tomas que no se tocan. Primero, las normas de cantidad (raciones_minimas); después, paso a paso, la
    porción vecina (de un plato ajustable) que más acerca el día al objetivo, hasta quedar dentro de la tolerancia o
    no poder acercarse más."""
    tomas = [dict(t) for t in tomas]
    cambiado = False
    minimas = {}
    for i, t in enumerate(tomas):
        p = platos.get(t.get("plato_id"))
        if not p or i in fijas or not (minima := raciones_minimas(p)):
            continue
        minimas[i] = minima
        if (t.get("raciones") or 1) < minima - 0.02:
            t["raciones"] = next((x["raciones"] for x in sorted(p.get("porciones") or [], key=lambda x: x["raciones"])
                                  if x["raciones"] >= minima - 0.02), round(minima, 3))
            cambiado = True
    if any(not platos.get(t.get("plato_id")) for t in tomas):
        return tomas if cambiado else None
    diferencia = sum(platos[t["plato_id"]]["kcal"] * (t.get("raciones") or 1) for t in tomas) - objetivo_kcal
    escalas = {}
    for i, t in enumerate(tomas):
        p = platos[t["plato_id"]]
        valores = sorted({x["raciones"] for x in p["porciones"] if x["raciones"] >= minimas.get(i, 0) - 0.02})
        actual = next((j for j, v in enumerate(valores) if abs(v - (t.get("raciones") or 1)) < 0.02), None)
        if i not in fijas and ajustable(p) and actual is not None:
            escalas[i] = (valores, actual)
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
