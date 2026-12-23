"""Completar y corregir la autorización desde el turno, y buscarla por paciente.

  DATABASE_URL=postgresql://.../miagendam_test python -m pytest tests_portal -q
"""
import os
from datetime import datetime, timedelta

import pytest

if "miagendam_test" not in os.getenv("DATABASE_URL", ""):
    pytest.skip("Solo contra la base de prueba miagendam_test", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from auth.jwt import get_current_user  # noqa: E402
from database import Base, SessionLocal, engine  # noqa: E402
from models import Agenda, ObraSocial, Paciente, Practica, Turno  # noqa: E402

ADMIN = {"id": 1, "username": "admin", "role": "ADMIN", "allowed_agendas": None}
HOY = datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
AUT = {"estado": "autorizada", "codigo": "34.02", "nro_autorizacion": "N-1"}


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    main.app.dependency_overrides[get_current_user] = lambda: ADMIN
    with TestClient(main.app) as c, SessionLocal() as db:
        os_ = ObraSocial(nombre="OS PRUEBA")
        ags = {k: Agenda(nombre=f"AG {k}", tipo=k) for k in ("TOMOGRAFIA", "RADIOTERAPIA", "CONSULTA_MEDICA")}
        prs = {"tac": Practica(nombre="TAC DE PRUEBA", categoria="TOMOGRAFIA"), "abd": Practica(nombre="TAC DE ABDOMEN P", categoria="TOMOGRAFIA"),
               "rt": Practica(nombre="RT 3D PRUEBA", categoria="RADIOTERAPIA"), "con": Practica(nombre="CONSULTA PRUEBA", categoria="CONSULTA_MEDICA"),
               "marc": Practica(nombre="TAC DE MARCACION P", categoria="TOMOGRAFIA")}
        db.add_all([os_, *ags.values(), *prs.values()])
        db.flush()
        pa = Paciente(nombre="JUANA MARIA", apellido="FICTICIA", dni="99400001", obra_social_id=os_.id)
        db.add(pa)
        db.flush()

        def turno(ag, dias, *p, estado="pendiente"):
            t = Turno(fecha=HOY + timedelta(days=dias), hora="09:00:00", duracion=10, paciente_id=pa.id, agenda_id=ags[ag].id, estado=estado)
            t.practicas = [prs[x] for x in p]
            db.add(t)
            db.flush()
            return t.id
        c.t = {"tac": turno("TOMOGRAFIA", 40, "tac", "abd"), "viejo": turno("TOMOGRAFIA", -30, "tac", estado="completado"),
               "con": turno("CONSULTA_MEDICA", 1, "con"), "marc": turno("TOMOGRAFIA", 2, "marc"),
               "rt_viejo": turno("RADIOTERAPIA", -100, "rt", estado="completado"),
               "rt": [turno("RADIOTERAPIA", n, "rt") for n in (3, 4, 5)]}
        c.p = {k: v.id for k, v in prs.items()}
        db.commit()
        yield c
    main.app.dependency_overrides.clear()


def _estado(c, *ids):
    return c.get("/turnos/autorizaciones/estado?ids=" + ",".join(map(str, ids))).json()


def _ficha(c, tid):
    return c.get(f"/turnos/autorizaciones/turno/{tid}").json()["turnos"]


def test_pendiente_se_completa_y_despues_se_corrige(client):
    t, tac, abd = client.t["tac"], client.p["tac"], client.p["abd"]
    assert _estado(client, t) == {str(t): "sin_cargar"}
    client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": p, "estado": "pendiente", "motivo": "Otro"} for p in (tac, abd)])
    assert _estado(client, t) == {str(t): "pendiente"}
    assert client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": tac, **AUT}]).status_code == 200
    assert _estado(client, t) == {str(t): "pendiente"}   # falta la otra práctica
    client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": abd, **AUT}])
    assert _estado(client, t) == {str(t): "autorizada"}
    pr = {p["practica_id"]: p for p in _ficha(client, t)[0]["practicas"]}
    assert pr[tac]["estado"] == "autorizada" and pr[tac]["actual"]["nro_autorizacion"] == "N-1"
    client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": tac, **AUT, "nro_autorizacion": "N-2"}])
    pr = {p["practica_id"]: p for p in _ficha(client, t)[0]["practicas"]}
    assert (pr[tac]["actual"]["nro_autorizacion"], pr[abd]["actual"]["nro_autorizacion"]) == ("N-2", "N-1")


def test_consulta_no_lleva_autorizacion(client):
    assert _estado(client, client.t["con"]) == {} and _ficha(client, client.t["con"]) == []


def test_tac_de_marcacion(client):
    t = client.t["marc"]
    f = _ficha(client, t)[0]
    assert f["practicas"][0]["rt_marcacion"] and "tratamiento" not in f
    client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": client.p["rt"], **AUT}])
    assert _estado(client, t) == {str(t): "autorizada"}
    assert _ficha(client, t)[0]["practicas"][0]["practica_id"] == client.p["rt"]


def test_radioterapia_todo_el_tratamiento(client):
    a, b, c = client.t["rt"]
    f = _ficha(client, b)[0]
    assert f["tratamiento"]["turno_ids"] == [a, b, c]   # no toma el tratamiento de hace 100 días
    client.put(f"/turnos/{a}/autorizaciones", json=[{"practica_id": client.p["rt"], **AUT}])
    assert _ficha(client, b)[0]["tratamiento"]["turno_ids"] == [b, c]          # completa las que faltan
    assert _ficha(client, a)[0]["tratamiento"]["turno_ids"] == [a, b, c]       # corrige todas
    r = client.put("/turnos/autorizaciones/tratamiento", json={"turno_ids": [a, b, c], "autorizacion": {"practica_id": client.p["rt"], **AUT}})
    assert r.status_code == 200 and set(_estado(client, a, b, c).values()) == {"autorizada"}


def test_busca_por_paciente_en_todas_las_fechas(client):
    url = "/turnos/autorizaciones/pendientes"
    viejo = client.t["viejo"]
    assert viejo not in {t["turno_id"] for t in client.get(url).json()["turnos"]}
    for q in ("ficticia", "Ficticia, Juana", "99.400.001", "99400001"):
        assert viejo in {t["turno_id"] for t in client.get(url, params={"paciente": q}).json()["turnos"]}, q
    assert client.get(url, params={"paciente": "nadie"}).json()["turnos"] == []


def test_agenda_sin_permiso(client):
    main.app.dependency_overrides[get_current_user] = lambda: {"id": 99, "username": "x", "role": "RECEPCION", "allowed_agendas": "999"}
    try:
        assert _estado(client, client.t["tac"]) == {}
        assert client.get(f"/turnos/autorizaciones/turno/{client.t['tac']}").status_code == 403
    finally:
        main.app.dependency_overrides[get_current_user] = lambda: ADMIN
