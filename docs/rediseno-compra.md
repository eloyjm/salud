# Rediseño de la compra: una sola cuenta (encargo 51)

Petición del 22/12/2026, tras un día de fallos. **Aprobado por Eloy el 22/12 e implementado en salud (encargo 52)**:
ver «La compra» en el README. Sus decisiones a la sección 8: viaje como dato, sí; lista calculada y fuera `desde-menu`,
sí; recuento de hasta 8 la víspera, sí; el picoteo **se aplica solo** tras dos recuentos seguidos con la desviación (la
respuesta lo dice para que Jarvis lo cuente); **acopio fuera** también (`acopio_ciclos` se quita: la passata la cubre la
cadencia de 14 días del Mas). Cambios al implementar: la lista va en `GET /api/compra/viajes` (`GET /api/compra` sigue
siendo lo apuntado a mano) y mover un viaje es `PATCH /api/compra/viajes/<súper>`. Lo viejo que aún lee Jarvis
(sección 3) queda como adaptador sobre la cuenta nueva hasta que el encargo 53 (jarvis) esté integrado.

**Objetivo (el único que importa):** al ir al súper, saber qué comprar y cuánto para llegar al **siguiente viaje**, sin
volver un día intermedio (a) y sin quedarse sin comida o sin variedad (b), y sin despensa ilimitada.

**Resumen.** La propuesta de Jarvis (una función de necesidad) es buena y hay que hacerla, pero no basta: casi todos
los fallos vienen de que **la lista de la compra está guardada** (filas con textos que luego se rehacen, se
auto-añaden o se quedan «ya no hace falta») y de que **la fecha del viaje se calcula** (regla voraz con adelantos).
Idea mejor, en tres frases:

1. **El viaje es un dato, no un cálculo.** Cada súper tiene su próximo viaje apuntado (fecha); al comprar, el siguiente
   se pone solo a fecha + cadencia. Jarvis o Eloy lo mueven («este sábado no, el viernes»).
2. **La lista no se guarda: se calcula** con una sola función, `necesidad(producto)`, para el próximo viaje de cada
   súper. En la BD solo queda lo apuntado a mano y lo comprado (movimientos).
3. **Lo que se come de verdad corrige la cuenta** con un recuento corto antes de cada viaje (los ≤ 8 productos en que
   más se juega la cantidad), y lo que se desvía siempre (picoteo) se propone como consumo fijo.

Con eso desaparecen: `cesta_auto`, el estado «poco» a 3 días con la media de 7, la cantidad en texto que se rehace,
«ya no hace falta», `desde-menu`, la regla voraz de fechas (límite, tope, costumbre, adelanto) y la lista «revisar».
El encargo 50 (ya integrado, PR #58) queda absorbido: se conserva su cálculo toma a toma (`agotamientos`) y se borra el
resto del plan voraz que afinó.

## 1. Diagnóstico: quién calcula qué hoy

| Pieza | Dónde | Qué calcula | Horizonte |
|---|---|---|---|
| Descuento de existencias | `existencias.poner_al_dia` | Resta el menú **planeado** (o la plantilla) + `consumo_extra` × `ajuste` desde la última lectura | lo transcurrido |
| Consumo medio y estado | `uso_semana`, `_vista` | `consumo_diario`, `dias_restantes`, estado `poco` (≤ `AVISO_DIAS` = 3) / `agotado` / `ok` / `sin_datos` | **7 días, media** |
| Auto-cesta | `_ver` + `cesta_auto` | Mete en `compra` lo «poco» o «agotado», una vez por aviso | 7 días (media) |
| Cuándo se acaba | `agotamientos` (encargo 50) | Primera toma que no se cubre, día a día | 35 días (`VENTANA`) |
| Fecha de cada viaje | `_planificar` | Voraz: límite del primer fijo que se acaba vs costumbre; adelantos, festivos, móviles | 14 días (`HORIZONTE`) |
| Cantidad | `_necesidades` + `cantidad` | Gasto hasta el viaje siguiente − existencias, en envases, **como texto** («2 × pack · necesitas…, tienes…») | hasta el viaje siguiente |
| Rehacer la lista | `_rehacer_compra` | Reescribe `compra.cantidad` de lo pendiente en cada lectura; si sobra, «ya no hace falta» | ídem |
| Lista desde un menú | `cocina.compra_de_menu` | Suma ingredientes del menú; con existencias, `necesidades`; si no, **la semana del menú** | la semana del menú |
| Lo comprado | `existencias.comprado` | Suma a existencias leyendo **el texto** de la cantidad (`gramos_comprados`, que corta en «· necesitas») | — |
| Plan para Jarvis | `plan_viajes` | `llevar` (del plan) + `revisar` + `apuntados` (filas de `compra` que no están en `llevar`) | — |
| Jarvis | `compra`, `compra_plan`, `existencias` (`cesta`: «para 7 días»), `viajes.py` (víspera, hoy, **adelantos**), resumen de la mañana (`dias_restantes`, 7 días) | — |

Problemas de fondo:
- **Cuatro horizontes** (7 días de media, 35 toma a toma, 14 del plan, la semana del menú) y **dos listas** (las filas
  de `compra` y el `llevar` del plan, que se reconcilian con `apuntados`/`revisados`). Cada parche alinea dos y deja otra.
- **Estado guardado que se recalcula**: `compra.cantidad` es texto que se reescribe y se vuelve a leer como número;
  `cesta_auto` decide si añadir; `ultimas_compras` + cadencia + límites decide la fecha. Cualquier lectura (Jarvis cada
  15 min) escribe en la lista.
- **Fechas que se mueven solas**: si la cuenta de cantidades y la de fechas no coinciden al gramo, el plan adelanta un
  viaje justo después de comprar (fallo 1).
- **Existencias = menú planeado**: nada corrige la deriva (fallo 6) salvo que Eloy recuente por iniciativa propia.

## 2. Modelo propuesto

### Datos

| Tabla | Cambio |
|---|---|
| `productos` | Se quedan: nombre, macros, `envase`/`envase_g`, `unidad`, `categoria`, `supermercado` (preferido), `alternativos`, `vida_util_dias`, `acopio_ciclos`, `existencias_g`, `ultima_actualizacion`, `consumo_extra_g` (el picoteo). **Se van**: `cesta_auto`, `existencias_motivo` (pasa a movimientos) y `ajuste` (si en la BD de Eloy está todo a 1; si no, se pasa a `consumo_extra_g` con el gasto de la semana del menú y se avisa). |
| `viajes` (nueva) | `id, supermercado, fecha, hecho_en`. Uno pendiente por súper con cadencia; HSN sin cadencia: solo cuando hace falta (ver abajo). Sustituye a `ultimas_compras`. |
| `movimientos` (nueva) | `id, producto_id, cuando, tipo (compra, recuento, ajuste), gramos, previsto_g, viaje_id`. Historial: lo comprado (con su viaje) y cada recuento con lo que la app creía que había (`previsto_g`), para medir la deriva. |
| `compra` | Solo **lo apuntado a mano** (con o sin producto: «servilletas», «2 burger para el viernes»), con su cantidad tal cual (no se rehace) y su súper. Nada calculado se guarda aquí. |

### La única cuenta

```
para cada producto p con gasto previsto en la ventana o apuntado a mano:
    V      = próximo viaje pendiente entre sus súper (preferido + alternativos; «donde sea»: Dia/Mercadona/Mas)
             · si un alternativo va antes y llega a tiempo, ese; si empatan, el preferido
    hasta  = el viaje siguiente en que se podría volver a comprar p (V + cadencia, o antes si otro de sus súper va antes)
             · como mucho V + vida útil; lo perecedero, + 1 día de margen; lo de acopio, × acopio_ciclos
    gasto  = tomas del menú (cada semana con menú; la que no tiene, la plantilla → «estimado») en (ahora, hasta]
             + consumo_extra según pasa el tiempo
    falta  = gasto − existencias
    línea  = ceil(falta / envase) envases si falta > 0; si no, no hay línea
    rotura = se acaba (toma a toma) antes de V a mediodía → aviso, no línea nueva
```

- Sale como datos, no como texto: `{producto_id, nombre, envases, cantidad ("2 × pack de 4"), necesita_g, tiene_g,
  se_acaba, estimado, sin_recuento}`. El «necesitas X, tienes Y» lo pinta la app (o Jarvis) con esos campos.
- **Sin existencias** (`sin_datos`) y con gasto: la línea pide todo el gasto, marcada `sin_recuento`. Sin gasto en la
  ventana (burger, picos, barra de pan): **no sale nunca** salvo apuntado a mano. Se acaba la lista «revisar».
- **Perecedero vs duradero (punto B de Jarvis)**: no hace falta un segundo modelo. La misma cuenta ya pide 0 o 1
  envase de lo que dura (pasta, tortillas, passata, caldo, whey) y cantidad exacta de lo perecedero. La diferencia
  solo está en **cómo se recuenta**: lo perecedero, en unidades o gramos («quedan 4 yogures»); lo que dura, en envases
  cerrados («2 paquetes de pasta sin abrir y uno empezado» = 2,5). Así Eloy recuenta rápido y la cuenta sigue siendo
  una.
- **Rotura**: si algo se acaba antes de su próximo viaje (deriva, compra a medias, vida útil corta), no se mueve
  ningún viaje solo: sale un aviso «Faltará queso fresco el mié 23 (el Mercadona es el sáb 26): ¿adelantas el viaje,
  lo compras en el Dia del jue o cambias el menú?». Si se adelanta, se mueve el viaje (un dato) y la cuenta se rehace.
- **HSN y online**: sin cadencia; su «viaje» se crea cuando algo de allí rompería antes de hoy + envío + 14 días, con
  fecha «pedir antes del …». Es la única fecha calculada y es una regla de una línea.

### Flujo

1. **Planear**: cada viaje pendiente tiene fecha. Al marcar comprado algo de un súper, su viaje se cierra (`hecho_en`)
   y se crea el siguiente: fecha + cadencia, al último día abierto (domingos y festivos, `abierto()` de hoy).
2. **Lista** (`GET /api/compra`): por cada viaje pendiente, por fecha: sus líneas calculadas + lo apuntado a mano de
   ese súper (lo «donde sea» a mano, en el primero); y arriba `roturas`, `recuento` y `estimado` (días sin menú en
   alguna ventana). Una respuesta para la app y para Jarvis; sustituye a `GET /api/compra/plan`.
3. **Comprar** (lo que funciona hoy, igual para Eloy): marcar una línea calculada (`POST /api/compra/comprado`
   `{producto_id, envases|cantidad, supermercado}`) suma a existencias y apunta un movimiento `compra`; una a mano,
   como hoy (`PATCH /api/compra/<id>`). El ticket de Jarvis hace lo mismo línea a línea.
4. **Recontar**: la víspera del viaje, `GET /api/despensa/recuento?viaje=<id>` da hasta 8 productos: los de ese
   viaje cuya cantidad depende de lo que hay (existencias > 0 y la línea cambiaría en ≥ 1 envase con un ±30 %),
   ordenados por lo que llevan sin recontar. Cada respuesta es un movimiento `recuento` con `previsto_g`.
5. **Corregir la deriva**: si en dos recuentos seguidos un producto baja ≥ 20 % más de lo previsto (grissinis
   ~40 g/día), la respuesta del recuento trae `propuesta: {consumo_extra_semanal: 280}` y Jarvis se lo propone a Eloy;
   no se cambia solo.

### El menú siguiente (punto D)

Lo que hace falta no es un menú «los miércoles», sino **un menú para la ventana de cada viaje**. La lista marca
`estimado` con los días sin menú (se usa la plantilla, que ya da variedad: fallo b). En el aviso de la víspera, si la
ventana del viaje tiene días `estimado`, Jarvis hace antes el menú de esos días y luego da la lista. Sin plantilla y
sin menú, la línea solo lleva el picoteo y lo dice. Un recordatorio fijo los miércoles sobra.

## 3. Qué se borra

- **salud**: `cesta_auto`, `existencias_motivo`, `ajuste` (ver arriba), `ultimas_compras`; `DIAS`, `AVISO_DIAS`,
  `URGENCIA`, `uso_semana`, `consumo_diario`, `dias_restantes` y el estado `poco` (la vista lleva `se_acaba` y
  `va_en`: el viaje donde se compra); `_rehacer_compra`, `YA_NO`, `hace_falta`, `_anadir`, `a_la_cesta`; de
  `_planificar`: `limite`, `tope`, `costumbre`, `adelantado`, `por`, `motivo`, `HORIZONTE`, `revisar`, `apuntados`;
  `plan_viajes` y `GET /api/compra/plan`; `POST /api/compra/desde-menu/<id>`; `POST /api/productos/<id>/cesta`;
  `GET /api/despensa/alertas`; en `cantidades.py`, `para_comprar` con «· necesitas» y el corte de ese texto en
  `gramos_comprados`. En la app: botón «a la cesta», «pasar menú a la compra», la línea por súper duplicada encima de la
  lista (la lista ya va por viaje).
- **jarvis** (encargo aparte, mismo día): `compra_plan` se funde en `compra` (`ver` devuelve los viajes);
  `existencias` pierde `cesta` y gana `recontar`; `compra` pierde `desde_menu` y gana `mover_viaje` (súper, fecha);
  `viajes.py` deja de avisar adelantos y avisa **roturas**, el **recuento** y los días **estimados** en la víspera;
  el resumen de la mañana usa `se_acaba` en vez de `dias_restantes`; el texto de `compra` que dice «se lo avisas tú
  cada hora» y el de `cesta` «para 7 días» se quitan.

Quedan intactos: el ticket (marcar suma existencias), platos con ingredientes y gramos, menú con macros, cadencias por
súper (Dia y Mercadona 7, Mas 14, HSN online), preferido + alternativos, festivos sin agenda, `agotamientos` toma a toma.

## 4. Migración sin perder existencias

Una función `migrar` (como la del encargo 47) que se ejecuta una vez y se borra en el siguiente cambio:
1. `poner_al_dia` con el código viejo (descuenta hasta ahora) y, por cada producto con existencias, un movimiento
   `recuento` inicial con ese valor. `existencias_g` y `ultima_actualizacion` no se tocan.
2. `ultimas_compras` → `viajes` hechos; para cada súper con cadencia, el pendiente = última + cadencia (sin última, el
   próximo día abierto desde hoy: Eloy compró hoy en Mercadona y lo dirá Jarvis si hace falta moverlo).
3. `compra`: lo pendiente con `origen` «despensa» o «menú …» y con producto se borra (ahora es calculado); lo «a mano»
   y lo sin producto se queda; lo `hecho` ya está sumado: pasa a movimientos `compra` (con `sumado_g`) y se borra.
4. Columnas que se van: SQLite ≥ 3.35 `ALTER TABLE … DROP COLUMN`. `desplegar.sh` ya copia la BD antes de avanzar;
   test de la migración sobre una BD con los datos del 22/12 (existencias iguales antes y después).

## 5. Casos de prueba (los 7 fallos)

Reloj fijo, menú y existencias de prueba en `tests/test_compra.py` (sustituye a `test_viajes.py`).

| # | Fallo | Caso | Esperado |
|---|---|---|---|
| 1 | Horizontes que se contradicen | Martes 22: Mercadona hecho hoy; menú hasta el domingo, plantilla después | El próximo Mercadona es el mar 29 (dato); ninguna línea ni aviso lo adelanta al jueves; lo comprado cubre hasta el 29 |
| 2 | «Se acaba» por media | Queso fresco 200 g; pizza del mié gasta 150 g y la del sáb otros 150 | `se_acaba` = sáb (toma que no se cubre), no vie; rotura si su viaje es después del sáb |
| 3 | Acopio por defecto | Pasta con `acopio_ciclos` 1, viaje al Mas cada 14 | Pide lo de 14 días menos lo que hay, no 28 |
| 4 | Líneas congeladas | Línea de yogures; cambia el menú (2 yogures más) | La siguiente lectura pide 1 pack más; no hay fila que rehacer ni texto que parsear |
| 5 | Ruido | Burger y barra de pan agotados sin uso; plátanos comprados hoy | Ni burger ni pan salen ni fuerzan viaje; plátanos sin línea hasta el próximo viaje |
| 6 | Deriva y picoteo | Grissinis: dos recuentos con 280 g/semana menos de lo previsto | El recuento trae la propuesta de `consumo_extra_semanal` 280; tras aceptarla la línea la incluye |
| 7 | Sin menú siguiente | Viaje del sáb, ventana hasta el sáb siguiente, menú solo hasta el dom | Las líneas con gasto en días sin menú llevan `estimado` (plantilla); con plantilla vacía lo dice |
| — | Alternativos | Panecillos (Mercadona, alt. Dia): Dia el mié, Mercadona el sáb | Van en el Dia del mié y cubren hasta el sáb |
| — | Festivo | Viaje cae el 25/12 | Se pone el 24 con «horario reducido» |
| — | Compra a medias | No había huevos en el Mercadona | Tras cerrar el viaje, rotura «faltarán huevos el …» con opción Dia |

## 6. Cómo lo usa Jarvis

- `compra` `ver`: los viajes con sus líneas, roturas, recuento pendiente y días estimados. Es lo único que lee para
  hablar de compra. `marcar` (línea calculada por `producto_id` o a mano por `id`), `anadir` (a mano), `mover_viaje`.
- `existencias`: `ver` (con `se_acaba` y `va_en`), `ajustar` (entrada o salida suelta) y `recontar` (lista de
  respuestas del recuento; devuelve las propuestas de picoteo).
- `viajes.py` (cada 15 min, como hoy): víspera → si hay días estimados, hacer el menú primero; después la lista y las
  preguntas del recuento; el día → recordatorio si no se ha hecho; en cualquier momento → una vez por rotura.
- Contrato nuevo en el README de salud; se cambia en dos PR seguidos: salud añade lo nuevo (con `/api/compra/plan`
  todavía), jarvis pasa a usarlo, y salud borra lo viejo. Sin convivencia más allá de ese día.

## 7. Pasos de implementación

| # | Paso | Repo | Esfuerzo |
|---|---|---|---|
| 1 | Tablas `viajes` y `movimientos`, migración y su test con la BD del 22/12 | salud | S |
| 2 | `necesidad()` única y `GET /api/compra` por viajes (líneas calculadas + a mano, roturas, estimado); `POST /api/compra/comprado` y `PATCH /api/compra/viaje/<id>` (mover); tests de §5 | salud | M |
| 3 | Recuento (`GET /api/despensa/recuento`, `POST` con varias respuestas) y propuesta de picoteo | salud | S |
| 4 | Pestaña Compra por viaje (sin «ya no hace falta», sin botón cesta ni «pasar menú») | salud | M |
| 5 | Herramientas y avisos de Jarvis (§6), textos de `cerebro.py` y resumen de la mañana | jarvis | M |
| 6 | Borrar lo de §3 en salud, README y `docs/estudio-viajes-compra.md` (pasa a histórico: `docs/historico/`) | salud | S |

Total: unas 3 sesiones. Los pasos 1-3 y 6 se pueden hacer en un PR de salud si el 5 va justo detrás.

## 8. Lo que tiene que decidir Eloy

1. ¿Viaje como **dato** (fecha apuntada, se mueve a mano o por rotura) en vez de calculado? Es la clave de la
   propuesta.
2. ¿Se borra `desde-menu` (la lista sale sola del menú) y la lista guarda solo lo apuntado a mano?
3. ¿Recuento de hasta 8 productos en la víspera de cada viaje (en el mismo mensaje del aviso)?
4. ¿El picoteo se propone y él lo acepta, o se aplica solo tras dos recuentos?
5. ¿Se mantiene `acopio_ciclos` (hoy solo la passata) o se quita también?
