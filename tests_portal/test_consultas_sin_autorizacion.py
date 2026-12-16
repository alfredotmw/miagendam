"""Consultas (consultorios privados): por ahora no se facturan, no piden autorización.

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
from routers.autorizaciones import es_consulta, lleva_autorizacion  # noqa: E402

USER = {"id": 1, "username": "admin", "role": "ADMIN", "allowed_agendas": None}


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    os_ = ObraSocial(nombre="IOSCOR")
    cons = Agenda(nombre="CONSULTORIO 1", tipo="CONSULTORIO", slot_minutos=20, activo=True)
    tom = Agenda(nombre="TOMOGRAFIA", tipo="TOMOGRAFIA", slot_minutos=20, activo=True)
    c1 = Practica(nombre="CONSULTA DE 1RA VEZ", categoria="CONSULTA_MEDICA")
    rec = Practica(nombre="RECETA/CERTIFICADO", categoria="CONSULTA_MEDICA")
    tac = Practica(nombre="TAC DE TORAX", categoria="TOMOGRAFIA")
    db.add_all([os_, cons, tom, c1, rec, tac])
    db.commit()
    pa = Paciente(nombre="PRUEBA", apellido="CONSULTA", dni="99200001", obra_social_id=os_.id)
    db.add(pa)
    db.commit()
    manana = datetime.combine(date.today() + timedelta(days=1), datetime.min.time()).replace(hour=9)
    t1 = Turno(fecha=manana, hora="09:00:00", duracion=20, paciente_id=pa.id, agenda_id=cons.id, estado="PENDIENTE")
    t2 = Turno(fecha=manana, hora="10:00:00", duracion=20, paciente_id=pa.id, agenda_id=tom.id, estado="PENDIENTE")
    db.add_all([t1, t2])
    db.commit()
    db.add_all([TurnoPractica(turno_id=t1.id, practica_id=c1.id), TurnoPractica(turno_id=t1.id, practica_id=rec.id),
                TurnoPractica(turno_id=t2.id, practica_id=tac.id)])
    db.commit()
    ids = {"consulta": t1.id, "tac": t2.id}
    db.close()
    main.app.dependency_overrides[get_current_user] = lambda: USER
    with TestClient(main.app) as c:
        c.ids = ids
        yield c
    main.app.dependency_overrides.clear()


def test_es_consulta():
    assert es_consulta(Practica(nombre="CONSULTA DE CONTROL", categoria="CONSULTA_MEDICA"))
    assert es_consulta(Practica(nombre="RECETA/CERTIFICADO", categoria="CONSULTA_MEDICA"))
    assert es_consulta(Practica(nombre="Consulta oncológica", categoria="QUIMIOTERAPIA"))
    assert not es_consulta(Practica(nombre="TAC DE TORAX", categoria="TOMOGRAFIA"))
    assert not lleva_autorizacion(Practica(nombre="TAC DE MARCACION", categoria="TOMOGRAFIA"))
    assert lleva_autorizacion(Practica(nombre="TAC DE TORAX", categoria="TOMOGRAFIA"))


def test_pendientes_no_incluye_consultas(client):
    turnos = client.get("/turnos/autorizaciones/pendientes").json()["turnos"]
    ids = {t["turno_id"] for t in turnos}
    assert client.ids["consulta"] not in ids
    assert client.ids["tac"] in ids
