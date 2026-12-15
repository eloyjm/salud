# Salud

Dieta, peso y días de entreno de Eloy: el dashboard y la API con la que Jarvis apunta lo que Eloy le cuenta (comidas
por texto, voz o foto; pesajes; si ha entrenado) y lee los resúmenes. Los entrenos detallados irán en openGym.

Corre en el servidor (eloydev) y solo se ve desde la tailnet: **https://eloydev.taildf0e61.ts.net:10003**.
Este repo solo tiene el código; los datos están en el servidor (`~/salud/datos/salud.db`) y entran en la copia diaria
(`copia-servidor`, repo medios).

## Las cuentas (`app/calculos.py`)

- **Gasto**: al principio, Mifflin-St Jeor × actividad del día a día (sin el gimnasio). Con 14 días de comidas
  apuntados en las últimas 3 semanas y pesajes al principio y al final, el **gasto real**: media de lo comido −
  variación de peso × 7700 / días. Corrige a la fórmula y al reloj.
- **Objetivo del día**: gasto + ritmo (kg/semana × 7700 / 7; por defecto −0,5 % del peso para definir, +0,25 % para
  volumen). Los días de entreno, +10 % (más hidratos) y los de descanso lo que toque de menos, con la misma media.
- **Macros**: proteína 2 g/kg y grasa 0,8 g/kg (cambiables en el perfil); los hidratos, lo que queda.
- **Peso**: media de los pesajes de los últimos 7 días.

## Cómo está hecho

| Fichero | Qué hace |
|---|---|
| `app/main.py` | FastAPI: la página y la API. SQLite en `datos/salud.db` (perfil, comidas, pesos, días) |
| `app/cocina.py` | Gustos, despensa (con Open Food Facts por código de barras), platos, menús, lista de la compra y probados |
| `app/suplementos.py` | Suplementos (dosis, momento, todos los días o solo de entreno) y sus tomas diarias |
| `app/entrenos.py` | Las sesiones de openGym (token de solo lectura `SALUD_OPENGYM_TOKEN` en `~/.config/salud/salud.env`): días de entreno reales, series por músculo |
| `scripts/instalar-opengym.sh` | Instala openGym (versión fija, sin Docker): API como servicio de usuario, web con nginx en 127.0.0.1:8500, tailnet :10004 |
| `app/calculos.py` | Gasto, objetivos, macros, IMC y tendencia de peso (funciones puras) |
| `static/index.html` | La app (se añade a la pantalla de inicio del iPhone: `manifest.webmanifest` e iconos): Hoy (anillo de kcal, macros, suplementos para marcar, comidas), Entreno, Cocina (menú, platos, despensa, gustos, probados, suplementos), Compra y Progreso (peso y % grasa, kcal, proteína, constancia) |
| `scripts/instalar.sh` | Instala o actualiza todo como eloy: clon en `~/salud`, servicio de usuario, despliegue y `tailscale serve` |
| `scripts/desplegar.sh` | `salud-github.timer` cada 5 min: tests → copia de la BD → avance → reinicio → `/salud` → vuelta atrás |

API (solo 127.0.0.1 y la tailnet, sin token, como pelucos):
- `GET|PATCH /api/perfil` (nacimiento, sexo, altura_cm, actividad, objetivo, ritmo_kg_semana, dias_entreno 0=lunes,
  proteina_g_kg, grasa_g_kg, notas)
- `POST /api/comidas`, `GET /api/comidas?desde&hasta`, `PATCH|DELETE /api/comidas/<id>` (`cantidad` aparte: «2 huevos», «175 g de pasta»; con `plato_id` o `producto_id`, si no se da, la porción del plato o los gramos)
- `PUT|DELETE /api/pesos/<fecha>` (kg y, opcional, grasa_pct de la báscula), `PATCH /api/dias/<fecha>` (entreno, pasos, kcal_ejercicio, sueno_h, nota)
- Cocina: `GET|PUT /api/gustos`, `DELETE /api/gustos/<alimento>`; `GET /api/productos?q`, `POST /api/productos`,
  `PUT|DELETE /api/productos/<id>`, `GET /api/productos/codigo/<ean>` (despensa u Open Food Facts; solo sale el
  código), `GET /api/productos/<id>/foto` (la de Open Food Facts, bajada al guardar un producto con código de barras
  a `datos/fotos/productos`; es una caché fuera de la copia), `GET /api/productos/<id>/fotos-candidatas` (busca en Open Food Facts por nombre y marca),
  `PUT /api/productos/<id>/foto` ({url} de una candidata) y `POST /api/productos/<id>/foto` (cuerpo: la imagen),
  `POST /api/productos/fotos` (baja las que falten); cada
  producto lleva `supermercado` (Dia, Mercadona, Mas, HSN o null, «Donde sea»; `PATCH /api/productos/<id>` cambia solo eso, y
  el `PUT` sin él lo conserva), `envase` y `envase_g` (cómo se compra; de Open Food Facts si tiene código) y `categoria` (proteina, lacteos, cereales, fruta_verdura, snacks, bebidas, salsas, otros; si no se
  da, por el nombre o las categorías de Open Food Facts); `GET|POST /api/platos` (con `tipo`: desayuno, primero, principal, acompanamiento, postre, merienda;
  si no se da, por el nombre; y `porciones`: [{texto, raciones}], las cantidades que se
  ofrecen al apuntarlo, en su unidad; cada ingrediente con `gramos` por ración, `producto_id` y
  `comprar`; al leerlos, `faltan`: los ingredientes que están en la compra por comprar, para «Disponibles»), `DELETE /api/platos/<id>`; `GET /api/menus?semana`, `POST /api/menus`,
  `PUT|DELETE /api/menus/<id>`; `GET|POST /api/compra`, `PATCH|DELETE /api/compra/<id>` (`hecho`, `supermercado`, `queda`: pendiente pero aún queda algo, no quita recetas de disponibles; cada artículo con su `producto_id`, que se busca por el nombre si no se manda), `POST /api/compra/limpiar`,
  `POST /api/compra/desde-menu/<id>` (suma gramos por producto y redondea a envases: «4 × paquete de 225 g · necesitas 50 lonchas» y hereda el supermercado del producto); `GET|POST /api/probados` (con valoración pasa a gustos)
- Suplementos: `GET|POST /api/suplementos`, `PUT|DELETE /api/suplementos/<id>`, `GET /api/suplementos/dia?f`,
  `PUT|DELETE /api/suplementos/<id>/tomas/<fecha>`, `GET /api/suplementos/constancia?dias`
- Una comida también se apunta con `producto_id` + `gramos`/`unidades` o `plato_id` + `raciones`
- `GET /api/entrenos?dias` (sesiones de openGym y series por músculo de 7 días)
- `GET /api/resumen?fecha` (el día frente al objetivo), `GET /api/tendencia?dias&hasta`, `GET /salud`

## Desplegar

Llegar a `main` de GitHub es desplegar (como pelucos y jarvis). Logs:
`sudo -u eloy XDG_RUNTIME_DIR=/run/user/$(id -u eloy) journalctl --user -u salud -u salud-github`.

## Desarrollo

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
SALUD_DATOS=/tmp/salud .venv/bin/uvicorn app.main:app --port 8400
```
