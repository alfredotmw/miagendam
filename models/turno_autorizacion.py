# models/turno_autorizacion.py
"""Autorización de la obra social por práctica del turno (la carga la secretaria al dar el turno).

Igual que turno_estudio_links: tabla separada, sin columnas ni relaciones nuevas en
`turnos`. Si esta tabla no existiera, el resto del sistema sigue igual. La lee
facturación (solo lectura) para traer el código y el n° de autorización.
"""
from datetime import datetime
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from database import Base


class TurnoAutorizacion(Base):
    __tablename__ = "turno_autorizaciones"
    __table_args__ = (UniqueConstraint("turno_id", "practica_id", name="uq_turno_autorizacion"),)

    id = Column(Integer, primary_key=True, index=True)
    turno_id = Column(Integer, ForeignKey("turnos.id", ondelete="CASCADE"), nullable=False, index=True)
    practica_id = Column(Integer, nullable=False)
    estado = Column(String(20), nullable=False)            # "autorizada" | "pendiente"
    codigo = Column(String(40), nullable=True)             # código del nomenclador de la obra social
    codigo_descripcion = Column(String(200), nullable=True)
    codigo_ref = Column(Integer, nullable=True)            # id del código en facturación
    nro_autorizacion = Column(String(60), nullable=True)
    contraste_codigo = Column(String(40), nullable=True)   # tomografía con contraste autorizado
    contraste_ref = Column(Integer, nullable=True)
    # Otros códigos autorizados para la misma práctica (p. ej. quimioterapia en IOSCOR lleva dos o más).
    # JSON: [{"codigo": "...", "descripcion": "...", "ref": id en facturación o null}]
    codigos_extra = Column(Text, nullable=True)
    motivo = Column(String(120), nullable=True)            # si está pendiente
    valor_pactado = Column(Numeric(14, 2), nullable=True)  # obras sociales con valor negociado por práctica
    capitado = Column(Boolean, nullable=False, default=False)  # p. ej. PAMI: lo marca la secretaria por turno
    cargado_por_id = Column(Integer, nullable=True)
    fecha_carga = Column(DateTime, nullable=False, default=datetime.now)
    modificado_por_id = Column(Integer, nullable=True)
    fecha_modificacion = Column(DateTime, nullable=True)
