"""Viajes al súper: cuándo ir a cada uno y qué llevar (docs/estudio-viajes-compra.md, pasos 1-4)."""
import importlib
import sqlite3
from datetime import datetime

from test_existencias import LUNES, producto, quedan, reloj  # noqa: F401 (reloj es un fixture)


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
    # cubre hasta el viaje siguiente: 3 + 7 días = 5 bricks, hay 2
    assert lleva(m) == {"Leche": "3 × brick de 1 l · necesitas ~5 l, tienes ~2 l"}
    assert plan(cliente)["Dia"]["fecha"] == "2026-12-21"   # los demás, a lo suyo


def test_domingos_y_festivos_van_el_dia_anterior(cliente, reloj):
    i = leche(cliente, 3.5)   # 7 días: tendría que ir el domingo 20
    m = plan(cliente)["Mercadona"]
    assert (m["fecha"], m["motivo"]) == ("2026-12-19", "se acaba Leche lun 21; dom 20 cierra")
    reloj(datetime(2026, 12, 21, 8))
    quedan(cliente, i, 2.5)   # 5 días: tendría que ir el viernes 25, Navidad
    m = plan(cliente)["Mercadona"]
    assert (m["fecha"], m["nota"]) == ("2026-12-24", "horario reducido") and m["motivo"].endswith("vie 25 cierra")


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
    m = plan(cliente)["Mas"]   # dos ciclos después del viaje de dentro de 14 días = 42 días, 6 botellas
    assert lleva(m) == {"Passata": "3 × botella de 690 g · necesitas ~4,1 kg, tienes ~2,1 kg"}
    assert m["llevar"][0]["acopio_ciclos"] == 2
    # cambiar el producto entero (lo que hace Jarvis) sin mandar acopio_ciclos lo conserva; mandándolo, lo cambia
    cuerpo = {"nombre": "Passata", "kcal": 100, "proteina": 10, "hidratos": 5, "grasa": 2, "envase": "botella de 690 g",
              "envase_g": 690}
    assert cliente.put(f"/api/productos/{passata}", json=cuerpo).json()["acopio_ciclos"] == 2
    assert cliente.put(f"/api/productos/{passata}", json={**cuerpo, "acopio_ciclos": 1}).json()["acopio_ciclos"] == 1
    assert cliente.patch(f"/api/productos/{passata}", json={"acopio_ciclos": 0}).status_code == 422
    assert cliente.patch(f"/api/productos/{passata}", json={"acopio_ciclos": 5}).status_code == 422


def test_el_acopio_como_mucho_su_vida_util(cliente, reloj):
    i = leche(cliente, 2)   # jueves 17: 3 días + 7 de ciclo
    cliente.patch(f"/api/productos/{i}", json={"acopio_ciclos": 3, "vida_util_dias": 10})
    # 3 ciclos serían 21 días después del viaje; la leche aguanta 10: 13 días, 6,5 l
    assert lleva(plan(cliente)["Mercadona"]) == {"Leche": "5 × brick de 1 l · necesitas ~6,5 l, tienes ~2 l"}


def test_lo_perecedero_como_mucho_su_vida_util(cliente, reloj):
    i = leche(cliente, 2)   # jueves 17: 3 días + 7 de ciclo
    cliente.patch(f"/api/productos/{i}", json={"vida_util_dias": 4})
    assert lleva(plan(cliente)["Mercadona"]) == {"Leche": "2 × brick de 1 l · necesitas ~3,5 l, tienes ~2 l"}
    a = cliente.post(f"/api/productos/{i}/cesta").json()   # la cesta, igual: una sola cuenta
    assert a["cantidad"].startswith("2 × brick")


def test_hsn_se_pide_con_los_dias_de_envio(cliente, reloj):
    whey = producto(cliente, "Whey", envase="bolsa de 1 kg", envase_g=1000, supermercado="HSN")
    cliente.patch(f"/api/productos/{whey}", json={"consumo_extra_semanal": .21, "vida_util_dias": 365})
    quedan(cliente, whey, .3)   # 10 días; 3 de envío → pedirlo el lunes 21 (los domingos también vale)
    h = plan(cliente)["HSN"]
    assert (h["fecha"], h["online"], h["motivo"]) == ("2026-12-21", True, "se acaba Whey jue 24 (envío ~3 días)")
    assert lleva(h) == {"Whey": "1 × bolsa de 1 kg · necesitas ~630 g, tienes ~300 g"}   # 7 + 14 días, sin acopio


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
