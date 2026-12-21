from datetime import date, timedelta

from app import calculos

PERFIL = {"nacimiento": "1993-05-10", "sexo": "hombre", "altura_cm": 180, "actividad": "moderado",
          "objetivo": "definir", "dias_entreno": [0, 2, 4]}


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
ELOY = {"nacimiento": "2002-07-16", "sexo": "hombre", "altura_cm": 172, "actividad": "sedentario",
        "objetivo": "volumen", "ritmo_kg_semana": 0.15, "dias_entreno": [0, 2, 3, 4, 5]}
BMR_ELOY = 10 * 67.1 + 6.25 * 172 - 5 * 24 + 5    # 1631


def test_gasto_base_es_bmr_por_la_vida_diaria():
    # 10·80 + 6,25·180 − 5·33 + 5 = 1765; × 1,55 (moderado, sin el gimnasio)
    assert calculos.gasto_base(PERFIL, 80, date(2026, 12, 14)) == 1765 * 1.55
    assert round(calculos.gasto_base(ELOY, 67.1, date(2026, 12, 17))) == 1957     # 1631 × 1,2
    assert calculos.gasto_base({}, 80, date(2026, 12, 14)) is None


def test_kcal_del_entreno_reloj_o_estimacion_por_tipo():
    jueves, sabado, martes = date(2026, 12, 17), date(2026, 12, 19), date(2026, 12, 15)
    assert calculos.kcal_entreno(ELOY, jueves, True, 343) == (343, "reloj")
    assert calculos.kcal_entreno(ELOY, jueves, True, None) == (400, "gym")
    assert calculos.kcal_entreno(ELOY, martes, False, None) == (0, None)
    assert calculos.kcal_entreno(ELOY, martes, False, 300) == (300, "reloj")      # un partido en un día de descanso
    hyrox = {**ELOY, "dias_hyrox": [5], "kcal_gym": 420}
    assert calculos.kcal_entreno(hyrox, sabado, True, None) == (450, "hyrox")
    assert calculos.kcal_entreno(hyrox, jueves, True, None) == (420, "gym")
    assert calculos.entreno_medio(hyrox) == (4 * 420 + 450) / 7


def test_gasto_adaptativo_corrige_la_formula():
    hoy = date(2026, 12, 22)
    dias = [hoy - timedelta(days=d) for d in range(1, 22)]
    kcal = {d.isoformat(): 2500 for d in dias}
    # pierde 0,03 kg al día comiendo 2500 → gasta 2500 + 0,03·7700 = 2731
    pesos = [(d.isoformat(), 80 + 0.03 * (hoy - d).days) for d in sorted(dias)]
    assert round(calculos.gasto_adaptativo(kcal, pesos, hoy)) == 2731
    # con solo dos pesajes, lo mismo
    assert round(calculos.gasto_adaptativo(kcal, [pesos[3], pesos[-2]], hoy)) == 2731
    assert calculos.gasto_adaptativo(dict(list(kcal.items())[:5]), pesos, hoy) is None   # pocos días apuntados


def test_caso_de_eloy_descanso_y_entreno(cliente):
    """67,1 kg, 172 cm, 24 años, sedentario, 5 entrenos y +0,15 kg/semana: ~2.100 en descanso, ~2.550-2.650 en
    entreno y ~70 g de grasa (con el #49 salían 2.784 kcal, 441 g de hidratos y 54 g de grasa en entreno)."""
    cliente.patch("/api/perfil", json=ELOY)
    cliente.put("/api/pesos/2026-12-17", json={"kg": 67.1})
    superavit = 0.15 * 7700 / 7                         # 165
    martes = cliente.get("/api/resumen?fecha=2026-12-22").json()
    assert martes["entreno"] is False and martes["gasto"]["kcal"] == round(BMR_ELOY * 1.2)
    assert martes["gasto"]["detalle"] == {"base": 1957, "entreno": 0, "entreno_fuente": None}
    assert martes["objetivo"]["kcal"] == round(BMR_ELOY * 1.2 + superavit) == 2122
    # jueves sin datos del reloj: la estimación de una sesión de gym
    jueves = cliente.get("/api/resumen?fecha=2026-12-24").json()
    assert jueves["objetivo"]["kcal"] == round(BMR_ELOY * 1.2 + 400 + superavit) == 2522
    assert jueves["gasto"]["detalle"]["entreno_fuente"] == "gym"
    # con las kcal activas del reloj, esas
    cliente.patch("/api/dias/2026-12-17", json={"kcal_ejercicio": 490})
    r = cliente.get("/api/resumen?fecha=2026-12-17").json()
    assert r["gasto"]["detalle"] == {"base": 1957, "entreno": 490, "entreno_fuente": "reloj"}
    assert r["objetivo"]["kcal"] == round(BMR_ELOY * 1.2 + 490 + superavit) == 2612
    o = r["objetivo"]
    assert (o["proteina"], o["grasa"]) == (134, 67)
    assert abs(o["proteina"] * 4 + o["hidratos"] * 4 + o["grasa"] * 9 - o["kcal"]) < 10
    # gasto medio de la semana: ~2.250, no los 2.523 del #49
    assert r["gasto"]["media"] == round(BMR_ELOY * 1.2 + 5 * 400 / 7) == 2243
    assert r["gasto"]["fuente"] == "formula"


def test_ajustes_de_las_sesiones_en_el_perfil(cliente):
    cliente.patch("/api/perfil", json={**ELOY, "dias_hyrox": [5], "kcal_hyrox": 500})
    cliente.put("/api/pesos/2026-12-17", json={"kg": 67.1})
    sabado = cliente.get("/api/resumen?fecha=2026-12-19").json()["gasto"]
    assert sabado["detalle"] == {"base": 1957, "entreno": 500, "entreno_fuente": "hyrox"}
    assert cliente.patch("/api/perfil", json={"kcal_gym": -5}).status_code == 400
    assert cliente.patch("/api/perfil", json={"kcal_gym": "mucho"}).status_code == 400
    assert cliente.patch("/api/perfil", json={"dias_hyrox": [9]}).status_code == 400


def test_macros_proteina_2_grasa_1_minimo_08():
    o = calculos.objetivos({}, 80, 2800)
    assert (o["proteina"], o["grasa"], o["hidratos"]) == (160, 80, round((2800 - 640 - 720) / 4))
    assert calculos.objetivos({"grasa_g_kg": 0.5}, 80, 2800)["grasa"] == 64     # nunca menos de 0,8 g/kg
    assert calculos.objetivos({"grasa_g_kg": 1.2}, 80, 2800)["grasa"] == 96


def test_tendencia_da_el_gasto_medio(cliente):
    cliente.patch("/api/perfil", json=ELOY)
    cliente.put("/api/pesos/2026-12-14", json={"kg": 67.1})
    lunes = cliente.get("/api/resumen?fecha=2026-12-14").json()
    assert cliente.get("/api/tendencia?dias=7&hasta=2026-12-20").json()["gasto"]["kcal"] == lunes["gasto"]["media"]


def test_dia_futuro_con_el_gasto_real_de_hoy_y_la_diferencia_de_entreno(cliente):
    cliente.patch("/api/perfil", json=PERFIL)
    hoy = date.today()
    for n in range(1, 22):
        f = hoy - timedelta(days=n)
        cliente.put(f"/api/pesos/{f}", json={"kg": 80})
        cliente.post("/api/comidas", json={"descripcion": "a", "kcal": 2500, "proteina": 150, "hidratos": 300,
                                           "grasa": 70, "cuando": f"{f}T13:00:00"})
    futuro = hoy + timedelta(days=14)
    lunes = futuro - timedelta(days=futuro.weekday())       # entreno según el perfil (0, 2, 4)
    entreno, descanso = (cliente.get(f"/api/resumen?fecha={f}").json()["gasto"] for f in (lunes, lunes + timedelta(1)))
    assert (entreno["fuente"], entreno["media"]) == ("adaptativo", 2500)
    base = 2500 - 3 * 400 / 7                               # la media real menos los entrenos de la semana
    assert (descanso["kcal"], entreno["kcal"]) == (round(base), round(base + 400))


def test_definir_baja_calorias_y_mantener_no_cambia():
    assert calculos.objetivos({"objetivo": "definir"}, 80, 2500)["kcal"] == 2500 - round(0.4 * 7700 / 7)
    assert calculos.objetivos({"objetivo": "mantener"}, 80, 2500)["kcal"] == 2500


def test_peso_con_grasa_y_sin_ella_la_conserva(cliente):
    assert cliente.put("/api/pesos/2026-12-14", json={"kg": 80, "grasa_pct": 18.5}).json()["grasa_pct"] == 18.5
    assert cliente.put("/api/pesos/2026-12-14", json={"kg": 79.9}).json() == {"fecha": "2026-12-14", "kg": 79.9,
                                                                             "grasa_pct": 18.5}
    assert cliente.get("/api/resumen?fecha=2026-12-14").json()["grasa_pct"] == 18.5
    assert cliente.put("/api/pesos/2026-12-14", json={"kg": 80, "grasa_pct": 90}).status_code == 422


# --- cocina ------------------------------------------------------------------------------------------------------
def test_gustos_sin_duplicados_por_tildes(cliente):
    cliente.put("/api/gustos", json={"alimento": "Cebolla", "nivel": "a_veces", "matiz": "solo si no se nota"})
    cliente.put("/api/gustos", json={"alimento": "cebólla ", "nivel": "no"})
    cliente.put("/api/gustos", json={"alimento": "Pollo", "nivel": "me_gusta"})
    g = cliente.get("/api/gustos").json()
    assert g["no"] == [{"alimento": "cebólla", "matiz": None}] and g["a_veces"] == []
    assert g["me_gusta"][0]["alimento"] == "Pollo"
    assert cliente.put("/api/gustos", json={"alimento": "x", "nivel": "odio"}).status_code == 422
    assert cliente.delete("/api/gustos/CEBOLLA").status_code == 204


YOGUR = {"nombre": "Yogur proteico natural", "marca": "Hacendado", "codigo": "8480000123456", "kcal": 60,
         "proteina": 10, "hidratos": 4, "grasa": 0.2, "racion_g": 120, "racion": "1 yogur"}


def test_despensa_y_comida_con_producto(cliente):
    p = cliente.post("/api/productos", json=YOGUR).json()
    # el mismo código de barras actualiza en vez de duplicar
    assert cliente.post("/api/productos", json={**YOGUR, "kcal": 62}).json()["id"] == p["id"]
    assert len(cliente.get("/api/productos?q=yogur hacendado").json()) == 1
    assert cliente.get("/api/productos?q=leche").json() == []
    c = cliente.post("/api/comidas", json={"producto_id": p["id"], "unidades": 2,
                                           "cuando": "2026-12-14T11:00:00"}).json()
    assert c["kcal"] == 148.8 and c["proteina"] == 24 and (c["descripcion"], c["cantidad"]) == ("Yogur proteico natural (Hacendado)", "240 g")
    c = cliente.post("/api/comidas", json={"producto_id": p["id"], "gramos": 50}).json()
    assert c["kcal"] == 31
    assert cliente.post("/api/comidas", json={"descripcion": "algo"}).status_code == 400
    assert cliente.post("/api/comidas", json={"producto_id": 999, "gramos": 1}).status_code == 404


def test_codigo_de_barras_open_food_facts(cliente, monkeypatch):
    import httpx
    from app import cocina

    def off(req):
        if "8410000000000" in str(req.url):
            return httpx.Response(200, json={"product": {"product_name": "Galletas", "brands": "Marca, Otra",
                                                         "nutriments": {"energy-kcal_100g": 450, "proteins_100g": 7,
                                                                        "carbohydrates_100g": 65, "fat_100g": "17.5"},
                                                         "serving_quantity": "30"}})
        return httpx.Response(404, json={"status": 0})
    monkeypatch.setattr(cocina, "TRANSPORTE_OFF", httpx.MockTransport(off))
    r = cliente.get("/api/productos/codigo/8410000000000").json()
    assert r["en_despensa"] is False and r["producto"]["grasa"] == 17.5 and r["producto"]["marca"] == "Marca"
    assert cliente.get("/api/productos/codigo/1111111").status_code == 404
    cliente.post("/api/productos", json=YOGUR)
    assert cliente.get(f"/api/productos/codigo/{YOGUR['codigo']}").json()["en_despensa"] is True


def _plato(cliente, nombre="Pasta con pollo", **extra):
    return cliente.post("/api/platos", json={"nombre": nombre, "kcal": 700, "proteina": 45, "hidratos": 85,
                                             "grasa": 18, "ingredientes": [
                                                 {"nombre": "Pechuga de pollo", "cantidad": "150 g"},
                                                 {"nombre": "Macarrones", "cantidad": "100 g"}], **extra}).json()


def test_platos_menu_y_compra(cliente):
    pasta = _plato(cliente)
    assert _plato(cliente, kcal=710)["id"] == pasta["id"]          # mismo nombre: se actualiza
    tortilla = cliente.post("/api/platos", json={"nombre": "Tortilla", "kcal": 400, "proteina": 25, "hidratos": 20,
                                                 "grasa": 25, "ingredientes": [{"nombre": "Huevos", "cantidad": "3"},
                                                                               {"nombre": "pechuga de POLLO",
                                                                                "cantidad": "150 g"}]}).json()
    c = cliente.post("/api/comidas", json={"plato_id": pasta["id"], "raciones": 1.5}).json()
    assert c["kcal"] == 1065 and (c["descripcion"], c["cantidad"]) == ("Pasta con pollo", "×1,5")
    menu = {"nombre": "Semana 1", "semana": "2026-12-14", "autor": "jarvis", "dias": [
        [{"momento": "comida", "plato_id": pasta["id"]}, {"momento": "cena", "plato_id": tortilla["id"]}],
        [{"momento": "comida", "plato_id": pasta["id"], "raciones": 2}, {"momento": "cena", "descripcion": "fuera"}]]}
    m = cliente.post("/api/menus", json=menu).json()
    assert m["totales_dia"][0]["kcal"] == 1110 and m["dias"][0][0]["plato"] == "Pasta con pollo"
    assert cliente.post("/api/menus", json={**menu, "dias": [[{"momento": "cena", "plato_id": 99}]]}).status_code == 400
    assert cliente.post("/api/menus", json={**menu, "dias": [[{"momento": "cena"}]]}).status_code == 400
    cliente.post("/api/compra", json={"articulo": "Macarrones"})          # ya estaba: no se duplica
    r = cliente.post(f"/api/compra/desde-menu/{m['id']}").json()
    assert r["ya_estaban"] == 1
    assert {a["articulo"]: a["cantidad"] for a in r["anadidos"]} == {"Pechuga de pollo": "~600 g", "Huevos": "3"}
    lista = cliente.get("/api/compra").json()
    assert len(lista) == 3
    cliente.patch(f"/api/compra/{lista[0]['id']}", json={"hecho": True})
    assert cliente.post("/api/compra/limpiar").json() == {"quitados": 1}
    assert len(cliente.get("/api/menus?semana=2026-12-14").json()) == 1


def test_probados_pasan_a_gustos(cliente):
    cliente.post("/api/probados", json={"alimento": "Pavo empanado", "fecha": "2026-12-14", "propuesto": True,
                                        "parecido_a": "nuggets"})
    r = cliente.post("/api/probados", json={"alimento": "pavo empanado", "fecha": "2026-12-16",
                                            "valoracion": "me_gusta"}).json()
    assert r["propuesto"] == 1 and r["valoracion"] == "me_gusta"             # completa la propuesta
    assert len(cliente.get("/api/probados").json()) == 1
    assert cliente.get("/api/gustos").json()["me_gusta"][0]["alimento"] == "pavo empanado"
    cliente.post("/api/probados", json={"alimento": "Sepia", "fecha": "2026-12-17", "valoracion": "no",
                                        "nota": "la textura"})
    assert cliente.get("/api/gustos").json()["no"] == [{"alimento": "Sepia", "matiz": "la textura"}]


def test_sumar_cantidades():
    from app.cantidades import sumar_cantidades
    assert sumar_cantidades({"150 g": 9}) == "1,35 kg"
    assert sumar_cantidades({"200 ml": 2, "1 lata": 3, "2": 2}) == "400 ml + 4 + 1 lata ×3"
    assert sumar_cantidades({"una pizca": 1}) == "una pizca"


def test_suplementos(cliente):
    cliente.patch("/api/perfil", json=PERFIL)       # entrena lunes, miércoles y viernes
    crea = cliente.post("/api/suplementos", json={"nombre": "Creatina", "dosis": "5 g", "momento": "manana"}).json()
    pre = cliente.post("/api/suplementos", json={"nombre": "Cafeína", "dosis": "200 mg", "momento": "pre_entreno",
                                                 "dias": "entreno"}).json()
    assert cliente.post("/api/suplementos", json={"nombre": "x", "momento": "siempre"}).status_code == 422
    lunes = cliente.get("/api/suplementos/dia?f=2026-12-14").json()
    martes = cliente.get("/api/suplementos/dia?f=2026-12-15").json()
    assert [s["nombre"] for s in lunes] == ["Creatina", "Cafeína"] and [s["nombre"] for s in martes] == ["Creatina"]
    cliente.put(f"/api/suplementos/{crea['id']}/tomas/2026-12-14")
    cliente.put(f"/api/suplementos/{crea['id']}/tomas/2026-12-14")          # dos veces: sigue siendo una toma
    r = cliente.get("/api/resumen?fecha=2026-12-14").json()
    assert [(s["nombre"], s["tomado"]) for s in r["suplementos"]] == [("Creatina", True), ("Cafeína", False)]
    cliente.delete(f"/api/suplementos/{crea['id']}/tomas/2026-12-14")
    assert cliente.get("/api/suplementos/dia?f=2026-12-14").json()[0]["tomado"] is False
    cliente.put(f"/api/suplementos/{pre['id']}", json={**pre, "activo": False})
    assert len(cliente.get("/api/suplementos/dia?f=2026-12-14").json()) == 1
    assert cliente.delete(f"/api/suplementos/{pre['id']}").status_code == 204
    assert cliente.put("/api/suplementos/999/tomas/2026-12-14").status_code == 404
    assert cliente.get("/api/suplementos/constancia?dias=7").json()[0]["nombre"] == "Creatina"


def test_manifest_e_iconos(cliente):
    assert cliente.get("/manifest.webmanifest").json()["display"] == "standalone"
    assert cliente.get("/icono.svg").headers["content-type"].startswith("image/svg")
    assert cliente.get("/icono-180.png").status_code == 200
    assert cliente.get("/salud").json() == {"ok": True}
    assert cliente.get("/main.py").status_code == 404


def test_entrenos_de_opengym(cliente, monkeypatch):
    import httpx
    from app import entrenos
    hoy = date.today()
    ayer = (hoy - timedelta(days=1)).isoformat()
    estado = {"workouts": [
        {"id": "w1", "d": ayer, "name": "Pierna", "start": 0, "end": 3_600_000, "vol": 5230.4, "entries": [
            {"id": "0001", "sets": [{"w": 0, "r": 20, "done": True}, {"w": 0, "r": 15, "done": False}]},
            {"id": "c1", "sets": [{"w": 100, "r": 5, "done": True}, {"w": 60, "r": 10, "done": True, "warmup": True}]}]}],
        "customEx": [{"id": "c1", "n": "Sentadilla en multipower"}]}
    vistas = []

    def servidor(req):
        vistas.append(req.headers.get("authorization"))
        return httpx.Response(200, json={"state": estado, "rev": 3})
    monkeypatch.setattr(entrenos, "TRANSPORTE", httpx.MockTransport(servidor))
    monkeypatch.setattr(entrenos, "_cache", {"t": 0.0, "estado": None, "error": None})
    # sin token: no conectado y mandan los días del perfil
    monkeypatch.setattr(entrenos, "TOKEN", "")
    assert cliente.get("/api/entrenos").json()["conectado"] is False
    monkeypatch.setattr(entrenos, "TOKEN", "ogt_x")
    r = cliente.get("/api/entrenos?dias=7").json()
    s = r["sesiones"][0]
    assert r["conectado"] and s["nombre"] == "Pierna" and s["duracion_min"] == 60 and s["volumen"] == 5230
    assert s["series"] == 2 and s["ejercicios"][1] == {"nombre": "Sentadilla en multipower", "musculo": None,
                                                       "series": [{"kg": 100, "reps": 5}]}
    assert vistas[0] == "Bearer ogt_x"
    # el día con sesión cuenta como entreno aunque el perfil no lo diga
    cliente.patch("/api/perfil", json={**PERFIL, "dias_entreno": []})
    assert cliente.get(f"/api/resumen?fecha={ayer}").json()["entreno"] is True
    assert cliente.get(f"/api/resumen?fecha={(hoy - timedelta(days=2)).isoformat()}").json()["entreno"] is False


def test_categoria_y_foto_de_open_food_facts(cliente, monkeypatch, tmp_path):
    import httpx
    from app import cocina
    JPG = b"\xff\xd8\xff\xe0foto"
    pedidas = []

    def off(req):
        pedidas.append(str(req.url))
        if req.url.host == "world.openfoodfacts.org":
            return httpx.Response(200, json={"product": {
                "product_name": "Skyr natural", "categories_tags": ["en:dairies", "en:yogurts"],
                "image_front_url": "https://images.openfoodfacts.org/images/products/848/000/012/3456/front_es.4.400.jpg",
                "nutriments": {"energy-kcal_100g": 60, "proteins_100g": 10, "carbohydrates_100g": 4, "fat_100g": 0.2}}})
        return httpx.Response(200, content=JPG, headers={"content-type": "image/jpeg"})
    monkeypatch.setattr(cocina, "TRANSPORTE_OFF", httpx.MockTransport(off))
    assert cliente.get("/api/productos/codigo/8480000123456").json()["producto"]["categoria"] == "lacteos"
    p = cliente.post("/api/productos", json=YOGUR).json()
    assert p["categoria"] == "lacteos" and p["foto"].startswith(f"{p['id']}-") and p["foto"].endswith(".jpg")
    r = cliente.get(f"/api/productos/{p['id']}/foto")
    assert r.status_code == 200 and r.content == JPG
    # sin código de barras: sin foto, y la categoría por el nombre
    q = cliente.post("/api/productos", json={"nombre": "Pechuga de pollo", "kcal": 110, "proteina": 23,
                                             "hidratos": 0, "grasa": 1.5, "fuente": "estimado"}).json()
    assert q["categoria"] == "proteina" and q["foto"] is None
    assert cliente.get(f"/api/productos/{q['id']}/foto").status_code == 404
    # una URL de foto que no es de Open Food Facts no se baja
    pedidas.clear()
    monkeypatch.setattr(cocina, "TRANSPORTE_OFF", httpx.MockTransport(lambda req: (pedidas.append(str(req.url)), httpx.Response(
        200, json={"product": {"product_name": "x", "image_front_url": "https://malo.example/x.jpg"}}))[1]))
    z = cliente.post("/api/productos", json={**YOGUR, "codigo": "8480000999999", "nombre": "Otro"}).json()
    assert z["foto"] is None and not any("malo.example" in u for u in pedidas)
    # borrar quita la foto; rehacer la vuelve a bajar
    monkeypatch.setattr(cocina, "TRANSPORTE_OFF", httpx.MockTransport(off))
    ruta = tmp_path / "fotos" / "productos" / p["foto"]
    ruta.unlink()
    assert cliente.post("/api/productos/fotos").json() == {"con_foto": 2, "productos": 2} and ruta.is_file()
    cliente.delete(f"/api/productos/{p['id']}")
    assert not ruta.exists()


def test_categoria_por_nombre():
    from app.cocina import categoria_de
    assert categoria_de("Atún en aceite de oliva") == "proteina"
    assert categoria_de("Pan de molde integral") == "cereales"
    assert categoria_de("Plátanos de Canarias") == "fruta_verdura"
    assert categoria_de("Cosa rara") == "otros"
    assert categoria_de("Skyr natural", ["en:desserts", "en:dairy-desserts"]) == "lacteos"
    assert categoria_de("Nutella", ["en:spreads", "en:sweet-spreads", "en:cocoa-and-hazelnuts-spreads"]) == "snacks"
    assert categoria_de("Huevos camperos") == "proteina"
    assert categoria_de("Mini pizzas jamón y queso Fiesta! x9") == "cereales"
    assert categoria_de("Estrellitas (pasta para sopa)") == "cereales"
    assert categoria_de("Caldo de pollo") == "salsas"
    assert categoria_de("Puré de tomate (passata)") == "salsas"
    assert categoria_de("Jamón cocido extra") == "proteina"


def test_tipo_de_plato(cliente):
    from app.cocina import tipo_de
    assert tipo_de("Desayuno: leche con café + 6 lonchas de jamón") == "desayuno"
    assert tipo_de("Sopa de estrellitas con caldo de pollo") == "primero"
    assert tipo_de("Patatas al horno con AOVE en spray") == "acompanamiento"
    assert tipo_de("Yogur proteico de postre") == "postre"
    assert tipo_de("Burger 99% con queso y patatas al horno") == "principal"
    assert tipo_de("Batido de proteínas con plátano") == "merienda"
    p = _plato(cliente)
    assert p["tipo"] == "principal"
    assert _plato(cliente, "Flan casero", tipo="postre")["tipo"] == "postre"
    assert cliente.post("/api/platos", json={"nombre": "x", "kcal": 1, "proteina": 1, "hidratos": 1, "grasa": 1,
                                             "tipo": "cena"}).status_code == 422


def test_porciones_de_plato(cliente):
    p = _plato(cliente, "Croquetas", porciones=[{"texto": "4 croquetas", "raciones": 0.67},
                                                 {"texto": "6 croquetas", "raciones": 1}])
    assert p["porciones"][0] == {"texto": "4 croquetas", "raciones": 0.67}
    assert _plato(cliente)["porciones"] == []
    c = cliente.post("/api/comidas", json={"plato_id": p["id"], "raciones": 0.67}).json()
    assert round(c["kcal"]) == round(700 * 0.67)


def test_compra_en_envases(cliente):
    from app.cantidades import envase_de, gramos_en
    assert gramos_en("6 lonchas (~90 g)") == 90 and gramos_en("1 l") == 1000 and gramos_en("4 x 120 g") == 480
    assert envase_de("4 x 120 g") == {"envase": "pack de 4", "envase_g": 480}
    jamon = cliente.post("/api/productos", json={"nombre": "Jamón cocido extra", "kcal": 100, "proteina": 20,
        "hidratos": 1, "grasa": 2, "racion_g": 15, "racion": "1 loncha", "envase": "paquete de 225 g",
        "envase_g": 225}).json()
    yogur = cliente.post("/api/productos", json={"nombre": "Yogur proteico", "kcal": 60, "proteina": 10,
        "hidratos": 4, "grasa": 0, "racion_g": 120, "racion": "1 yogur", "envase": "pack de 4", "envase_g": 480}).json()
    desayuno = cliente.post("/api/platos", json={"nombre": "Desayuno", "kcal": 200, "proteina": 30, "hidratos": 10,
        "grasa": 3, "ingredientes": [{"nombre": "Jamón cocido", "cantidad": "6 lonchas (~90 g)", "producto_id": jamon["id"]},
                                     {"nombre": "Yogur proteico", "cantidad": "2 yogures"},
                                     {"nombre": "Croquetas de la abuela", "cantidad": "6", "comprar": False}]}).json()
    pizza = cliente.post("/api/platos", json={"nombre": "Pizza", "kcal": 900, "proteina": 50, "hidratos": 100,
        "grasa": 30, "ingredientes": [{"nombre": "Jamón", "cantidad": "medio paquete", "producto_id": jamon["id"]}]}).json()
    dias = [[{"momento": "desayuno", "plato_id": desayuno["id"]}] for _ in range(7)]
    dias[0].append({"momento": "cena", "plato_id": pizza["id"]})
    m = cliente.post("/api/menus", json={"nombre": "S", "semana": "2026-12-14", "dias": dias}).json()
    r = {a["articulo"]: a["cantidad"] for a in cliente.post(f"/api/compra/desde-menu/{m['id']}").json()["anadidos"]}
    # 7 × 90 g + medio paquete (112,5 g) = 742,5 g → 4 paquetes de 225 g = 50 lonchas
    assert r["Jamón cocido extra"] == "4 × paquete de 225 g · necesitas 50 lonchas"
    assert r["Yogur proteico"] == "4 × pack de 4 · necesitas 14 yogures"
    assert "Croquetas de la abuela" not in r


def test_compra_unidades():
    from app.cantidades import para_comprar
    leche = {"racion": "1 vaso (250 ml)", "racion_g": 250, "envase": "brick de 1 l", "envase_g": 1000}
    assert para_comprar("Leche", 3250, leche) == "4 × brick de 1 l · necesitas ~3,2 l"
    pasta = {"racion": "1 ración en crudo (150 g)", "racion_g": 150, "envase": "paquete de 500 g", "envase_g": 500}
    assert para_comprar("Pasta", 1050, pasta) == "3 × paquete de 500 g · necesitas ~1,1 kg"
    mini = {"racion": "3 minipizzas (90 g)", "racion_g": 90, "envase": "caja de 9", "envase_g": 270}
    assert para_comprar("Minipizzas", 225, mini) == "1 × caja de 9 · necesitas 8 minipizzas"
    assert para_comprar("Patata", 600, None) == "~600 g"
    assert para_comprar("Whey", 210, {"racion": "1 dosificador de 70 ml (30 g)", "racion_g": 30}) == "~210 g"
    # con lo que hay en casa: solo lo que falta, y se dice cuánto hay
    assert para_comprar("Pasta", 1050, pasta, 1000) == "1 × paquete de 500 g · necesitas ~1,1 kg, tienes ~1 kg"
    assert para_comprar("Minipizzas", 360, mini, 180) == "1 × caja de 9 · necesitas 12 minipizzas, tienes 6 minipizzas"
    assert para_comprar("Patata", 600, None, 450) == "~150 g · necesitas ~600 g, tienes ~450 g"


def test_compra_de_menu_resta_lo_que_hay(cliente):
    """Lo que ya hay en la despensa no se compra: solo lo que falta, en envases; lo que hay de sobra va a
    `cubiertos` y lo que no tiene existencias se compra entero (`sin_datos`)."""
    from app.cantidades import gramos_comprados
    base = {"kcal": 200, "proteina": 10, "hidratos": 30, "grasa": 5}

    def producto(nombre, existencias=None, **kw):
        p = cliente.post("/api/productos", json={"nombre": nombre, **base, **kw}).json()
        if existencias is not None:
            cliente.put(f"/api/productos/{p['id']}/existencias", json={"existencias": existencias})
        return p
    mini = producto("Minipizzas", 6, racion="3 minipizzas (90 g)", racion_g=90, envase="caja de 9", envase_g=270)
    caldo = producto("Caldo", 1, envase="brick de 1 l", envase_g=1000)
    pasta = producto("Macarrones", 2, racion="1 ración (75 g)", racion_g=75, envase="paquete de 500 g", envase_g=500)
    pollo = producto("Pechuga de pollo", envase="bandeja de 500 g", envase_g=500)
    agotado = producto("Passata", 0, envase="botella de 700 g", envase_g=700)
    cliente.post("/api/compra", json={"articulo": "Pan"})
    ings = [{"nombre": "Minipizzas", "gramos": 90, "producto_id": mini["id"]},
            {"nombre": "Caldo", "cantidad": "500 ml", "producto_id": caldo["id"]},
            {"nombre": "Macarrones", "cantidad": "150 g", "producto_id": pasta["id"]},
            {"nombre": "Pollo", "cantidad": "150 g", "producto_id": pollo["id"]},
            {"nombre": "Passata", "cantidad": "100 g", "producto_id": agotado["id"]},
            {"nombre": "Pan", "cantidad": "1 barra"}, {"nombre": "Plátano", "cantidad": "1"}]
    plato = cliente.post("/api/platos", json={"nombre": "Todo", **base, "ingredientes": ings}).json()
    toma = {"momento": "comida", "plato_id": plato["id"]}
    dias = [[toma], [toma], [{**toma, "raciones": 2}], [{**toma, "raciones": 3}]]      # 7 raciones
    m = cliente.post("/api/menus", json={"nombre": "S", "semana": "2030-01-07", "dias": dias}).json()
    r = cliente.post(f"/api/compra/desde-menu/{m['id']}").json()
    anadidos = {a["articulo"]: a for a in r["anadidos"]}
    # 1050 g de macarrones con 1 kg en casa: falta 50 g → 1 paquete (antes, 3)
    assert anadidos["Macarrones"]["cantidad"] == "1 × paquete de 500 g · necesitas ~1,1 kg, tienes ~1 kg"
    assert gramos_comprados(anadidos["Macarrones"]["cantidad"], pasta) == 500    # lo que suma al marcarlo
    # 21 minipizzas con 6: faltan 15 → 2 cajas de 9
    assert anadidos["Minipizzas"]["cantidad"] == "2 × caja de 9 · necesitas 21 minipizzas, tienes 6 minipizzas"
    # sin existencias apuntadas: como antes, entero, y marcado
    assert anadidos["Pechuga de pollo"]["cantidad"] == "3 × bandeja de 500 g · necesitas ~1,1 kg"
    assert anadidos["Pechuga de pollo"]["sin_datos"] and not anadidos["Macarrones"]["sin_datos"]
    assert r["sin_datos"] == ["Pechuga de pollo"]
    # sin producto: como antes
    assert anadidos["Plátano"]["cantidad"] == "7" and not anadidos["Plátano"]["sin_datos"]
    # lo pendiente no se toca: el pan apuntado a mano y la passata, que al agotarse entró sola
    assert r["ya_estaban"] == 2 and "Pan" not in anadidos and "Passata" not in anadidos
    # 3,5 l de caldo con 1 l: faltan 2,5 → 3 bricks
    assert anadidos["Caldo"]["cantidad"] == "3 × brick de 1 l · necesitas ~3,5 l, tienes ~1 l"
    assert r["cubiertos"] == []

    # Con lo justo o de sobra no se añade: va a cubiertos
    cliente.post("/api/compra/limpiar")
    for a in cliente.get("/api/compra").json():
        cliente.delete(f"/api/compra/{a['id']}")
    cliente.put(f"/api/productos/{caldo['id']}/existencias", json={"existencias": 3.5})
    cliente.put(f"/api/productos/{mini['id']}/existencias", json={"existencias": 30})
    r = cliente.post(f"/api/compra/desde-menu/{m['id']}").json()
    assert {a["articulo"] for a in r["anadidos"]} == {"Macarrones", "Pechuga de pollo", "Passata", "Pan", "Plátano"}
    # agotada (0): se compra entera, sin «tienes»
    assert {a["articulo"]: a["cantidad"] for a in r["anadidos"]}["Passata"] == "1 × botella de 700 g · necesitas ~700 g"
    assert r["cubiertos"] == [
        {"articulo": "Minipizzas", "necesitas": "21 minipizzas", "tienes": "30 minipizzas", "necesitas_g": 630,
         "existencias_g": 900},
        {"articulo": "Caldo", "necesitas": "~3,5 l", "tienes": "~3,5 l", "necesitas_g": 3500, "existencias_g": 3500}]
    assert {a["articulo"] for a in cliente.get("/api/compra").json()} == {a["articulo"] for a in r["anadidos"]}


def test_buscar_elegir_y_subir_foto(cliente, monkeypatch, tmp_path):
    import httpx
    from app import cocina
    URL = "https://images.openfoodfacts.org/images/products/848/000/080/8943/front_es.43.400.jpg"
    buscados = []

    def off(req):
        if req.url.path == "/cgi/search.pl":
            buscados.append(req.url.params["search_terms"])
            return httpx.Response(200, json={"products": [
                {"code": "8480000808943", "product_name": "4 piadinas", "brands": "Hacendado", "image_front_url": URL},
                {"code": "1", "product_name": "sin foto"},
                {"code": "2", "product_name": "foto rara", "image_front_url": "https://malo.example/x.jpg"}]})
        return httpx.Response(200, content=b"\xff\xd8piadina", headers={"content-type": "image/jpeg"})
    monkeypatch.setattr(cocina, "TRANSPORTE_OFF", httpx.MockTransport(off))
    p = cliente.post("/api/productos", json={"nombre": "Piadinas (para pizza)", "marca": "Hacendado (Mercadona)",
                                             "kcal": 300, "proteina": 8, "hidratos": 50, "grasa": 7}).json()
    cand = cliente.get(f"/api/productos/{p['id']}/fotos-candidatas").json()
    assert buscados == ["Piadinas Hacendado", "Piadinas"] and [x["url"] for x in cand] == [URL]
    assert cliente.put(f"/api/productos/{p['id']}/foto", json={"url": "https://malo.example/x.jpg"}).status_code == 400
    elegida = cliente.put(f"/api/productos/{p['id']}/foto", json={"url": URL}).json()["foto"]
    assert cliente.get(f"/api/productos/{p['id']}/foto").content == b"\xff\xd8piadina"
    # una foto propia sustituye a la anterior (y la vieja se borra)
    r = cliente.post(f"/api/productos/{p['id']}/foto", content=b"\xff\xd8mia", headers={"content-type": "image/jpeg"})
    assert r.status_code == 200 and r.json()["foto"] != elegida
    assert not (tmp_path / "fotos" / "productos" / elegida).exists()
    assert cliente.get(f"/api/productos/{p['id']}/foto").content == b"\xff\xd8mia"
    assert cliente.post(f"/api/productos/{p['id']}/foto", content=b"x", headers={"content-type": "text/plain"}).status_code == 415
    monkeypatch.setattr(cocina, "TRANSPORTE_OFF", httpx.MockTransport(lambda req: httpx.Response(503)))
    assert cliente.get(f"/api/productos/{p['id']}/fotos-candidatas").status_code == 503


def test_compra_por_supermercado(cliente):
    base = {"kcal": 100, "proteina": 10, "hidratos": 5, "grasa": 2}
    jamon = cliente.post("/api/productos", json={"nombre": "Jamón", **base, "supermercado": "Dia"}).json()
    leche = cliente.post("/api/productos", json={"nombre": "Leche", **base}).json()
    assert jamon["supermercado"] == "Dia" and leche["supermercado"] is None
    assert cliente.post("/api/productos", json={"nombre": "X", **base, "supermercado": "Lidl"}).status_code == 422
    plato = cliente.post("/api/platos", json={"nombre": "Desayuno", **base, "ingredientes": [
        {"nombre": "Jamón cocido", "cantidad": "90 g", "producto_id": jamon["id"]},
        {"nombre": "leche", "cantidad": "200 ml"}, {"nombre": "Pan", "cantidad": "1 barra"}]}).json()
    m = cliente.post("/api/menus", json={"nombre": "S", "dias": [[{"momento": "desayuno",
                                                                   "plato_id": plato["id"]}]]}).json()

    def lista():
        return {a["articulo"]: a["supermercado"] for a in cliente.get("/api/compra").json()}
    r = cliente.post(f"/api/compra/desde-menu/{m['id']}").json()
    assert {a["articulo"]: a["supermercado"] for a in r["anadidos"]} == lista() == {
        "Jamón": "Dia", "Leche": None, "Pan": None}
    # Al asignarlo en la despensa y volver a pasar el menú se rellena lo que estaba sin asignar, y solo eso
    assert cliente.patch(f"/api/productos/{leche['id']}", json={"supermercado": "Mercadona"}).json()["kcal"] == 100
    cliente.patch(f"/api/productos/{jamon['id']}", json={"supermercado": "Mercadona"})
    assert cliente.post(f"/api/compra/desde-menu/{m['id']}").json() == {"anadidos": [], "ya_estaban": 3,
                                                                          "cubiertos": [], "sin_datos": []}
    assert lista() == {"Jamón": "Dia", "Leche": "Mercadona", "Pan": None}


def test_supermercado_de_un_articulo(cliente):
    a = cliente.post("/api/compra", json={"articulo": "Pan", "supermercado": "Dia"}).json()
    assert a["supermercado"] == "Dia"
    ruta = f"/api/compra/{a['id']}"
    cliente.patch(ruta, json={"hecho": True})
    assert cliente.get("/api/compra").json()[0]["supermercado"] == "Dia"        # marcar no lo toca
    cliente.patch(ruta, json={"supermercado": "Mercadona"})
    assert cliente.get("/api/compra").json()[0] | {"hecho": 1, "supermercado": "Mercadona"} == \
        cliente.get("/api/compra").json()[0]                                    # ni al revés
    cliente.patch(ruta, json={"supermercado": None})
    assert cliente.get("/api/compra").json()[0]["supermercado"] is None
    assert cliente.patch(ruta, json={}).status_code == 400
    assert cliente.patch(ruta, json={"supermercado": "Lidl"}).status_code == 422
    assert cliente.patch("/api/compra/99", json={"hecho": True}).status_code == 404


def test_cambiar_un_producto_conserva_su_supermercado(cliente):
    datos = {"nombre": "Leche", "codigo": "8480000000001", "kcal": 40, "proteina": 5, "hidratos": 5, "grasa": 0}
    p = cliente.post("/api/productos", json={**datos, "supermercado": "Mercadona"}).json()
    assert cliente.post("/api/productos", json={**datos, "kcal": 41}).json()["supermercado"] == "Mercadona"
    assert cliente.put(f"/api/productos/{p['id']}", json={**datos, "supermercado": None}).json()["supermercado"] is None
    assert cliente.patch("/api/productos/99", json={"supermercado": "Dia"}).status_code == 404


def test_recetas_disponibles(cliente):
    """Con existencias, falta lo que se ha acabado o no llega a una ración; sin ellas, lo pendiente en la compra.
    Por producto_id o por el nombre; lo que no se compra, nunca."""
    def producto(nombre):
        return cliente.post("/api/productos", json={"nombre": nombre, "kcal": 300, "proteina": 9, "hidratos": 50,
                                                    "grasa": 6}).json()["id"]
    pan, queso, huevos = producto("Pan brioche"), producto("Queso en lonchas"), producto("Huevos")
    plato = {"kcal": 500, "proteina": 30, "hidratos": 40, "grasa": 20}
    cliente.post("/api/platos", json={**plato, "nombre": "Burger", "ingredientes": [
        {"nombre": "Pan", "producto_id": pan, "gramos": 80}, {"nombre": "Queso en lonchas", "gramos": 20},
        {"nombre": "Ketchup casero", "comprar": False}]})
    cliente.post("/api/platos", json={**plato, "nombre": "Tortilla", "ingredientes": [{"nombre": "Huevos"}]})

    def faltan():
        return {p["nombre"]: p["faltan"] for p in cliente.get("/api/platos").json()}

    def quedan(id, g):
        assert cliente.put(f"/api/productos/{id}/existencias", json={"existencias": g}).status_code == 200
    assert faltan() == {"Burger": [], "Tortilla": []}                            # sin existencias ni compra
    h = cliente.post("/api/compra", json={"articulo": "Huevos (Dia)"}).json()
    q = cliente.post("/api/compra", json={"articulo": "Queso en lonchas cuadradas (Dia)"}).json()
    cliente.post("/api/compra", json={"articulo": "Pan de hamburguesa"})       # «Pan» del plato es el brioche: no
    assert faltan() == {"Burger": ["Queso en lonchas"], "Tortilla": ["Huevos"]}   # en la lista y sin existencias
    cliente.patch(f"/api/compra/{h['id']}", json={"hecho": True})
    assert faltan()["Tortilla"] == []                                            # comprado
    quedan(pan, 50)                                                              # no llega a una ración
    quedan(queso, 0)
    quedan(huevos, 300)
    assert faltan() == {"Burger": ["Pan", "Queso en lonchas"], "Tortilla": []}
    quedan(pan, 300)
    quedan(queso, 100)                                                           # en la lista, pero aún queda
    assert faltan() == {"Burger": [], "Tortilla": []}
    assert q["id"]
    a = cliente.post("/api/compra", json={"articulo": "Pan brioche El Molino de Dia"}).json()
    assert a["producto_id"] == pan                                               # se reconoce el producto


def test_cantidad_de_lo_comido(cliente):
    """Con plato, la cantidad va aparte en su unidad."""
    p = cliente.post("/api/platos", json={"nombre": "Pasta", "kcal": 500, "proteina": 20, "hidratos": 90, "grasa": 3,
                                          "porciones": [{"texto": "150 g", "raciones": 1},
                                                        {"texto": "200 g", "raciones": 1.33}]}).json()
    c = cliente.post("/api/comidas", json={"plato_id": p["id"], "raciones": 1.33}).json()
    assert (c["descripcion"], c["cantidad"]) == ("Pasta", "200 g")
    c = cliente.post("/api/comidas", json={"descripcion": "Huevos fritos", "cantidad": "2 huevos", "kcal": 180,
                                           "proteina": 13, "hidratos": 0, "grasa": 14}).json()
    assert c["cantidad"] == "2 huevos"
    assert cliente.patch(f"/api/comidas/{c['id']}", json={"cantidad": "3 huevos"}).json()["cantidad"] == "3 huevos"


def test_menu_del_dia_para_el_widget(cliente):
    pasta = _plato(cliente)
    yogur = cliente.post("/api/platos", json={"nombre": "Yogur", "kcal": 100, "proteina": 10, "hidratos": 5,
                                              "grasa": 2, "porciones": [{"texto": "1 yogur", "raciones": 1}]}).json()
    dias = [[]] * 7
    dias[1] = [{"momento": "cena", "plato_id": yogur["id"]}, {"momento": "comida", "plato_id": pasta["id"], "raciones": 2},
               {"momento": "comida", "plato_id": yogur["id"]}, {"momento": "merienda", "descripcion": "fruta"}]
    cliente.post("/api/menus", json={"nombre": "S", "semana": "2026-12-14", "dias": dias})
    # el martes 15: uno de los dos yogures ya está apuntado
    c = cliente.post("/api/comidas", json={"plato_id": yogur["id"], "cuando": "2026-12-15T14:30:00"}).json()
    r = cliente.get("/api/menu/hoy?fecha=2026-12-15").json()
    assert r["menu"] == "S" and [x["momento"] for x in r["comidas"]] == ["comida", "merienda", "cena"]
    comida = r["comidas"][0]
    assert comida["kcal"] == 2 * pasta["kcal"] + 100
    assert [(p["nombre"], p["cantidad"], p["comida_id"]) for p in comida["platos"]] == [
        ("Pasta con pollo", "×2", None), ("Yogur", "1 yogur", c["id"])]
    assert comida["platos"][0]["ingredientes"][0] == {"nombre": "Pechuga de pollo", "producto_id": None, "gramos": 300}
    assert r["comidas"][1]["platos"][0] == {"plato_id": None, "nombre": "fruta", "raciones": 1, "cantidad": None,
                                            "ingredientes": [], "kcal": None, "proteina": None, "comida_id": None}
    assert r["comidas"][2]["platos"][0]["comida_id"] is None          # el segundo yogur, aún no
    assert r["kcal"] == 2 * pasta["kcal"] + 200
    assert r["comidas"][0]["comido"] == 100 and r["comido"] == {"kcal": 100, "proteina": 10}
    assert cliente.get("/api/menu/hoy?fecha=2027-01-04").json() == {
        "fecha": "2027-01-04", "menu": None, "comidas": [], "kcal": 0, "proteina": 0,
        "comido": {"kcal": 0, "proteina": 0}}


def test_lo_que_se_come_en_lugar_del_plan_cuenta_en_su_momento(cliente):
    """La foto de la comida que manda a Jarvis no se llama como el plato del menú, pero es la comida de ese día:
    el momento queda cubierto y se ve lo que comió de verdad."""
    pasta = _plato(cliente)
    desayuno = _plato(cliente, "Tostadas")
    dias = [[]] * 7
    dias[2] = [{"momento": "desayuno", "plato_id": desayuno["id"]}, {"momento": "comida", "plato_id": pasta["id"]},
               {"momento": "cena", "plato_id": pasta["id"]}]
    cliente.post("/api/menus", json={"nombre": "S", "semana": "2026-12-14", "dias": dias})
    macros = {"proteina": 10, "hidratos": 10, "grasa": 10}
    # el desayuno a las 11:16: el menú no tiene media mañana, así que es el desayuno
    d = cliente.post("/api/comidas", json={"plato_id": desayuno["id"], "cuando": "2026-12-16T11:16:00"}).json()
    assert d["momento"] == "desayuno" and d["plato_id"] == desayuno["id"]
    fotos = [cliente.post("/api/comidas", json={"descripcion": n, "kcal": k, **macros,
                                               "cuando": "2026-12-16T14:08:00"}).json()
             for n, k in (("Solomillo a la plancha", 400), ("Patatas fritas", 550))]
    assert {x["momento"] for x in fotos} == {"comida"}
    # la pasta de la cena, apuntada a mediodía pero diciendo el momento
    cena = cliente.post("/api/comidas", json={"plato_id": pasta["id"], "momento": "cena",
                                              "cuando": "2026-12-16T13:00:00"}).json()
    r = cliente.get("/api/menu/hoy?fecha=2026-12-16").json()
    por = {x["momento"]: x for x in r["comidas"]}
    assert por["desayuno"]["platos"][0]["comida_id"] == d["id"] and por["desayuno"]["otras"] == []
    comida = por["comida"]
    assert comida["platos"][0]["comida_id"] is None
    assert [(x["nombre"], x["kcal"], x["comida_id"]) for x in comida["otras"]] == [
        ("Solomillo a la plancha", 400, fotos[0]["id"]), ("Patatas fritas", 550, fotos[1]["id"])]
    assert comida["comido"] == 950 and comida["kcal"] == 700
    assert por["cena"]["platos"][0]["comida_id"] == cena["id"]
    assert r["comido"]["kcal"] == 700 + 950 + 700
    # cambiada de hora sin decir el momento, se vuelve a calcular; si se dice, manda
    assert cliente.patch(f"/api/comidas/{cena['id']}", json={"cuando": "2026-12-16T21:30:00"}).json()["momento"] == "cena"
    assert cliente.patch(f"/api/comidas/{fotos[1]['id']}", json={"momento": "cena"}).json()["momento"] == "cena"
    # sin menú, solo la hora
    assert cliente.post("/api/comidas", json={"descripcion": "Fruta", "kcal": 80, **macros,
                                              "cuando": "2027-01-05T18:00:00"}).json()["momento"] == "merienda"

    assert cliente.get("/api/menu/hoy?fecha=ayer").status_code == 400


def test_nombre_de_plato_sin_cantidades_ni_comida(cliente):
    for malo in ("Desayuno: leche con café", "Pasta radiatori (almuerzo)", "Yogur proteico de postre",
                 "Tortilla francesa (2 huevos)", "3 minipizzas jamón y queso", "Picoteo: grissinis"):
        r = cliente.post("/api/platos", json={"nombre": malo, "kcal": 1, "proteina": 1, "hidratos": 1, "grasa": 1})
        assert r.status_code == 422, malo
    for bueno in ("Burger 99% con queso", "Pizza 4 quesos", "Comida china de arroz tres delicias"):
        assert _plato(cliente, bueno)["nombre"] == bueno


def test_cambiar_plato_conserva_el_id(cliente):
    p, otro = _plato(cliente, "Tortilla"), _plato(cliente, "Sopa")
    cuerpo = {"nombre": "Tortilla francesa", "kcal": 180, "proteina": 12, "hidratos": 1, "grasa": 14, "tipo": "principal",
              "porciones": [{"texto": "2 huevos", "raciones": 1}]}
    r = cliente.put(f"/api/platos/{p['id']}", json=cuerpo)
    assert r.status_code == 200 and r.json()["id"] == p["id"] and r.json()["nombre"] == "Tortilla francesa"
    assert cliente.put(f"/api/platos/{otro['id']}", json=cuerpo).status_code == 409
    assert cliente.put("/api/platos/999", json={**cuerpo, "nombre": "Nada"}).status_code == 404
