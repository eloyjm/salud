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
| `app/calculos.py` | Gasto, objetivos, macros, IMC y tendencia de peso (funciones puras) |
| `static/index.html` | El dashboard: el día (con navegación), comidas, calorías y proteína de 30 días, peso de 90 |
| `scripts/instalar.sh` | Instala o actualiza todo como eloy: clon en `~/salud`, servicio de usuario, despliegue y `tailscale serve` |
| `scripts/desplegar.sh` | `salud-github.timer` cada 5 min: tests → copia de la BD → avance → reinicio → `/salud` → vuelta atrás |

API (solo 127.0.0.1 y la tailnet, sin token, como pelucos):
- `GET|PATCH /api/perfil` (nacimiento, sexo, altura_cm, actividad, objetivo, ritmo_kg_semana, dias_entreno 0=lunes,
  proteina_g_kg, grasa_g_kg, notas)
- `POST /api/comidas`, `GET /api/comidas?desde&hasta`, `PATCH|DELETE /api/comidas/<id>`
- `PUT|DELETE /api/pesos/<fecha>` (kg y, opcional, grasa_pct de la báscula), `PATCH /api/dias/<fecha>` (entreno, pasos, kcal_ejercicio, sueno_h, nota)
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
