# routers/autorizaciones.py
"""Autorización de la obra social por práctica, cargada por la secretaria al dar el turno.

Aislado del resto: tabla propia (turno_autorizaciones) y router propio. No modifica el
modelo Turno ni las respuestas existentes de /turnos. Si la tabla no existe, estos
endpoints responden 503 y el resto del sistema no se entera.

La lista de códigos la pide al sistema de facturación (servidor a servidor, con una clave
compartida). Si facturación no responde, se puede escribir el código a mano: nunca frena
la carga del turno.
"""
import os
from datetime import date, datetime, timedelta
from typing import List, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.jwt import get_current_user
from database import get_db
from models.obra_social import ObraSocial
from models.paciente import Paciente
from models.practica import Practica
from models.turno import Turno
from models.turno_autorizacion import TurnoAutorizacion
from routers.estudio_links import _verificar_agenda

router = APIRouter(prefix="/turnos", tags=["Autorizaciones"])

ROLES_EDICION = ("ADMIN", "RECEPCION")
NO_DISPONIBLE = "La carga de autorizaciones no está disponible en este momento."
MOTIVOS = ("En auditoría de la obra social", "Falta la orden o la credencial", "Particular / no corresponde",
           "Otro")
ESTADOS_IGNORADOS = ("CANCELADO", "ANULADO", "AUSENTE")


def no_facturable(nombre: str) -> bool:
    """TAC de marcación y TAC de control RT: no se facturan, no llevan autorización."""
    from routers.estudios_sin_informe import es_marcacion
    return es_marcacion(nombre)


def _rol(current_user: dict) -> str:
    return str(current_user.get("role") or "").upper()


def _puede_editar(current_user: dict) -> None:
    if _rol(current_user) not in ROLES_EDICION:
        raise HTTPException(403, "Solo recepción o administración cargan autorizaciones.")


def _os_id(db: Session, obra_social_id: Optional[int], nombre: Optional[str]) -> Optional[int]:
    if obra_social_id:
        return obra_social_id
    if nombre:
        os_ = db.query(ObraSocial).filter(func.upper(ObraSocial.nombre) == nombre.strip().upper()).first()
        return os_.id if os_ else None
    return None


# ---------------- Lista de códigos (desde facturación) ----------------

@router.get("/autorizaciones/codigos")
def codigos(practica_id: int, obra_social_id: Optional[int] = None, obra_social: Optional[str] = None,
            db: Session = Depends(get_db), current_user: dict = Depends(get_current_user)):
    """Códigos del nomenclador de la obra social para la práctica (el habitual primero)."""
    os_id = _os_id(db, obra_social_id, obra_social)
    base, token = os.getenv("FACTURACION_URL"), os.getenv("FACTURACION_TOKEN")
    if not os_id or not base or not token:
        return {"disponible": False, "codigos": [], "contraste": []}
    try:
        r = httpx.get(f"{base.rstrip('/')}/api/externo/codigos",
                      params={"os_id": os_id, "practica_id": practica_id},
                      headers={"X-Integracion-Token": token}, timeout=6)
        r.raise_for_status()
        data = r.json()
        return {"disponible": True, "codigos": data.get("codigos", []), "contraste": data.get("contraste", [])}
    except Exception as e:  # facturación caída o lenta: se carga a mano
        print(f"[AUTORIZACIONES] facturación no respondió: {e}")
        return {"disponible": False, "codigos": [], "contraste": []}


# ---------------- Carga por turno ----------------

class AutorizacionIn(BaseModel):
    practica_id: int
    estado: str = Field(pattern="^(autorizada|pendiente)$")
    codigo: Optional[str] = Field(default=None, max_length=40)
    codigo_descripcion: Optional[str] = Field(default=None, max_length=200)
    codigo_ref: Optional[int] = None
    nro_autorizacion: Optional[str] = Field(default=None, max_length=60)
    contraste_codigo: Optional[str] = Field(default=None, max_length=40)
    contraste_ref: Optional[int] = None
    motivo: Optional[str] = Field(default=None, max_length=120)


def _validar(a: AutorizacionIn) -> AutorizacionIn:
    a.codigo = (a.codigo or "").strip() or None
    a.nro_autorizacion = (a.nro_autorizacion or "").strip() or None
    a.motivo = (a.motivo or "").strip() or None
    if a.estado == "autorizada":
        if not a.codigo or not a.nro_autorizacion:
            raise HTTPException(422, "Si está autorizada, cargá el código y el número de autorización.")
        a.motivo = None
    else:
        if not a.motivo:
            raise HTTPException(422, "Si queda pendiente, indicá el motivo.")
    return a


def _salida(f: TurnoAutorizacion) -> dict:
    return {"practica_id": f.practica_id, "estado": f.estado, "codigo": f.codigo,
            "codigo_descripcion": f.codigo_descripcion, "codigo_ref": f.codigo_ref,
            "nro_autorizacion": f.nro_autorizacion, "contraste_codigo": f.contraste_codigo,
            "contraste_ref": f.contraste_ref, "motivo": f.motivo,
            "fecha_carga": f.fecha_carga.isoformat() if f.fecha_carga else None}


@router.get("/{turno_id}/autorizaciones")
def ver(turno_id: int, db: Session = Depends(get_db), current_user: dict = Depends(get_current_user)):
    turno = db.get(Turno, turno_id)
    if not turno:
        raise HTTPException(404, "Turno no encontrado")
    _verificar_agenda(db, current_user, turno)
    try:
        filas = db.query(TurnoAutorizacion).filter(TurnoAutorizacion.turno_id == turno_id).all()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, NO_DISPONIBLE)
    return [_salida(f) for f in filas]


@router.put("/{turno_id}/autorizaciones")
def guardar(turno_id: int, datos: List[AutorizacionIn], db: Session = Depends(get_db),
            current_user: dict = Depends(get_current_user)):
    _puede_editar(current_user)
    turno = db.get(Turno, turno_id)
    if not turno:
        raise HTTPException(404, "Turno no encontrado")
    _verificar_agenda(db, current_user, turno)
    datos = [_validar(a) for a in datos]
    uid = current_user.get("id")
    try:
        for a in datos:
            f = (db.query(TurnoAutorizacion)
                 .filter(TurnoAutorizacion.turno_id == turno_id, TurnoAutorizacion.practica_id == a.practica_id).first())
            campos = a.model_dump()
            if f:
                for k, v in campos.items():
                    setattr(f, k, v)
                f.modificado_por_id, f.fecha_modificacion = uid, datetime.now()
            else:
                db.add(TurnoAutorizacion(turno_id=turno_id, cargado_por_id=uid, **campos))
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        print(f"[AUTORIZACIONES] error al guardar: {e}")
        raise HTTPException(503, NO_DISPONIBLE)
    return {"ok": True}


# ---------------- Turnos sin autorizar ----------------

@router.get("/autorizaciones/pendientes")
def pendientes(desde: Optional[date] = None, hasta: Optional[date] = None, db: Session = Depends(get_db),
               current_user: dict = Depends(get_current_user)):
    """Turnos del período con alguna práctica pendiente o sin autorización cargada."""
    desde = desde or date.today()
    hasta = hasta or desde + timedelta(days=7)
    try:
        turnos = (db.query(Turno).filter(Turno.fecha >= datetime.combine(desde, datetime.min.time()),
                                         Turno.fecha < datetime.combine(hasta + timedelta(days=1), datetime.min.time()))
                  .order_by(Turno.fecha, Turno.hora).all())
        ids = [t.id for t in turnos]
        auts = {}
        if ids:
            for f in db.query(TurnoAutorizacion).filter(TurnoAutorizacion.turno_id.in_(ids)).all():
                auts[(f.turno_id, f.practica_id)] = f
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, NO_DISPONIBLE)
    out = []
    for t in turnos:
        if str(t.estado or "").upper() in ESTADOS_IGNORADOS:
            continue
        try:
            _verificar_agenda(db, current_user, t)
        except HTTPException:
            continue
        practicas = list(t.practicas or []) or ([t.practica] if t.practica else [])
        practicas = [p for p in practicas if not no_facturable(p.nombre)]
        items = []
        for p in practicas:
            f = auts.get((t.id, p.id))
            if f and f.estado == "autorizada":
                continue
            items.append({"practica_id": p.id, "practica": p.nombre,
                          "estado": f.estado if f else "sin_cargar", "motivo": f.motivo if f else None})
        if items:
            pac = t.paciente
            out.append({"turno_id": t.id, "fecha": t.fecha.date().isoformat(), "hora": (t.hora or "")[:5],
                        "estado_turno": t.estado, "agenda": t.agenda.nombre if t.agenda else "",
                        "paciente": f"{pac.apellido}, {pac.nombre}" if pac else "", "dni": pac.dni if pac else "",
                        "obra_social_id": pac.obra_social_id if pac else None,
                        "obra_social": pac.obra_social.nombre if pac and getattr(pac, "obra_social", None) else "",
                        "practicas": items})
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "motivos": MOTIVOS, "turnos": out}
