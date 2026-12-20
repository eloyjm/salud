"""Cantidades escritas como las escribe una persona («4 × paquete de 225 g», «medio paquete», «1 yogur»), pasadas a
gramos y al revés. Los mililitros cuentan como gramos."""
import math
import re
import unicodedata


def clave(texto: str) -> str:
    """«Cebolla » y «cebolla» son el mismo alimento: minúsculas, sin tildes ni espacios de más."""
    sin = unicodedata.normalize("NFKD", texto.strip().lower())
    return " ".join("".join(ch for ch in sin if not unicodedata.combining(ch)).split())


CANTIDAD = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(g|kg|ml|l)?\s*$", re.I)
A_BASE = {"g": ("g", 1), "kg": ("g", 1000), "ml": ("ml", 1), "l": ("ml", 1000)}


GRAMOS = re.compile(r"(\d+(?:[.,]\d+)?)\s*(kg|g|ml|cl|l)\b", re.I)
POR_X = re.compile(r"(\d+)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*(kg|g|ml|cl|l)\b", re.I)
A_G = {"g": 1, "kg": 1000, "ml": 1, "cl": 10, "l": 1000}
NUMERO = re.compile(r"^\s*(\d+(?:[.,]\d+)?|medio|media|un|una|uno)\b", re.I)
ENVASES = ("paquete", "envase", "brick", "bolsa", "pack", "bote", "lata", "tarrina", "caja", "botella")
DICE_ENVASE = re.compile(rf"\b({'|'.join(ENVASES)})s?\b")   # palabras enteras: «plátano» no es una lata


def _num(x: str) -> float:
    return {"medio": .5, "media": .5, "un": 1, "una": 1, "uno": 1}.get(x.lower()) or float(x.replace(",", "."))


def gramos_en(texto: str | None) -> float | None:
    """Los gramos (o ml) que dice un texto: «6 lonchas (~90 g)» → 90, «1 l» → 1000, «4 x 120 g» → 480."""
    if not texto:
        return None
    m = POR_X.search(texto)
    if m:
        return int(m[1]) * _num(m[2]) * A_G[m[3].lower()]
    m = GRAMOS.search(texto)
    return _num(m[1]) * A_G[m[2].lower()] if m else None


def envase_de(cantidad: str | None) -> dict:
    """El envase de Open Food Facts («225 g», «4 x 120 g», «1 L») como {envase, envase_g}."""
    g = gramos_en(cantidad)
    if not g:
        return {}
    m = POR_X.search(cantidad)
    return {"envase": f"pack de {m[1]}" if m else cantidad.strip(), "envase_g": g}


def gramos_ingrediente(ing: dict, prod: dict | None) -> float | None:
    """Gramos por ración de un ingrediente: los suyos, los que diga su cantidad o, con su producto, unidades por
    ración del producto («2 yogures» con yogures de 120 g → 240) o envases («medio paquete» de 225 g → 112,5)."""
    if ing.get("gramos"):
        return ing["gramos"]
    texto = ing.get("cantidad") or ""
    g = gramos_en(texto)
    if g or not prod:
        return g
    m = NUMERO.match(texto)
    n = _num(m[1]) if m else 1
    if prod.get("envase_g") and DICE_ENVASE.search(clave(texto)):
        return n * prod["envase_g"]
    return n * prod["racion_g"] if prod.get("racion_g") else None


def _plural(palabra: str, n: float) -> str:
    if round(n) == 1:
        return palabra
    return palabra + ("s" if palabra[-1] in "aeiouáéó" else "es")


# Raciones que no son una unidad que se cuente al comprar: van en gramos (o litros)
VAGAS = ("racion", "portion", "serving", "taza", "vaso", "punado", "dosificador", "cucharada", "plato")


def contable(prod: dict | None) -> tuple[int, str] | None:
    """(cuántas, palabra) si la ración del producto se cuenta: «3 minipizzas (90 g)» → (3, «minipizzas»)."""
    if not prod or not prod.get("racion_g") or not prod.get("racion"):
        return None
    m = re.match(r"^\s*(\d+)\s+([^\d(]+?)\s*(\(|$)", prod["racion"])
    if not m or int(m[1]) < 1 or clave(m[2]) in A_G or GRAMOS.search(m[2]) or any(v in clave(m[2]) for v in VAGAS):
        return None
    return int(m[1]), m[2].strip()


def es_liquido(prod: dict | None) -> bool:
    """Por el envase: la ración engaña («dosificador de 70 ml (30 g)»)."""
    return bool(prod and re.search(r"\d\s*(ml|cl|l)\b", prod.get("envase") or "", re.I))


def gramos_unidad(prod: dict) -> float | None:
    """Lo que pesa una unidad: la ración entre las que trae («3 minipizzas (90 g)» → 30); sin ración, None."""
    if not prod.get("racion_g"):
        return None
    cont = contable(prod)
    return prod["racion_g"] / (cont[0] if cont else 1)


def gramos_comprados(cantidad: str | None, prod: dict) -> float | None:
    """Los gramos que entran en casa al comprar un artículo: «4 × pack de 450 g (8 tarrinas)» → 1800, «2 paquetes»
    → 2 envases, «7 plátanos» → 7 unidades, «~1 kg» → 1000; sin cantidad, un envase. None si no se puede saber."""
    envase, unidad = prod.get("envase_g"), gramos_unidad(prod)
    texto = (cantidad or "").split("· necesitas")[0].split("(")[0].strip(" ~")
    if not texto:
        return envase
    if m := re.match(r"^(\d+(?:[.,]\d+)?)\s*[x×]\s*(.+)$", texto, re.I):
        cada = gramos_en(m[2]) or envase
        return _num(m[1]) * cada if cada else None
    m = NUMERO.match(texto)
    n, resto = (_num(m[1]), clave(texto[m.end():])) if m else (1, clave(texto))
    if DICE_ENVASE.search(resto):
        cada = gramos_en(resto) or envase
        return n * cada if cada else None
    if g := gramos_en(texto):
        return g
    if not resto:
        cada = envase or unidad
        return n * cada if cada else None
    if unidad and resto.startswith("docena"):
        return n * 12 * unidad
    cont = contable(prod)
    return n * unidad if m and cont and resto[:4] == clave(cont[1])[:4] else None


def cuanto(gramos: float, prod: dict | None) -> str:
    """Una cantidad para leer: «8 minipizzas» si el producto se cuenta y si no «~880 g» o «~3,2 l»."""
    if cont := contable(prod):
        por_racion, palabra = cont
        ud = gramos / prod["racion_g"] * por_racion
        if por_racion > 1 and round(ud) == 1:
            palabra = re.sub(r"e?s$", "", palabra)
        elif por_racion == 1:
            palabra = _plural(palabra, ud)
        return f"{math.ceil(ud - .05):g} {palabra}"
    liquido = es_liquido(prod)
    if gramos >= 1000:
        return f"~{gramos / 1000:.1f} {'l' if liquido else 'kg'}".replace(".", ",").replace(",0 ", " ")
    return f"~{gramos:.0f} {'ml' if liquido else 'g'}"


def para_comprar(nombre: str, gramos: float, prod: dict | None, tienes: float = 0) -> str:
    """«4 × paquete de 225 g · necesitas 107 lonchas», «4 × pack de 4 · necesitas 13 yogures» o «~880 g». Con lo que
    ya hay en casa (`tienes`, en gramos) se compra solo lo que falta y se dice: «1 × paquete de 500 g · necesitas
    ~1,1 kg, tienes ~1 kg»."""
    falta = gramos - tienes
    necesitas = cuanto(gramos, prod) + (f", tienes {cuanto(tienes, prod)}" if tienes else "")
    if prod and prod.get("envase_g"):
        n = max(1, math.ceil(falta / prod["envase_g"] - .05))
        envase = prod.get("envase") or f"envase de {prod['envase_g']:g} g"
        return f"{n} × {envase} · necesitas {necesitas}"
    return f"{cuanto(falta, prod)} · necesitas {necesitas}" if tienes else necesitas


def sumar_cantidades(veces: dict[str, float]) -> str:
    """{«150 g»: 9, «1 lata»: 2} → «1350 g + 1 lata ×2». Gramos y mililitros (y números sueltos) se suman; el resto
    va tal cual con sus veces."""
    sumas: dict[str, float] = {}
    otras = []
    for cant, n in veces.items():
        m = CANTIDAD.match(cant)
        if m:
            unidad, factor = A_BASE.get((m[2] or "").lower(), ("", 1))
            sumas[unidad] = sumas.get(unidad, 0) + float(m[1].replace(",", ".")) * factor * n
        else:
            otras.append(f"{cant} ×{n:g}" if n != 1 else cant)
    partes = []
    for unidad, total in sumas.items():
        if unidad and total >= 1000:
            partes.append(f"{total / 1000:g} {'kg' if unidad == 'g' else 'l'}".replace(".", ","))
        else:
            partes.append(f"{total:g} {unidad}".strip().replace(".", ","))
    return " + ".join(partes + otras)
