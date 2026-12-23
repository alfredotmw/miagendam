"""Cambio de obra social a partir de una fecha (ver models/paciente_cobertura.py)."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy.orm import Session

from models.obra_social import ObraSocial
from models.paciente import Paciente
from models.paciente_cobertura import PacienteCobertura
from models.turno import Turno
from models.turno_autorizacion import TurnoAutorizacion

MOTIVO_CAMBIO = "Cambió la obra social: volver a autorizar"
RT_CORTE_DIAS = 30   # mismo criterio que facturación para separar dos tratamientos de radioterapia
IGNORADOS = ("CANCELADO", "ANULADO")


def hoy() -> date:
    """Hoy en Argentina (el servidor puede estar en UTC)."""
    return datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()


def _dia(f):
    return f.date() if isinstance(f, datetime) else f


def _bloquear(db: Session, paciente_id: int) -> None:
    """Dos personas no pueden cambiar la obra social del mismo paciente a la vez."""
    db.query(Paciente.id).filter(Paciente.id == paciente_id).with_for_update().first()


def _nombre(db: Session, os_id) -> str:
    o = db.get(ObraSocial, os_id) if os_id else None
    return o.nombre if o else "sin obra social"


def _sincronizar(paciente: Paciente) -> None:
    """Deja en el paciente la obra social que rige hoy."""
    vig = paciente.cobertura_en(hoy())
    if vig is not None:
        paciente.obra_social_id = vig.obra_social_id
        paciente.nro_afiliado = vig.nro_afiliado


def _turnos_afectados(db: Session, paciente_id: int, desde: date) -> list:
    """Turnos desde la fecha que pasan a la obra social nueva. Las sesiones de un tratamiento de
    radioterapia empezado antes no cuentan: se factura entero a la obra social con la que empezó."""
    turnos = (db.query(Turno).filter(Turno.paciente_id == paciente_id).order_by(Turno.fecha).all())
    turnos = [t for t in turnos if str(t.estado or "").upper() not in IGNORADOS]
    out, inicio, ultima = [], None, None
    for t in turnos:
        f = _dia(t.fecha)
        rt = "RADIOTERAP" in str(getattr(t.agenda, "tipo", "") or "").upper()
        if rt:
            if ultima is None or (f - ultima).days > RT_CORTE_DIAS:
                inicio = f
            ultima = f
        if f >= desde and not (rt and inicio < desde):
            out.append(t)
    return out


def _marcar_autorizaciones(db: Session, paciente_id: int, desde: date, uid) -> int:
    """Las autorizaciones ya cargadas eran de la obra social anterior: quedan pendientes (no se
    borra ni el código ni el número) para que aparezcan en Autorizaciones."""
    ids = [t.id for t in _turnos_afectados(db, paciente_id, desde)]
    filas = (db.query(TurnoAutorizacion)
             .filter(TurnoAutorizacion.turno_id.in_(ids or [-1]), TurnoAutorizacion.estado == "autorizada").all())
    for f in filas:
        f.estado, f.motivo = "pendiente", MOTIVO_CAMBIO
        f.modificado_por_id, f.fecha_modificacion = uid, datetime.now()
    return len(filas)


def _restituir_autorizaciones(db: Session, paciente_id: int, desde: date, uid) -> None:
    ids = [i for (i,) in db.query(Turno.id).filter(
        Turno.paciente_id == paciente_id, Turno.fecha >= datetime.combine(desde, datetime.min.time()))]
    for f in (db.query(TurnoAutorizacion)
              .filter(TurnoAutorizacion.turno_id.in_(ids or [-1]), TurnoAutorizacion.estado == "pendiente",
                      TurnoAutorizacion.motivo == MOTIVO_CAMBIO).all()):
        f.estado, f.motivo = "autorizada", None
        f.modificado_por_id, f.fecha_modificacion = uid, datetime.now()


def _validar_desde(desde: date) -> None:
    if desde > hoy() + timedelta(days=366):
        raise HTTPException(422, "Revisá la fecha del cambio de obra social: es más de un año adelante.")
    if desde.year < 2000:
        raise HTTPException(422, "Revisá la fecha del cambio de obra social.")


def guardar(db: Session, paciente: Paciente, os_id, afiliado, *, desde=None, correccion=False,
            referencia=None, uid=None) -> None:
    """Guarda obra social y n° de afiliado del paciente. No hace commit.

    referencia: fecha para la que se cargó el formulario (hoy, o la del turno). Contra la obra social
      de esa fecha se decide si hay un cambio.
    correccion: estaba mal cargada -> se corrige la que está, sin guardar un cambio.
    desde: fecha desde la que rige la nueva (por defecto, hoy). Lo anterior no cambia."""
    _bloquear(db, paciente.id)
    db.refresh(paciente)
    vig = paciente.cobertura_en(referencia or hoy())
    os_actual = vig.obra_social_id if vig is not None else paciente.obra_social_id

    if not os_id or os_id == os_actual:          # misma obra social: a lo sumo cambia el n° de afiliado
        if afiliado:
            if vig is not None:
                vig.nro_afiliado = afiliado
                vig.modificado_por_id, vig.fecha_modificacion = uid, datetime.now()
                _sincronizar(paciente)
            else:
                paciente.nro_afiliado = afiliado
        return

    # Cambia la obra social: sin n° nuevo queda vacío (el que había era de la otra).
    if correccion or os_actual is None:
        if vig is not None:
            vig.obra_social_id, vig.nro_afiliado = os_id, afiliado
            vig.modificado_por_id, vig.fecha_modificacion = uid, datetime.now()
            _sincronizar(paciente)
        else:
            paciente.obra_social_id, paciente.nro_afiliado = os_id, afiliado
        return

    desde = desde or hoy()
    _validar_desde(desde)
    filas = paciente.coberturas_vigentes
    ultima = filas[-1] if filas else None
    if ultima is not None and ultima.desde and desde < ultima.desde:
        raise HTTPException(409, f"Este paciente ya tiene un cambio de obra social a partir del "
                                 f"{ultima.desde:%d/%m/%Y} ({_nombre(db, ultima.obra_social_id)}). "
                                 f"Corregí la fecha de ese cambio o anulalo antes de cargar otro.")
    if ultima is not None and ultima.desde == desde:   # el mismo día: vale lo último que se cargó
        ultima.obra_social_id, ultima.nro_afiliado = os_id, afiliado
        ultima.modificado_por_id, ultima.fecha_modificacion = uid, datetime.now()
    else:
        if ultima is None:
            paciente.coberturas.append(PacienteCobertura(obra_social_id=paciente.obra_social_id, creado_por_id=uid,
                                                         nro_afiliado=paciente.nro_afiliado, desde=None, anulada=False))
        paciente.coberturas.append(PacienteCobertura(obra_social_id=os_id, nro_afiliado=afiliado, desde=desde,
                                                     creado_por_id=uid, anulada=False))
    _sincronizar(paciente)
    db.flush()
    _marcar_autorizaciones(db, paciente.id, desde, uid)


def _ultimo_cambio(db: Session, paciente_id: int, cobertura_id: int):
    _bloquear(db, paciente_id)
    paciente = db.get(Paciente, paciente_id)
    if not paciente:
        raise HTTPException(404, "Paciente no encontrado")
    db.refresh(paciente)
    filas = paciente.coberturas_vigentes
    if not filas or filas[-1].id != cobertura_id or filas[-1].desde is None:
        raise HTTPException(409, "Solo se puede modificar el último cambio de obra social. Volvé a abrir la ficha.")
    return paciente, filas


def cambiar_fecha(db: Session, paciente_id: int, cobertura_id: int, desde: date, uid) -> Paciente:
    paciente, filas = _ultimo_cambio(db, paciente_id, cobertura_id)
    _validar_desde(desde)
    previa = filas[-2] if len(filas) > 1 else None
    if previa is not None and previa.desde and desde <= previa.desde:
        raise HTTPException(409, f"Tiene que ser posterior al cambio anterior ({previa.desde:%d/%m/%Y}).")
    fila = filas[-1]
    _restituir_autorizaciones(db, paciente_id, fila.desde, uid)
    fila.desde = desde
    fila.modificado_por_id, fila.fecha_modificacion = uid, datetime.now()
    _sincronizar(paciente)
    db.flush()
    _marcar_autorizaciones(db, paciente_id, desde, uid)
    return paciente


def anular(db: Session, paciente_id: int, cobertura_id: int, uid) -> Paciente:
    """Cambio cargado por error: vuelve a regir la obra social anterior."""
    paciente, filas = _ultimo_cambio(db, paciente_id, cobertura_id)
    fila = filas[-1]
    _restituir_autorizaciones(db, paciente_id, fila.desde, uid)
    fila.anulada = True
    fila.modificado_por_id, fila.fecha_modificacion = uid, datetime.now()
    _sincronizar(paciente)
    return paciente


def impacto(db: Session, paciente_id: int, desde: date) -> dict:
    """Qué pasa si la obra social cambia desde esa fecha (para avisar antes de guardar)."""
    turnos = _turnos_afectados(db, paciente_id, desde)
    ids = [t.id for t in turnos]
    con_aut = {a for (a,) in db.query(TurnoAutorizacion.turno_id).filter(
        TurnoAutorizacion.turno_id.in_(ids or [-1]), TurnoAutorizacion.estado == "autorizada")}
    todos = db.query(Turno).filter(Turno.paciente_id == paciente_id,
                                   Turno.fecha >= datetime.combine(desde, datetime.min.time())).all()
    todos = [t for t in todos if str(t.estado or "").upper() not in IGNORADOS]
    return {"turnos": len(ids), "con_autorizacion": len(con_aut), "sesiones_rt_en_curso": len(todos) - len(ids)}


# ---------------- Cambios con fecha futura ----------------
_ultimo_dia = None


def aplicar_programados(db: Session) -> int:
    """Cuando llega la fecha de un cambio programado, pasa a ser la obra social actual del paciente."""
    ids = [i for (i,) in db.query(PacienteCobertura.paciente_id)
           .filter(PacienteCobertura.desde.isnot(None), PacienteCobertura.anulada.is_(False)).distinct()]
    n = 0
    for i in range(0, len(ids), 500):
        for p in db.query(Paciente).filter(Paciente.id.in_(ids[i:i + 500])).all():
            vig = p.cobertura_en(hoy())
            if vig is not None and (vig.obra_social_id, vig.nro_afiliado) != (p.obra_social_id, p.nro_afiliado):
                _sincronizar(p)
                n += 1
    db.commit()
    return n


def revisar_dia() -> None:
    """Una vez por día y por proceso (la llama la app con el primer uso del día)."""
    global _ultimo_dia
    d = hoy()
    if _ultimo_dia == d:
        return
    from database import SessionLocal
    db = SessionLocal()
    try:
        aplicar_programados(db)
        _ultimo_dia = d
    except Exception as e:
        db.rollback()
        print(f"[COBERTURAS] no se pudieron aplicar los cambios programados: {e}")
    finally:
        db.close()
