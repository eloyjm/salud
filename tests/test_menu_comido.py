"""El menú se da por comido a su hora (menu_comido, 23/12/2026): Eloy solo cuenta las excepciones."""
import sqlite3
from datetime import datetime

import pytest

LUNES = "2026-12-28"


@pytest.fixture
def reloj(cliente, monkeypatch, tmp_path):
    """Una hora fija para la app, y lo dado por comido desde el lunes a las 8:00."""
    import app.main
    hora = {"ahora": datetime(2026, 12, 28, 8, 0)}
    monkeypatch.setattr(app.main, "_ahora", lambda: hora["ahora"])
    with sqlite3.connect(tmp_path / "salud.db") as c:
        c.execute("UPDATE menu_dado SET hasta = '2026-12-28T08:00'")

    def ir(h, m=0, dia=28):
        hora["ahora"] = datetime(2026, 12, dia, h, m)
    return ir


def _plato(cliente, nombre, kcal):
    return cliente.post("/api/platos", json={"nombre": nombre, "kcal": kcal, "proteina": 30, "hidratos": 50,
                                             "grasa": 10}).json()["id"]


@pytest.fixture
def menu(cliente):
    avena, pasta, tortilla = _plato(cliente, "Avena", 400), _plato(cliente, "Pasta", 700), _plato(cliente, "Tortilla", 500)
    cliente.post("/api/menus", json={"nombre": "Semana", "semana": LUNES, "dias": [
        [{"momento": "desayuno", "plato_id": avena}, {"momento": "comida", "plato_id": pasta, "raciones": 1.5},
         {"momento": "cena", "plato_id": tortilla}, {"momento": "cena", "descripcion": "Fruta"}],
        [{"momento": "comida", "plato_id": pasta}]]})
    return {"avena": avena, "pasta": pasta, "tortilla": tortilla}


def _del_dia(cliente, fecha=LUNES):
    return [(c["momento"], c["descripcion"], c["kcal"], c["origen"]) for c in cliente.get(f"/api/comidas?desde={fecha}&hasta={fecha}").json()]


def test_se_apunta_solo_a_su_hora(cliente, reloj, menu):
    reloj(9, 59)
    assert _del_dia(cliente) == []
    reloj(10)
    assert _del_dia(cliente) == [("desayuno", "Avena", 400, "menu")]
    reloj(23)
    # la comida con sus raciones; la cena sin la toma que no es un plato guardado (no tiene macros)
    assert _del_dia(cliente) == [("desayuno", "Avena", 400, "menu"), ("comida", "Pasta", 1050, "menu"),
                                 ("cena", "Tortilla", 500, "menu")]
    assert cliente.get(f"/api/comidas?desde={LUNES}&hasta={LUNES}").json()[0]["cuando"] == "2026-12-28T10:00+01:00"
    reloj(23, 30)
    assert len(_del_dia(cliente)) == 3                                         # una sola vez


def test_al_dia_siguiente_y_sin_ir_hacia_atras(cliente, reloj, menu):
    reloj(17, dia=29)                                                          # la app no se abrió en todo el lunes
    assert len(_del_dia(cliente)) == 3 and _del_dia(cliente, "2026-12-29") == [("comida", "Pasta", 700, "menu")]
    # lo que se borra después de su hora no vuelve
    lunes = cliente.get(f"/api/comidas?desde={LUNES}&hasta={LUNES}").json()
    cliente.delete(f"/api/comidas/{lunes[0]['id']}")
    reloj(18, dia=29)
    assert len(_del_dia(cliente)) == 2


def test_lo_ya_apuntado_no_se_repite_y_lo_de_mas_suma(cliente, reloj, menu):
    reloj(9)
    cliente.post("/api/comidas", json={"plato_id": menu["avena"], "momento": "desayuno", "cuando": "2026-12-28T09:00"})  # el tic de antes
    cliente.post("/api/comidas", json={"descripcion": "Café con leche", "kcal": 60, "proteina": 3, "hidratos": 5,
                                       "grasa": 3, "momento": "desayuno", "cuando": "2026-12-28T09:05"})            # además del menú
    reloj(11)
    assert [d for _, d, _, _ in _del_dia(cliente)] == ["Avena", "Café con leche"]


def test_comio_otra_cosa_en_lugar_del_menu(cliente, reloj, menu):
    reloj(13)                                                                  # antes de su hora
    cliente.post("/api/comidas", json={"descripcion": "Hamburguesa", "kcal": 900, "proteina": 40, "hidratos": 60,
                                       "grasa": 50, "momento": "comida", "en_lugar_del_menu": True,
                                       "cuando": "2026-12-28T13:00"})
    reloj(17)
    assert [(m, d) for m, d, _, _ in _del_dia(cliente)] == [("desayuno", "Avena"), ("comida", "Hamburguesa")]
    reloj(23)                                                                  # después de su hora: quita lo del menú
    cliente.post("/api/comidas", json={"descripcion": "Pizza", "kcal": 1000, "proteina": 40, "hidratos": 100,
                                       "grasa": 40, "momento": "cena", "en_lugar_del_menu": True,
                                       "cuando": "2026-12-28T22:45"})
    assert [d for _, d, _, _ in _del_dia(cliente)] == ["Avena", "Hamburguesa", "Pizza"]


def test_se_la_salto_y_deshacerlo(cliente, reloj, menu):
    reloj(9)
    assert cliente.post("/api/menu/excepciones", json={"fecha": LUNES, "momento": "desayuno"}).json()["quitadas"] == 0
    reloj(11)
    assert _del_dia(cliente) == []
    r = cliente.delete(f"/api/menu/excepciones/{LUNES}/desayuno").json()
    assert r["apuntadas"] == 1 and _del_dia(cliente) == [("desayuno", "Avena", 400, "menu")]
    assert cliente.delete(f"/api/menu/excepciones/{LUNES}/desayuno").status_code == 404
    reloj(17)                                                                  # saltada después de su hora: se quita
    assert cliente.post("/api/menu/excepciones", json={"fecha": LUNES, "momento": "comida"}).json()["quitadas"] == 1
    hoy = {c["momento"]: c for c in cliente.get(f"/api/menu/hoy?fecha={LUNES}").json()["comidas"]}
    assert hoy["comida"]["excepcion"] == "saltada" and hoy["comida"]["a_las"] == "16:00"
    assert hoy["desayuno"]["excepcion"] is None and hoy["desayuno"]["platos"][0]["comida_id"]


def test_sin_menu_no_se_apunta_nada(cliente, reloj):
    reloj(23)
    assert _del_dia(cliente) == []
