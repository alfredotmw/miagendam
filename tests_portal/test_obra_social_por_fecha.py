"""Cambio de obra social a partir de una fecha: lo anterior se mantiene.

  DATABASE_URL=postgresql://.../miagendam_test python -m pytest tests_portal -q
"""
import os
from datetime import date, datetime, timedelta

import pytest

if "miagendam_test" not in os.getenv("DATABASE_URL", ""):
    pytest.skip("Solo contra la base de prueba miagendam_test", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from auth.jwt import create_access_token, get_current_user  # noqa: E402
from database import Base, SessionLocal, engine  # noqa: E402
from models import Agenda, Paciente, Practica, Turno, TurnoAutorizacion  # noqa: E402
from services import coberturas  # noqa: E402

HOY = coberturas.hoy()
D = lambda n: HOY + timedelta(days=n)  # noqa: E731
_dni = iter(range(99300001, 99400000))


@pytest.fixture(scope="module")
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    main.app.dependency_overrides[get_current_user] = lambda: {"id": 1, "username": "admin", "role": "ADMIN", "allowed_agendas": None}
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


def _paciente(client, **extra):
    r = client.post("/pacientes/", json={"nombre": "Prueba", "apellido": "Ficticio", "dni": str(next(_dni)),
                                         "fecha_nacimiento": "1960-05-10", "obra_social_nombre": "IOSCOR",
                                         "nro_afiliado": "A-1", **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _turno(pid, dia, tipo="ECOGRAFIA", aut=None):
    with SessionLocal() as db:
        ag = db.query(Agenda).filter(Agenda.tipo == tipo).first()
        if not ag:
            ag = Agenda(nombre=f"AG {tipo}", tipo=tipo)
            db.add(ag)
            db.flush()
        pr = db.query(Practica).filter(Practica.categoria == tipo).first()
        t = Turno(fecha=datetime(dia.year, dia.month, dia.day, 9), hora="09:00:00", paciente_id=pid, agenda_id=ag.id,
                  practica_id=pr.id, estado="completado" if dia < HOY else "pendiente", duracion=10)
        db.add(t)
        db.flush()
        if aut:
            db.add(TurnoAutorizacion(turno_id=t.id, practica_id=pr.id, estado="autorizada", codigo="180101", nro_autorizacion=aut))
        db.commit()
        return t.id


def _os(tid):
    with SessionLocal() as db:
        return db.get(Turno, tid).obra_social_nombre


def _aut(tid):
    with SessionLocal() as db:
        a = db.query(TurnoAutorizacion).filter_by(turno_id=tid).one()
        return a.estado, a.motivo, a.codigo, a.nro_autorizacion


def _put(client, pid, **d):
    return client.put(f"/pacientes/{pid}", json=d)


def test_cambio_desde_una_fecha_mantiene_lo_anterior(client):
    pid = _paciente(client)
    antes, el_dia, despues = _turno(pid, D(-20)), _turno(pid, D(-10)), _turno(pid, D(5))
    p = _put(client, pid, obra_social_nombre="OSDE", nro_afiliado="B-2", obra_social_desde=str(D(-10))).json()
    assert p["obra_social"]["nombre"] == "OSDE" and p["nro_afiliado"] == "B-2"
    assert [(c["desde"], c["obra_social"]["nombre"], c["nro_afiliado"]) for c in p["coberturas_vigentes"]] == [
        (None, "IOSCOR", "A-1"), (str(D(-10)), "OSDE", "B-2")]
    assert (_os(antes), _os(el_dia), _os(despues)) == ("IOSCOR", "OSDE", "OSDE")
    # Detalle del turno y exportación: la del día del turno.
    assert client.get(f"/turnos/{antes}/detalle").json()["obra_social_nombre"] == "IOSCOR"
    filas = client.get(f"/exports/turnos?desde={D(-21)}&hasta={D(6)}",
                       headers={"Authorization": "Bearer " + create_access_token({"sub": "admin", "id": 1, "role": "ADMIN"})}).json()
    filas = filas if isinstance(filas, list) else filas.get("data", filas)
    assert [f["Obra Social"] for f in filas if f["Fecha"] == str(D(-20))] == ["IOSCOR"]


def test_sin_fecha_rige_desde_hoy(client):
    pid = _paciente(client)
    ayer, hoy = _turno(pid, D(-1)), _turno(pid, HOY)
    assert _put(client, pid, obra_social_nombre="OSDE").json()["nro_afiliado"] is None
    assert (_os(ayer), _os(hoy)) == ("IOSCOR", "OSDE")


def test_correccion_cambia_todo(client):
    pid = _paciente(client, obra_social_nombre="IOSCRO")
    t = _turno(pid, D(-20))
    p = _put(client, pid, obra_social_nombre="IOSCOR", nro_afiliado="A-1", obra_social_correccion=True).json()
    assert p["coberturas_vigentes"] == [] and p["nro_afiliado"] == "A-1" and _os(t) == "IOSCOR"


def test_correccion_despues_de_un_cambio_solo_corrige_la_actual(client):
    pid = _paciente(client)
    viejo, nuevo = _turno(pid, D(-20)), _turno(pid, D(-2))
    _put(client, pid, obra_social_nombre="OSDEE", obra_social_desde=str(D(-5)))
    _put(client, pid, obra_social_nombre="OSDE", obra_social_correccion=True)
    assert (_os(viejo), _os(nuevo)) == ("IOSCOR", "OSDE")


def test_guardar_la_ficha_sin_cambiar_la_obra_social_no_registra_nada(client):
    pid = _paciente(client)
    p = _put(client, pid, obra_social_nombre="ioscor", nro_afiliado="A-9", telefono="379").json()
    assert p["coberturas_vigentes"] == [] and p["nro_afiliado"] == "A-9"


def test_cambio_programado_se_aplica_cuando_llega_el_dia(client, monkeypatch):
    pid = _paciente(client)
    antes, despues = _turno(pid, D(3)), _turno(pid, D(12))
    p = _put(client, pid, obra_social_nombre="OSDE", nro_afiliado="B-2", obra_social_desde=str(D(10))).json()
    assert p["obra_social"]["nombre"] == "IOSCOR" and p["nro_afiliado"] == "A-1"
    assert (_os(antes), _os(despues)) == ("IOSCOR", "OSDE")
    # Turno para después del cambio: el formulario muestra OSDE y no registra otro cambio.
    p = _put(client, pid, obra_social_nombre="OSDE", nro_afiliado="B-3", obra_social_referencia=str(D(12))).json()
    assert [c["nro_afiliado"] for c in p["coberturas_vigentes"]] == ["A-1", "B-3"] and p["nro_afiliado"] == "A-1"
    monkeypatch.setattr(coberturas, "hoy", lambda: D(10))
    client.get("/obras-sociales/")   # el primer uso del día lo aplica
    with SessionLocal() as db:
        pac = db.get(Paciente, pid)
        assert (pac.obra_social.nombre, pac.nro_afiliado) == ("OSDE", "B-3")
    monkeypatch.undo()
    coberturas._ultimo_dia = None


def test_autorizaciones_de_la_anterior_quedan_pendientes_y_vuelven_al_anular(client):
    pid = _paciente(client)
    viejo, nuevo = _turno(pid, D(-3), aut="111"), _turno(pid, D(4), aut="222")
    i = client.get(f"/pacientes/{pid}/coberturas/impacto?desde={HOY}").json()
    assert i == {"turnos": 1, "con_autorizacion": 1, "sesiones_rt_en_curso": 0}
    p = _put(client, pid, obra_social_nombre="OSDE").json()
    assert _aut(viejo) == ("autorizada", None, "180101", "111")
    assert _aut(nuevo) == ("pendiente", coberturas.MOTIVO_CAMBIO, "180101", "222")   # no se borra nada
    fila = next(t for t in client.get(f"/turnos/autorizaciones/pendientes?desde={HOY}&hasta={D(5)}").json()["turnos"]
                if t["turno_id"] == nuevo)
    assert fila["obra_social"] == "OSDE"
    cid = p["coberturas_vigentes"][-1]["id"]
    p = client.post(f"/pacientes/{pid}/coberturas/{cid}/anular").json()
    assert p["obra_social"]["nombre"] == "IOSCOR" and p["nro_afiliado"] == "A-1"
    assert _aut(nuevo) == ("autorizada", None, "180101", "222") and _os(nuevo) == "IOSCOR"
    # Después de anular se puede volver a cambiar.
    assert _put(client, pid, obra_social_nombre="PAMI").json()["obra_social"]["nombre"] == "PAMI"
    assert (_os(viejo), _os(nuevo)) == ("IOSCOR", "PAMI")


def test_cambiar_la_fecha_del_ultimo_cambio(client):
    pid = _paciente(client)
    a, b = _turno(pid, D(-8), aut="1"), _turno(pid, D(2), aut="2")
    p = _put(client, pid, obra_social_nombre="OSDE", obra_social_desde=str(D(-10))).json()
    assert _os(a) == "OSDE" and _aut(a)[0] == "pendiente"
    cid = p["coberturas_vigentes"][-1]["id"]
    r = client.put(f"/pacientes/{pid}/coberturas/{cid}", json={"desde": str(D(-1))})
    assert r.status_code == 200, r.text
    assert (_os(a), _os(b)) == ("IOSCOR", "OSDE") and _aut(a)[0] == "autorizada" and _aut(b)[0] == "pendiente"


def test_radioterapia_empezada_conserva_la_autorizacion(client):
    pid = _paciente(client)
    ses = [_turno(pid, D(n), "RADIOTERAPIA", aut="RT") for n in (-3, -2, 1, 2)]
    assert client.get(f"/pacientes/{pid}/coberturas/impacto?desde={HOY}").json() == {
        "turnos": 0, "con_autorizacion": 0, "sesiones_rt_en_curso": 2}
    _put(client, pid, obra_social_nombre="OSDE")
    assert {_aut(t)[0] for t in ses} == {"autorizada"}


def test_fechas_invalidas(client):
    pid = _paciente(client)
    assert _put(client, pid, obra_social_nombre="OSDE", obra_social_desde=str(D(800))).status_code == 422
    _put(client, pid, obra_social_nombre="OSDE", obra_social_desde=str(D(-5)))
    r = _put(client, pid, obra_social_nombre="PAMI", obra_social_desde=str(D(-9)))
    assert r.status_code == 409 and "OSDE" in r.json()["detail"]
    # Varios cambios seguidos.
    p = _put(client, pid, obra_social_nombre="PAMI", obra_social_desde=str(D(-1))).json()
    assert [c["obra_social"]["nombre"] for c in p["coberturas_vigentes"]] == ["IOSCOR", "OSDE", "PAMI"]
    prim = p["coberturas_vigentes"][1]["id"]
    assert client.post(f"/pacientes/{pid}/coberturas/{prim}/anular").status_code == 409   # solo el último


def test_permisos(client):
    pid = _paciente(client)
    cid = _put(client, pid, obra_social_nombre="OSDE").json()["coberturas_vigentes"][-1]["id"]
    main.app.dependency_overrides[get_current_user] = lambda: {"id": 2, "username": "m", "role": "MEDICO", "allowed_agendas": None}
    try:
        assert client.post(f"/pacientes/{pid}/coberturas/{cid}/anular").status_code == 403
    finally:
        main.app.dependency_overrides[get_current_user] = lambda: {"id": 1, "username": "admin", "role": "ADMIN", "allowed_agendas": None}
