"""La compra en una sola cuenta (docs/rediseno-compra.md): viajes como dato, lista calculada, roturas, recuento,
picoteo y la migración. Los casos 1-7 son los fallos de la sección 5."""
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from test_existencias import menu, plato, producto, quedan, reloj  # noqa: F401 (reloj es un fixture)

MARTES = datetime(2026, 12, 22, 10)   # martes 22: el menú de la semana del 21 llega hasta el domingo 27


def viajes(cliente):
    return cliente.get("/api/compra/viajes").json()


def bloque(cliente, super_, hecho=False):
    return next(b for b in viajes(cliente)["viajes"] if b["supermercado"] == super_ and b["hecho"] == hecho)


def lineas(b):
    return {x["nombre"]: x for x in b["lineas"]}


def todas(cliente):
    return {x["nombre"]: (b["supermercado"], x) for b in viajes(cliente)["viajes"] for x in b["lineas"]}


def mover(cliente, super_, fecha):
    r = cliente.patch(f"/api/compra/viajes/{super_}", json={"fecha": fecha})
    assert r.status_code == 200, r.text
    return r.json()


def diario(cliente, nombre, prod, gramos=None, cantidad=None, momento="desayuno", semana="2026-12-21", raciones=1):
    """Un plato con `prod` todos los días de la semana."""
    ing = {"producto_id": prod, **({"gramos": gramos} if gramos else {"cantidad": cantidad})}
    p = plato(cliente, nombre, ing)
    return menu(cliente, [[(momento, p, raciones)]] * 7, semana=semana), p


def test_1_comprar_no_adelanta_el_viaje_siguiente(cliente, reloj):
    reloj(MARTES)
    leche = producto(cliente, "Leche", envase="brick de 1 l", envase_g=1000, supermercado="Mercadona",
                     categoria="lacteos")
    diario(cliente, "Café con leche", leche, gramos=500)
    diario(cliente, "Café con leche (plantilla)", leche, gramos=500, semana=None)
    quedan(cliente, leche, 1)
    # el Mercadona de hoy (BD nueva: el primer día abierto): hasta el siguiente (mar 29) y el día de margen de lo
    # perecedero, a mediodía: los desayunos del 23 al 30 (8 × 500 ml) − 1 l → 3 bricks
    m = bloque(cliente, "Mercadona")
    assert (m["fecha"], m["siguiente"]) == ("2026-12-22", "2026-12-29")
    assert lineas(m)["Leche"]["envases"] == 3 and lineas(m)["Leche"]["cantidad"] == "3 × brick de 1 l"
    r = cliente.post("/api/compra/comprado", json={"producto_id": leche}).json()
    assert (r["sumado"], r["despensa"], r["supermercado"]) == (3, "sumado", "Mercadona")
    hoy, siguiente = bloque(cliente, "Mercadona", hecho=True), bloque(cliente, "Mercadona")
    assert siguiente["fecha"] == "2026-12-29" and [x["nombre"] for x in hoy["comprado"]] == ["Leche"]
    assert hoy["lineas"] == [] and viajes(cliente)["roturas"] == []
    # cubre hasta el 29 (se acaba el desayuno del 31) y ninguna lectura lo adelanta
    for dia in range(23, 30):
        reloj(datetime(2026, 12, dia, 13))
        assert bloque(cliente, "Mercadona")["fecha"] == "2026-12-29" and viajes(cliente)["roturas"] == []
    p = next(x for x in cliente.get("/api/despensa/existencias").json() if x["id"] == leche)
    assert p["se_acaba"] == "2026-12-31" and p["va_en"] == {"supermercado": "Mercadona", "fecha": "2026-12-29"}


def test_2_se_acaba_toma_a_toma_y_rotura(cliente, reloj):
    reloj(MARTES)
    queso = producto(cliente, "Queso fresco", racion_g=125, racion="1 bola", supermercado="Mercadona",
                     categoria="lacteos")
    pizza = plato(cliente, "Pizza", {"producto_id": queso, "gramos": 150})
    menu(cliente, [[], [], [("cena", pizza, 1)], [], [], [("cena", pizza, 1)], []], semana="2026-12-21")   # mié 23 y sáb 26
    quedan(cliente, queso, 1.6)   # 200 g
    p = next(x for x in cliente.get("/api/productos").json() if x["id"] == queso)
    assert p["se_acaba"] == "2026-12-26"                           # la pizza del sábado, no el viernes de la media
    mover(cliente, "Mercadona", "2026-12-28")
    mover(cliente, "Dia", "2026-12-24")
    mover(cliente, "Mas", "2026-12-30")
    [r] = viajes(cliente)["roturas"]
    assert (r["nombre"], r["se_acaba"], r["viaje"]) == ("Queso fresco", "2026-12-26",
                                                         {"supermercado": "Mercadona", "fecha": "2026-12-28"})
    assert [o["supermercado"] for o in r["opciones"]] == ["Dia"]
    assert r["texto"] == ("Faltará Queso fresco el sáb 26 (el Mercadona es el lun 28): ¿adelantas el viaje, lo "
                          "compras en el Dia el jue 24 o cambias el menú?")
    assert bloque(cliente, "Mercadona")["fecha"] == "2026-12-28"   # el viaje no se mueve solo
    mover(cliente, "Mercadona", "2026-12-26")                     # se adelanta a mano: ya no rompe
    assert viajes(cliente)["roturas"] == []


def test_3_sin_acopio_pide_un_ciclo(cliente, reloj):
    reloj(MARTES)
    pasta = producto(cliente, "Pasta", envase="paquete de 500 g", envase_g=500, supermercado="Mas",
                     categoria="cereales")
    diario(cliente, "Pasta", pasta, gramos=100, momento="comida", semana=None)   # la plantilla, todos los días
    quedan(cliente, pasta, .6)
    m = bloque(cliente, "Mas")
    # del 22 al 4 de enero (el siguiente Mas es el mar 5, a mediodía): 14 comidas, 1,4 kg; hay 300 g → 3 paquetes
    assert (m["fecha"], m["siguiente"]) == ("2026-12-22", "2027-01-05")
    x = lineas(m)["Pasta"]
    assert (x["necesita_g"], x["tiene_g"], x["envases"]) == (1400, 300, 3)


def test_4_la_linea_sigue_al_menu(cliente, reloj):
    reloj(MARTES)
    yogur = producto(cliente, "Yogur", racion_g=125, racion="1 yogur", envase="pack de 4", envase_g=500,
                     supermercado="Mercadona", categoria="lacteos")
    m, p = diario(cliente, "Yogur", yogur, cantidad="1 yogur", momento="comida")
    diario(cliente, "Yogur (plantilla)", yogur, cantidad="1 yogur", momento="comida", semana=None)
    quedan(cliente, yogur, 4)
    # del 22 al 29 (hasta el 30 a mediodía): 8 yogures con 4 → 1 pack
    x = lineas(bloque(cliente, "Mercadona"))["Yogur"]
    assert (x["envases"], x["necesita"], x["tiene"]) == (1, "8 yogures", "4 yogures")
    cliente.put(f"/api/menus/{m}", json={"nombre": "Menú", "semana": "2026-12-21", "dias": [
        [{"momento": "comida", "plato_id": p, "raciones": 2 if d in (3, 4) else 1}] for d in range(7)]})
    assert lineas(bloque(cliente, "Mercadona"))["Yogur"]["envases"] == 2   # 2 yogures más: un pack más
    assert cliente.get("/api/compra").json() == []                        # nada guardado que rehacer


def test_5_lo_que_nada_gasta_no_sale(cliente, reloj):
    reloj(MARTES)
    burger = producto(cliente, "Burger", racion_g=150, racion="1 burger", supermercado="Dia")
    pan = producto(cliente, "Barra de pan", supermercado="Dia")
    platano = producto(cliente, "Plátano", racion_g=120, racion="1 plátano", categoria="fruta_verdura")
    quedan(cliente, burger, 0)
    quedan(cliente, pan, 0)
    cliente.patch(f"/api/productos/{platano}", json={"consumo_extra_semanal": 7})
    quedan(cliente, platano, 2)
    mover(cliente, "Dia", "2026-12-24")
    mover(cliente, "Mas", "2026-12-26")
    assert set(todas(cliente)) == {"Plátano"} and todas(cliente)["Plátano"][0] == "Mercadona"
    cliente.post("/api/compra/comprado", json={"producto_id": platano, "supermercado": "Mercadona"})
    assert todas(cliente) == {} and viajes(cliente)["roturas"] == []
    assert (bloque(cliente, "Dia")["fecha"], bloque(cliente, "Mercadona")["fecha"]) == ("2026-12-24", "2026-12-29")
    # lo comprado llega hasta el siguiente viaje en que se pueden comprar (el Dia del jueves): allí vuelven
    reloj(datetime(2026, 12, 24, 9))
    assert todas(cliente)["Plátano"][0] == "Dia" and viajes(cliente)["roturas"] == []
    assert (bloque(cliente, "Dia")["fecha"], bloque(cliente, "Mercadona")["fecha"]) == ("2026-12-24", "2026-12-29")


def test_6_el_picoteo_se_aplica_tras_dos_recuentos(cliente, reloj):
    reloj(MARTES)
    gris = producto(cliente, "Grissinis", envase="paquete de 250 g", envase_g=250, supermercado="Dia",
                    categoria="snacks")
    quedan(cliente, gris, 4)                                           # 1 kg; nada los gasta
    assert todas(cliente) == {}
    reloj(MARTES + timedelta(days=7))
    r = cliente.post("/api/despensa/recuento", json={"respuestas": [{"producto_id": gris, "existencias": 2.88}]}).json()
    assert r["picoteo"] == [] and r["productos"][0]["existencias"] == 2.88   # uno solo no basta
    reloj(MARTES + timedelta(days=14))
    r = cliente.post("/api/despensa/recuento", json={"respuestas": [{"producto_id": gris, "existencias": 1.76}]}).json()
    [p] = r["picoteo"]
    assert (p["semanal_g"], p["antes"], p["ahora"], p["unidad"]) == (280, 0, 1.12, "envase")
    assert "pasa de ~0 g a ~280 g a la semana" in p["texto"]
    g = next(x for x in cliente.get("/api/productos").json() if x["id"] == gris)
    assert g["consumo_extra_semanal"] == 1.12
    reloj(MARTES + timedelta(days=21))                                 # ya se descuenta solo, y la línea lo pide
    assert todas(cliente)["Grissinis"][1]["necesita_g"] == 283   # 40 g al día: 7 días y 2 h
    # el recuento ya da lo previsto: nada que cambiar
    r = cliente.post("/api/despensa/recuento", json={"respuestas": [{"producto_id": gris, "existencias": .64}]}).json()
    assert r["picoteo"] == []


def test_7_sin_menu_siguiente_es_estimado(cliente, reloj):
    reloj(MARTES)
    yogur = producto(cliente, "Yogur", racion_g=125, racion="1 yogur", envase="pack de 4", envase_g=500,
                     supermercado="Mercadona", categoria="lacteos")
    diario(cliente, "Yogur", yogur, cantidad="1 yogur", momento="comida")
    plantilla, _ = diario(cliente, "Yogur doble", yogur, cantidad="2 yogures", momento="comida", semana=None)
    quedan(cliente, yogur, 0)
    mover(cliente, "Mercadona", "2026-12-26")
    l = viajes(cliente)
    m = next(b for b in l["viajes"] if b["supermercado"] == "Mercadona")
    # del sáb 26 al sáb siguiente y su día de margen: del 28 en adelante, la plantilla
    assert l["plantilla"] and m["estimado"][:2] == ["2026-12-28", "2026-12-29"] and m["estimado"][-1] == "2027-01-03"
    x = lineas(m)["Yogur"]
    assert x["estimado"] and x["necesita"] == "18 yogures"             # 22-27: 6 del menú; 28-2: 12 de la plantilla
    cliente.delete(f"/api/menus/{plantilla}")
    l = viajes(cliente)
    x = lineas(bloque(cliente, "Mercadona"))["Yogur"]
    assert not l["plantilla"] and not x["estimado"] and x["necesita"] == "6 yogures"   # sin plantilla: solo el menú


def test_alternativos_van_en_el_primero(cliente, reloj):
    reloj(MARTES)
    pan = producto(cliente, "Panecillos", racion_g=45, racion="1 panecillo", supermercado="Mercadona")
    cliente.patch(f"/api/productos/{pan}", json={"alternativos": ["Dia"]})
    diario(cliente, "Cena", pan, cantidad="1 panecillo", momento="cena")
    quedan(cliente, pan, 0)
    mover(cliente, "Dia", "2026-12-23")
    mover(cliente, "Mercadona", "2026-12-26")
    mover(cliente, "Mas", "2026-12-30")
    super_, x = todas(cliente)["Panecillos"]
    # en el Dia del miércoles, para llegar al Mercadona del sábado (y su día de margen): las cenas del 22 al 26
    assert (super_, x["necesita"]) == ("Dia", "5 panecillos")


def test_festivo_y_viaje_siguiente(cliente, reloj):
    reloj(datetime(2026, 12, 18, 10))                                  # viernes 18
    a = cliente.post("/api/compra", json={"articulo": "Servilletas", "supermercado": "Mercadona"}).json()
    r = cliente.patch(f"/api/compra/{a['id']}", json={"hecho": True}).json()
    assert (r["despensa"], r["hecho"]) == ("sin_producto", 1)
    m = bloque(cliente, "Mercadona")                                   # el 25 cierra: el jueves 24
    assert (m["fecha"], m["nota"]) == ("2026-12-24", "horario reducido")
    assert cliente.get("/api/compra").json() == []
    assert cliente.patch("/api/compra/viajes/Mercadona", json={"fecha": "2026-12-25"}).status_code == 400
    assert cliente.patch("/api/compra/viajes/Mercadona", json={"fecha": "2026-12-01"}).status_code == 400
    assert cliente.patch("/api/compra/viajes/Lidl", json={"fecha": "2026-12-23"}).status_code == 404


def test_compra_a_medias_avisa_la_rotura(cliente, reloj):
    reloj(MARTES)
    huevos = producto(cliente, "Huevos", racion_g=60, racion="1 huevo", envase="media docena", envase_g=360,
                      supermercado="Mercadona", categoria="proteina")
    leche = producto(cliente, "Leche", envase="brick de 1 l", envase_g=1000, supermercado="Mercadona")
    tortilla = plato(cliente, "Tortilla", {"producto_id": huevos, "cantidad": "2 huevos"},
                     {"producto_id": leche, "gramos": 200})
    menu(cliente, [[("cena", tortilla, 1)]] * 7, semana="2026-12-21")
    menu(cliente, [[("cena", tortilla, 1)]] * 7, semana=None)
    quedan(cliente, huevos, 6)
    quedan(cliente, leche, 0)
    mover(cliente, "Dia", "2026-12-24")
    mover(cliente, "Mas", "2026-12-30")
    assert set(lineas(bloque(cliente, "Mercadona"))) == {"Huevos", "Leche"}
    cliente.post("/api/compra/comprado", json={"producto_id": leche})   # no había huevos
    assert viajes(cliente)["roturas"] == []                              # hoy aún se está comprando
    assert set(lineas(bloque(cliente, "Mercadona", hecho=True))) == {"Huevos"}
    reloj(MARTES + timedelta(days=1))
    [r] = viajes(cliente)["roturas"]
    assert (r["nombre"], r["se_acaba"], r["viaje"]["fecha"]) == ("Huevos", "2026-12-25", "2026-12-29")
    assert r["opciones"] == [{"supermercado": "Dia", "fecha": "2026-12-24", "cuando": "mañana"}]


def test_a_mano_va_en_su_viaje(cliente, reloj):
    reloj(MARTES)
    yogur = producto(cliente, "Yogur", racion_g=125, racion="1 yogur", envase="pack de 4", envase_g=500,
                     supermercado="Mercadona")
    burger = producto(cliente, "Burger", racion_g=150, racion="1 burger", supermercado="Dia")
    diario(cliente, "Yogur", yogur, cantidad="1 yogur", momento="comida")
    quedan(cliente, yogur, 0)
    mover(cliente, "Dia", "2026-12-24")
    cliente.post("/api/compra", json={"articulo": "Servilletas"})
    cliente.post("/api/compra", json={"articulo": "Burger", "cantidad": "2 para el viernes"})
    a = cliente.post("/api/compra", json={"articulo": "Yogur", "cantidad": "2 packs"}).json()
    assert a["producto_id"] == yogur and a["cantidad"] == "2 packs"   # tal cual: no se rehace
    m, d = bloque(cliente, "Mercadona"), bloque(cliente, "Dia")
    assert [x["articulo"] for x in m["a_mano"]] == ["Servilletas"]    # lo «donde sea», en el primero
    assert lineas(m)["Yogur"]["a_mano"]["cantidad"] == "2 packs"      # con su línea, no dos veces
    assert [(x["articulo"], x["producto_id"]) for x in d["a_mano"]] == [("Burger", burger)]
    assert viajes(cliente)["por_comprar"] == 3
    cliente.post("/api/compra/comprado", json={"producto_id": yogur, "envases": 2})
    assert [x["articulo"] for x in cliente.get("/api/compra").json()] == ["Burger", "Servilletas"]


def test_comprar_corregir_y_deshacer(cliente, reloj):
    reloj(MARTES)
    pasta = producto(cliente, "Pasta", envase="paquete de 500 g", envase_g=500, supermercado="Mercadona")
    diario(cliente, "Pasta", pasta, gramos=100, momento="comida")
    r = cliente.post("/api/compra/comprado", json={"producto_id": pasta}).json()   # sin datos: lo de la línea
    assert (r["despensa"], r["sumado"]) == ("iniciado", 2) and r["unidad"] == "envase"   # 7 comidas, 700 g
    ruta = f"/api/compra/comprado/{r['movimiento_id']}"
    assert cliente.patch(ruta, json={"cantidad": 3}).json()["sumado"] == 3
    p = next(x for x in cliente.get("/api/productos").json() if x["id"] == pasta)
    assert p["existencias"] == 3
    assert cliente.delete(ruta).json()["despensa"] == "restado"
    p = next(x for x in cliente.get("/api/productos").json() if x["id"] == pasta)
    assert (p["existencias"], p["estado"]) == (None, "sin_datos")      # vuelve a estar sin datos
    assert cliente.delete(ruta).status_code == 404
    assert cliente.post("/api/compra/comprado", json={"producto_id": 99}).status_code == 404
    nada = producto(cliente, "Sal")
    assert cliente.post("/api/compra/comprado", json={"producto_id": nada}).status_code == 400
    assert cliente.post("/api/compra/comprado", json={"producto_id": nada, "envases": 1}).status_code == 400
    # a mano: suma lo que dice el texto y la fila se va; sin saber cuánto, se queda
    a = cliente.post("/api/compra", json={"articulo": "Pasta", "cantidad": "2 paquetes"}).json()
    r = cliente.patch(f"/api/compra/{a['id']}", json={"hecho": True}).json()
    assert (r["despensa"], r["sumado"], r["movimiento_id"] is not None) == ("iniciado", 2, True)
    m = producto(cliente, "Mandarina", racion_g=80, racion="1 mandarina")
    a = cliente.post("/api/compra", json={"articulo": "Mandarina", "cantidad": "1 malla"}).json()
    assert cliente.patch(f"/api/compra/{a['id']}", json={"hecho": True}).json()["despensa"] == "sin_cantidad"
    r = cliente.patch(f"/api/compra/{a['id']}", json={"hecho": True, "cantidad_comprada": 12}).json()
    assert (r["despensa"], r["sumado"]) == ("iniciado", 12)
    assert cliente.patch(f"/api/compra/{a['id']}", json={"hecho": False}).status_code == 400
    assert cliente.patch("/api/compra/99", json={"hecho": True}).status_code == 404



def test_recuento_de_la_vispera(cliente, reloj):
    reloj(MARTES)
    ids = {}
    for n, envase_g in (("Pasta", 500), ("Arroz", 1000), ("Harina", 1000)):
        ids[n] = producto(cliente, n, envase=f"paquete de {envase_g} g", envase_g=envase_g, supermercado="Mercadona",
                          categoria="cereales")
    yogur = producto(cliente, "Yogur", racion_g=125, racion="1 yogur", envase="pack de 4", envase_g=500,
                     supermercado="Mercadona", categoria="lacteos")
    p = plato(cliente, "Comida", {"producto_id": ids["Pasta"], "gramos": 100}, {"producto_id": ids["Arroz"], "gramos": 100},
              {"producto_id": yogur, "cantidad": "1 yogur"})
    menu(cliente, [[("comida", p, 1)]] * 7, semana="2026-12-21")
    menu(cliente, [[("comida", p, 1)]] * 7, semana=None)
    quedan(cliente, ids["Pasta"], 1.5)    # 750 g para 800: un 30 % menos y cambia en un paquete → se pregunta
    quedan(cliente, ids["Arroz"], 5)      # 5 kg para 800 g: dé igual → no
    quedan(cliente, ids["Harina"], 1)     # nada la gasta → no
    quedan(cliente, yogur, 6)             # 6 para 8: con 4 o con 8 cambia → sí, en yogures (perecedero)
    r = cliente.get("/api/despensa/recuento").json()
    assert r["viaje"]["supermercado"] == "Mercadona"
    assert [(x["nombre"], x["unidad"], x["previsto"]) for x in r["productos"]] == [
        ("Pasta", "envase", 1.5), ("Yogur", "ud", 6)]
    assert r["productos"][0]["pregunta"] == "Pasta: ¿cuántos paquetes quedan? (creo que 1.5)"
    assert bloque(cliente, "Mercadona")["recuento"] == r["productos"]
    r = cliente.post("/api/despensa/recuento", json={"respuestas": [
        {"producto_id": ids["Pasta"], "existencias": 2, "unidad": "envase"}, {"producto_id": yogur, "existencias": 3}]})
    assert r.status_code == 200 and [x["existencias"] for x in r.json()["productos"]] == [2, 3]
    assert cliente.post("/api/despensa/recuento", json={"respuestas": [{"producto_id": 99, "existencias": 1}]}
                        ).status_code == 404
    assert cliente.get("/api/despensa/recuento?viaje=999").status_code == 404


def test_hsn_solo_cuando_hace_falta(cliente, reloj):
    reloj(MARTES)
    whey = producto(cliente, "Whey", supermercado="HSN", categoria="proteina")
    cliente.patch(f"/api/productos/{whey}", json={"vida_util_dias": 365})
    diario(cliente, "Batido", whey, gramos=30, momento="merienda", semana=None)
    quedan(cliente, whey, 1000)                                       # 33 días: sin pedido
    assert "HSN" not in {b["supermercado"] for b in viajes(cliente)["viajes"]}
    quedan(cliente, whey, 300)                                        # 10 batidos: falta el del vie 1
    h = bloque(cliente, "HSN")
    # con 3 días de envío, pedido antes del mar 29; cubre 14 días más el envío (hasta el 15 a mediodía)
    assert (h["fecha"], h["online"], h["id"]) == ("2026-12-29", True, None)
    assert lineas(h)["Whey"]["necesita_g"] == 30 * 24


def test_contrato_viejo_de_jarvis(cliente, reloj):
    """Lo que jarvis lee hoy sigue respondiendo, sacado de la cuenta nueva (se borra con el encargo 53)."""
    reloj(MARTES)
    leche = producto(cliente, "Leche", envase="brick de 1 l", envase_g=1000, supermercado="Mercadona")
    diario(cliente, "Café", leche, gramos=500)
    quedan(cliente, leche, 1)
    plan = {v["supermercado"]: v for v in cliente.get("/api/compra/plan").json()}
    assert [x["nombre"] for x in plan["Mercadona"]["llevar"]] == ["Leche"] and not plan["Mercadona"]["adelantado"]
    assert plan["Mercadona"]["llevar"][0]["cantidad"] == "2 × brick de 1 l"   # 5 desayunos (sin plantilla) − 1 l
    a = cliente.post(f"/api/productos/{leche}/cesta").json()
    assert (a["ya_estaba"], a["cantidad"]) == (False, "2 × brick de 1 l")
    assert cliente.post(f"/api/productos/{leche}/cesta").json()["ya_estaba"]
    assert cliente.post("/api/compra/desde-menu/1").json()["anadidos"] == []
    assert cliente.post("/api/compra/limpiar").json() == {"quitados": 0}
    assert [p["id"] for p in cliente.get("/api/despensa/alertas").json()] == [leche]


def test_lo_casero_no_se_compra(cliente, reloj):
    """Las croquetas de la abuela: cuentan en existencias y menús, pero no salen en la compra (ni línea, ni rotura,
    ni recuento, ni alerta) y no tienen viaje."""
    reloj(MARTES)
    croquetas = producto(cliente, "Croquetas de puchero", no_se_compra=True,
                         vida_util_dias=90)
    leche = producto(cliente, "Leche", envase="brick de 1 l", envase_g=1000, supermercado="Mercadona")
    p = plato(cliente, "Croquetas con leche", {"producto_id": croquetas, "gramos": 150},
              {"producto_id": leche, "gramos": 250})
    menu(cliente, [[("cena", p, 1)]] * 7, semana="2026-12-21")
    quedan(cliente, croquetas, 300)                                   # 2 cenas (mar y mié): falta la del jueves
    quedan(cliente, leche, 0.25)
    mover(cliente, "Mercadona", "2026-12-28")
    v = viajes(cliente)
    assert "Croquetas de puchero" not in todas(cliente) and "Leche" in todas(cliente)
    assert [r["nombre"] for r in v["roturas"]] == ["Leche"]
    assert "Croquetas de puchero" not in {x["nombre"] for b in v["viajes"] for x in b["recuento"]}
    c = next(x for x in cliente.get("/api/productos").json() if x["id"] == croquetas)
    assert (c["no_se_compra"], c["vida_util"], c["va_en"], c["se_acaba"]) == (True, 90, None, "2026-12-24")
    assert (c["unidad"], c["existencias"]) == ("g", 300)              # cuenta en existencias
    assert croquetas not in {x["id"] for x in cliente.get("/api/despensa/alertas").json()}
    # se vuelve a comprar: sale como cualquier otro («donde sea», en el primer viaje)
    r = cliente.patch(f"/api/productos/{croquetas}", json={"no_se_compra": False})
    assert r.status_code == 200 and r.json()["no_se_compra"] is False and r.json()["va_en"]
    assert "Croquetas de puchero" in todas(cliente)


def test_cambiar_producto_entero_con_vida_util_y_no_se_compra(cliente, reloj):
    """El PUT (la herramienta despensa de Jarvis, accion cambiar) acepta vida_util_dias y no_se_compra; sin ellos,
    los conserva, como el supermercado."""
    reloj(MARTES)
    datos = {"nombre": "Croquetas de puchero", "kcal": 220, "proteina": 8, "hidratos": 20, "grasa": 12}
    i = cliente.post("/api/productos", json=datos).json()["id"]
    p = cliente.get("/api/productos").json()[0]
    assert (p["categoria"], p["vida_util"], p["vida_util_dias"], p["no_se_compra"]) == ("otros", 7, None, False)
    r = cliente.put(f"/api/productos/{i}", json={**datos, "vida_util_dias": 90, "no_se_compra": True})
    assert r.status_code == 200, r.text
    assert (r.json()["vida_util"], r.json()["vida_util_dias"], r.json()["no_se_compra"]) == (90, 90, True)
    r = cliente.put(f"/api/productos/{i}", json={**datos, "nota": "la de la abuela"}).json()
    assert (r["nota"], r["vida_util"], r["no_se_compra"]) == ("la de la abuela", 90, True)
    r = cliente.put(f"/api/productos/{i}", json={**datos, "vida_util_dias": None}).json()
    assert (r["vida_util"], r["vida_util_dias"], r["no_se_compra"]) == (7, None, True)   # null: la de su categoría
    assert cliente.put(f"/api/productos/{i}", json={**datos, "vida_util_dias": 0}).status_code == 422


# --- migración ---------------------------------------------------------------------------------------------------
ESQUEMA_VIEJO = """
CREATE TABLE perfil (id INTEGER PRIMARY KEY CHECK (id = 1), datos TEXT NOT NULL);
CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, marca TEXT,
    codigo TEXT UNIQUE, kcal REAL NOT NULL, proteina REAL NOT NULL, hidratos REAL NOT NULL, grasa REAL NOT NULL,
    azucares REAL, fibra REAL, sal REAL, racion_g REAL, racion TEXT, fuente TEXT NOT NULL, nota TEXT,
    categoria TEXT, foto TEXT, envase TEXT, envase_g REAL, supermercado TEXT,
    existencias_g REAL, unidad TEXT, consumo_extra_g REAL NOT NULL DEFAULT 0,
    ajuste REAL NOT NULL DEFAULT 1, ultima_actualizacion TEXT, existencias_motivo TEXT, cesta_auto TEXT,
    vida_util_dias INTEGER, alternativos TEXT, acopio_ciclos INTEGER NOT NULL DEFAULT 1);
CREATE TABLE platos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL UNIQUE, kcal REAL NOT NULL,
    proteina REAL NOT NULL, hidratos REAL NOT NULL, grasa REAL NOT NULL, ingredientes TEXT NOT NULL DEFAULT '[]',
    preparacion TEXT, nota TEXT, tipo TEXT, porciones TEXT NOT NULL DEFAULT '[]');
CREATE TABLE menus (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, semana TEXT, dias TEXT NOT NULL,
    autor TEXT NOT NULL DEFAULT 'eloy');
CREATE TABLE compra (id INTEGER PRIMARY KEY, articulo TEXT NOT NULL, cantidad TEXT,
    hecho INTEGER NOT NULL DEFAULT 0, origen TEXT, supermercado TEXT, producto_id INTEGER, sumado_g REAL);
CREATE TABLE ultimas_compras (supermercado TEXT PRIMARY KEY, fecha TEXT NOT NULL);
"""
CUANDO = datetime(2026, 12, 22, 19, 50)


def bd_del_22(ruta: Path) -> dict:
    """La BD de antes del cambio con la despensa y la lista de Eloy del 22/12 (tests/datos)."""
    datos = json.loads((Path(__file__).parent / "datos" / "compra-2026-12-22.json").read_text())
    c = sqlite3.connect(ruta)
    c.executescript(ESQUEMA_VIEJO)
    for p in datos["productos"]:
        fila = {**p, "kcal": 0, "proteina": 0, "hidratos": 0, "grasa": 0, "fuente": "etiqueta",
                "ultima_actualizacion": CUANDO.isoformat() if p["existencias_g"] is not None else None}
        c.execute(f"INSERT INTO productos ({', '.join(fila)}) VALUES ({', '.join('?' * len(fila))})", tuple(fila.values()))
    for a in datos["compra"]:
        c.execute(f"INSERT INTO compra ({', '.join(a)}) VALUES ({', '.join('?' * len(a))})", tuple(a.values()))
    c.executemany("INSERT INTO ultimas_compras VALUES (?, ?)", datos["ultimas_compras"].items())
    # uno con ajuste y sin poner al día: se descuenta con el código de antes y el ajuste pasa al extra
    c.execute("UPDATE productos SET ajuste = 2, consumo_extra_g = 70, ultima_actualizacion = ? WHERE id = 23",
              ((CUANDO - timedelta(days=1)).isoformat(),))
    c.commit()
    c.close()
    return datos


def test_migracion_sin_perder_existencias(tmp_path, monkeypatch):
    ruta = tmp_path / "salud.db"
    datos = bd_del_22(ruta)
    from app import compra
    c = sqlite3.connect(ruta)
    c.row_factory = sqlite3.Row
    c.executescript(compra.ESQUEMA)
    avisos = compra.migrar(c, CUANDO)
    assert avisos == ["Mandarinas: ajuste ×2 pasa al consumo extra (140 g/semana)"]
    antes = {p["id"]: p["existencias_g"] for p in datos["productos"]}
    antes[23] -= 70 / 7 * 2                                            # un día de su extra, ×2
    despues = {f["id"]: f["existencias_g"] for f in c.execute("SELECT id, existencias_g FROM productos")}
    assert despues == antes
    columnas = {f["name"] for f in c.execute("PRAGMA table_info(productos)")}
    assert not columnas & {"cesta_auto", "existencias_motivo", "ajuste", "acopio_ciclos"}
    assert not c.execute("SELECT name FROM sqlite_master WHERE name = 'ultimas_compras'").fetchone()
    # un recuento inicial por producto con existencias, con lo que había
    recuentos = {f["producto_id"]: f["gramos"] for f in c.execute("SELECT * FROM movimientos WHERE tipo = 'recuento'")}
    assert recuentos == {i: g for i, g in despues.items() if g is not None}
    # viajes: los del 22 hechos y el siguiente de cada súper (Mas a 14 días)
    viajes = {(f["supermercado"], f["fecha"], bool(f["hecho_en"])) for f in c.execute("SELECT * FROM viajes")}
    assert viajes == {("Dia", "2026-12-22", True), ("Mercadona", "2026-12-22", True), ("Mas", "2026-12-22", True),
                      ("Dia", "2026-12-29", False), ("Mercadona", "2026-12-29", False), ("Mas", "2027-01-05", False)}
    # de la lista se queda lo apuntado a mano (con o sin producto) y lo sin producto; lo comprado, a movimientos
    quedan = {f["id"] for f in c.execute("SELECT id FROM compra")}
    esperado = {a["id"] for a in datos["compra"] if not a["hecho"] and (
        a["producto_id"] is None or a["origen"] == "a mano" and not a["cantidad"].startswith("ya no hace falta"))}
    assert quedan == esperado
    compras = c.execute("SELECT count(*) FROM movimientos WHERE tipo = 'compra'").fetchone()[0]
    assert compras == sum(1 for a in datos["compra"] if a["hecho"] and a["producto_id"] and a["sumado_g"] is not None)
    assert compra.migrar(c, CUANDO) == []                              # una sola vez
    c.close()
    # y la app arranca con ella
    import importlib
    from fastapi.testclient import TestClient
    monkeypatch.setenv("SALUD_DATOS", str(tmp_path))
    import app.main
    importlib.reload(app.main)
    monkeypatch.setattr(app.main, "_ahora", lambda: CUANDO)
    cliente = TestClient(app.main.app)
    l = cliente.get("/api/compra/viajes").json()
    # los del 22 siguen siendo los de hoy (con lo comprado); los siguientes, el 29 y el 5
    assert [(b["supermercado"], b["fecha"], b["hecho"]) for b in l["viajes"] if not b["online"]] == [
        ("Dia", "2026-12-22", True), ("Mercadona", "2026-12-22", True), ("Mas", "2026-12-22", True),
        ("Dia", "2026-12-29", False), ("Mercadona", "2026-12-29", False), ("Mas", "2027-01-05", False)]


class _CortaEn:
    """Una conexión que falla al llegar a una sentencia, como si se cortase el arranque a medias."""
    def __init__(self, c, corte):
        self.c, self.corte = c, corte

    def execute(self, sql, *args):
        if sql.startswith(self.corte):
            raise sqlite3.OperationalError("corte simulado")
        return self.c.execute(sql, *args)

    def commit(self):
        self.c.commit()

    def rollback(self):
        self.c.rollback()


def volcado(ruta):
    c = sqlite3.connect(ruta)
    try:
        return list(c.iterdump())
    finally:
        c.close()


def test_migracion_cortada_a_medias_no_deja_nada_y_se_repite(tmp_path):
    """Si falla a medias (tras borrar columnas y antes del final) la BD queda como estaba y el siguiente arranque la
    hace entera, igual que si no se hubiese cortado (encargo 54)."""
    ruta = tmp_path / "salud.db"
    bd_del_22(ruta)
    from app import compra
    c = sqlite3.connect(ruta)
    c.row_factory = sqlite3.Row
    c.executescript(compra.ESQUEMA)
    antes = volcado(ruta)
    try:
        compra.migrar(_CortaEn(c, "DROP TABLE IF EXISTS ultimas_compras"), CUANDO)
        raise AssertionError("tenía que fallar")
    except sqlite3.OperationalError:
        pass
    assert volcado(ruta) == antes                                      # ni columnas borradas ni movimientos
    assert compra.migrar(c, CUANDO) == ["Mandarinas: ajuste ×2 pasa al consumo extra (140 g/semana)"]
    assert c.execute("SELECT count(*) FROM movimientos WHERE tipo = 'recuento'").fetchone()[0] == sum(
        1 for f in c.execute("SELECT existencias_g FROM productos") if f[0] is not None)
    assert compra.migrar(c, CUANDO) == []
    c.close()


def test_migracion_sin_ultimas_compras_ni_fecha(tmp_path):
    """Una BD vieja sin `ultimas_compras` o con existencias sin fecha también migra (nada se da por hecho)."""
    ruta = tmp_path / "salud.db"
    bd_del_22(ruta)
    c = sqlite3.connect(ruta)
    c.execute("DROP TABLE ultimas_compras")
    c.execute("UPDATE productos SET ultima_actualizacion = NULL WHERE id = 1")
    c.commit()
    from app import compra
    c.row_factory = sqlite3.Row
    c.executescript(compra.ESQUEMA)
    compra.migrar(c, CUANDO)
    assert {(f["supermercado"], f["hecho_en"]) for f in c.execute("SELECT * FROM viajes")} == {
        ("Dia", None), ("Mercadona", None), ("Mas", None)}
    assert c.execute("SELECT existencias_g FROM productos WHERE id = 1").fetchone()[0] is not None
    c.close()


def test_nada_de_tests_queda_fuera_de_git():
    """El despliegue del encargo 52 falló porque `datos/` del .gitignore dejó fuera tests/datos: los tests pasaban
    aquí y en el servidor no estaba el fichero. Nada de tests/ puede estar ignorado."""
    import shutil
    import subprocess
    import pytest
    raiz = Path(__file__).parent.parent
    if not shutil.which("git") or not (raiz / ".git").exists():
        pytest.skip("sin git")
    r = subprocess.run(["git", "-C", str(raiz), "ls-files", "--others", "--ignored", "--exclude-standard", "tests"],
                       capture_output=True, text=True, check=True)
    ignorados = [f for f in r.stdout.split() if "__pycache__" not in f]
    assert ignorados == []


def test_migracion_no_se_compra(tmp_path, monkeypatch):
    """(encargo 57) La BD de antes gana `productos.no_se_compra` (0) al arrancar, sin tocar lo demás."""
    import importlib
    ruta = tmp_path / "salud.db"
    bd_del_22(ruta)
    monkeypatch.setenv("SALUD_DATOS", str(tmp_path))
    import app.main
    importlib.reload(app.main)
    c = sqlite3.connect(ruta)
    assert {f[0] for f in c.execute("SELECT DISTINCT no_se_compra FROM productos")} == {0}
    c.close()
