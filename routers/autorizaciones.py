# routers/autorizaciones.py
"""Autorización de la obra social por práctica, cargada por la secretaria al dar el turno.

Aislado del resto: tabla propia (turno_autorizaciones) y router propio. No modifica el
modelo Turno ni las respuestas existentes de /turnos. Si la tabla no existe, estos
endpoints responden 503 y el resto del sistema no se entera.

La lista de códigos la pide al sistema de facturación (servidor a servidor, con una clave
compartida). Si facturación no responde, se puede escribir el código a mano: nunca frena
la carga del turno.
"""
import json
import os
import re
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
MOTIVOS = ("En auditoría de la obra social", "Falta la orden o la credencial", "Presupuesto en trámite",
           "Particular / no corresponde", "Otro")
ESTADOS_IGNORADOS = ("CANCELADO", "ANULADO", "AUSENTE")


def no_facturable(nombre: str) -> bool:
    """TAC de marcación y TAC de control RT: no se facturan, no llevan autorización."""
    from routers.estudios_sin_informe import es_marcacion
    return es_marcacion(nombre)


def es_consulta(practica) -> bool:
    """Consultas médicas (consultorios privados): por ahora no se facturan, así que no
    llevan autorización. Por categoría CONSULTA_MEDICA o porque el nombre empieza con CONSULTA."""
    cat = getattr(practica, "categoria", None)
    cat = str(getattr(cat, "value", cat) or "").upper()
    if "CONSULTA" in cat:
        return True
    nombre = " ".join(str(getattr(practica, "nombre", "") or "").upper().split())
    return nombre == "CONSULTA" or nombre.startswith("CONSULTA ")


def lleva_autorizacion(practica) -> bool:
    return not (no_facturable(practica.nombre) or es_consulta(practica))


# ---------------- Tratamiento de radioterapia autorizado en la TAC de marcación ----------------
# La TAC de marcación no se factura, pero al darla la secretaria carga la autorización del
# tratamiento de radioterapia (técnica, código del nomenclador y n° de autorización). Se guarda
# en turno_autorizaciones con el turno de la TAC y la práctica de radioterapia (RT 3D, IMRT...).
# El seguimiento de radioterapia toma de ahí la práctica a realizar. Facturación no se ve
# afectada: la TAC de marcación no entra en sus prestaciones y la clave (turno, práctica) no
# coincide con ninguna práctica facturable del turno.

RT_MARCACION_TITULO = "Tratamiento de radioterapia (se autoriza con la TAC de marcación)"


def es_tac_marcacion(nombre: str) -> bool:
    """Solo la TAC de marcación (la TAC de control RT no lleva esta autorización)."""
    from routers.estudios_sin_informe import _sin_acentos
    texto = " ".join(re.sub(r"[^A-Z0-9]+", " ", _sin_acentos(nombre or "")).split())
    return "MARCACION" in texto


def es_practica_rt(practica) -> bool:
    """Técnica de tratamiento de radioterapia (RT 3D, IMRT, radiocirugía...). La verificación en
    equipo RT es de categoría RADIOTERAPIA pero no es una técnica: no entra."""
    cat = getattr(practica, "categoria", None)
    if "RADIOTERAP" not in str(getattr(cat, "value", cat) or "").upper():
        return False
    from routers.estudios_sin_informe import _sin_acentos
    return "VERIFICACION" not in _sin_acentos(getattr(practica, "nombre", "") or "").upper()


def _practicas_de(turno: Turno) -> list:
    return [p for p in (list(turno.practicas or []) or ([turno.practica] if turno.practica else [])) if p]


def tiene_marcacion(turno: Turno) -> bool:
    return any(es_tac_marcacion(p.nombre) for p in _practicas_de(turno))


def _ids_rt(db: Session) -> set:
    return {p.id for p in db.query(Practica).all() if es_practica_rt(p)}


def _filas_rt_marcacion(db: Session, turno: Turno) -> list:
    """Autorizaciones del tratamiento de RT guardadas en el turno de la TAC de marcación."""
    propias = {p.id for p in _practicas_de(turno)}
    rt = _ids_rt(db) - propias
    if not rt:
        return []
    return (db.query(TurnoAutorizacion)
            .filter(TurnoAutorizacion.turno_id == turno.id, TurnoAutorizacion.practica_id.in_(rt))
            .order_by(TurnoAutorizacion.id).all())


def _preparar_rt_marcacion(db: Session, turno: Turno, datos: List["AutorizacionIn"]) -> None:
    """Si viene la autorización del tratamiento de RT en una TAC de marcación: una sola por turno.
    Si la secretaria cambia la técnica (p. ej. de RT 3D a IMRT), se actualiza la misma fila
    (no se borra nada)."""
    propias = {p.id for p in _practicas_de(turno)}
    ajenas = [a for a in datos if a.practica_id not in propias]
    if not ajenas:
        return
    practicas = {p.id: p for p in db.query(Practica).filter(Practica.id.in_([a.practica_id for a in ajenas])).all()}
    rt = [a for a in ajenas if practicas.get(a.practica_id) is not None and es_practica_rt(practicas[a.practica_id])]
    if not rt:
        return   # otras prácticas: mismo comportamiento de siempre
    if not tiene_marcacion(turno):
        raise HTTPException(422, "La autorización del tratamiento de radioterapia se carga en la TAC de marcación.")
    if len(rt) > 1:
        raise HTTPException(422, "Cargá un solo tratamiento de radioterapia por TAC de marcación.")
    nueva = rt[0].practica_id
    previas = _filas_rt_marcacion(db, turno)
    if previas and not any(f.practica_id == nueva for f in previas):
        previas[0].practica_id = nueva   # cambió la técnica: se reutiliza la fila existente
        db.flush()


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
    vacio = {"disponible": False, "codigos": [], "contraste": [], "radioterapia": False,
             "valor_por_practica": False, "capitada": False, "marca_capitada": False, "presupuesto": False}
    if not os_id or not base or not token:
        return vacio
    try:
        r = httpx.get(f"{base.rstrip('/')}/api/externo/codigos",
                      params={"os_id": os_id, "practica_id": practica_id},
                      headers={"X-Integracion-Token": token}, timeout=6)
        r.raise_for_status()
        data = r.json()
        return {"disponible": True, "codigos": data.get("codigos", []), "contraste": data.get("contraste", []),
                "radioterapia": bool(data.get("radioterapia")), "valor_por_practica": bool(data.get("valor_por_practica")),
                "capitada": bool(data.get("capitada")), "marca_capitada": bool(data.get("marca_capitada")),
                "presupuesto": bool(data.get("presupuesto"))}
    except Exception as e:  # facturación caída o lenta: se carga a mano
        print(f"[AUTORIZACIONES] facturación no respondió: {e}")
        return vacio


# ---------------- Carga por turno ----------------

MAX_CODIGOS_EXTRA = 10


class CodigoExtraIn(BaseModel):
    codigo: str = Field(max_length=40)
    descripcion: Optional[str] = Field(default=None, max_length=200)
    ref: Optional[int] = None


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
    valor_pactado: Optional[float] = Field(default=None, ge=0, le=9999999999)
    capitado: bool = False
    # Otros códigos de la misma práctica (p. ej. quimioterapia en IOSCOR: dos o más códigos).
    codigos_extra: List[CodigoExtraIn] = Field(default_factory=list, max_length=MAX_CODIGOS_EXTRA)


def _limpiar_extras(a: AutorizacionIn) -> list:
    """Sin vacíos, sin repetidos y sin repetir el código principal."""
    vistos = {(a.codigo or "").strip().upper()} - {""}
    out = []
    for c in a.codigos_extra or []:
        cod = (c.codigo or "").strip()
        if not cod or cod.upper() in vistos:
            continue
        vistos.add(cod.upper())
        out.append(CodigoExtraIn(codigo=cod, descripcion=(c.descripcion or "").strip() or None, ref=c.ref))
    return out


def _validar(a: AutorizacionIn) -> AutorizacionIn:
    a.codigo = (a.codigo or "").strip() or None
    a.nro_autorizacion = (a.nro_autorizacion or "").strip() or None
    a.motivo = (a.motivo or "").strip() or None
    if a.estado == "autorizada":
        # El código lo exige la pantalla salvo en capitadas (no llevan código ni valor).
        if not a.nro_autorizacion and not a.capitado:
            raise HTTPException(422, "Si está autorizada, cargá el número de autorización.")
        a.motivo = None
        a.codigos_extra = _limpiar_extras(a)
        if a.capitado:
            a.valor_pactado = None
            a.codigos_extra = []
    else:
        if not a.motivo:
            raise HTTPException(422, "Si queda pendiente, indicá el motivo.")
        a.valor_pactado = None
        a.capitado = False
        a.codigos_extra = []
    return a


def _extras_salida(texto) -> list:
    try:
        v = json.loads(texto) if texto else []
        return v if isinstance(v, list) else []
    except (TypeError, ValueError):
        return []


def _salida(f: TurnoAutorizacion) -> dict:
    return {"practica_id": f.practica_id, "estado": f.estado, "codigo": f.codigo,
            "codigo_descripcion": f.codigo_descripcion, "codigo_ref": f.codigo_ref,
            "nro_autorizacion": f.nro_autorizacion, "contraste_codigo": f.contraste_codigo,
            "contraste_ref": f.contraste_ref, "motivo": f.motivo,
            "valor_pactado": float(f.valor_pactado) if f.valor_pactado is not None else None,
            "capitado": bool(f.capitado),
            "codigos_extra": _extras_salida(getattr(f, "codigos_extra", None)),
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


def _guardar_turno(db: Session, turno_id: int, datos: List[AutorizacionIn], uid) -> None:
    for a in datos:
        f = (db.query(TurnoAutorizacion)
             .filter(TurnoAutorizacion.turno_id == turno_id, TurnoAutorizacion.practica_id == a.practica_id).first())
        campos = a.model_dump()
        campos["codigos_extra"] = json.dumps(campos.get("codigos_extra") or [], ensure_ascii=False) if campos.get("codigos_extra") else None
        if f:
            for k, v in campos.items():
                setattr(f, k, v)
            f.modificado_por_id, f.fecha_modificacion = uid, datetime.now()
        else:
            db.add(TurnoAutorizacion(turno_id=turno_id, cargado_por_id=uid, **campos))


@router.put("/{turno_id}/autorizaciones")
def guardar(turno_id: int, datos: List[AutorizacionIn], db: Session = Depends(get_db),
            current_user: dict = Depends(get_current_user)):
    _puede_editar(current_user)
    turno = db.get(Turno, turno_id)
    if not turno:
        raise HTTPException(404, "Turno no encontrado")
    _verificar_agenda(db, current_user, turno)
    datos = [_validar(a) for a in datos]
    try:
        _preparar_rt_marcacion(db, turno, datos)
        _guardar_turno(db, turno_id, datos, current_user.get("id"))
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        print(f"[AUTORIZACIONES] error al guardar: {e}")
        raise HTTPException(503, NO_DISPONIBLE)
    return {"ok": True}


class TratamientoIn(BaseModel):
    turno_ids: List[int] = Field(min_length=1, max_length=120)
    autorizacion: AutorizacionIn   # practica_id se ignora: vale para las prácticas de cada sesión


@router.put("/autorizaciones/tratamiento")
def guardar_tratamiento(datos: TratamientoIn, db: Session = Depends(get_db),
                        current_user: dict = Depends(get_current_user)):
    """Radioterapia: una sola autorización para todo el tratamiento, guardada en cada sesión."""
    _puede_editar(current_user)
    a = _validar(datos.autorizacion)
    uid = current_user.get("id")
    try:
        turnos = db.query(Turno).filter(Turno.id.in_(datos.turno_ids)).all()
        if len(turnos) != len(set(datos.turno_ids)):
            raise HTTPException(404, "Alguna sesión del tratamiento no existe")
        pacientes = {t.paciente_id for t in turnos}
        if len(pacientes) != 1:
            raise HTTPException(422, "Las sesiones son de pacientes distintos")
        for t in turnos:
            _verificar_agenda(db, current_user, t)
            practicas = [p for p in (list(t.practicas or []) or ([t.practica] if t.practica else []))
                         if not no_facturable(p.nombre)]
            _guardar_turno(db, t.id, [a.model_copy(update={"practica_id": p.id}) for p in practicas], uid)
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        print(f"[AUTORIZACIONES] error al guardar el tratamiento: {e}")
        raise HTTPException(503, NO_DISPONIBLE)
    return {"ok": True, "sesiones": len(turnos)}


# ---------------- Turnos sin autorizar ----------------

@router.get("/autorizaciones/pendientes")
def pendientes(desde: Optional[date] = None, hasta: Optional[date] = None, agenda_id: Optional[int] = None,
               db: Session = Depends(get_db), current_user: dict = Depends(get_current_user)):
    """Turnos del período con alguna práctica pendiente o sin autorización cargada (opcional: de una agenda)."""
    desde = desde or date.today()
    hasta = hasta or desde + timedelta(days=7)
    try:
        q = db.query(Turno).filter(Turno.fecha >= datetime.combine(desde, datetime.min.time()),
                                   Turno.fecha < datetime.combine(hasta + timedelta(days=1), datetime.min.time()))
        if agenda_id:
            q = q.filter(Turno.agenda_id == agenda_id)
        turnos = q.order_by(Turno.fecha, Turno.hora).all()
        ids = [t.id for t in turnos]
        auts = {}
        if ids:
            for f in db.query(TurnoAutorizacion).filter(TurnoAutorizacion.turno_id.in_(ids)).all():
                auts[(f.turno_id, f.practica_id)] = f
        practicas_rt = sorted((p for p in db.query(Practica).all() if es_practica_rt(p)), key=lambda p: p.nombre)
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
        todas = _practicas_de(t)
        practicas = [p for p in todas if lleva_autorizacion(p)]
        items = []
        for p in practicas:
            f = auts.get((t.id, p.id))
            if f and f.estado == "autorizada":
                continue
            items.append({"practica_id": p.id, "practica": p.nombre,
                          "estado": f.estado if f else "sin_cargar", "motivo": f.motivo if f else None})
        marcacion = any(es_tac_marcacion(p.nombre) for p in todas)
        if marcacion:   # TAC de marcación: falta autorizar el tratamiento de radioterapia
            propias = {p.id for p in todas}
            f = next((a for p in practicas_rt if p.id not in propias for a in [auts.get((t.id, p.id))] if a), None)
            if not (f and f.estado == "autorizada"):
                items.append({"practica_id": f.practica_id if f else None, "practica": RT_MARCACION_TITULO,
                              "estado": f.estado if f else "sin_cargar", "motivo": f.motivo if f else None,
                              "rt_marcacion": True})
        if items:
            pac = t.paciente
            out.append({"turno_id": t.id, "fecha": t.fecha.date().isoformat(), "hora": (t.hora or "")[:5],
                        "estado_turno": t.estado, "agenda": t.agenda.nombre if t.agenda else "",
                        "paciente": f"{pac.apellido}, {pac.nombre}" if pac else "", "dni": pac.dni if pac else "",
                        "obra_social_id": pac.obra_social_id if pac else None,
                        "obra_social": pac.obra_social.nombre if pac and getattr(pac, "obra_social", None) else "",
                        "practicas": items, "_rt": _es_rt(t) and not marcacion, "_pac": t.paciente_id, "_ag": t.agenda_id})
    out = _agrupar_tratamientos(db, out, desde)
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "motivos": MOTIVOS, "turnos": out,
            "practicas_rt": [{"id": p.id, "nombre": p.nombre} for p in practicas_rt]}


def _es_rt(t: Turno) -> bool:
    return "RADIOTERAP" in str(getattr(t.agenda, "tipo", "") or "").upper()


def _agrupar_tratamientos(db: Session, filas: list, desde: date) -> list:
    """Radioterapia lleva una sola autorización por tratamiento: las sesiones del mismo paciente y agenda van en
    un renglón, con todas sus sesiones desde 'desde' que todavía no están autorizadas (también las posteriores)."""
    out, vistos = [], {}
    for f in filas:
        rt, pac, ag = f.pop("_rt"), f.pop("_pac"), f.pop("_ag")
        if not rt:
            out.append(f)
            continue
        k = (pac, ag)
        if k in vistos:
            continue
        sesiones = (db.query(Turno).filter(Turno.paciente_id == pac, Turno.agenda_id == ag,
                                           Turno.fecha >= datetime.combine(desde, datetime.min.time()))
                    .order_by(Turno.fecha).all())
        sesiones = [t for t in sesiones if str(t.estado or "").upper() not in ESTADOS_IGNORADOS]
        ids = [t.id for t in sesiones]
        autorizadas = {a.turno_id for a in db.query(TurnoAutorizacion)
                       .filter(TurnoAutorizacion.turno_id.in_(ids or [-1]), TurnoAutorizacion.estado == "autorizada")}
        faltan = [t for t in sesiones if t.id not in autorizadas]
        f["tratamiento"] = {"turno_ids": [t.id for t in faltan], "sesiones": len(faltan),
                            "desde": faltan[0].fecha.date().isoformat() if faltan else f["fecha"],
                            "hasta": faltan[-1].fecha.date().isoformat() if faltan else f["fecha"]}
        vistos[k] = f
        out.append(f)
    return out
