"""Prácticas que no llevan informe y no deben figurar en Estudios sin informe."""
import pytest

from routers.estudios_sin_informe import es_marcacion


@pytest.mark.parametrize("nombre", [
    "TAC DE CONTROL RT", "TAC de control RT", "TAC DE CONTROL R.T.", "TAC CONTROL RADIOTERAPIA",
    "TAC DE MARCACIÓN", "TAC DE MARCACION",
])
def test_no_llevan_informe(nombre):
    assert es_marcacion(nombre)


@pytest.mark.parametrize("nombre", [
    "TAC DE TORAX", "TAC DE CONTROL", "TAC DE ABDOMEN Y PELVIS", "ECOGRAFIA CONTROL", "CONTROL RTA", "",
])
def test_si_llevan_informe(nombre):
    assert not es_marcacion(nombre)
