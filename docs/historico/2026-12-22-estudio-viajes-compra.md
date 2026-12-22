# Estudio: cuándo ir a cada supermercado (encargo 44)

> **Histórico (2026-12-22, encargo 52).** La regla voraz de este estudio se sustituyó por el rediseño de
> `docs/rediseno-compra.md` (viajes como dato y lista calculada; ver «La compra» en el README). Se guarda solo como
> historia de las decisiones.

**Pasos 1-4 implementados (encargo 45, 22/12/2026)**: ver «Viajes al súper» en el README. Decisiones de Eloy: cadencia
Dia 7, Mercadona 7, Mas 14 y HSN por envío; panecillos en Mercadona o Dia y nueces con dos súper; aviso de Jarvis por
viaje en lugar del de `cesta_auto` (lado jarvis, encargo aparte); la agenda no interviene. El paso 5 queda fuera.

Solo análisis, sin implementar. Petición de Eloy (22/12/2026): menos viajes sin quedarse sin cosas. Se apoya en lo que
ya hay en `app/existencias.py` (encargo 43: cantidades en envases calculadas en vivo).

**Resumen.** Es viable y barato si se hace con una regla voraz sobre los datos actuales: «próximo viaje a cada súper =
el día antes de que se acabe lo primero que solo se compra allí, menos un margen; y en ese viaje, todo lo de ese súper
que no aguante hasta el viaje siguiente». Lo que limita la calidad no es el algoritmo sino los datos: hoy no hay
historial de existencias (no se puede medir el consumo real), ni caducidad, ni qué productos se pueden comprar en más
de un súper. Propuesta: 4 pasos S/M, unas 2-3 sesiones de trabajo en total; programación entera, no.

## 1. Formulación

**Qué hay hoy.** Por producto: `existencias_g`, `consumo_diario` (menú de los próximos 7 días + `consumo_extra_semanal`,
por `ajuste`), `dias_restantes`, `estado`, `supermercado` (Dia, Mercadona, Mas, HSN o null = «donde sea»),
`envase_g`. La cesta mira siempre a 7 días (`DIAS`) y avisa a 3 (`AVISO_DIAS`). No hay noción de «viaje».

**Modelo propuesto** (horizonte H = 14 días, para que quepa el ciclo de 2 semanas del Mas):

- Para cada súper *s* con productos «fijos» (asignados solo a *s*):
  `límite(s) = min(dias_restantes(p) para p fijo en s) − margen(p)`.
  Margen: 1 día para perecederos y lo que se gasta a diario, 0 para lo demás. Sin productos con días → sin límite.
- **Próximo viaje(s)** = el día más tardío ≤ `límite(s)` en que se puede ir (abierto, no festivo, Eloy disponible);
  si no hay límite en el horizonte, su **cadencia habitual** (Dia y Mercadona 7 días, Mas 14) desde la última compra.
  Si el límite cae antes de la cadencia, manda el límite (viaje adelantado).
- **Qué llevar en el viaje a *s* en el día *t*:** todo producto de *s* cuyo `dias_restantes` no llegue al
  **siguiente** viaje posible a *s* (`t + cadencia(s)`) más el margen; cantidad = lo que gasta hasta ese siguiente viaje
  menos lo que haya, en envases (la misma `cantidad()` de hoy, cambiando los 7 días fijos por «días hasta el próximo
  viaje»).
- **Acopio (no perecederos: pasta, passata, caldo, whey):** si se va igualmente, cubrir 2 ciclos (o hasta un tope de
  envases), para que no sean ellos los que fuercen un viaje. Así el Mas solo se visita cada 2 semanas.
  *Cambiado el 2026-12-22 (encargo 47):* ×2 por defecto pedía el doble de todo lo que dura (13 mini tortillas, 2,2 kg de
  pasta) y la despensa de Eloy no da para eso. Ahora cada producto cubre un ciclo (el Mas ya son 14 días por su
  cadencia) y solo lo marcado (`acopio_ciclos`, hoy la passata) se compra para más.
- **Perecederos (leche, yogur, fruta, jamón, huevos):** se compra como mucho lo que se gasta en `vida_util(p)` días,
  aunque eso obligue a volver antes. Son los que en la práctica marcan el ritmo semanal de Dia y Mercadona.
- **Productos móviles** («donde sea» o con varios súper posibles): no fijan fecha; se cuelgan del primer viaje
  previsto a cualquiera de sus súper que llegue antes de que se acaben. Si ninguno llega a tiempo, cuentan como fijos
  del súper preferido.
- **Coste.** Implícito y sencillo: quedarse sin algo fijo es inadmisible (restricción), un viaje cuesta 1 y se
  intenta retrasar cada viaje al máximo. Se puede afinar con prioridad por producto (no es lo mismo sin leche que sin
  estrellitas): los de prioridad baja no adelantan un viaje, se esperan.

Pseudocódigo (voraz, por súper):

```
para cada súper s:
    fijos = productos con supermercado == s y días conocidos
    límite = min(p.dias_restantes - margen(p) for p in fijos)  # o +∞
    día = último día abierto y disponible ≤ min(límite, última_compra(s) + cadencia(s))
    siguiente = día + cadencia(s)
    llevar = [p de s si p.dias_restantes - margen(p) < siguiente - hoy]
    cantidad(p) = consumo(p, hasta siguiente) - existencias(p), tope vida_util si perecedero,
                  ×2 ciclos si acopiable
móviles: asignar al viaje previsto más temprano de sus súper que llegue antes de que se acaben
```

## 2. Datos que faltan o no son fiables, y cómo degradar

| Dato | Hoy | Qué haría falta | Si falta |
|---|---|---|---|
| Consumo real | Solo el del menú + extra; no hay historial de existencias (solo el último valor) | Tabla de movimientos (recuentos y compras con fecha) para comparar real vs menú y corregir `ajuste` | Usar el del menú, con margen mayor |
| Existencias `sin_datos` | No entran en cuentas | Que Eloy las cuente una vez | No fijan fecha; aparecen como «revisa si queda» en el viaje de su súper |
| Caducidad / perecedero | No existe | Campo `vida_util_dias` (o por `categoria`: lácteos, fruta_verdura ≈ 5-7) | Por categoría; sin categoría, se trata como acopiable no (conservador: 7 días) |
| Súper alternativos | Un solo `supermercado` | Lista de súper posibles por producto (preferido + alternativos) | null = cualquiera; uno = fijo |
| Última compra por súper | `compra` no guarda fecha de «hecho» | Fecha al marcar `hecho` (o en la tabla de movimientos) | Cadencia contada desde hoy |
| Disponibilidad de Eloy | No hay | Agenda de Jarvis (Google Calendar): días con hueco | Todos los días valen; Eloy elige |
| Horarios y festivos | No hay | Calendario de festivos (nacional, autonómico y local) y domingos cerrados | Lun-sáb, aviso «comprueba horario» en festivos conocidos |
| Imprevistos (comer fuera, viaje) | Comidas fuera no gastan si se marcan `comprar: false` | Nada nuevo: que Jarvis lo apunte al menú | Recalcular en vivo (el cálculo ya es perezoso); el plan se rehace cada vez que se lee |

Regla general: **nunca inventar**. Si un súper no tiene ningún producto con datos, el plan dice «sin datos: según
costumbre, el sábado» en vez de una fecha falsa.

## 3. Salida y dónde mostrarla

Ejemplo:

> **Dia: jueves 24** (se acaba la leche el viernes) — leche 2 × brick 6, yogures 1 × pack de 4, plátanos 6 ud.
> **Mercadona: sábado 26** — pechuga 2 × bandeja, huevos 1 × docena. **Mas: 3 de enero** — passata 4, estrellitas 2.
> **HSN:** whey para 19 días, pedir antes del 2 de enero (envío ~3 días).

- **API:** `GET /api/compra/plan` (solo lectura, calculado al vuelo como hoy la lista; sin tabla nueva para el plan).
- **App:** en la pestaña Compra, una línea por súper encima de la lista agrupada (la lista ya está agrupada por súper;
  no hace falta pantalla nueva).
- **Jarvis:** en vez del aviso actual por producto (`cesta_auto`), uno por viaje: la víspera del viaje previsto
  («mañana toca Dia: …») y cuando el plan se adelanta. Jarvis solo lee la API: la regla vive en salud.
- HSN es online: su «viaje» es un pedido con plazo de entrega (margen = días de envío).

## 4. ¿Voraz o programación entera?

**Voraz.** Motivos:
- El problema se separa por súper casi del todo: lo único que acopla es lo «móvil», que es poco y barato (fruta,
  patatas) y se resuelve colgándolo del primer viaje.
- Los datos de entrada son aproximados (consumo del menú, margen de días). Un óptimo exacto sobre datos de ±2 días
  no es mejor que una regla que Eloy entiende y puede corregir.
- Se recalcula en vivo en cada lectura; la regla voraz es O(productos) y no necesita dependencias (un solver como
  OR-Tools/PuLP pesa en un portátil de 3 GB y añade una pieza más al despliegue).
- Explicable: cada fecha va con su «por qué» («se acaba la leche el viernes»).

La programación entera tendría sentido solo si se quisiera optimizar varios súper a la vez con costes de viaje
distintos (ir a Dia y Mercadona el mismo día, rutas) o muchos productos móviles. Se puede revisar más adelante si con
datos reales la voraz deja viajes evitables.

## 5. Casos límite

- **Festivos y cierres** (24, 25 y 31 dic, 1 y 6 ene; domingos): el viaje se adelanta al último día abierto anterior;
  con dos festivos seguidos, cubrir hasta el siguiente día abierto (más cantidad).
- **Navidad:** comidas fuera y menús raros; si no está en el menú, el plan sobrestima. Cuando se marque como fuera
  (`comprar: false`) se corrige solo. Avisar si el menú de la semana siguiente no existe (se usa la plantilla).
- **El menú cambia:** como todo es en vivo, el plan cambia al leerlo; Jarvis solo avisa si cambia la **fecha** de un
  viaje, no por cada gramo.
- **Compras parciales** (no había algo, o se compró menos): ya se marca `hecho` con `cantidad_comprada`; lo que no se
  compró sigue pendiente y puede adelantar el siguiente viaje, o pasarse a otro súper si es móvil.
- **Producto en 2 súper:** preferido + alternativo; va al primer viaje que llegue a tiempo, y si da igual, al
  preferido.
- **Producto nuevo sin datos / sin envase:** no fija fecha, se lista como «revisar».
- **Pack grande que dura más que el horizonte** (whey, aceite): sale del plan hasta que su `dias_restantes` < H.
- **Viaje no hecho** (el plan decía jueves y no fue): al día siguiente el límite sigue vencido; el plan dice «hoy» y
  Jarvis insiste una vez, no cada hora.
- **Existencias desfasadas** (no se descontó algo): el margen lo absorbe; un recuento rápido antes del viaje corrige.

## 6. Pasos de implementación (por orden)

| # | Paso | Esfuerzo | Pruebas |
|---|---|---|---|
| 1 | Datos mínimos: `vida_util_dias` por producto (por defecto según `categoria`), fecha al marcar `hecho` en `compra`, cadencia por súper en el perfil (Dia 7, Mercadona 7, Mas 14, HSN con días de envío) | S | Migración sobre BD de prueba; valores por defecto por categoría |
| 2 | Generalizar `cantidad()` para cubrir «hasta el próximo viaje» en vez de 7 días fijos, con tope de vida útil y acopio ×2 (un solo modo: la cesta pasa a usar el horizonte del viaje) | S | Los tests actuales de cantidades con horizonte 7 siguen igual; casos perecedero (tope) y acopiable (×2) |
| 3 | `plan_viajes()` voraz en `existencias.py` + `GET /api/compra/plan` con fecha, motivo y qué llevar; festivos como lista fija en el código por ahora | M | Reloj fijo: súper sin datos → cadencia; límite antes de la cadencia → adelanta; festivo → día anterior; móvil al viaje más temprano; Mas a 14 días; HSN con envío |
| 4 | Línea por súper en la pestaña Compra y aviso de Jarvis por viaje (la víspera y si se adelanta), sustituyendo al aviso por producto de `cesta_auto` (sin dejar los dos) | M | Test de la API que lee Jarvis (repo jarvis, encargo aparte); captura en móvil |
| 5 | (Después, opcional) Historial de movimientos para medir consumo real y proponer `ajuste`; disponibilidad desde la agenda de Jarvis; súper alternativos por producto | M-L | Tras 3-4 semanas de datos |

Lo que tiene que decidir Eloy antes de empezar:
1. ¿Vale la cadencia por defecto (Dia y Mercadona semanal, Mas quincenal) como «costumbre» cuando no hay urgencia?
2. ¿Qué productos se pueden comprar en más de un súper, además de fruta y patatas?
3. ¿El aviso de Jarvis sustituye al de «queda poco» por producto (propuesta) o conviven?
4. ¿Se usa la agenda para la disponibilidad desde el principio o se deja para el paso 5?
