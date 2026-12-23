"""El menú se da por comido (23/12/2026, Eloy): marcar cada plato era un rollo y se fía del menú.

Cuando pasa la hora de cada comida (HORA_MOMENTO), sus platos del menú se apuntan solos en `comidas`, con
`origen = 'menu'`. Eloy solo cuenta las excepciones, a Jarvis o en la app:
  - comió otra cosa en su lugar → POST /api/comidas con `en_lugar_del_menu`: quita lo del menú de ese momento (si ya
    se había apuntado) y deja la excepción para que no se apunte después;
  - se la saltó → POST /api/menu/excepciones con tipo «saltada»;
  - algo además del menú → POST /api/comidas normal: no cambia lo del menú.
Lo que ya está apuntado con el mismo plato en ese momento no se repite. Las tomas del menú sin plato guardado (solo
descripción) no tienen macros y no se apuntan solas.

Se hace al abrir la BD (`dar_por_comido` en main._bd), desde `menu_dado.hasta`: solo lo que ha pasado desde la última
vez, nunca hacia atrás antes de que existiera (la primera vez apunta la hora y no rellena nada). Así un plato que se
borra después de su hora no vuelve a salir.
"""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import cocina

ESQUEMA = """
CREATE TABLE IF NOT EXISTS menu_dado (id INTEGER PRIMARY KEY CHECK (id = 1), hasta TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS menu_excepciones (fecha TEXT NOT NULL, momento TEXT NOT NULL, tipo TEXT NOT NULL,
    PRIMARY KEY (fecha, momento));
"""
TIPOS = ("cambiada", "saltada")
# A qué hora se da por comida cada una (la cena, antes del cierre del día de Jarvis, a las 22:30)
HORA_MOMENTO = {"desayuno": time(10, 0), "media_manana": time(12, 30), "comida": time(16, 0),
                "merienda": time(19, 0), "cena": time(22, 0), "picoteo": time(22, 0)}


def _pendientes(desde: datetime, hasta: datetime) -> list[tuple[date, str, datetime]]:
    """Los momentos cuya hora cae en (desde, hasta], en orden."""
    fuera = []
    dia = desde.date()
    while dia <= hasta.date():
        for momento, hora in HORA_MOMENTO.items():
            cuando = datetime.combine(dia, hora)
            if desde < cuando <= hasta:
                fuera.append((dia, momento, cuando))
        dia += timedelta(days=1)
    return sorted(fuera, key=lambda x: x[2])


def rellenar(c, dia: date, momento: str, cuando: datetime) -> int:
    """Apunta los platos del menú de ese día y momento que falten, salvo que haya una excepción. Sin commit."""
    if c.execute("SELECT 1 FROM menu_excepciones WHERE fecha = ? AND momento = ?",
                 (dia.isoformat(), momento)).fetchone():
        return 0
    _, tomas = cocina.menu_de(c, dia)
    ya = {f[0] for f in c.execute("SELECT plato_id FROM comidas WHERE cuando >= ? AND cuando < ? AND momento = ? "
                                  "AND plato_id IS NOT NULL",
                                  (dia.isoformat(), (dia + timedelta(days=1)).isoformat(), momento))}
    hechas = 0
    for t in tomas:
        if t.get("momento") != momento or t.get("plato_id") is None or t["plato_id"] in ya:
            continue
        try:
            macros, descripcion, cantidad = cocina.macros_de(c, None, None, None, t["plato_id"], t.get("raciones") or 1)
        except Exception:   # el plato se borró después de hacer el menú: no hay de dónde sacar las cuentas
            continue
        c.execute("INSERT INTO comidas (cuando, descripcion, kcal, proteina, hidratos, grasa, cantidad, momento, "
                  "plato_id, origen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'menu')",
                  (cuando.isoformat(timespec="minutes") + _zona(cuando), descripcion, macros["kcal"],
                   macros["proteina"], macros["hidratos"], macros["grasa"], cantidad, momento, t["plato_id"]))
        ya.add(t["plato_id"])
        hechas += 1
    return hechas


def _zona(cuando: datetime) -> str:
    """El desfase de Madrid en esa fecha («+01:00»), como lo guarda main._local."""
    return cuando.replace(tzinfo=ZoneInfo("Europe/Madrid")).isoformat(timespec="minutes")[-6:]


def dar_por_comido(c, ahora: datetime) -> int:
    """Apunta lo del menú cuya hora ha pasado desde la última vez. `ahora`, hora de Madrid sin zona."""
    fila = c.execute("SELECT hasta FROM menu_dado WHERE id = 1").fetchone()
    if not fila:
        c.execute("INSERT OR IGNORE INTO menu_dado (id, hasta) VALUES (1, ?)", (ahora.isoformat(timespec="minutes"),))
        c.commit()
        return 0
    if not _pendientes(datetime.fromisoformat(fila[0]), ahora):
        return 0
    c.execute("BEGIN IMMEDIATE")
    try:
        desde = datetime.fromisoformat(c.execute("SELECT hasta FROM menu_dado WHERE id = 1").fetchone()[0])
        hechas = sum(rellenar(c, dia, momento, cuando) for dia, momento, cuando in _pendientes(desde, ahora))
        c.execute("UPDATE menu_dado SET hasta = ? WHERE id = 1", (ahora.isoformat(timespec="minutes"),))
        c.commit()
    except Exception:
        c.rollback()
        raise
    return hechas


def ya_paso(dia: date, momento: str, ahora: datetime) -> bool:
    return datetime.combine(dia, HORA_MOMENTO[momento]) <= ahora


def quitar_del_menu(c, dia: date, momento: str) -> int:
    """Borra lo apuntado solo desde el menú en ese día y momento. Sin commit."""
    return c.execute("DELETE FROM comidas WHERE origen = 'menu' AND cuando >= ? AND cuando < ? AND momento = ?",
                     (dia.isoformat(), (dia + timedelta(days=1)).isoformat(), momento)).rowcount


def anotar_excepcion(c, dia: date, momento: str, tipo: str) -> int:
    """Esa comida del menú no se da por comida (la cambió o se la saltó): quita lo ya apuntado y lo deja dicho."""
    quitadas = quitar_del_menu(c, dia, momento)
    c.execute("INSERT INTO menu_excepciones (fecha, momento, tipo) VALUES (?, ?, ?) "
              "ON CONFLICT(fecha, momento) DO UPDATE SET tipo = excluded.tipo", (dia.isoformat(), momento, tipo))
    return quitadas


def quitar_excepcion(c, dia: date, momento: str, ahora: datetime) -> int:
    """Vuelve a darla por comida; si su hora ya pasó, apunta ahora lo del menú."""
    if not c.execute("DELETE FROM menu_excepciones WHERE fecha = ? AND momento = ?",
                     (dia.isoformat(), momento)).rowcount:
        return -1
    return rellenar(c, dia, momento, datetime.combine(dia, HORA_MOMENTO[momento])) if ya_paso(dia, momento, ahora) else 0
