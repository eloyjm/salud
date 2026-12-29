# Salud

Dieta, peso y días de entreno de Eloy: el dashboard y la API con la que Jarvis apunta lo que Eloy le cuenta (comidas
por texto, voz o foto; pesajes; si ha entrenado) y lee los resúmenes. Los entrenos detallados irán en openGym.

Corre en el servidor (eloydev) y solo se ve desde la tailnet: **https://eloydev.taildf0e61.ts.net:10003**.
Este repo solo tiene el código; los datos están en el servidor (`~/salud/datos/salud.db`) y entran en la copia diaria
(`copia-servidor`, repo medios).

## Las cuentas (`app/calculos.py`)

- **Gasto del día** (estimado): Mifflin-St Jeor × actividad de la vida diaria sin el gimnasio (sedentario 1,2,
  ligero 1,375, moderado 1,55, muy activo 1,725) + las kcal activas del entreno de ese día: las del reloj
  (`kcal_ejercicio` del día) o, si no las hay, la estimación de su tipo de sesión. Un día de descanso es solo BMR ×
  actividad.
- **Tipo de sesión**: con sesión en openGym ese día, gym; un entreno ya pasado sin ella, Hyrox; hoy (sin sesión aún) y
  los días futuros, Hyrox si está en `dias_hyrox` del perfil y si no, gym.
- **kcal estimadas de una sesión**: la media de las últimas 8 de ese tipo medidas por el reloj antes de esa fecha, sin
  las que bajan del 60 % o pasan del 150 % de su mediana (el reloj a medias, un partido sumado al entreno). Con menos
  de 3, o sin openGym, 320 en gym y 490 en Hyrox. `kcal_gym` y `kcal_hyrox` del perfil, si se ponen, mandan sobre la
  media.
- **Gasto real**: con 14 días de comidas apuntados en las últimas 3 semanas y pesajes al principio y al final, media
  de lo comido − variación de peso × 7700 / días. Corrige a la fórmula y al reloj; el de cada día es esa media − la
  media de los entrenos del perfil + el entreno del día (la misma diferencia entre entreno y descanso). Hasta tenerlo,
  la app dice «estimado».
- En `/api/resumen`, `gasto.kcal` es el del día, `gasto.media` el medio de la semana y `gasto.detalle` de qué sale el
  del día (`base`, `entreno` y su fuente: reloj, gym o hyrox); en `/api/tendencia`, `gasto.kcal` es la media.
- **Objetivo del día**: gasto del día + ritmo (kg/semana × 7700 / 7; por defecto −0,5 % del peso para definir, +0,25 %
  para volumen): superávit en volumen, déficit en definir, nada en mantener.
- **Macros**: proteína 2 g/kg y grasa 1 g/kg (cambiables en el perfil; la grasa nunca por debajo de 0,8 g/kg); los
  hidratos, lo que queda.
- **Peso**: media de los pesajes de los últimos 7 días.
- **Entreno o descanso de un día**: la marca de esa fecha (`PATCH /api/dias/<fecha>` con `entreno`) manda, también en
  días futuros; sin marca, openGym (hasta hoy) y si no, `dias_entreno` del perfil. Cambiar un entreno de día es marcar
  las dos fechas y volver a comparar la semana.
- **Planeado frente a objetivo** (`GET /api/menus/comparar`): diferencia = planeado − objetivo, y por macro `ok`
  (dentro de ±100 kcal, ±10 g de proteína, ±25 g de hidratos, ±10 g de grasa), `falta` o `sobra`.
- **Lo que falta** (`GET /api/falta`): objetivo − lo apuntado − lo que se supone de lo que come fuera; y las 3
  combinaciones de hasta 3 platos (en sus porciones guardadas) que mejor lo cuadran: primero kcal y proteína, y pasarse
  de kcal pesa el doble que quedarse corto. Solo platos que no sean desayunos, que tengan sus ingredientes en casa para
  esa porción y que no lleven nada que no le guste (las palabras de un gusto «no» en su nombre o sus ingredientes).

## Comidas y menú del día

Cada comida apuntada lleva su **momento** (desayuno, media mañana, comida, merienda, cena, picoteo) y, si sale de un
plato guardado, su `plato_id`. Quien apunta puede decir el momento; si no, la app lo saca de la hora y del menú del día
(`cocina.momento_de`): el del plato si está en el menú y, si no, el momento del menú más cercano a esa hora.
`GET /api/menu/hoy` (el widget del iPhone) cruza el plan con lo apuntado por momentos: un plato del plan está hecho si
se apuntó ese plato en ese momento, y lo demás que se apuntó en ese momento sale en `otras` (lo que se comió en su
lugar, como lo que Jarvis apunta de una foto). Nunca se empareja por el nombre.

**El menú se da por comido** (`app/menu_comido.py`, desde el 23/12/2026): a su hora (desayuno 10:00, media mañana 12:30,
comida 16:00, merienda 19:00, cena y picoteo 22:00) los platos del menú de ese momento se apuntan solos, con
`origen = 'menu'`. Eloy solo cuenta las excepciones: otra cosa en su lugar (`POST /api/comidas` con
`en_lugar_del_menu`), saltada (`POST /api/menu/excepciones`) o algo además (`POST /api/comidas` normal). Lo ya
apuntado con el mismo plato no se repite; las tomas sin plato guardado no se apuntan (no tienen macros). Se hace al abrir
la BD y solo hacia delante desde `menu_dado.hasta`: lo que se borra después de su hora no vuelve.

## Las existencias (`app/existencias.py`)

Se descuentan solas con el menú de la semana (o la plantilla más reciente si esa semana no tiene), cada toma a su hora, más
el consumo fuera del menú. Solo cuentan los ingredientes con `producto_id` y sin `comprar: false`: lo que se come fuera no gasta.
Hasta que no se indica cuánto queda de un producto o se compra, está «sin datos». Cada producto lleva `se_acaba` (el día
de la primera toma que ya no se cubre, mirando el menú día a día: el queso fresco que se gasta en la pizza del miércoles
no se acaba hasta la siguiente pizza, aunque la media diga el viernes) y `va_en` (el viaje en que se compra:
`{supermercado, fecha}`). `estado`, `consumo_diario` y `dias_restantes` (la media de 7 días) siguen mientras Jarvis los
lea (encargo 53); luego se quitan.
Cada recuento, compra o ajuste queda en `movimientos` (`tipo` recuento, compra, ajuste o picoteo; `gramos`, `previsto_g`:
lo que la app creía que había al recontar; `viaje_id` de la compra).

## La compra (`app/compra.py`, docs/rediseno-compra.md)

Una sola cuenta para despensa, lista y viajes (encargo 52; el estudio anterior, en `docs/historico/`):
- **El viaje es un dato** (tabla `viajes`: `supermercado`, `fecha`, `hecho_en`): cada súper con cadencia (Dia y
  Mercadona 7 días, Mas 14; perfil: `cadencia_compra` y `envio_dias`, `{súper: días}`) tiene su viaje pendiente. Al
  marcar algo comprado allí se cierra y se crea el siguiente a hoy + cadencia, al último día abierto (cierran los
  domingos, los festivos nacionales y Jueves y Viernes Santo; el 24 y el 31 de diciembre, «horario reducido»). **Nunca
  se mueve solo**: lo cambia Eloy en la app («Cambiar día») o Jarvis (`PATCH /api/compra/viajes/<súper>`). El cerrado
  hoy sigue siendo el de su súper hasta que acaba el día, para no saltar al siguiente a mitad de la compra. Lo online
  (HSN) no tiene viaje salvo que se apunte o que algo que solo se compra allí se acabe antes de hoy + envío + 14 días:
  entonces sale uno calculado, «pedir antes del …».
- **La lista se calcula** en cada lectura; en la tabla `compra` solo queda lo apuntado a mano (con su cantidad tal
  cual: no se rehace). Por producto: su viaje es el primero de sus súper (`supermercado`, el preferido, y
  `alternativos`; «donde sea», Dia, Mercadona o Mas; si empatan, el preferido) y tiene que llegar hasta la siguiente
  vez que se podrá comprar (el viaje siguiente de ese súper, o antes si otro de los suyos va antes), como mucho su vida
  útil (`vida_util_dias` o la de su categoría: fruta_verdura, lacteos, proteina y otros 7; cereales 60; snacks y bebidas
  90; salsas 180), más un día de margen lo perecedero (menos de 30 días) y el envío lo online, comprado a mediodía. Lo
  que gastan en ese tiempo el menú (la semana sin menú, la plantilla: `estimado`) y el consumo fuera del menú
  (`consumo_extra_semanal`), menos lo que hay, en envases. Sin existencias, todo (`sin_recuento`). Lo que nada gasta no
  sale nunca (salvo apuntado a mano). Sin acopio: un ciclo, y la despensa no es ilimitada.
- **Lo que no se compra** (`no_se_compra`: lo casero, como las croquetas que hace la abuela): cuenta en existencias y
  en el menú (`se_acaba` sigue), pero no tiene viaje (`va_en` null) ni sale en la lista, las roturas, el recuento ni
  las alertas. Lo apuntado a mano sí sale. En la app, «No se compra (casero)» entre los súper del producto.
- **Roturas**: lo que se acaba antes de su viaje (a mediodía) sale arriba con el texto para Eloy y los otros súper que
  van antes («Faltará Queso fresco el sáb 26 (el Mercadona es el lun 28): ¿adelantas el viaje, lo compras en el Dia el
  jue 24 o cambias el menú?»). No se mueve nada.
- **Recuento**: por viaje, hasta 8 productos con existencias y gasto cuya línea cambiaría en un envase (o unidad) con un
  30 % más o menos de lo que se cree; lo que lleva más sin recontar, primero. Lo que dura se cuenta en envases cerrados
  («2,5 paquetes»), lo perecedero en su unidad. Jarvis lo pregunta la víspera.
- **Picoteo**: si en dos recuentos seguidos lo gastado se desvía de lo previsto en el mismo sentido (≥ 20 % y ≥ 20 g), el
  consumo fuera del menú se corrige **solo** con la media de la desviación por semana y la respuesta lo dice
  (`picoteo`), para que Jarvis se lo cuente.
- En la app, la pestaña Compra es una tarjeta por viaje (por fecha): sus líneas, lo apuntado a mano, lo comprado (con
  «corregir» y «deshacer»), lo que conviene recontar y los días estimados; arriba, las roturas.

## Cómo está hecho

| Fichero | Qué hace |
|---|---|
| `app/main.py` | FastAPI: la página y la API. SQLite en `datos/salud.db` (perfil, comidas, pesos, días) |
| `app/cocina.py` | Gustos, despensa (con Open Food Facts por código de barras), platos, menús, lo apuntado a mano y probados |
| `app/existencias.py` | Lo que queda de cada producto y cuándo se acaba según el menú (toma a toma) |
| `app/compra.py` | La compra: viajes, la lista calculada, roturas, lo comprado, recuento y picoteo (y la migración del 22/12) |
| `docs/rediseno-compra.md` | El diseño de la compra (encargo 51, aprobado e implementado en el 52) |
| `docs/historico/` | Lo sustituido, con fecha (el estudio de viajes de la regla voraz) |
| `app/cantidades.py` | Cantidades escritas («4 × paquete de 225 g», «medio paquete», «2 yogures») a gramos y al revés |
| `app/suplementos.py` | Suplementos (dosis, momento, todos los días o solo de entreno) y sus tomas diarias |
| `app/entrenos.py` | Las sesiones de openGym (token de solo lectura `SALUD_OPENGYM_TOKEN` en `~/.config/salud/salud.env`): días de entreno reales, series por músculo |
| `scripts/instalar-opengym.sh` | Instala openGym (versión fija, sin Docker): API como servicio de usuario, web con nginx en 127.0.0.1:8500, tailnet :10004 |
| `app/calculos.py` | Gasto, objetivos, macros, IMC, tendencia de peso, planeado frente a objetivo y combinaciones para lo que falta (funciones puras) |
| `static/index.html` | La app (se añade a la pantalla de inicio del iPhone: `manifest.webmanifest` e iconos): Hoy (anillo de kcal, macros, suplementos para marcar, comidas), Entreno, Cocina (menú, platos, despensa, gustos, probados, suplementos), Compra y Progreso (peso y % grasa, kcal, proteína, constancia) |
| `scripts/instalar.sh` | Instala o actualiza todo como eloy: clon en `~/salud`, servicio de usuario, despliegue y `tailscale serve` |
| `scripts/desplegar.sh` | `salud-github.timer` cada 5 min: tests → copia de la BD → avance → reinicio → `/salud` → vuelta atrás |

API (solo 127.0.0.1 y la tailnet, sin token, como pelucos):
- `GET|PATCH /api/perfil` (nacimiento, sexo, altura_cm, actividad, objetivo, ritmo_kg_semana, dias_entreno y dias_hyrox 0=lunes,
  kcal_gym, kcal_hyrox, proteina_g_kg, grasa_g_kg, notas, cadencia_compra y envio_dias: {súper: días})
- `POST /api/comidas`, `GET /api/comidas?desde&hasta`, `PATCH|DELETE /api/comidas/<id>` (`cantidad` aparte: «2 huevos», «175 g de pasta»; con `plato_id` o `producto_id`, si no se da, la porción del plato o los gramos)
- `POST /api/menu/excepciones` {`fecha`?, `momento`, `tipo`: `saltada` | `cambiada`}: esa comida del menú no cuenta (quita lo apuntado solo y no se apunta después); `DELETE /api/menu/excepciones/<fecha>/<momento>` la vuelve a contar. `GET /api/menu/hoy` dice por momento `a_las` y `excepcion`
- `PUT|DELETE /api/pesos/<fecha>` (kg y, opcional, grasa_pct de la báscula), `PATCH /api/dias/<fecha>` (entreno, pasos, kcal_ejercicio, sueno_h, nota)
- Cocina: `GET|PUT /api/gustos`, `DELETE /api/gustos/<alimento>`; `GET /api/productos?q`, `POST /api/productos`,
  `PUT|DELETE /api/productos/<id>` (el producto entero; `vida_util_dias` y `no_se_compra`, como `supermercado`, se
  conservan si no se mandan), `GET /api/productos/codigo/<ean>` (despensa u Open Food Facts; solo sale el
  código), `GET /api/productos/<id>/foto` (la de Open Food Facts, bajada al guardar un producto con código de barras
  a `datos/fotos/productos`; es una caché fuera de la copia), `GET /api/productos/<id>/fotos-candidatas` (busca en Open Food Facts por nombre y marca),
  `PUT /api/productos/<id>/foto` ({url} de una candidata) y `POST /api/productos/<id>/foto` (cuerpo: la imagen),
  `POST /api/productos/fotos` (baja las que falten); cada
  producto lleva `supermercado` (Dia, Mercadona, Mas, HSN o null, «Donde sea»; `PATCH /api/productos/<id>` lo cambia sin tocar lo demás, y
  el `PUT` sin él lo conserva), `envase` y `envase_g` (cómo se compra; de Open Food Facts si tiene código) y `categoria` (proteina, lacteos, cereales, fruta_verdura, snacks, bebidas, salsas, otros; si no se
  da, por el nombre o las categorías de Open Food Facts); `GET|POST /api/platos` (con `tipo`: desayuno, primero, principal, acompanamiento, postre, merienda;
  si no se da, por el nombre; y `porciones`: [{texto, raciones}], las cantidades que se
  ofrecen al apuntarlo, en su unidad; cada ingrediente con `gramos` por ración, `producto_id` y
  `comprar`; al leerlos, `faltan`: los ingredientes que no hay en casa, para «Disponibles»: con existencias, si se ha acabado o no llega a una ración; sin ellas, si está pendiente en la compra), `PUT|DELETE /api/platos/<id>` (PUT cambia el plato entero, nombre incluido, sin perder su id; el nombre no lleva cantidades ni la comida: «Tortilla francesa», no «Tortilla francesa (2 huevos)» ni «Yogur de postre», o da 422); `GET /api/menus?semana`, `POST /api/menus`,
  `PUT|DELETE /api/menus/<id>` (cada toma con `cantidad` e `ingredientes`: `gramos` reales por sus raciones, `unidades` si
  el producto se cuenta, como huevos o yogures; sin gramos conocidos, `cantidad_racion`);
  `GET /api/menus/comparar?semana` (cualquier día de la semana; por día: `entreno`, `objetivo`, `planeado`, `diferencia`,
  `ajuste`, `comido`, `tomas`; y el `total` de la semana); `GET|POST /api/probados` (con valoración pasa a gustos)
- Existencias (en la `unidad` del producto: g, ml, ud o envase): `GET /api/despensa/existencias` (lo que antes se
  acaba, primero); cada producto, también en `GET /api/productos`, con `existencias`, `unidad`, `se_acaba`, `va_en`
  ({supermercado, fecha} o null). `PUT /api/productos/<id>/existencias` ({existencias}: un recuento, o {delta}; devuelve
  el producto y `picoteo`, null o lo cambiado); `PATCH /api/productos/<id>` (`unidad`, `consumo_extra_semanal`,
  `supermercado`, `alternativos` (lista de súper), `vida_util_dias` (null: la de su categoría; cada producto lleva
  también `vida_util`, la que vale) y `no_se_compra` (true: fuera de la compra)).
- **La compra** (el contrato que usa Jarvis; ver «La compra»):
  - `GET /api/compra/viajes`: `{viajes, roturas, sin_viaje, plantilla, por_comprar}`. `viajes`, por fecha, uno por súper
    (y, si el de hoy ya está hecho, también el siguiente): `id`, `supermercado`, `fecha`, `cuando` («hoy», «mañana»,
    «jue 24»), `dias`, `online` (el `id` de un online calculado es null), `hecho` (cerrado hoy), `atrasado`, `nota`
    («horario reducido»), `siguiente`, `lineas` [{`producto_id`, `nombre`, `envases` (null sin envase), `cantidad`
    («2 × pack de 4», «~300 g»), `necesita`, `tiene` (para leer), `necesita_g`, `tiene_g`, `falta_g`, `se_acaba`,
    `estimado`, `sin_recuento`, `a_mano` (lo apuntado a mano de ese producto, o null)}], `a_mano` [{`id`, `articulo`,
    `cantidad`, `producto_id`, `supermercado`}] (lo «donde sea» sin producto, en el primer viaje), `comprado`
    [{`movimiento_id`, `producto_id`, `nombre`, `sumado`, `unidad`}], `recuento` (como abajo) y `estimado` (días sin
    menú en su ventana). `roturas` [{`producto_id`, `nombre`, `se_acaba`, `cuando`, `viaje` {supermercado, fecha},
    `opciones` [{supermercado, fecha, cuando}], `texto`}]. `plantilla`: false si no hay plantilla (los días sin menú solo
    cuentan el picoteo).
  - `POST /api/compra/comprado` ({`producto_id`, `envases` o `cantidad` (en su unidad); sin ninguna, lo de la línea;
    `supermercado`, sin él el de la línea}): suma a existencias, cierra el viaje y quita lo apuntado de ese producto.
    Devuelve `movimiento_id`, `sumado`, `unidad`, `despensa` (`sumado` o `iniciado`: no había datos).
    `PATCH /api/compra/comprado/<movimiento_id>` ({cantidad}) lo corrige y `DELETE` lo deshace.
  - `GET|POST /api/compra`: lo apuntado a mano ({articulo, cantidad, supermercado, producto_id}; sin producto_id se
    busca por el nombre); la cantidad se queda tal cual. `PATCH /api/compra/<id>` (`supermercado`, o `hecho: true` con
    `cantidad_comprada` opcional: con producto suma lo que diga la cantidad, cierra el viaje y la fila se va; `despensa`:
    `sumado`, `iniciado`, `sin_producto` o `sin_cantidad`, y entonces la fila se queda hasta que se diga cuánto),
    `DELETE /api/compra/<id>`.
  - `PATCH /api/compra/viajes/<súper>` ({fecha}): mueve el próximo viaje (400 si cierra o ya ha pasado).
  - `GET /api/despensa/recuento?viaje=<id>` (sin él, el próximo con algo que recontar): `{viaje, productos: [{producto_id,
    nombre, unidad, previsto, ultimo_recuento, pregunta}]}`; `POST /api/despensa/recuento` ({respuestas: [{producto_id,
    existencias, unidad}]}, unidad por defecto la del recuento): `{productos, picoteo: [{producto_id, nombre, antes,
    ahora, unidad, semanal_g, texto}]}`.
  - **Contrato viejo, hasta que el encargo 53 (jarvis) esté integrado** (sacado de la cuenta nueva, se borra después):
    `GET /api/compra/plan` (viajes pendientes con `llevar` = las líneas, `apuntados` = lo apuntado; nunca `adelantado`),
    `POST /api/productos/<id>/cesta` (lo apunta a mano), `POST /api/compra/desde-menu/<id>` (no hace nada: la lista
    sale sola), `POST /api/compra/limpiar` (no hace nada), `GET /api/despensa/alertas` y en cada producto `estado`,
    `consumo_diario`, `dias_restantes` y `en_cesta`.
- Suplementos: `GET|POST /api/suplementos`, `PUT|DELETE /api/suplementos/<id>`, `GET /api/suplementos/dia?f`,
  `PUT|DELETE /api/suplementos/<id>/tomas/<fecha>`, `GET /api/suplementos/constancia?dias`
- Una comida también se apunta con `producto_id` + `gramos`/`unidades` o `plato_id` + `raciones`
- `GET /api/entrenos?dias` (sesiones de openGym y series por músculo de 7 días)
- `GET /api/resumen?fecha` (el día frente al objetivo),
  `GET /api/falta?fecha&kcal&proteina&hidratos&grasa` (lo que queda con lo apuntado y un supuesto de lo que come fuera, y
  `propuestas`: [{opciones (plato, cantidad, raciones, macros, ingredientes en gramos), total, queda}]), `GET /api/tendencia?dias&hasta`, `GET /salud`

## Desplegar

Llegar a `main` de GitHub es desplegar (como pelucos y jarvis). Logs:
`sudo -u eloy XDG_RUNTIME_DIR=/run/user/$(id -u eloy) journalctl --user -u salud -u salud-github`.

## Desarrollo

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
SALUD_DATOS=/tmp/salud .venv/bin/uvicorn app.main:app --port 8400
```
