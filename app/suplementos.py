"""Suplementos: lo que toma Eloy (creatina, omega 3…), con dosis y cuándo, y si se lo ha tomado cada día.

Cada suplemento dice qué días toca (todos o solo los de entreno) y en qué momento; las tomas son una fila por día y
suplemento. Así el dashboard enseña la lista del día para marcar y Jarvis sabe lo que falta.
"""
from contextlib import closing
from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

ZONA = ZoneInfo("Europe/Madrid")
ESQUEMA = """
CREATE TABLE IF NOT EXISTS suplementos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, marca TEXT, dosis TEXT,
    momento TEXT NOT NULL DEFAULT 'cualquiera', dias TEXT NOT NULL DEFAULT 'todos', activo INTEGER NOT NULL DEFAULT 1,
    nota TEXT);
CREATE TABLE IF NOT EXISTS tomas (fecha TEXT NOT NULL, suplemento_id INTEGER NOT NULL, hora TEXT,
    PRIMARY KEY (fecha, suplemento_id));
"""
MOMENTOS = ("manana", "con_comida", "pre_entreno", "post_entreno", "noche", "cualquiera")


class Suplemento(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    marca: str | None = Field(None, max_length=100)
    dosis: str | None = Field(None, max_length=100)      # «5 g», «2 cápsulas»
    momento: Literal["manana", "con_comida", "pre_entreno", "post_entreno", "noche", "cualquiera"] = "cualquiera"
    dias: Literal["todos", "entreno"] = "todos"
    activo: bool = True
    nota: str | None = Field(None, max_length=300)


def del_dia(c, fecha: date, entreno: bool) -> list[dict]:
    """Los suplementos activos que tocan ese día, con si ya están tomados."""
    tomas = {f["suplemento_id"]: f["hora"] for f in c.execute("SELECT * FROM tomas WHERE fecha = ?",
                                                              (fecha.isoformat(),))}
    filas = c.execute("SELECT * FROM suplementos WHERE activo = 1 ORDER BY CASE momento WHEN 'manana' THEN 0 "
                      "WHEN 'con_comida' THEN 1 WHEN 'pre_entreno' THEN 2 WHEN 'post_entreno' THEN 3 "
                      "WHEN 'cualquiera' THEN 4 ELSE 5 END, nombre")
    return [{**dict(f), "tomado": f["id"] in tomas, "hora": tomas.get(f["id"])}
            for f in filas if f["dias"] == "todos" or entreno]


def crear_router(bd, fecha, es_entreno) -> APIRouter:
    """fecha: texto → date (valida); es_entreno(c, date) → bool, de main."""
    r = APIRouter(prefix="/api/suplementos")

    def _uno(c, id: int) -> dict:
        f = c.execute("SELECT * FROM suplementos WHERE id = ?", (id,)).fetchone()
        if not f:
            raise HTTPException(404, "Ese suplemento no existe")
        return dict(f)

    @r.get("")
    def ver():
        with closing(bd()) as c:
            return [dict(f) for f in c.execute("SELECT * FROM suplementos ORDER BY activo DESC, nombre")]

    @r.post("", status_code=201)
    def guardar(s: Suplemento):
        datos = s.model_dump()
        with closing(bd()) as c:
            cur = c.execute(f"INSERT INTO suplementos ({', '.join(datos)}) VALUES ({', '.join('?' * len(datos))})",
                            tuple(datos.values()))
            c.commit()
            return _uno(c, cur.lastrowid)

    @r.put("/{id}")
    def cambiar(id: int, s: Suplemento):
        datos = s.model_dump()
        with closing(bd()) as c:
            _uno(c, id)
            c.execute(f"UPDATE suplementos SET {', '.join(f'{k} = ?' for k in datos)} WHERE id = ?",
                      (*datos.values(), id))
            c.commit()
            return _uno(c, id)

    @r.delete("/{id}")
    def borrar(id: int):
        with closing(bd()) as c:
            _uno(c, id)
            c.execute("DELETE FROM tomas WHERE suplemento_id = ?", (id,))
            c.execute("DELETE FROM suplementos WHERE id = ?", (id,))
            c.commit()
        return Response(status_code=204)

    @r.get("/dia")
    def dia(f: str | None = None):
        d = fecha(f) if f else datetime.now(ZONA).date()
        with closing(bd()) as c:
            return del_dia(c, d, es_entreno(c, d))

    @r.put("/{id}/tomas/{f}")
    def tomar(id: int, f: str):
        d = fecha(f)
        with closing(bd()) as c:
            _uno(c, id)
            hora = datetime.now(ZONA).strftime("%H:%M") if d == datetime.now(ZONA).date() else None
            c.execute("INSERT OR IGNORE INTO tomas (fecha, suplemento_id, hora) VALUES (?, ?, ?)",
                      (d.isoformat(), id, hora))
            c.commit()
        return {"id": id, "fecha": d.isoformat(), "tomado": True}

    @r.delete("/{id}/tomas/{f}")
    def desmarcar(id: int, f: str):
        with closing(bd()) as c:
            c.execute("DELETE FROM tomas WHERE fecha = ? AND suplemento_id = ?", (fecha(f).isoformat(), id))
            c.commit()
        return {"id": id, "fecha": f, "tomado": False}

    @r.get("/constancia")
    def constancia(dias: int = 30):
        """Por suplemento: cuántos de los días que tocaba se lo tomó (últimos N días, hoy incluido)."""
        from datetime import timedelta
        hoy = datetime.now(ZONA).date()
        with closing(bd()) as c:
            supl = [dict(f) for f in c.execute("SELECT * FROM suplementos WHERE activo = 1")]
            tomas = {(f["fecha"], f["suplemento_id"]) for f in c.execute("SELECT * FROM tomas")}
            dias_l = [hoy - timedelta(days=n) for n in range(max(1, min(dias, 365)))]
            entreno = {d: es_entreno(c, d) for d in dias_l}
        salida = []
        for s in supl:
            tocaban = [d for d in dias_l if s["dias"] == "todos" or entreno[d]]
            hechos = sum((d.isoformat(), s["id"]) in tomas for d in tocaban)
            salida.append({"id": s["id"], "nombre": s["nombre"], "tocaban": len(tocaban), "tomados": hechos})
        return salida

    return r
