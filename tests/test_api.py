import importlib
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import calculos

PERFIL = {"nacimiento": "1993-05-10", "sexo": "hombre", "altura_cm": 180, "actividad": "moderado",
          "objetivo": "definir", "dias_entreno": [0, 2, 4]}


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("SALUD_DATOS", str(tmp_path))
    import app.main
    importlib.reload(app.main)
    return TestClient(app.main.app)


def test_pagina_y_salud(cliente):
    assert cliente.get("/salud").json() == {"ok": True}
    r = cliente.get("/")
    assert r.status_code == 200 and "<title>Salud</title>" in r.text


def test_perfil_se_mezcla_y_valida(cliente):
    assert cliente.get("/api/perfil").json()["imc"] is None
    cliente.patch("/api/perfil", json=PERFIL)
    cliente.put(f"/api/pesos/{date.today()}", json={"kg": 81})
    p = cliente.patch("/api/perfil", json={"notas": "sin lactosa"}).json()
    assert p["altura_cm"] == 180 and p["notas"] == "sin lactosa" and p["imc"] == {"valor": 25.0, "clase": "sobrepeso"}
    assert cliente.patch("/api/perfil", json={"altura": 1}).status_code == 400
    assert cliente.patch("/api/perfil", json={"dias_entreno": [7]}).status_code == 400
    assert cliente.patch("/api/perfil", json={"objetivo": "ser Thor"}).status_code == 400
    assert "notas" not in cliente.patch("/api/perfil", json={"notas": None}).json()   # None borra


def test_comidas_crear_cambiar_borrar(cliente):
    c = cliente.post("/api/comidas", json={"descripcion": "Lentejas con chorizo", "kcal": 650, "proteina": 32,
                                           "hidratos": 70, "grasa": 24, "cuando": "2026-12-14T14:30:00"}).json()
    assert c["cuando"] == "2026-12-14T14:30+01:00"
    assert cliente.post("/api/comidas", json={"descripcion": "x", "kcal": -1, "proteina": 0, "hidratos": 0,
                                              "grasa": 0}).status_code == 422
    assert cliente.patch(f"/api/comidas/{c['id']}", json={"kcal": 700}).json()["kcal"] == 700
    assert [x["id"] for x in cliente.get("/api/comidas?desde=2026-12-14&hasta=2026-12-14").json()] == [c["id"]]
    assert cliente.delete(f"/api/comidas/{c['id']}").status_code == 204
    assert cliente.delete(f"/api/comidas/{c['id']}").status_code == 404


def test_resumen_sin_perfil_dice_que_falta(cliente):
    r = cliente.get("/api/resumen?fecha=2026-12-14").json()
    assert r["perfil_completo"] is False and r["objetivo"] is None and r["falta"] is None
    assert r["total"] == {"kcal": 0, "proteina": 0, "hidratos": 0, "grasa": 0}


def test_resumen_con_objetivos_y_entreno(cliente):
    cliente.patch("/api/perfil", json=PERFIL)
    cliente.put("/api/pesos/2026-12-14", json={"kg": 80})
    cliente.post("/api/comidas", json={"descripcion": "Desayuno", "kcal": 500, "proteina": 30, "hidratos": 60,
                                       "grasa": 15, "cuando": "2026-12-14T08:00:00"})
    lunes = cliente.get("/api/resumen?fecha=2026-12-14").json()      # lunes: día de entreno según el perfil
    martes = cliente.get("/api/resumen?fecha=2026-12-15").json()
    assert lunes["entreno"] is True and martes["entreno"] is False
    assert lunes["objetivo"]["kcal"] > martes["objetivo"]["kcal"]
    assert lunes["objetivo"]["proteina"] == 160 and lunes["gasto"]["fuente"] == "formula"
    assert lunes["falta"]["proteina"] == 130 and lunes["total"]["kcal"] == 500
    # se puede corregir: el martes sí entrenó
    cliente.patch("/api/dias/2026-12-15", json={"entreno": True, "pasos": 9000})
    martes = cliente.get("/api/resumen?fecha=2026-12-15").json()
    assert martes["entreno"] is True and martes["dia"]["pasos"] == 9000


def test_tendencia(cliente):
    cliente.patch("/api/perfil", json=PERFIL)
    for i, kg in enumerate([80.0, 79.8, 79.6]):
        cliente.put(f"/api/pesos/2026-12-{10 + i:02d}", json={"kg": kg})
    cliente.post("/api/comidas", json={"descripcion": "a", "kcal": 2000, "proteina": 150, "hidratos": 200,
                                       "grasa": 60, "cuando": "2026-12-11T13:00:00"})
    t = cliente.get("/api/tendencia?dias=7&hasta=2026-12-14").json()
    assert len(t["serie"]) == 7 and t["dias_apuntados"] == 1 and t["medias_dias_apuntados"]["kcal"] == 2000
    assert t["serie"][2]["peso"] == 80.0 and t["variacion_peso"] < 0


# --- cálculos ----------------------------------------------------------------------------------------------------
def test_gasto_formula_mifflin():
    # 10·80 + 6,25·180 − 5·33 + 5 = 1765; × 1,55 = 2735,75
    assert round(calculos.gasto_formula(PERFIL, 80, date(2026, 12, 14)), 2) == 2735.75


def test_gasto_adaptativo_corrige_la_formula():
    hoy = date(2026, 12, 22)
    dias = [hoy - timedelta(days=d) for d in range(1, 22)]
    kcal = {d.isoformat(): 2500 for d in dias}
    # pierde 0,6 kg en ~3 semanas comiendo 2500 → gasta ~2500 + 0,6·7700/20 ≈ 2731
    pesos = [(d.isoformat(), 80 - 0.6 * (20 - (hoy - d).days + 1) / 20) for d in sorted(dias)]
    g = calculos.gasto_adaptativo(kcal, pesos, hoy)
    assert 2600 < g < 2800
    assert calculos.gasto_adaptativo(dict(list(kcal.items())[:5]), pesos, hoy) is None   # pocos días apuntados


def test_reparto_semanal_mantiene_la_media():
    p = {**PERFIL, "ritmo_kg_semana": 0}
    entreno = calculos.objetivos(p, 80, 2500, True)["kcal"]
    descanso = calculos.objetivos(p, 80, 2500, False)["kcal"]
    assert abs((3 * entreno + 4 * descanso) / 7 - 2500) < 2


def test_definir_baja_calorias():
    assert calculos.objetivos({"objetivo": "definir"}, 80, 2500, False)["kcal"] == 2500 - round(0.4 * 7700 / 7)


def test_peso_con_grasa_y_sin_ella_la_conserva(cliente):
    assert cliente.put("/api/pesos/2026-12-14", json={"kg": 80, "grasa_pct": 18.5}).json()["grasa_pct"] == 18.5
    assert cliente.put("/api/pesos/2026-12-14", json={"kg": 79.9}).json() == {"fecha": "2026-12-14", "kg": 79.9,
                                                                             "grasa_pct": 18.5}
    assert cliente.get("/api/resumen?fecha=2026-12-14").json()["grasa_pct"] == 18.5
    assert cliente.put("/api/pesos/2026-12-14", json={"kg": 80, "grasa_pct": 90}).status_code == 422
