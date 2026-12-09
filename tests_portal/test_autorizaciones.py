"""Autorización de la obra social al dar el turno (base de prueba local).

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

USER = {"id": 1, "username": "admin", "role": "ADMIN", "allowed_agendas": None}


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    os_ = ObraSocial(nombre="IOSCOR")
    ag = Agenda(nombre="TOMOGRAFIA", tipo="TOMOGRAFIA", slot_minutos=20, activo=True)
    tac = Practica(nombre="TAC DE TORAX", categoria="TOMOGRAFIA")
    abd = Practica(nombre="TAC DE ABDOMEN", categoria="TOMOGRAFIA")
    ctrl = Practica(nombre="TAC DE CONTROL RT", categoria="TOMOGRAFIA")
    db.add_all([os_, ag, tac, abd, ctrl])
    db.commit()
    pa = Paciente(nombre="PRUEBA", apellido="FICTICIO", dni="99000011", obra_social_id=os_.id)
    db.add(pa)
    db.commit()
    manana = datetime.combine(date.today() + timedelta(days=1), datetime.min.time()).replace(hour=9)
    t = Turno(fecha=manana, hora="09:00:00", duracion=20, paciente_id=pa.id, agenda_id=ag.id, estado="PENDIENTE")
    db.add(t)
    db.commit()
    db.add_all([TurnoPractica(turno_id=t.id, practica_id=tac.id), TurnoPractica(turno_id=t.id, practica_id=abd.id)])
    t2 = Turno(fecha=manana, hora="10:00:00", duracion=20, paciente_id=pa.id, agenda_id=ag.id, estado="PENDIENTE")
    db.add(t2)
    db.commit()
    db.add(TurnoPractica(turno_id=t2.id, practica_id=ctrl.id))   # no se factura: no pide autorización
    db.commit()
    ids = {"turno": t.id, "tac": tac.id, "abd": abd.id, "os": os_.id, "agenda": ag.id}
    db.close()
    main.app.dependency_overrides[get_current_user] = lambda: USER
    with TestClient(main.app) as c:
        c.ids = ids
        yield c
    main.app.dependency_overrides.clear()


def test_codigos_sin_facturacion_no_rompe(client, monkeypatch):
    monkeypatch.delenv("FACTURACION_URL", raising=False)
    r = client.get(f"/turnos/autorizaciones/codigos?practica_id={client.ids['tac']}&obra_social=ioscor")
    assert r.status_code == 200 and r.json()["disponible"] is False


def test_validaciones_y_carga(client):
    t = client.ids["turno"]
    r = client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": client.ids["tac"], "estado": "autorizada",
                                                          "codigo": "34.02.01"}])
    assert r.status_code == 422 and "número de autorización" in r.json()["detail"]
    r = client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": client.ids["abd"], "estado": "pendiente"}])
    assert r.status_code == 422 and "motivo" in r.json()["detail"]
    r = client.put(f"/turnos/{t}/autorizaciones", json=[
        {"practica_id": client.ids["tac"], "estado": "autorizada", "codigo": "34.02.01", "codigo_ref": 7,
         "nro_autorizacion": " AUT-1 ", "contraste_codigo": "34.50.22", "contraste_ref": 9},
        {"practica_id": client.ids["abd"], "estado": "pendiente", "motivo": "En auditoría de la obra social"}])
    assert r.status_code == 200, r.text
    v = {a["practica_id"]: a for a in client.get(f"/turnos/{t}/autorizaciones").json()}
    assert v[client.ids["tac"]]["nro_autorizacion"] == "AUT-1" and v[client.ids["tac"]]["contraste_codigo"] == "34.50.22"
    assert v[client.ids["abd"]]["estado"] == "pendiente"
    p = client.get("/turnos/autorizaciones/pendientes").json()
    assert [(x["turno_id"], [i["practica"] for i in x["practicas"]]) for x in p["turnos"]] == [(t, ["TAC DE ABDOMEN"])]
    # Se completa después (cuando el paciente se presenta) y deja de figurar como pendiente.
    client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": client.ids["abd"], "estado": "autorizada",
                                                      "codigo": "34.02.05", "nro_autorizacion": "AUT-2"}])
    assert client.get("/turnos/autorizaciones/pendientes").json()["turnos"] == []
    # El resto de /turnos sigue igual.
    assert client.get(f"/turnos/{t}/detalle").status_code == 200


def test_recepcion_puede_y_medico_no(client):
    main.app.dependency_overrides[get_current_user] = lambda: {"id": 2, "username": "dr", "role": "MEDICO",
                                                               "allowed_agendas": None}
    r = client.put(f"/turnos/{client.ids['turno']}/autorizaciones", json=[])
    assert r.status_code == 403
    main.app.dependency_overrides[get_current_user] = lambda: USER


def test_radioterapia_un_renglon_y_una_autorizacion_por_tratamiento(client):
    db = SessionLocal()
    ag = Agenda(nombre="RADIOTERAPIA SAN MARTIN", tipo="RADIOTERAPIA", slot_minutos=15, activo=True)
    pr = Practica(nombre="RADIOTERAPIA 3D", categoria="RADIOTERAPIA")
    pa = Paciente(nombre="RT", apellido="FICTICIO", dni="99000022", obra_social_id=client.ids["os"])
    db.add_all([ag, pr, pa])
    db.commit()
    base = datetime.combine(date.today() + timedelta(days=1), datetime.min.time()).replace(hour=8)
    ses = []
    for i in range(12):   # 12 sesiones: algunas caen fuera de la semana que muestra la lista
        t = Turno(fecha=base + timedelta(days=i), hora="08:00:00", duracion=15, paciente_id=pa.id, agenda_id=ag.id,
                  estado="PENDIENTE")
        db.add(t)
        db.commit()
        db.add(TurnoPractica(turno_id=t.id, practica_id=pr.id))
        ses.append(t.id)
    db.commit()
    pr_id = pr.id
    db.close()
    p = client.get("/turnos/autorizaciones/pendientes").json()
    rt = [x for x in p["turnos"] if x.get("tratamiento")]
    assert len(rt) == 1 and rt[0]["tratamiento"]["sesiones"] == 12 and rt[0]["tratamiento"]["turno_ids"] == ses
    r = client.put("/turnos/autorizaciones/tratamiento", json={"turno_ids": ses, "autorizacion": {
        "practica_id": 0, "estado": "autorizada", "codigo": "35.03.16", "nro_autorizacion": "RT-1", "valor_pactado": 2500000}})
    assert r.status_code == 200 and r.json()["sesiones"] == 12
    v = client.get(f"/turnos/{ses[-1]}/autorizaciones").json()
    assert v[0]["practica_id"] == pr_id and v[0]["nro_autorizacion"] == "RT-1" and v[0]["valor_pactado"] == 2500000
    assert not [x for x in client.get("/turnos/autorizaciones/pendientes").json()["turnos"] if x.get("tratamiento")]


def test_capitada_sin_codigo(client):
    t = client.ids["turno"]
    r = client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": client.ids["tac"], "estado": "autorizada",
                                                          "nro_autorizacion": "OME-123"}])
    assert r.status_code == 200
    r = client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": client.ids["tac"], "estado": "autorizada"}])
    assert r.status_code == 422


def test_capitada_marcada_por_turno(client):
    t = client.ids["turno"]
    r = client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": client.ids["abd"], "estado": "autorizada",
                                                          "capitado": True, "valor_pactado": 10}])
    assert r.status_code == 200
    v = {a["practica_id"]: a for a in client.get(f"/turnos/{t}/autorizaciones").json()}[client.ids["abd"]]
    assert v["capitado"] is True and v["valor_pactado"] is None


def test_pendientes_filtra_por_agenda(client):
    db = SessionLocal()
    ags = [Agenda(nombre=n, tipo="ECOGRAFIA", slot_minutos=15, activo=True) for n in ("ECO 1 PRUEBA", "ECO 2 PRUEBA")]
    pr = Practica(nombre="ECOGRAFIA ABDOMINAL", categoria="ECOGRAFIA")
    pa = Paciente(nombre="ECO", apellido="FICTICIO", dni="99000055", obra_social_id=client.ids["os"])
    db.add_all(ags + [pr, pa])
    db.commit()
    manana = datetime.combine(date.today() + timedelta(days=1), datetime.min.time()).replace(hour=10)
    for a in ags:
        t = Turno(fecha=manana, hora="10:00:00", duracion=15, paciente_id=pa.id, agenda_id=a.id, estado="PENDIENTE")
        db.add(t)
        db.commit()
        db.add(TurnoPractica(turno_id=t.id, practica_id=pr.id))
    db.commit()
    a1 = ags[0].id
    db.close()
    todos = [t["agenda"] for t in client.get("/turnos/autorizaciones/pendientes").json()["turnos"]]
    assert {"ECO 1 PRUEBA", "ECO 2 PRUEBA"} <= set(todos)
    solo = [t["agenda"] for t in client.get(f"/turnos/autorizaciones/pendientes?agenda_id={a1}").json()["turnos"]]
    assert solo == ["ECO 1 PRUEBA"]
    assert client.get("/turnos/autorizaciones/pendientes?agenda_id=999999").json()["turnos"] == []


def test_varios_codigos_para_la_misma_practica(client):
    """Quimioterapia en IOSCOR: la secretaria autoriza dos o más códigos para la misma práctica."""
    t = client.ids["turno"]
    r = client.put(f"/turnos/{t}/autorizaciones", json=[{
        "practica_id": client.ids["tac"], "estado": "autorizada", "codigo": "41.01.01", "codigo_ref": 11,
        "nro_autorizacion": "Q-1", "codigos_extra": [
            {"codigo": " 41.01.02 ", "ref": 12, "descripcion": "ADMINISTRACION"},
            {"codigo": "41.01.03"}, {"codigo": "41.01.02"}, {"codigo": ""}, {"codigo": "41.01.01"}]}])
    assert r.status_code == 200, r.text
    v = {a["practica_id"]: a for a in client.get(f"/turnos/{t}/autorizaciones").json()}[client.ids["tac"]]
    # Sin vacíos, sin repetidos y sin repetir el código principal.
    assert [(c["codigo"], c["ref"]) for c in v["codigos_extra"]] == [("41.01.02", 12), ("41.01.03", None)]
    # Al quitar los extras, quedan vacíos; si pasa a capitada, no lleva extras.
    client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": client.ids["tac"], "estado": "autorizada",
                                                      "codigo": "41.01.01", "nro_autorizacion": "Q-1"}])
    v = {a["practica_id"]: a for a in client.get(f"/turnos/{t}/autorizaciones").json()}[client.ids["tac"]]
    assert v["codigos_extra"] == []
    client.put(f"/turnos/{t}/autorizaciones", json=[{"practica_id": client.ids["tac"], "estado": "autorizada",
                                                      "capitado": True, "codigos_extra": [{"codigo": "41.01.02"}]}])
    v = {a["practica_id"]: a for a in client.get(f"/turnos/{t}/autorizaciones").json()}[client.ids["tac"]]
    assert v["codigos_extra"] == []


def test_migracion_agrega_la_columna(client):
    from sqlalchemy import inspect, text
    from migration_utils import check_and_migrate_db
    with engine.connect() as c:
        c.execute(text("ALTER TABLE turno_autorizaciones DROP COLUMN codigos_extra"))
        c.commit()
    check_and_migrate_db(engine)
    assert "codigos_extra" in {col["name"] for col in inspect(engine).get_columns("turno_autorizaciones")}
