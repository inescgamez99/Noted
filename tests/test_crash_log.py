"""crash.log: la pila de Python si Noted se rompe en codigo nativo (18/12/2026).

Ese dia Noted murio en ntdll (0xC0000005) al reabrir el microfono en una
llamada, y en noted.log no quedo ni una linea que dijera donde. faulthandler
escribe la pila de cada hilo en el momento del fallo.

LO QUE ESTOS TESTS PROTEGEN
1. main() lo activa al arrancar, en crash.log, con una linea por arranque.
2. Si crash.log crece (en Windows tambien apunta excepciones de COM que luego se
   manejan), se vacia al arrancar.
3. Si no se puede abrir, Noted arranca igual.
"""
import faulthandler
import sys

import pytest

import main

pytestmark = pytest.mark.unit

# La funcion real: conftest la sustituye en todos los tests (sin_crash_log).
REAL_ENABLE = main._enable_crash_log


@pytest.fixture
def faulthandler_de_pytest():
    """Deja faulthandler como estaba: pytest lo usa para sus propios cuelgues."""
    estaba = faulthandler.is_enabled()
    yield
    faulthandler.disable()
    if main._crash_log_file is not None:
        main._crash_log_file.close()
        main._crash_log_file = None
    if estaba:
        faulthandler.enable(file=sys.__stderr__)


def test_se_activa_y_apunta_el_arranque(tmp_path, faulthandler_de_pytest):
    log = tmp_path / 'crash.log'
    assert REAL_ENABLE(log)
    assert faulthandler.is_enabled()
    assert 'arranque' in log.read_text(encoding='utf-8')


def test_un_crash_log_grande_se_vacia_al_arrancar(tmp_path, faulthandler_de_pytest, monkeypatch):
    log = tmp_path / 'crash.log'
    monkeypatch.setattr(main, '_CRASH_LOG_MAX_BYTES', 1000)
    log.write_text('x' * 2000, encoding='utf-8')
    assert REAL_ENABLE(log)
    texto = log.read_text(encoding='utf-8')
    assert 'xxx' not in texto and 'arranque' in texto


def test_sin_ruta_va_a_la_carpeta_de_noted_de_ese_momento(tr_dirs, faulthandler_de_pytest):
    """La ruta se calcula al llamar: con una por defecto fijada al importar, los
    tests que arrancan main.main() escribian crash.log en el repo."""
    assert REAL_ENABLE()
    assert (tr_dirs / 'crash.log').exists()


def test_si_no_se_puede_abrir_noted_arranca_igual(tmp_path, faulthandler_de_pytest):
    assert REAL_ENABLE(tmp_path / 'no-existe' / 'crash.log') is False


def test_main_lo_activa_al_arrancar():
    import inspect
    cuerpo = inspect.getsource(main.main)
    assert cuerpo.index('_enable_crash_log()') < cuerpo.index('importing storage')
