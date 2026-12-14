"""N° de afiliado del paciente (lo carga recepción al dar el turno, lo usa facturación).

  DATABASE_URL=postgresql://.../miagendam_test python -m pytest tests_portal -q
"""
import os

import pytest

if "miagendam_test" not in os.getenv("DATABASE_URL", ""):
    pytest.skip("Solo contra la base de prueba miagendam_test", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from auth.jwt import get_current_user  # noqa: E402
from database import Base, engine  # noqa: E402

USER = {"id": 1, "username": "admin", "role": "ADMIN", "allowed_agendas": None}


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    main.app.dependency_overrides[get_current_user] = lambda: USER
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


def _crear(client, dni, **extra):
    data = {"nombre": "Prueba", "apellido": "Ficticio", "dni": dni,
            "fecha_nacimiento": "1960-05-10", "obra_social_nombre": "IOSCOR", **extra}
    r = client.post("/pacientes/", json=data)
    assert r.status_code == 200, r.text
    return r.json()


def test_alta_guarda_y_devuelve_afiliado(client):
    p = _crear(client, "99100001", nro_afiliado="  12345/01 ab ")
    assert p["nro_afiliado"] == "12345/01 AB"
    r = client.get("/pacientes/dni/99.100.001")
    assert r.json()["nro_afiliado"] == "12345/01 AB"


def test_alta_sin_afiliado_sigue_funcionando(client):
    p = _crear(client, "99100002")
    assert p["nro_afiliado"] is None


def test_editar_sin_mandar_afiliado_no_lo_borra(client):
    p = _crear(client, "99100003", nro_afiliado="777")
    # Otra pantalla que no conoce el campo (o lo manda vacío): no se pierde.
    r = client.put(f"/pacientes/{p['id']}", json={"telefono": "3794000000"})
    assert r.json()["nro_afiliado"] == "777"
    r = client.put(f"/pacientes/{p['id']}", json={"nro_afiliado": "", "obra_social_nombre": "IOSCOR"})
    assert r.json()["nro_afiliado"] == "777"
    r = client.put(f"/pacientes/{p['id']}", json={"nro_afiliado": None})
    assert r.json()["nro_afiliado"] == "777"


def test_editar_cambia_afiliado(client):
    p = _crear(client, "99100004", nro_afiliado="111")
    r = client.put(f"/pacientes/{p['id']}", json={"nro_afiliado": "222"})
    assert r.json()["nro_afiliado"] == "222"


def test_cambio_de_obra_social_sin_afiliado_nuevo_lo_borra(client):
    p = _crear(client, "99100005", nro_afiliado="999")
    r = client.put(f"/pacientes/{p['id']}", json={"obra_social_nombre": "OSDE"})
    assert r.json()["obra_social"]["nombre"] == "OSDE"
    assert r.json()["nro_afiliado"] is None


def test_cambio_de_obra_social_con_afiliado_nuevo(client):
    p = _crear(client, "99100006", nro_afiliado="999")
    r = client.put(f"/pacientes/{p['id']}", json={"obra_social_nombre": "OSDE", "nro_afiliado": "6100 2233"})
    assert r.json()["nro_afiliado"] == "6100 2233"
