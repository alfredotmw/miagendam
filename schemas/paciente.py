from pydantic import BaseModel, EmailStr
from typing import List, Optional
from datetime import date, datetime
from schemas.obra_social import ObraSocialOut  # 👈 Importamos para mostrar el nombre en la respuesta

class PacienteBase(BaseModel):
    nombre: str
    apellido: str
    dni: str
    fecha_nacimiento: Optional[date] = None
    sexo: Optional[str] = None
    telefono: Optional[str] = None
    celular: Optional[str] = None
    email: Optional[EmailStr] = None
    direccion: Optional[str] = None
    obra_social_id: Optional[int] = None  # se elige desde el combo
    nro_afiliado: Optional[str] = None  # n° de afiliado en esa obra social (lo usa facturación)
    medico_derivante_id: Optional[int] = None # 👈 Nuevo campo habilitado para update
    patologia: Optional[str] = None

class PacienteCreate(PacienteBase):
    obra_social_nombre: Optional[str] = None
    medico_derivante_nombre: Optional[str] = None # 👈 Nuevo

class PacienteUpdate(PacienteBase):
    # En una edición se mandan solo los datos que cambian: nombre, apellido y DNI
    # dejan de ser obligatorios (antes "Editar Datos" fallaba con "Field required"
    # porque no enviaba el DNI).
    nombre: Optional[str] = None
    apellido: Optional[str] = None
    dni: Optional[str] = None
    obra_social_nombre: Optional[str] = None
    # Cambio de obra social: desde qué fecha rige (por defecto, hoy). Lo anterior no cambia.
    obra_social_desde: Optional[date] = None
    obra_social_correccion: bool = False         # estaba mal cargada: se corrige también lo anterior
    obra_social_referencia: Optional[date] = None  # fecha del turno para la que se cargó el formulario
    medico_derivante_nombre: Optional[str] = None # 👈 Nuevo

class MedicoDerivanteOut(BaseModel):
    id: int
    nombre: str

    # Auditoría
    creado_por_id: Optional[int] = None
    fecha_creacion: Optional[datetime] = None
    modificado_por_id: Optional[int] = None
    fecha_modificacion: Optional[datetime] = None

    class Config:
        from_attributes = True

class CoberturaOut(BaseModel):
    id: int
    desde: Optional[date] = None
    nro_afiliado: Optional[str] = None
    obra_social: Optional[ObraSocialOut] = None

    class Config:
        from_attributes = True

class PacienteOut(PacienteBase):
    id: int
    edad: Optional[int] = None # Campo calculado
    obra_social: Optional[ObraSocialOut] = None  # 👈 devuelve datos de la obra social
    coberturas_vigentes: List[CoberturaOut] = []  # vacío si nunca cambió de obra social
    medico_derivante_id: Optional[int] = None
    medico_derivante: Optional[MedicoDerivanteOut] = None # Para devolver nombre, etc.

    # Auditoría
    creado_por_id: Optional[int] = None
    fecha_creacion: Optional[datetime] = None
    modificado_por_id: Optional[int] = None
    fecha_modificacion: Optional[datetime] = None

    class Config:
        from_attributes = True


