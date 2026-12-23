# models/paciente_cobertura.py
"""Obra social del paciente a partir de una fecha.

`pacientes.obra_social_id` y `pacientes.nro_afiliado` siguen siendo los ACTUALES (los de hoy).
Esta tabla solo tiene filas de los pacientes que cambiaron de obra social:
  - la primera fila (desde NULL) es la que tenía antes del primer cambio;
  - cada cambio agrega una fila con la fecha desde la que rige.
La obra social de un turno es la de la última fila con desde <= fecha del turno; si el
paciente no tiene filas, la del paciente. Nada se borra: un cambio cargado por error se anula.
La lee facturación (solo lectura).
"""
from datetime import datetime
from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship
from database import Base


class PacienteCobertura(Base):
    __tablename__ = "paciente_coberturas"

    id = Column(Integer, primary_key=True, index=True)
    paciente_id = Column(Integer, ForeignKey("pacientes.id", ondelete="CASCADE"), nullable=False, index=True)
    obra_social_id = Column(Integer, ForeignKey("obras_sociales.id"), nullable=True)
    nro_afiliado = Column(String, nullable=True)
    desde = Column(Date, nullable=True)   # NULL = desde siempre (la que tenía antes del primer cambio)
    anulada = Column(Boolean, nullable=False, default=False, server_default="false")
    creado_por_id = Column(Integer, nullable=True)
    fecha_creacion = Column(DateTime, nullable=False, default=datetime.now)
    modificado_por_id = Column(Integer, nullable=True)
    fecha_modificacion = Column(DateTime, nullable=True)

    obra_social = relationship("ObraSocial")
