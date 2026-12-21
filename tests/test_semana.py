"""Las cuentas que Jarvis no hace de cabeza: el menú de la semana frente a los objetivos de cada día (con su marca de
entreno), lo que falta hoy si come fuera (con propuestas de sus platos) y los gramos reales de cada toma del menú."""
from app import calculos

ELOY = {"nacimiento": "2002-07-16", "sexo": "hombre", "altura_cm": 172, "actividad": "sedentario",
        "objetivo": "volumen", "ritmo_kg_semana": 0.15, "dias_entreno": [0, 2, 3, 4, 5]}
PASTA = {"nombre": "Pasta radiatori", "kcal": 359, "proteina": 12.5, "hidratos": 72, "grasa": 1.5, "racion_g": 150,
         "racion": "1 ración en crudo (150 g)", "categoria": "cereales"}
HUEVOS = {"nombre": "Huevos L", "kcal": 143, "proteina": 12.6, "hidratos": 0.7, "grasa": 9.9, "racion_g": 63,
          "racion": "1 huevo (L)"}
YOGUR = {"nombre": "Yogur +Proteínas", "kcal": 54, "proteina": 8, "hidratos": 4.6, "grasa": 0.2, "racion_g": 125,
         "racion": "1 yogur"}


def _producto(cliente, datos, existencias=None):
    p = cliente.post("/api/productos", json=datos).json()
    if existencias is not None:
        cliente.put(f"/api/productos/{p['id']}/existencias", json={"existencias": existencias})
    return p


def _plato(cliente, nombre, kcal, proteina, hidratos, grasa, ingredientes=(), porciones=(), tipo=None):
    return cliente.post("/api/platos", json={"nombre": nombre, "kcal": kcal, "proteina": proteina, "hidratos": hidratos,
                                             "grasa": grasa, "ingredientes": list(ingredientes),
                                             "porciones": list(porciones), "tipo": tipo}).json()


def test_menu_con_gramos_reales(cliente):
    pasta = _producto(cliente, PASTA)
    huevos = _producto(cliente, HUEVOS)
    plato = _plato(cliente, "Pasta con tomate", 577, 24, 110, 4,
                   [{"nombre": "Pasta radiatori, en crudo", "gramos": 150, "producto_id": pasta["id"]}],
                   [{"texto": "125 g de pasta", "raciones": 0.833}, {"texto": "150 g de pasta", "raciones": 1}])
    tortilla = _plato(cliente, "Tortilla francesa", 180, 15, 1, 13,
                      [{"nombre": "Huevos", "cantidad": "2 huevos", "producto_id": huevos["id"]},
                       {"nombre": "Aceite", "cantidad": "unas gotas"}])
    m = cliente.post("/api/menus", json={"nombre": "S", "semana": "2026-12-14", "dias": [
        [{"momento": "comida", "plato_id": plato["id"], "raciones": 0.83},
         {"momento": "cena", "plato_id": tortilla["id"], "raciones": 1.5}]]}).json()
    comida, cena = m["dias"][0]
    assert comida["cantidad"] == "125 g de pasta"
    assert comida["ingredientes"] == [{"nombre": "Pasta radiatori, en crudo", "producto_id": pasta["id"], "gramos": 125}]
    assert cena["ingredientes"][0] == {"nombre": "Huevos", "producto_id": huevos["id"], "gramos": 189, "unidades": 3.0}
    assert cena["ingredientes"][1] == {"nombre": "Aceite", "producto_id": None, "gramos": None,
                                       "cantidad_racion": "unas gotas"}
    assert m["totales_dia"][0]["kcal"] == round(577 * 0.83 + 180 * 1.5)
    # lo mismo en el menú del día
    hoy = cliente.get("/api/menu/hoy?fecha=2026-12-14").json()
    assert hoy["comidas"][0]["platos"][0]["ingredientes"][0]["gramos"] == 125


def test_cambiar_el_entreno_de_dia_y_comparar_la_semana(cliente):
    """18/12: Hombro y brazos pasa del sábado al domingo. El objetivo de cada día sigue a la marca de su fecha aunque
    sea futuro, y el perfil (que tiene el sábado como día de entreno) no la pisa."""
    cliente.patch("/api/perfil", json=ELOY)
    cliente.put("/api/pesos/2026-12-13", json={"kg": 67.1})
    plato = _plato(cliente, "Plato", 700, 40, 80, 20)
    dias = [[{"momento": "comida", "plato_id": plato["id"]}, {"momento": "cena", "plato_id": plato["id"],
                                                               "raciones": 2}]] * 6 + [[{"momento": "cena",
                                                                                          "descripcion": "fuera"}]]
    cliente.post("/api/menus", json={"nombre": "S", "semana": "2026-12-14", "dias": dias})
    antes = cliente.get("/api/menus/comparar?semana=2026-12-17").json()
    assert antes["semana"] == "2026-12-14" and antes["menu"]["nombre"] == "S"
    sab, dom = antes["dias"][5], antes["dias"][6]
    assert (sab["dia"], sab["entreno"], sab["objetivo"]["kcal"]) == ("sábado", True, 2522)
    assert (dom["entreno"], dom["objetivo"]["kcal"]) == (False, 2122)

    cliente.patch("/api/dias/2026-12-19", json={"entreno": False})
    cliente.patch("/api/dias/2026-12-20", json={"entreno": True})
    assert cliente.get("/api/resumen?fecha=2026-12-19").json()["objetivo"]["kcal"] == 2122
    r = cliente.get("/api/menus/comparar?semana=2026-12-14").json()
    sab, dom = r["dias"][5], r["dias"][6]
    assert (sab["entreno"], sab["entreno_kcal"], sab["objetivo"]["kcal"]) == (False, 0, 2122)
    assert (dom["entreno"], dom["entreno_fuente"], dom["objetivo"]["kcal"]) == (True, "gym", 2522)
    # sábado: planeado 2.100 frente a 2.122; cada macro con su diferencia y qué hacer
    assert sab["planeado"] == {"kcal": 2100, "proteina": 120, "hidratos": 240, "grasa": 60}
    o = sab["objetivo"]
    assert sab["diferencia"] == {k: sab["planeado"][k] - o[k] for k in o}
    assert sab["ajuste"]["kcal"] == "ok" and sab["ajuste"]["proteina"] == "falta"
    # domingo: solo «fuera», sin macros: no hay con qué comparar
    assert dom["planeado"] == {"kcal": 0, "proteina": 0, "hidratos": 0, "grasa": 0} and dom["tomas_sin_macros"] == 1
    assert r["total"]["dias"] == 7
    assert r["total"]["diferencia"]["kcal"] == sum(d["diferencia"]["kcal"] for d in r["dias"])
    # una semana sin menú: objetivos sí, planeado no
    vacia = cliente.get("/api/menus/comparar?semana=2027-01-04").json()
    assert vacia["menu"] is None and vacia["total"] is None
    assert vacia["dias"][0]["objetivo"]["kcal"] == 2522 and vacia["dias"][0]["planeado"] is None


def test_lo_que_falta_si_come_fuera(cliente):
    cliente.patch("/api/perfil", json=ELOY)
    cliente.put("/api/pesos/2026-12-17", json={"kg": 67.1})
    cliente.put("/api/gustos", json={"alimento": "pescado", "nivel": "no"})
    yogur = _producto(cliente, YOGUR, existencias=1)          # queda 1 yogur: «2 yogures» no se puede
    pan = _producto(cliente, {**PASTA, "nombre": "Pan brioche", "racion_g": 75, "racion": "1 pan"}, existencias=0)
    _plato(cliente, "Batido de leche y whey", 204, 40, 9, 1, porciones=[{"texto": "1 batido", "raciones": 1}],
           tipo="merienda")
    _plato(cliente, "Yogur proteico", 68, 10, 6, 0.3,
           [{"nombre": "Yogur", "gramos": 125, "producto_id": yogur["id"]}],
           [{"texto": "1 yogur", "raciones": 1}, {"texto": "2 yogures", "raciones": 2}], tipo="postre")
    _plato(cliente, "Plátano", 99, 1, 23, 0.3, tipo="merienda")
    _plato(cliente, "Pizza de piadina", 525, 36, 50, 18, porciones=[{"texto": "1 pizza", "raciones": 1},
                                                                    {"texto": "2 pizzas", "raciones": 2}])
    _plato(cliente, "Pescado rebozado con patatas", 400, 40, 30, 10)                       # no le gusta el pescado
    _plato(cliente, "Burger en pan brioche", 695, 41, 50, 30,
           [{"nombre": "Pan", "gramos": 75, "producto_id": pan["id"]}])            # no queda pan
    _plato(cliente, "Tostadas con mantequilla", 420, 21, 50, 15, tipo="desayuno")       # no es hora de desayunar
    cliente.post("/api/comidas", json={"descripcion": "Desayuno", "kcal": 500, "proteina": 30, "hidratos": 60,
                                       "grasa": 15, "cuando": "2026-12-22T08:30:00"})
    r = cliente.get("/api/falta?fecha=2026-12-22&kcal=900&proteina=40&hidratos=100&grasa=35").json()
    o = r["objetivo"]
    assert r["entreno"] is False and o["kcal"] == 2122
    assert r["apuntado"]["kcal"] == 500 and r["supuesto"]["kcal"] == 900
    assert r["falta"] == {k: o[k] - r["apuntado"][k] - r["supuesto"][k] for k in o}
    assert r["falta"]["kcal"] == 722
    assert 1 <= len(r["propuestas"]) <= 3
    vistas = [(x["nombre"], x["cantidad"]) for p in r["propuestas"] for x in p["opciones"]]
    nombres = {n for n, _ in vistas}
    assert not nombres & {"Pescado rebozado con patatas", "Burger en pan brioche", "Tostadas con mantequilla"}
    assert ("Yogur proteico", "2 yogures") not in vistas
    mejor = r["propuestas"][0]
    assert abs(mejor["queda"]["kcal"]) <= 100 and mejor["queda"]["proteina"] <= 10
    assert mejor["total"] == calculos.sumar(*mejor["opciones"])
    assert mejor["queda"] == calculos.restar(r["falta"], mejor["total"])
    # si lo de fuera ya lo cubre todo, nada que proponer
    lleno = cliente.get("/api/falta?fecha=2026-12-22&kcal=1700&proteina=110&hidratos=180&grasa=55").json()
    assert lleno["propuestas"] == [] and lleno["ajuste"]["kcal"] == "ok"


def test_lo_que_falta_sin_perfil(cliente):
    assert cliente.get("/api/falta?kcal=500").status_code == 409


def test_combinar_prefiere_quedarse_corto_a_pasarse():
    falta = {"kcal": 300, "proteina": 40, "hidratos": 20, "grasa": 5}
    opciones = [{"plato_id": 1, "kcal": 200, "proteina": 40, "hidratos": 9, "grasa": 1},
                {"plato_id": 2, "kcal": 100, "proteina": 1, "hidratos": 23, "grasa": 0},
                {"plato_id": 3, "kcal": 500, "proteina": 40, "hidratos": 40, "grasa": 20}]
    mejor = calculos.combinar(falta, opciones)[0]
    assert {o["plato_id"] for o in mejor["opciones"]} == {1, 2}
    assert mejor["total"]["kcal"] == 300 and mejor["queda"]["kcal"] == 0
    assert calculos.combinar({"kcal": 50, "proteina": 5, "hidratos": 0, "grasa": 0}, opciones) == []
