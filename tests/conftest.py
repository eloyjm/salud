import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    import httpx
    from app import cocina
    # nunca a internet: Open Food Facts no tiene nada salvo que un test diga otra cosa
    monkeypatch.setattr(cocina, "TRANSPORTE_OFF", httpx.MockTransport(lambda req: httpx.Response(404, json={})))
    monkeypatch.setenv("SALUD_DATOS", str(tmp_path))
    import app.main
    importlib.reload(app.main)
    return TestClient(app.main.app)
