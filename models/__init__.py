# models/__init__.py

from .user import User, UserRole
from .paciente import Paciente
from .agenda import Agenda
from .turno import Turno
from .obra_social import ObraSocial
from .practica import Practica
from .medico import MedicoDerivante
from .turno_practica import TurnoPractica  # 👈 NUEVO
from .historia_clinica import HistoriaClinica # 👈 NUEVO HISTORIA CLINICA
from .radioterapia import SeguimientoRadioterapia # 👈 NUEVO RADIOTERAPIA
from .agenda_practica import AgendaPractica # 👈 NUEVO AGENDA PRACTICA
from .turno_estudio_link import TurnoEstudioLink # 👈 LINK DE ESTUDIO (tabla separada)
from .turno_estudio_archivo import TurnoEstudioArchivo # 👈 INFORME PDF (tabla separada)
from .feriado import Feriado # 👈 FERIADOS (tabla separada)
from .paciente_cobertura import PacienteCobertura # 👈 OBRA SOCIAL POR FECHA (tabla separada)
from .turno_autorizacion import TurnoAutorizacion # 👈 AUTORIZACIÓN OBRA SOCIAL (tabla separada)
