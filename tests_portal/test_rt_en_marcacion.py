"""Autorización del tratamiento de radioterapia cargada al dar la TAC de marcación (base de prueba local).

  DATABASE_URL=postgresql://.../miagendam_test python -m pytest tests_portal -q
"""
import os
from datetime import date, datetime, timedelta

import pytest

if "miagendam_test" not in os.getenv("DATABASE_URL", ""):
    pytest.skip("Solo contra la base de prueba miagendam_test", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from auth.jwt import get_current_user  # noqa: E402
from database import Base, SessionLocal, engine  # noqa: E402
from models import Agenda, ObraSocial, Paciente, Practica, Turno, TurnoPractica  # noqa: E402
from models.turno_autorizacion import TurnoAutorizacion  # noqa: E402

USER = {"id": 1, "username": "admin", "role": "ADMIN", "allowed_agendas": None}


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    os_ = ObraSocial(nombre="IOSCOR")
    ag = Agenda(nombre="TOMOGRAFIA", tipo="TOMOGRAFIA", slot_minutos=20, activo=True)
    marc = Practica(nombre="TAC DE MARCACIÓN", categoria="TOMOGRAFIA")
    ctrl = Practica(nombre="TAC DE CONTROL RT", categoria="TOMOGRAFIA")
    torax = Practica(nombre="TAC DE TORAX", categoria="TOMOGRAFIA")
    rt3d = Practica(nombre="RT 3D", categoria="RADIOTERAPIA")
    imrt = Practica(nombre="IMRT", categoria="RADIOTERAPIA")
    verif = Practica(nombre="VERIFICACIÓN EN EQUIPO RT", categoria="RADIOTERAPIA")   # no es una técnica
    db.add_all([os_, ag, marc, ctrl, torax, rt3d, imrt, verif])
    db.commit()
    pa = Paciente(nombre="PRUEBA", apellido="FICTICIO", dni="99000077", obra_social_id=os_.id)
    db.add(pa)
    db.commit()
    manana = datetime.combine(date.today() + timedelta(days=1), datetime.min.time())
    turnos = {}
    for nombre, hora, practicas in (("marc", 9, [marc]), ("ctrl", 10, [ctrl]), ("torax", 11, [torax]),
                                    ("marc2", 12, [marc, torax])):
        t = Turno(fecha=manana.replace(hour=hora), hora=f"{hora:02d}:00:00", duracion=20, paciente_id=pa.id,
                  agenda_id=ag.id, estado="PENDIENTE")
        db.add(t)
        db.commit()
        db.add_all([TurnoPractica(turno_id=t.id, practica_id=p.id) for p in practicas])
        db.commit()
        turnos[nombre] = t.id
    ids = {**turnos, "rt3d": rt3d.id, "imrt": imrt.id, "torax_p": torax.id}
    db.close()
    main.app.dependency_overrides[get_current_user] = lambda: USER
    with TestClient(main.app) as c:
        c.ids = ids
        yield c
    main.app.dependency_overrides.clear()


def _aut(pid, **kw):
    return {"practica_id": pid, "estado": "autorizada", "codigo": "1001", "codigo_ref": 5,
            "codigo_descripcion": "MODULO RT 3D", "nro_autorizacion": "AUT-RT-1", **kw}


def _pendientes(client):
    return {t["turno_id"]: t for t in client.get("/turnos/autorizaciones/pendientes").json()["turnos"]}


def test_marcacion_sin_cargar_figura_en_pendientes(client):
    datos = client.get("/turnos/autorizaciones/pendientes").json()
    assert [p["nombre"] for p in datos["practicas_rt"]] == ["IMRT", "RT 3D"]
    pend = _pendientes(client)
    it = pend[client.ids["marc"]]["practicas"]
    assert len(it) == 1 and it[0]["rt_marcacion"] is True and it[0]["practica_id"] is None
    assert client.ids["ctrl"] not in pend   # la TAC de control RT no pide nada


def test_guarda_el_tratamiento_en_la_tac(client):
    t = client.ids["marc"]
    r = client.put(f"/turnos/{t}/autorizaciones", json=[_aut(client.ids["rt3d"])])
    assert r.status_code == 200, r.text
    v = client.get(f"/turnos/{t}/autorizaciones").json()
    assert [(a["practica_id"], a["nro_autorizacion"], a["codigo"]) for a in v] == [(client.ids["rt3d"], "AUT-RT-1", "1001")]
    assert t not in _pendientes(client)


def test_cambiar_la_tecnica_reutiliza_la_fila(client):
    t = client.ids["marc"]
    r = client.put(f"/turnos/{t}/autorizaciones", json=[_aut(client.ids["imrt"], codigo="1002", codigo_ref=6)])
    assert r.status_code == 200, r.text
    db = SessionLocal()
    filas = db.query(TurnoAutorizacion).filter(TurnoAutorizacion.turno_id == t).all()
    db.close()
    assert [(f.practica_id, f.codigo) for f in filas] == [(client.ids["imrt"], "1002")]
    assert filas[0].modificado_por_id == 1


def test_pendiente_con_motivo(client):
    t = client.ids["marc2"]
    r = client.put(f"/turnos/{t}/autorizaciones",
                   json=[{"practica_id": client.ids["rt3d"], "estado": "pendiente", "motivo": "En auditoría de la obra social"}])
    assert r.status_code == 200, r.text
    it = {i["practica"]: i for i in _pendientes(client)[t]["practicas"]}
    rt = next(i for i in it.values() if i.get("rt_marcacion"))
    assert rt["estado"] == "pendiente" and rt["practica_id"] == client.ids["rt3d"]
    assert "TAC DE TORAX" in it   # la otra práctica del turno sigue pidiendo su autorización


def test_no_se_carga_en_turnos_sin_marcacion(client):
    for t in (client.ids["torax"], client.ids["ctrl"]):
        r = client.put(f"/turnos/{t}/autorizaciones", json=[_aut(client.ids["rt3d"])])
        assert r.status_code == 422 and "TAC de marcación" in r.json()["detail"]


def test_un_solo_tratamiento_por_tac(client):
    r = client.put(f"/turnos/{client.ids['marc']}/autorizaciones",
                   json=[_aut(client.ids["rt3d"]), _aut(client.ids["imrt"])])
    assert r.status_code == 422


def test_autorizacion_comun_sigue_igual(client):
    t = client.ids["torax"]
    r = client.put(f"/turnos/{t}/autorizaciones", json=[_aut(client.ids["torax_p"], codigo="34.02.01")])
    assert r.status_code == 200, r.text
    assert t not in _pendientes(client)
