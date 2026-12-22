# Salud

Dieta, peso y días de entreno de Eloy: el dashboard y la API con la que Jarvis apunta lo que Eloy le cuenta (comidas
por texto, voz o foto; pesajes; si ha entrenado) y lee los resúmenes. Los entrenos detallados irán en openGym.

Corre en el servidor (eloydev) y solo se ve desde la tailnet: **https://eloydev.taildf0e61.ts.net:10003**.
Este repo solo tiene el código; los datos están en el servidor (`~/salud/datos/salud.db`) y entran en la copia diaria
(`copia-servidor`, repo medios).

## Las cuentas (`app/calculos.py`)

- **Gasto del día** (estimado): Mifflin-St Jeor × actividad de la vida diaria sin el gimnasio (sedentario 1,2,
  ligero 1,375, moderado 1,55, muy activo 1,725) + las kcal activas del entreno de ese día: las del reloj
  (`kcal_ejercicio` del día) o, si no las hay, la estimación de la sesión del perfil (`kcal_gym` 400, `kcal_hyrox` 450;
  los días de Hyrox, en `dias_hyrox`). Un día de descanso es solo BMR × actividad.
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

## Las existencias (`app/existencias.py`)

Se descuentan solas con el menú de la semana (o la plantilla más reciente si esa semana no tiene), cada toma a su hora, más
el consumo fuera del menú. Solo cuentan los ingredientes con `producto_id` y sin `comprar: false`: lo que se come fuera no gasta.
Hasta que no se indica cuánto queda de un producto o se compra, está «sin datos». A cero está «agotado», lo gaste el menú o no.
Con existencias y sin consumo está «ok», sin días: `consumo_extra_semanal` permite calcularlos.
Cuando quedan 3 días o menos (o se acaba) pasa solo a la compra, una vez por aviso (`cesta_auto`); hasta que Jarvis pase al aviso por viaje (`GET /api/compra/plan`), lo avisa por Telegram con `cesta_auto`.
Lo que hay que comprar de un producto con existencias se calcula siempre igual: lo que gastan el menú y el consumo extra
hasta el viaje siguiente al próximo de su súper (ver «Viajes al súper») menos lo que hay, redondeado a envases («2 × pack de 4 · necesitas 11 yogures, tienes 6 yogures»).
Así lo añaden la cesta y el menú, y así se rehace la cantidad de cada artículo pendiente con producto cada vez que se lee
la lista (a mano o no): cambia al consumir, al cambiar el menú o el consumo extra. Si lo que hay ya llega, el artículo se
queda como «ya no hace falta · …» (`hace_falta: false`, atenuado en la app); no se borra. Lo comprado no se toca, y lo
que está «sin datos», sin producto o sin consumo se queda con la cantidad que tenga.
Al pasar un menú a la compra lo que no se gasta en esos días (un menú más lejano) cuenta con toda su semana, y lo
«sin datos», entero.

## Viajes al súper (`existencias.plan_viajes`, `GET /api/compra/plan`)

Regla voraz del estudio `docs/estudio-viajes-compra.md` (pasos 1-4), calculada al vuelo en cada lectura:
- **Cuándo se acaba** cada cosa se mira toma a toma, no con la media: el menú de cada día a su hora (la semana que no
  tiene menú, la plantilla) y el consumo extra según pasa el tiempo. Es la hora de la primera toma que ya no se cubre
  (el queso fresco que se gasta en la pizza del miércoles no se acaba hasta la siguiente pizza, aunque la media diga
  el viernes).
- **Cuándo**: cada súper va el último día abierto en que, comprando a mediodía, llega a tiempo lo primero que solo se
  compra allí (lo perecedero, un día antes de que se acabe, salvo que ese día cierre y aguante hasta el siguiente día
  abierto: lo que dura hasta el sábado no adelanta el viaje al jueves por el festivo del viernes; en los online, HSN,
  también los días de envío) o, si nada aprieta antes, por **costumbre**: Dia y
  Mercadona cada 7 días, Mas cada 14, HSN solo cuando hace falta (perfil: `cadencia_compra` y `envio_dias`,
  `{súper: días}`), desde la última compra allí (al marcar algo comprado se apunta en `ultimas_compras`; sin ninguna,
  desde hoy). Cierran los domingos, los festivos nacionales y Jueves y Viernes Santo (lista fija en el código); el 24 y
  el 31 de diciembre, «horario reducido». La agenda no cuenta.
- **Dónde**: `supermercado` es el preferido y `alternativos` los otros posibles (los panecillos, Dia o Mercadona; las
  nueces, Mercadona o Dia); lo «donde sea» vale en Dia, Mercadona o Mas. Van al primer viaje que llegue a tiempo (si
  empatan, al preferido); si ninguno llega, adelantan el de su preferido (o el más cercano).
- **Qué y cuánto**: en cada viaje va lo que no aguanta hasta el siguiente (fecha + cadencia); lo agotado que nada
  gasta (ni el menú ni el extra) no fuerza viaje ni se lleva: sale en «revisar». La cantidad cubre hasta ese siguiente
  viaje con su margen (el día de lo perecedero y el envío), para que lo comprado no haga adelantar ese viaje, y nada más
  (un ciclo: la cadencia de su súper; en el Mas, 14 días), aunque dure
  mucho: la despensa no es ilimitada. **Acopio** solo si se marca por producto: `acopio_ciclos` (1 por defecto; 2 o 3:
  para tantos viajes), en la hoja del producto («Se compra para») o con el `PATCH`/`PUT` del producto (Jarvis, en
  `despensa` → `producto`); hoy, la passata (2). Nunca más de su vida útil: `vida_util_dias` por producto o, sin él,
  por categoría (fruta_verdura, lacteos, proteina y otros 7; cereales 60; snacks y bebidas 90; salsas 180); por debajo
  de 30 días es perecedero (se va un día antes de que se acabe; el día de margen puede pasarse de su vida útil). Es la
  misma cuenta que la lista de la compra.
- En la app, la pestaña Compra tiene una línea por súper encima de la lista (y la fecha junto a cada súper de la lista).

## Cómo está hecho

| Fichero | Qué hace |
|---|---|
| `app/main.py` | FastAPI: la página y la API. SQLite en `datos/salud.db` (perfil, comidas, pesos, días) |
| `app/cocina.py` | Gustos, despensa (con Open Food Facts por código de barras), platos, menús, lista de la compra y probados |
| `app/existencias.py` | Lo que queda de cada producto, lo que dura según el menú, las alertas, la cesta y lo que suma cada compra |
| `docs/estudio-viajes-compra.md` | Estudio para planificar cuándo ir a cada supermercado (pasos 1-4 hechos: «Viajes al súper») |
| `docs/rediseno-compra.md` | Análisis (sin implementar, encargo 51): una sola cuenta para despensa, lista y viajes |
| `app/cantidades.py` | Cantidades escritas («4 × paquete de 225 g», «medio paquete», «2 yogures») a gramos y al revés |
| `app/suplementos.py` | Suplementos (dosis, momento, todos los días o solo de entreno) y sus tomas diarias |
| `app/entrenos.py` | Las sesiones de openGym (token de solo lectura `SALUD_OPENGYM_TOKEN` en `~/.config/salud/salud.env`): días de entreno reales, series por músculo |
| `scripts/instalar-opengym.sh` | Instala openGym (versión fija, sin Docker): API como servicio de usuario, web con nginx en 127.0.0.1:8500, tailnet :10004 |
| `app/calculos.py` | Gasto, objetivos, macros, IMC, tendencia de peso, planeado frente a objetivo y combinaciones para lo que falta (funciones puras) |
| `static/index.html` | La app (se añade a la pantalla de inicio del iPhone: `manifest.webmanifest` e iconos): Hoy (anillo de kcal, macros, suplementos para marcar, comidas), Entreno, Cocina (menú, platos, despensa, gustos, probados, suplementos), Compra y Progreso (peso y % grasa, kcal, proteína, constancia) |
| `scripts/instalar.sh` | Instala o actualiza todo como eloy: clon en `~/salud`, servicio de usuario, despliegue y `tailscale serve` |
| `scripts/desplegar.sh` | `salud-github.timer` cada 5 min: tests → copia de la BD → avance → reinicio → `/salud` → vuelta atrás |

API (solo 127.0.0.1 y la tailnet, sin token, como pelucos):
- `GET|PATCH /api/perfil` (nacimiento, sexo, altura_cm, actividad, objetivo, ritmo_kg_semana, dias_entreno 0=lunes,
  proteina_g_kg, grasa_g_kg, notas, cadencia_compra y envio_dias: {súper: días})
- `POST /api/comidas`, `GET /api/comidas?desde&hasta`, `PATCH|DELETE /api/comidas/<id>` (`cantidad` aparte: «2 huevos», «175 g de pasta»; con `plato_id` o `producto_id`, si no se da, la porción del plato o los gramos)
- `PUT|DELETE /api/pesos/<fecha>` (kg y, opcional, grasa_pct de la báscula), `PATCH /api/dias/<fecha>` (entreno, pasos, kcal_ejercicio, sueno_h, nota)
- Cocina: `GET|PUT /api/gustos`, `DELETE /api/gustos/<alimento>`; `GET /api/productos?q`, `POST /api/productos`,
  `PUT|DELETE /api/productos/<id>`, `GET /api/productos/codigo/<ean>` (despensa u Open Food Facts; solo sale el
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
  `ajuste`, `comido`, `tomas`; y el `total` de la semana); `GET|POST /api/compra` (al leerla, la cantidad de lo pendiente con existencias se rehace; `hace_falta`),
  `GET /api/compra/plan` (ver abajo), `PATCH|DELETE /api/compra/<id>` (`hecho`, `supermercado`, `cantidad_comprada`; cada artículo con su `producto_id`, que se busca por el nombre si no se manda), `POST /api/compra/limpiar`,
  `POST /api/compra/desde-menu/<id>` (por producto, lo que falta como en la cesta —hasta el viaje siguiente de su súper menos las existencias, ver «Las existencias»— o, si no se gasta en esos días, los gramos de la semana del menú, redondeado a envases: «1 × paquete de 500 g · necesitas ~1,1 kg, tienes ~1 kg»; hereda el supermercado del producto; lo que ya hay de sobra no se añade y sale en `cubiertos` con cuánto hace falta y cuánto hay; lo que no tiene existencias se compra entero y sale en `sin_datos`; lo ya pendiente no se toca, `ya_estaban`); `GET|POST /api/probados` (con valoración pasa a gustos)
- Existencias (en la `unidad` del producto: g, ml o ud): `GET /api/despensa/existencias` (lo que antes se acaba, primero) y
  `GET /api/despensa/alertas` (solo `poco` y `agotado`); cada producto, también en `GET /api/productos`, con `existencias`,
  `unidad`, `consumo_diario` (media de los próximos 7 días), `dias_restantes` (null sin consumo), `estado` (ok, poco, agotado, sin_datos) y `en_cesta`.
  `PUT /api/productos/<id>/existencias` ({existencias} o {delta}, y `motivo`); `PATCH /api/productos/<id>` (`unidad`,
  `consumo_extra_semanal`, `ajuste`, `supermercado`, `alternativos` (lista de súper), `vida_util_dias` (null: la de su
  categoría; cada producto lleva también `vida_util`, la que vale), `acopio_ciclos` (1-3: para cuántos viajes se compra;
  el `PUT` sin él lo conserva)); `POST /api/productos/<id>/cesta` (lo que falta
  hasta su viaje siguiente, en envases; si ya está pendiente, ese artículo con `ya_estaba`). `PATCH /api/compra/<id>` con `hecho` suma lo comprado
  (`cantidad_comprada` o lo que diga la cantidad) y al desmarcarlo lo resta; `sumado` dice cuánto y
  `despensa`, qué ha pasado: `sumado`, `iniciado` (no había datos: las existencias empiezan con lo comprado), `restado`,
  `sin_cantidad` (no se sabe cuánto es: falta `cantidad_comprada`), `sin_producto` o `sin_cambios`
- **`GET /api/compra/plan`** (solo lectura; el contrato que usa Jarvis para avisar por viaje, la víspera y cuando se
  adelanta, en lugar del aviso por producto de `cesta_auto`): lista de viajes, uno por súper, por fecha (los que no
  hacen falta, `fecha` null, al final). Cada uno: `supermercado`, `fecha` (AAAA-MM-DD o null), `cuando` («hoy»,
  «mañana», «jue 24»), `dias` (desde hoy), `online`, `por` (`se_acaba` o `costumbre`), `adelantado` (antes de lo que
  tocaba por costumbre), `motivo` («se acaba Leche vie 25; jue 24 cierra»), `nota` («horario reducido» o null),
  `costumbre` y `siguiente` (fechas), `llevar` [{`producto_id`, `nombre`, `cantidad` (como en la lista), `estado`,
  `dias_restantes` (la media), `se_acaba` (el día de la primera toma que no se cubre, mirando el menú día a día), `en_cesta`,
  `acopio_ciclos`, `movil`}], `revisar` [{`producto_id`, `nombre`}] (sin existencias, o agotado sin que nada lo gaste:
  «revisa si queda»; no fuerza viaje) y `apuntados` [{`id`, `articulo`, `cantidad`}] (lo pendiente de la lista de ese súper
  que no es de `llevar` ni lo que la despensa añadió sola y está en `revisar`; lo «donde sea», en el primer viaje). Para saber si un viaje se ha adelantado, se compara su
  `fecha` con la de la lectura anterior.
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
