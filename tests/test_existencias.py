"""Existencias de la despensa: lo que gasta el menú, lo que dura cada cosa, la cesta y las compras."""
from datetime import datetime, timedelta

import pytest

MACROS = {"kcal": 100, "proteina": 10, "hidratos": 5, "grasa": 2}
LUNES = datetime(2026, 12, 14, 8)


@pytest.fixture
def reloj(cliente, monkeypatch):
    """La hora de la app, que el test mueve con reloj(...)."""
    import app.main
    ahora = [LUNES]
    monkeypatch.setattr(app.main, "_ahora", lambda: ahora[0])

    def poner(cuando):
        ahora[0] = cuando
    return poner


def producto(cliente, nombre, **extra):
    return cliente.post("/api/productos", json={"nombre": nombre, **MACROS, **extra}).json()["id"]


def plato(cliente, nombre, *ingredientes):
    return cliente.post("/api/platos", json={"nombre": nombre, **MACROS, "ingredientes": [
        {"nombre": f"ing {i}", **ing} for i, ing in enumerate(ingredientes)]}).json()["id"]


def menu(cliente, dias, semana="2026-12-14"):
    return cliente.post("/api/menus", json={"nombre": "Menú", "semana": semana, "dias": [
        [{"momento": m, "plato_id": p, "raciones": r} for m, p, r in dia] for dia in dias]}).json()["id"]


def ver(cliente, id):
    return next(p for p in cliente.get("/api/despensa/existencias").json() if p["id"] == id)


def quedan(cliente, id, cantidad):
    r = cliente.put(f"/api/productos/{id}/existencias", json={"existencias": cantidad, "motivo": "recuento"})
    assert r.status_code == 200
    return r.json()


@pytest.fixture
def base(cliente, reloj):
    """«Semana base (volumen suave)», con las cantidades de la semana del 2026-12-14."""
    jamon = producto(cliente, "Jamón cocido extra", racion_g=15, racion="1 loncha", envase="paquete de 225 g",
                     envase_g=225, supermercado="Dia")
    pasta = producto(cliente, "Pasta radiatori", racion_g=150, racion="1 ración en crudo (150 g)",
                     envase="paquete de 500 g", envase_g=500, supermercado="Mercadona")
    yogur = producto(cliente, "Yogur +Proteínas", racion_g=125, racion="1 yogur", envase="pack de 4", envase_g=500)
    solomillo = producto(cliente, "Solomillo")
    desayuno = plato(cliente, "Desayuno", {"producto_id": jamon, "gramos": 90})
    almuerzo = plato(cliente, "Pasta", {"producto_id": pasta, "gramos": 150})
    mini = plato(cliente, "Mini pizza", {"producto_id": jamon, "gramos": 45})
    postre = plato(cliente, "Yogur de postre", {"producto_id": yogur, "cantidad": "1 yogur"})
    casera = plato(cliente, "Pizza casera", {"producto_id": jamon, "gramos": 225})
    piadina = plato(cliente, "Pizza de piadina", {"producto_id": jamon, "cantidad": "medio paquete (~112 g)"})
    for g in (jamon, pasta):   # se compran por paquetes, pero estos tests cuentan en gramos
        cliente.patch(f"/api/productos/{g}", json={"unidad": "g"})
    fuera = plato(cliente, "Solomillo en casa de mis abuelos", {"producto_id": solomillo, "gramos": 300, "comprar": False},
                  {"nombre": "Pasta radiatori", "gramos": 350})

    def dia(raciones, *cena):
        return [("desayuno", desayuno, 1), ("comida", almuerzo, raciones), ("comida", mini, 1), ("comida", postre, 1),
                *[("cena", p, 1) for p in cena]]
    menu(cliente, [dia(1, casera), dia(1, postre), [("desayuno", desayuno, 1), ("comida", fuera, 1), ("cena", casera, 1)],
                   dia(1.33, piadina, postre), dia(1.33, postre), dia(1.33, piadina, postre), dia(1, postre)])
    return {"jamon": jamon, "pasta": pasta, "yogur": yogur, "solomillo": solomillo}


def test_consumo_de_la_semana_base(cliente, base):
    # Jamón: 7 × 90 + 6 × 45 + 2 × 225 + 2 × 112 = 1574 g; pasta: (3 + 3 × 1,33) × 150 = 1048,5 g
    jamon, pasta, yogur = (ver(cliente, base[k]) for k in ("jamon", "pasta", "yogur"))
    assert (jamon["consumo_diario"], jamon["unidad"]) == (224.9, "g")
    assert (pasta["consumo_diario"], pasta["unidad"]) == (149.8, "g")        # lo de casa de los abuelos no cuenta
    assert (yogur["consumo_diario"], yogur["unidad"]) == (round(11 / 7, 2), "ud")
    assert ver(cliente, base["solomillo"])["consumo_diario"] == 0
    # Sin existencias puestas no se inventa nada ni avisa
    assert {jamon["estado"], pasta["estado"], yogur["estado"]} == {"sin_datos"} and jamon["existencias"] is None
    assert cliente.get("/api/despensa/alertas").json() == []
    assert quedan(cliente, base["jamon"], 900)["dias_restantes"] == 4.0
    assert quedan(cliente, base["solomillo"], 300)["estado"] == "ok"   # hay, aunque no se gaste


def test_se_descuenta_cada_toma_a_su_hora(cliente, base, reloj):
    quedan(cliente, base["jamon"], 900)
    quedan(cliente, base["yogur"], 8)
    reloj(LUNES + timedelta(hours=2))                                        # las 10: el desayuno
    assert ver(cliente, base["jamon"])["existencias"] == 810
    assert ver(cliente, base["jamon"])["existencias"] == 810                  # leer otra vez no descuenta dos veces
    reloj(LUNES + timedelta(days=1))                                          # martes a las 8: mini pizza y cena
    assert ver(cliente, base["jamon"])["existencias"] == 900 - 90 - 45 - 225
    assert ver(cliente, base["yogur"])["existencias"] == 7
    reloj(LUNES + timedelta(days=10))
    assert (ver(cliente, base["jamon"])["existencias"], ver(cliente, base["jamon"])["estado"]) == (0, "agotado")


def test_la_plantilla_vale_para_las_semanas_sin_menu(cliente, reloj):
    pan = producto(cliente, "Pan")
    tostada = plato(cliente, "Tostada", {"producto_id": pan, "gramos": 50})
    doble = plato(cliente, "Tostada doble", {"producto_id": pan, "gramos": 100})
    menu(cliente, [[("desayuno", tostada, 1)]] * 7, semana=None)
    menu(cliente, [[("desayuno", doble, 1)]] * 7)
    quedan(cliente, pan, 1000)
    reloj(LUNES + timedelta(days=8))                                          # 7 desayunos dobles y uno de plantilla
    assert ver(cliente, pan)["existencias"] == 1000 - 700 - 50
    assert ver(cliente, pan)["consumo_diario"] == 50


def test_cambiar_el_menu_no_cambia_lo_ya_gastado(cliente, reloj):
    pan = producto(cliente, "Pan")
    tostada = plato(cliente, "Tostada", {"producto_id": pan, "gramos": 50})
    m = menu(cliente, [[("desayuno", tostada, 1)]] * 7)
    quedan(cliente, pan, 1000)
    reloj(LUNES + timedelta(days=3))
    cliente.delete(f"/api/menus/{m}")
    assert ver(cliente, pan)["existencias"] == 850


def test_extra_ajuste_y_aviso(cliente, reloj):
    """Lo que se come fuera del menú (mandarinas) también se gasta, en su unidad."""
    m = producto(cliente, "Mandarina", racion_g=80, racion="1 mandarina")
    ruta = f"/api/productos/{m}"
    assert cliente.patch(ruta, json={"consumo_extra_semanal": 14}).json()["consumo_diario"] == 2
    assert quedan(cliente, m, 10)["dias_restantes"] == 5
    reloj(LUNES + timedelta(days=1))
    p = ver(cliente, m)
    assert (p["existencias"], p["dias_restantes"], p["estado"]) == (8, 4, "poco")   # no llega a la semana
    p = cliente.patch(ruta, json={"ajuste": 2}).json()
    assert (p["existencias"], p["consumo_diario"], p["dias_restantes"], p["estado"]) == (8, 4, 2, "poco")
    assert cliente.patch(ruta, json={"unidad": "g"}).json()["existencias"] == 640   # solo cambia cómo se enseña
    assert cliente.patch(ruta, json={}).status_code == 400
    assert cliente.patch(ruta, json={"ajuste": 0}).status_code == 422
    sin_racion = producto(cliente, "Aceite")
    assert cliente.patch(f"/api/productos/{sin_racion}", json={"unidad": "ud"}).status_code == 400


def test_recuento_y_delta(cliente, base):
    ruta = f"/api/productos/{base['yogur']}/existencias"
    assert cliente.put(ruta, json={"delta": 4}).status_code == 400            # sin existencias de partida
    assert cliente.put(ruta, json={}).status_code == 400
    assert cliente.put(ruta, json={"existencias": 1, "delta": 1}).status_code == 400
    assert cliente.put("/api/productos/99/existencias", json={"existencias": 1}).status_code == 404
    quedan(cliente, base["yogur"], 8)
    p = cliente.put(ruta, json={"delta": 4, "motivo": "ticket"}).json()
    assert (p["existencias"], p["existencias_motivo"]) == (12, "ticket")
    assert cliente.put(ruta, json={"delta": -50}).json()["estado"] == "agotado"
    # Volver a leer la etiqueta no toca las existencias
    quedan(cliente, base["yogur"], 8)
    p = cliente.put(f"/api/productos/{base['yogur']}", json={"nombre": "Yogur", **MACROS, "racion_g": 125,
                                                             "racion": "1 yogur"}).json()
    assert p["existencias"] == 8
    assert next(x for x in cliente.get("/api/productos").json() if x["id"] == p["id"])["estado"] == "poco"   # 8 no llegan a la semana


def test_alertas_y_cesta(cliente, base):
    quedan(cliente, base["jamon"], 450)
    quedan(cliente, base["pasta"], 0)
    quedan(cliente, base["yogur"], 100)
    alertas = cliente.get("/api/despensa/alertas").json()
    assert [(p["id"], p["estado"]) for p in alertas] == [(base["pasta"], "agotado"), (base["jamon"], "poco")]
    # Lo que queda poco o se ha acabado ya está en la compra, solo: 1574 g de jamón en la semana menos los 450 que
    # quedan = 1124 g → 5 paquetes
    compra = {a["producto_id"]: a for a in cliente.get("/api/compra").json()}
    a = compra[base["jamon"]]
    assert a["cantidad"] == "5 × paquete de 225 g · necesitas 75 lonchas"
    assert (a["articulo"], a["supermercado"], a["origen"]) == ("Jamón cocido extra", "Dia", "despensa")
    assert set(compra) == {base["jamon"], base["pasta"]} and all(p["en_cesta"] and p["cesta_auto"] for p in alertas)
    otra = cliente.post(f"/api/productos/{base['jamon']}/cesta").json()       # a mano: ya estaba
    assert otra["ya_estaba"] and otra["id"] == a["id"]
    assert cliente.post(f"/api/productos/{base['yogur']}/cesta").json()["cantidad"] == "1 × pack de 4"   # hay de sobra
    assert cliente.post("/api/productos/99/cesta").status_code == 404


def test_la_cesta_automatica_va_una_vez_por_aviso(cliente, base):
    quedan(cliente, base["jamon"], 450)
    [a] = cliente.get("/api/compra").json()
    cliente.delete(f"/api/compra/{a['id']}")                                  # lo quita: no vuelve en este aviso
    assert cliente.get("/api/compra").json() == [] and not ver(cliente, base["jamon"])["en_cesta"]
    quedan(cliente, base["jamon"], 2000)                                      # vuelve a haber
    assert ver(cliente, base["jamon"])["cesta_auto"] is None
    quedan(cliente, base["jamon"], 100)                                       # nuevo aviso: vuelve a la compra
    assert [x["producto_id"] for x in cliente.get("/api/compra").json()] == [base["jamon"]]


def test_comprar_suma_y_desmarcar_resta(cliente, base):
    quedan(cliente, base["jamon"], 100)
    a = cliente.post("/api/compra", json={"articulo": "Jamón cocido extra (Dia)",
                                          "cantidad": "4 × pack de 450 g (8 tarrinas de 225 g)"}).json()
    ruta = f"/api/compra/{a['id']}"
    assert (a["sumado"], a["unidad"]) == (None, "g")
    assert cliente.patch(ruta, json={"hecho": True}).json()["sumado"] == 1800
    cliente.patch(ruta, json={"hecho": True})                                 # marcarlo dos veces no suma dos
    assert ver(cliente, base["jamon"])["existencias"] == 1900
    assert cliente.patch(ruta, json={"cantidad_comprada": 900}).json()["sumado"] == 900   # corregido
    assert ver(cliente, base["jamon"])["existencias"] == 1000
    cliente.patch(ruta, json={"hecho": False})
    assert ver(cliente, base["jamon"])["existencias"] == 100
    assert cliente.patch(ruta, json={"cantidad_comprada": 900}).status_code == 400
    assert cliente.patch(ruta, json={"hecho": True, "cantidad_comprada": 225}).json()["sumado"] == 225
    cliente.post("/api/compra/limpiar")
    assert ver(cliente, base["jamon"])["existencias"] == 325


def comprar(cliente, articulo, cantidad=None):
    a = cliente.post("/api/compra", json={"articulo": articulo, "cantidad": cantidad}).json()
    return f"/api/compra/{a['id']}"


def test_comprar_sin_datos_inicia_las_existencias(cliente, base):
    ruta = comprar(cliente, "Pasta radiatori", "2 paquetes")
    a = cliente.patch(ruta, json={"hecho": True}).json()
    assert (a["despensa"], a["sumado"]) == ("iniciado", 1000)
    assert (ver(cliente, base["pasta"])["existencias"], ver(cliente, base["pasta"])["estado"]) == (1000, "poco")   # no llega a la semana
    assert cliente.patch(ruta, json={"hecho": True}).json()["despensa"] == "sin_cambios"
    assert cliente.patch(ruta, json={"supermercado": "Dia"}).json()["despensa"] is None
    # Desmarcarlo lo deja como estaba: sin datos, no agotado
    assert cliente.patch(ruta, json={"hecho": False}).json()["despensa"] == "restado"
    p = ver(cliente, base["pasta"])
    assert (p["existencias"], p["estado"], p["en_cesta"]) == (None, "sin_datos", True)


def test_comprar_lo_agotado_suma(cliente, base):
    quedan(cliente, base["pasta"], 0)
    [pendiente] = cliente.get("/api/compra").json()                           # ya estaba en la compra, solo
    ruta = f"/api/compra/{pendiente['id']}"
    a = cliente.patch(ruta, json={"hecho": True, "cantidad_comprada": 1000}).json()
    assert (a["despensa"], a["sumado"], ver(cliente, base["pasta"])["estado"]) == ("sumado", 1000, "poco")
    cliente.patch(ruta, json={"hecho": False})                                # había un recuento: vuelve a agotado
    assert (ver(cliente, base["pasta"])["existencias"], ver(cliente, base["pasta"])["estado"]) == (0, "agotado")


def test_comprar_sin_saber_cuanto(cliente, reloj):
    m = producto(cliente, "Mandarina", racion_g=80, racion="1 mandarina")
    ruta = comprar(cliente, "Mandarina", "1 malla")
    a = cliente.patch(ruta, json={"hecho": True}).json()
    assert (a["despensa"], a["sumado"], a["unidad"]) == ("sin_cantidad", None, "ud")
    assert ver(cliente, m)["estado"] == "sin_datos"
    a = cliente.patch(ruta, json={"cantidad_comprada": 12}).json()
    assert (a["despensa"], a["sumado"], ver(cliente, m)["existencias"]) == ("iniciado", 12, 12)
    otro = comprar(cliente, "Bombillas")
    assert cliente.patch(otro, json={"hecho": True}).json()["despensa"] == "sin_producto"


def test_estado_sin_consumo(cliente, reloj):
    """Lo que el menú no gasta: a cero está agotado; con existencias, ok sin días; sin contar, sin datos."""
    picos, mantequilla, huevos = (producto(cliente, n, racion_g=60, racion="1 ud") for n in ("Picos", "Mantequilla", "Huevos"))
    p = quedan(cliente, picos, 0)
    assert (p["consumo_diario"], p["dias_restantes"], p["estado"]) == (0, None, "agotado")
    p = quedan(cliente, mantequilla, 3)
    assert (p["existencias"], p["consumo_diario"], p["dias_restantes"], p["estado"]) == (3, 0, None, "ok")
    assert "Sin consumo estimado" in cliente.get("/").text                    # lo que enseña la app en vez de los días
    assert ver(cliente, huevos)["estado"] == "sin_datos"
    assert [x["id"] for x in cliente.get("/api/despensa/alertas").json()] == [picos]
    assert {x["id"]: x["estado"] for x in cliente.get("/api/productos").json()} == {
        picos: "agotado", mantequilla: "ok", huevos: "sin_datos"}
    [a] = cliente.get("/api/compra").json()                                   # pasa a la compra, como todo lo agotado
    assert a["producto_id"] == picos
    cliente.delete(f"/api/compra/{a['id']}")
    assert not cliente.post(f"/api/productos/{picos}/cesta").json()["ya_estaba"]   # y con el botón
    # Con días van antes que sin ellos; y con consumo_extra_semanal ya hay días
    quedan(cliente, huevos, 70)
    cliente.patch(f"/api/productos/{huevos}", json={"consumo_extra_semanal": 7})
    assert [x["id"] for x in cliente.get("/api/despensa/existencias").json()] == [picos, huevos, mantequilla]
    assert cliente.patch(f"/api/productos/{mantequilla}", json={"consumo_extra_semanal": 7}).json()["estado"] == "poco"


def test_gramos_comprados():
    from app.cantidades import gramos_comprados as g
    platano = {"racion_g": 110, "racion": "1 plátano", "envase": None, "envase_g": None}
    yogur = {"racion_g": 125, "racion": "1 yogur", "envase": "pack de 4", "envase_g": 500}
    picos = {"racion_g": 30, "racion": "1 puñado (30 g)", "envase": None, "envase_g": None}
    assert g("7 plátanos", platano) == 770 and g("~1 kg", platano) == 1000 and g("1 docena (L)", platano) == 1320
    assert g(None, platano) is None and g("1 malla", platano) is None
    assert g("4 × pack de 4 · necesitas 13 yogures", yogur) == 2000 and g("2", yogur) == 1000
    assert g("3 yogures", yogur) == 375 and g(None, yogur) == 500 and g("un pack", yogur) == 500
    assert g("1 bolsa de 250 g", picos) == 250 and g("1 bolsa", picos) is None


def test_unidad_de_cada_producto(cliente, reloj):
    def unidad(**extra):
        return ver(cliente, producto(cliente, "X", **extra))["unidad"]
    assert unidad(racion_g=125, racion="1 yogur") == "ud" and unidad(racion_g=15, racion="1 loncha") == "g"
    assert unidad(racion_g=100, racion="100 g") == "g" and unidad(racion_g=30, racion="1 puñado (30 g)") == "g"
    assert unidad(racion_g=250, racion="1 vaso (250 ml)", envase="brick de 1 l", envase_g=1000) == "envase"
    assert unidad(racion_g=125, racion="1 yogur", envase="pack de 4", envase_g=500) == "ud"   # se cuentan
    assert unidad() == "g"


def test_existencias_en_envases(cliente, reloj):
    """Lo que se compra en paquetes se cuenta en paquetes: por dentro, gramos."""
    queso = producto(cliente, "Queso mozzarella rallado", racion_g=30, racion="1 puñado (30 g)",
                     envase="bolsa de 200 g", envase_g=200)
    pizza = plato(cliente, "Pizza", {"producto_id": queso, "gramos": 50})
    menu(cliente, [[("cena", pizza, 1)]] * 7)
    p = quedan(cliente, queso, 1.5)
    assert (p["unidad"], p["envase_palabra"], p["existencias"], p["existencias_g"]) == ("envase", "bolsa", 1.5, 300)
    assert p["consumo_diario"] == 0.25                                          # 50 g al día
    reloj(LUNES + timedelta(days=1))                                            # la cena del lunes
    assert (ver(cliente, queso)["existencias"], ver(cliente, queso)["existencias_g"]) == (1.25, 250)
    a = cliente.post("/api/compra", json={"articulo": "Queso mozzarella rallado", "cantidad": "1 × bolsa de 200 g"}).json()
    assert cliente.patch(f"/api/compra/{a['id']}", json={"hecho": True}).json()["sumado"] == 1   # una bolsa
    assert ver(cliente, queso)["existencias"] == 2.25
    assert cliente.patch(f"/api/productos/{queso}", json={"unidad": "g"}).json()["existencias"] == 450
    sin = producto(cliente, "Sin envase")
    assert cliente.patch(f"/api/productos/{sin}", json={"unidad": "envase"}).status_code == 400


def test_la_referencia_es_la_semana(cliente, reloj):
    """Lo que no llega a 7 días queda «poco» y va a la compra con lo que falta para 10 (la semana y margen)."""
    m = producto(cliente, "Mandarina", racion_g=80, racion="1 mandarina")
    cliente.patch(f"/api/productos/{m}", json={"consumo_extra_semanal": 14})   # 2 al día
    assert quedan(cliente, m, 14)["estado"] == "ok"                              # justo una semana
    assert quedan(cliente, m, 13)["estado"] == "poco"
    [a] = cliente.get("/api/compra").json()
    assert a["producto_id"] == m and a["cantidad"].startswith("7 ")              # 20 para 10 días − 13
