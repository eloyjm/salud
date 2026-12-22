"""Viajes al súper: cuándo ir a cada uno y qué llevar (docs/estudio-viajes-compra.md, pasos 1-4)."""
import importlib
import sqlite3
from datetime import datetime

from test_existencias import LUNES, plato, producto, quedan, reloj  # noqa: F401 (reloj es un fixture)


def plan(cliente):
    return {v["supermercado"]: v for v in cliente.get("/api/compra/plan").json()}


def lleva(viaje):
    return {x["nombre"]: x["cantidad"] for x in viaje["llevar"]}


def leche(cliente, envases):
    """Leche del Mercadona: medio brick al día."""
    i = producto(cliente, "Leche", envase="brick de 1 l", envase_g=1000, supermercado="Mercadona", categoria="lacteos")
    cliente.patch(f"/api/productos/{i}", json={"consumo_extra_semanal": 3.5})
    quedan(cliente, i, envases)
    return i


def test_sin_datos_va_por_costumbre(cliente, reloj):
    p = plan(cliente)   # lunes 14: Dia y Mercadona cada 7 días, Mas cada 14, HSN solo cuando hace falta
    assert [v["supermercado"] for v in cliente.get("/api/compra/plan").json()] == ["Dia", "Mercadona", "Mas", "HSN"]
    assert (p["Dia"]["fecha"], p["Dia"]["por"], p["Dia"]["motivo"]) == ("2026-12-21", "costumbre", "costumbre: cada 7 días")
    assert (p["Mercadona"]["fecha"], p["Mas"]["fecha"], p["Mas"]["siguiente"]) == ("2026-12-21", "2026-12-28", "2027-01-11")
    assert (p["HSN"]["fecha"], p["HSN"]["online"], p["HSN"]["llevar"]) == (None, True, [])
    assert not any(v["adelantado"] for v in p.values())


def test_lo_que_se_acaba_adelanta_el_viaje(cliente, reloj):
    leche(cliente, 2)   # 4 días: se acaba el viernes; perecedera, un día antes → jueves 17
    m = plan(cliente)["Mercadona"]
    assert (m["fecha"], m["cuando"], m["dias"], m["por"], m["adelantado"]) == ("2026-12-17", "jue 17", 3, "se_acaba", True)
    assert m["motivo"] == "se acaba Leche vie 18" and m["siguiente"] == "2026-12-24"
    # cubre hasta el viaje siguiente y un día de margen, a mediodía (el viernes 25: 11 días y 4 h, 5,6 l), para que lo
    # comprado no haga adelantar ese viaje; hay 2
    assert lleva(m) == {"Leche": "4 × brick de 1 l · necesitas ~5,6 l, tienes ~2 l"}
    assert plan(cliente)["Dia"]["fecha"] == "2026-12-21"   # los demás, a lo suyo


def test_domingos_y_festivos_van_el_dia_anterior(cliente, reloj):
    i = leche(cliente, 3.5)   # 7 días: tendría que ir el domingo 20
    m = plan(cliente)["Mercadona"]
    assert (m["fecha"], m["motivo"]) == ("2026-12-19", "se acaba Leche lun 21; dom 20 cierra")
    reloj(datetime(2026, 12, 21, 8))
    quedan(cliente, i, 2.5)   # 5 días: tendría que ir el viernes 25, Navidad
    m = plan(cliente)["Mercadona"]
    assert (m["fecha"], m["nota"]) == ("2026-12-24", "horario reducido") and m["motivo"].endswith("vie 25 cierra")


def test_el_festivo_no_adelanta_lo_que_aguanta_hasta_el_dia_siguiente(cliente, reloj):
    reloj(datetime(2026, 12, 21, 20))
    i = leche(cliente, 2.5)   # se acaba el sábado 26 a las 20: el viernes (su día de margen) cierra
    m = plan(cliente)["Mercadona"]
    assert (m["fecha"], m["motivo"]) == ("2026-12-26", "se acaba Leche sáb 26")   # el sábado llega; no el jueves
    quedan(cliente, i, 2.25)   # el sábado a las 8, antes de que abra: entonces sí, el jueves
    m = plan(cliente)["Mercadona"]
    assert (m["fecha"], m["motivo"]) == ("2026-12-24", "se acaba Leche sáb 26; vie 25 cierra")


def test_lo_de_donde_sea_va_al_primer_viaje_que_llega(cliente, reloj):
    leche(cliente, 2)   # Mercadona el jueves 17
    platano = producto(cliente, "Plátano", racion_g=120, racion="1 plátano", categoria="fruta_verdura")
    cliente.patch(f"/api/productos/{platano}", json={"consumo_extra_semanal": 14})
    quedan(cliente, platano, 10)   # 5 días: llega el jueves (el Dia, el lunes, no)
    p = plan(cliente)
    assert "Plátano" in lleva(p["Mercadona"]) and p["Mercadona"]["fecha"] == "2026-12-17"
    assert next(x for x in p["Mercadona"]["llevar"] if x["nombre"] == "Plátano")["movil"]
    quedan(cliente, platano, 4)   # 2 días: no llega ninguno, aprieta el más cercano (Mercadona) al martes
    p = plan(cliente)
    assert p["Mercadona"]["fecha"] == "2026-12-15" and p["Mercadona"]["motivo"] == "se acaba Plátano mié 16"


def test_alternativos_al_primero_que_llega_y_si_empatan_al_preferido(cliente, reloj):
    pan = producto(cliente, "Panecillos", racion_g=45, racion="1 panecillo", supermercado="Dia")
    r = cliente.patch(f"/api/productos/{pan}", json={"alternativos": ["Mercadona"], "consumo_extra_semanal": 14})
    assert r.json()["alternativos"] == ["Mercadona"]
    quedan(cliente, pan, 12)   # 6 días: se acaba el domingo
    p = plan(cliente)   # Dia y Mercadona por costumbre el lunes 21: no llega ninguno; aprieta el preferido
    assert "Panecillos" in lleva(p["Dia"]) and p["Dia"]["fecha"] == "2026-12-19" and not p["Mercadona"]["llevar"]
    leche(cliente, 2)   # Mercadona el jueves: llega antes
    p = plan(cliente)
    assert "Panecillos" in lleva(p["Mercadona"]) and p["Dia"]["fecha"] == "2026-12-21"


def test_el_mas_cada_14_dias_cubre_su_ciclo_sin_acopio(cliente, reloj):
    passata = producto(cliente, "Passata", envase="botella de 690 g", envase_g=690, supermercado="Mas")
    p = cliente.get("/api/productos").json()[0]
    assert (p["vida_util"], p["acopio_ciclos"]) == (180, 1)   # salsas; aunque dure, no es de acopio si no se marca
    cliente.patch(f"/api/productos/{passata}", json={"consumo_extra_semanal": 1})
    quedan(cliente, passata, 3)   # 21 días: no aguanta hasta el viaje siguiente (14 + 14)
    m = plan(cliente)["Mas"]
    assert (m["fecha"], m["por"]) == ("2026-12-28", "costumbre")
    # hasta el viaje siguiente al de dentro de 14 días: 28 días (sus dos semanas), 4 botellas
    assert lleva(m) == {"Passata": "1 × botella de 690 g · necesitas ~2,8 kg, tienes ~2,1 kg"}
    assert m["llevar"][0]["acopio_ciclos"] == 1


def test_lo_marcado_de_acopio_para_mas_viajes(cliente, reloj):
    passata = producto(cliente, "Passata", envase="botella de 690 g", envase_g=690, supermercado="Mas")
    r = cliente.patch(f"/api/productos/{passata}", json={"consumo_extra_semanal": 1, "acopio_ciclos": 2}).json()
    assert r["acopio_ciclos"] == 2
    quedan(cliente, passata, 3)
    m = plan(cliente)["Mas"]   # dos ciclos después del viaje de dentro de 14 días, a mediodía: 42 días y 4 h
    assert lleva(m) == {"Passata": "3 × botella de 690 g · necesitas ~4,2 kg, tienes ~2,1 kg"}
    assert m["llevar"][0]["acopio_ciclos"] == 2
    # cambiar el producto entero (lo que hace Jarvis) sin mandar acopio_ciclos lo conserva; mandándolo, lo cambia
    cuerpo = {"nombre": "Passata", "kcal": 100, "proteina": 10, "hidratos": 5, "grasa": 2, "envase": "botella de 690 g",
              "envase_g": 690}
    assert cliente.put(f"/api/productos/{passata}", json=cuerpo).json()["acopio_ciclos"] == 2
    assert cliente.put(f"/api/productos/{passata}", json={**cuerpo, "acopio_ciclos": 1}).json()["acopio_ciclos"] == 1
    assert cliente.patch(f"/api/productos/{passata}", json={"acopio_ciclos": 0}).status_code == 422
    assert cliente.patch(f"/api/productos/{passata}", json={"acopio_ciclos": 4}).status_code == 422


def test_el_acopio_como_mucho_su_vida_util(cliente, reloj):
    i = leche(cliente, 2)   # jueves 17: 3 días + 7 de ciclo
    cliente.patch(f"/api/productos/{i}", json={"acopio_ciclos": 3, "vida_util_dias": 10})
    # 3 ciclos serían 21 días después del viaje; la leche aguanta 10, más el día de margen: hasta el domingo 28 a
    # mediodía, 14 días y 4 h, 7,1 l
    assert lleva(plan(cliente)["Mercadona"]) == {"Leche": "6 × brick de 1 l · necesitas ~7,1 l, tienes ~2 l"}


def test_lo_perecedero_como_mucho_su_vida_util(cliente, reloj):
    i = leche(cliente, 2)   # jueves 17: 3 días + 7 de ciclo
    cliente.patch(f"/api/productos/{i}", json={"vida_util_dias": 4})   # 4 días y el de margen: el martes 22 a mediodía
    assert lleva(plan(cliente)["Mercadona"]) == {"Leche": "3 × brick de 1 l · necesitas ~4,1 l, tienes ~2 l"}
    a = cliente.post(f"/api/productos/{i}/cesta").json()   # la cesta, igual: una sola cuenta
    assert a["cantidad"].startswith("3 × brick")


def test_hsn_se_pide_con_los_dias_de_envio(cliente, reloj):
    whey = producto(cliente, "Whey", envase="bolsa de 1 kg", envase_g=1000, supermercado="HSN")
    cliente.patch(f"/api/productos/{whey}", json={"consumo_extra_semanal": .21, "vida_util_dias": 365})
    quedan(cliente, whey, .3)   # 10 días: se acaba el jueves 24 a las 8; con 3 de envío, pedido el lunes llegaría
    h = plan(cliente)["HSN"]    # tarde (a mediodía): el domingo 20, que en lo online también vale
    assert (h["fecha"], h["online"], h["motivo"]) == ("2026-12-20", True, "se acaba Whey jue 24 (envío ~3 días)")
    # 6 días + 14 del ciclo + 3 de envío, hasta mediodía
    assert lleva(h) == {"Whey": "1 × bolsa de 1 kg · necesitas ~695 g, tienes ~300 g"}


def test_la_ultima_compra_marca_la_costumbre(cliente, reloj):
    a = cliente.post("/api/compra", json={"articulo": "Papel", "supermercado": "Mas"}).json()
    assert plan(cliente)["Mas"]["apuntados"] == [{"id": a["id"], "articulo": "Papel", "cantidad": None}]
    cliente.patch(f"/api/compra/{a['id']}", json={"hecho": True})
    reloj(datetime(2026, 12, 22, 8))
    m = plan(cliente)["Mas"]   # sin compra apuntada, dentro de 14 días desde hoy; comprado el 14, el 28
    assert (m["fecha"], m["motivo"], m["apuntados"]) == ("2026-12-28", "costumbre: cada 14 días (última compra lun 14)", [])


def test_cadencia_del_perfil(cliente, reloj):
    assert cliente.patch("/api/perfil", json={"cadencia_compra": {"Lidl": 3}}).status_code == 400
    assert cliente.patch("/api/perfil", json={"cadencia_compra": {"Dia": 0}}).status_code == 400
    assert cliente.patch("/api/perfil", json={"cadencia_compra": {"Dia": 3}, "envio_dias": {"HSN": 5}}).status_code == 200
    assert plan(cliente)["Dia"]["fecha"] == "2026-12-17"


def test_sin_datos_se_revisa_y_lo_apuntado_sin_super_va_al_primer_viaje(cliente, reloj):
    nueces = producto(cliente, "Nueces", envase="bolsa de 200 g", envase_g=200, supermercado="Mercadona")
    cliente.post("/api/compra", json={"articulo": "Patatas", "cantidad": "2 kg"})
    leche(cliente, 2)
    m = plan(cliente)["Mercadona"]
    assert m["revisar"] == [{"producto_id": nueces, "nombre": "Nueces"}]
    assert [x["articulo"] for x in m["apuntados"]] == ["Patatas"]


def test_vida_util_por_categoria(cliente, reloj):
    for nombre, cat, dias in (("Yogur", "lacteos", 7), ("Pasta", "cereales", 60), ("Cosa", "otros", 7)):
        i = producto(cliente, nombre, categoria=cat)
        assert next(p for p in cliente.get("/api/productos").json() if p["id"] == i)["vida_util"] == dias
    r = cliente.patch(f"/api/productos/{i}", json={"vida_util_dias": 40}).json()
    assert (r["vida_util_dias"], r["vida_util"]) == (40, 40)
    assert cliente.patch(f"/api/productos/{i}", json={"alternativos": ["Lidl"]}).status_code == 422


def test_migracion(tmp_path, monkeypatch):
    """Una BD de antes (sin acopio_ciclos) con los productos de Eloy: solo la passata queda de acopio."""
    c = sqlite3.connect(tmp_path / "salud.db")
    c.execute("CREATE TABLE productos (id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, marca TEXT, codigo TEXT UNIQUE, "
              "kcal REAL NOT NULL, proteina REAL NOT NULL, hidratos REAL NOT NULL, grasa REAL NOT NULL, azucares REAL, "
              "fibra REAL, sal REAL, racion_g REAL, racion TEXT, fuente TEXT NOT NULL, nota TEXT, categoria TEXT, "
              "foto TEXT, envase TEXT, envase_g REAL, supermercado TEXT, existencias_g REAL, unidad TEXT, "
              "consumo_extra_g REAL NOT NULL DEFAULT 0, ajuste REAL NOT NULL DEFAULT 1, ultima_actualizacion TEXT, "
              "existencias_motivo TEXT, cesta_auto TEXT, vida_util_dias INTEGER, alternativos TEXT)")
    for i, nombre, s in ((7, "Puré de tomate (passata)", "Mas"), (9, "Caldo de pollo", "Mercadona"),
                         (11, "Estrellitas (pasta para sopa)", "Mas"), (14, "Whey Protein Isolate sin sabor", "HSN")):
        c.execute("INSERT INTO productos (id, nombre, kcal, proteina, hidratos, grasa, fuente, supermercado, categoria) "
                  "VALUES (?, ?, 1, 1, 1, 1, 'etiqueta', ?, 'otros')", (i, nombre, s))
    c.commit()
    c.close()
    monkeypatch.setenv("SALUD_DATOS", str(tmp_path))
    import app.main
    importlib.reload(app.main)
    importlib.reload(app.main)   # repetible: la segunda vez no toca nada
    c = sqlite3.connect(tmp_path / "salud.db")
    assert dict(c.execute("SELECT id, acopio_ciclos FROM productos")) == {7: 2, 9: 1, 11: 1, 14: 1}


# --- el caso de Eloy del martes 22/12 (encargo 50) -----------------------------------------------------------------
MARTES = datetime(2026, 12, 22, 19, 5)   # vuelve de Mercadona (18:13) con el ticket marcado


def caso_22_12(cliente):
    """Su despensa y sus menús de ese día, reducidos a lo que movía el plan: el menú de la semana del 21 (hasta el
    domingo) y la plantilla para la siguiente, que aún no tiene menú."""
    jamon = producto(cliente, "Jamón cocido extra", racion_g=15, racion="1 loncha", envase="paquete de 225 g",
                     envase_g=225, supermercado="Dia", categoria="proteina")
    queso = producto(cliente, "Queso fresco light", racion_g=125, racion="1 bola", supermercado="Mercadona",
                     categoria="lacteos")
    masa = producto(cliente, "Masa fresca de pizza", racion_g=280, racion="1 masa", envase="pack de 2 masas",
                    envase_g=560, supermercado="Mercadona", categoria="cereales")
    mini = producto(cliente, "Mini pizzas Fiesta", racion_g=30, racion="1 minipizza", envase="caja de 9",
                    envase_g=270, supermercado="Mercadona", categoria="cereales")
    platano = producto(cliente, "Plátano", racion_g=110, racion="1 plátano", categoria="fruta_verdura")
    burger = producto(cliente, "Burger Maestra", racion_g=125, racion="1 burger", supermercado="Dia")
    picos = producto(cliente, "Picos de pan", envase="bolsa de 250 g", envase_g=250, supermercado="Dia",
                     categoria="cereales")
    tortilla = plato(cliente, "Mini pizza de tortilla", {"producto_id": jamon, "gramos": 45})
    piadina = plato(cliente, "Pizza de piadina", {"producto_id": jamon, "gramos": 112})
    casera = plato(cliente, "Pizza casera", {"producto_id": masa, "gramos": 280}, {"producto_id": queso, "gramos": 125},
                   {"producto_id": jamon, "gramos": 225})
    fiesta = plato(cliente, "Minipizzas", {"producto_id": mini, "gramos": 90})
    fruta = plato(cliente, "Plátano", {"producto_id": platano, "gramos": 110})
    desayuno = plato(cliente, "Café con leche y jamón", {"producto_id": jamon, "gramos": 90})

    def dia(*tomas):
        return [{"momento": m, "plato_id": p, "raciones": r} for m, p, r in tomas]
    semana = [dia(("comida", tortilla, 1)),
              dia(("comida", tortilla, 1), ("merienda", fruta, 2), ("cena", piadina, 1)),
              dia(("comida", tortilla, 1), ("merienda", fruta, 1), ("cena", casera, 1)),
              dia(("comida", tortilla, 1), ("merienda", fruta, 2)),
              dia(("merienda", fruta, 2)),
              dia(("comida", tortilla, 1), ("merienda", fruta, 1), ("cena", fiesta, 2)),
              dia(("comida", tortilla, 1), ("cena", piadina, 1))]
    base = [("desayuno", desayuno, 1), ("comida", tortilla, 1), ("merienda", fruta, 1)]
    plantilla = [dia(*base, ("cena", casera, 1)), dia(*base, ("cena", fiesta, 1)), dia(*base, ("cena", casera, 1)),
                 dia(*base, ("cena", piadina, 1)), dia(*base), dia(*base, ("cena", piadina, 1)), dia(*base)]
    cliente.post("/api/menus", json={"nombre": "Semana base", "dias": plantilla})
    cliente.post("/api/menus", json={"nombre": "Semana 21/12", "semana": "2026-12-21", "dias": semana})
    for i, n in ((jamon, 3.5), (queso, 1), (masa, 1), (mini, 6), (platano, 9), (burger, 0), (picos, 0)):
        quedan(cliente, i, n)
    # el ticket de Mercadona de las 18:13 (de lo que no movía el plan), marcado: ese es su viaje de esta semana
    a = cliente.post("/api/compra", json={"articulo": "Nueces", "supermercado": "Mercadona"}).json()
    cliente.patch(f"/api/compra/{a['id']}", json={"hecho": True})
    return {"jamon": jamon, "queso": queso, "platano": platano, "burger": burger, "picos": picos}


def test_caso_del_22_12(cliente, reloj):
    reloj(MARTES)
    caso_22_12(cliente)
    p = plan(cliente)
    m, d = p["Mercadona"], p["Dia"]
    # Antes: Mercadona y Dia el jueves 24. El queso fresco y la masa se gastan en la pizza del miércoles y no hacen
    # falta hasta la de la plantilla del lunes 28; el domingo cierra y el lunes llega: el lunes, no el jueves
    assert (m["fecha"], m["motivo"], m["costumbre"]) == ("2026-12-28", "se acaba Masa fresca de pizza lun 28",
                                                         "2026-12-29")
    queso = next(x for x in m["llevar"] if x["nombre"] == "Queso fresco light")
    assert queso["se_acaba"] == "2026-12-28" and queso["dias_restantes"] == 3.5   # la media decía el viernes
    assert lleva(m)["Masa fresca de pizza"] == "1 × pack de 2 masas · necesitas 3 masas, tienes 1 masa"
    # El jamón (3,5 paquetes) cubre lo que queda de semana (~2,8) y la plantilla hasta la cena del lunes 28
    assert (d["fecha"], d["motivo"]) == ("2026-12-28", "se acaba Jamón cocido extra lun 28")
    # Lo agotado que nada gasta no fuerza viaje ni va en «llevar»: «revisar»
    assert {x["nombre"] for x in d["revisar"]} == {"Burger Maestra", "Picos de pan"}
    assert not {"Burger Maestra", "Picos de pan"} & set(lleva(d))
    assert not d["apuntados"]   # la cesta automática los añadió (agotados), pero en el plan solo se revisan
    picos = next(a["id"] for a in cliente.get("/api/compra").json() if a["articulo"] == "Picos de pan")
    cliente.delete(f"/api/compra/{picos}")
    cliente.post("/api/compra", json={"articulo": "Picos de pan", "supermercado": "Dia"})
    assert [x["articulo"] for x in plan(cliente)["Dia"]["apuntados"]] == ["Picos de pan"]   # a mano, sí
    # Los 9 plátanos llegan hasta el miércoles 30: van en el primer viaje (lunes), no antes
    assert "Plátano" in lleva(d) and next(x for x in d["llevar"] if x["nombre"] == "Plátano")["se_acaba"] == "2026-12-31"
    assert not any(v["fecha"] and v["fecha"] < "2026-12-28" for v in p.values())


def test_lo_comprado_en_el_viaje_no_adelanta_el_siguiente(cliente, reloj):
    """El círculo: lo que manda el plan cubre hasta el viaje siguiente con su margen, así que comprado eso, el
    siguiente viaje va por costumbre."""
    reloj(MARTES)
    caso_22_12(cliente)
    reloj(datetime(2026, 12, 28, 10))   # el lunes 28, en el Mercadona y en el Dia: compra lo que dice el plan
    for v in cliente.get("/api/compra/plan").json():
        if v["fecha"] == "2026-12-28":
            for x in v["llevar"]:
                a = cliente.post(f"/api/productos/{x['producto_id']}/cesta").json()
                cliente.patch(f"/api/compra/{a['id']}", json={"hecho": True, "supermercado": v["supermercado"]})
    p = plan(cliente)
    for s in ("Dia", "Mercadona"):
        assert (p[s]["fecha"], p[s]["por"]) == ("2027-01-04", "costumbre"), p[s]
