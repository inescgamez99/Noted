"""El latido del daemon, que mira watchdog.ps1 (18/12/2026).

Ese dia Noted se congelo al reabrir el microfono en una llamada y el watchdog
solo esperaba a que el proceso terminase: tardo 3 min. Ahora un hilo propio
toca PROJECT_DIR/.heartbeat cada 5 s y el watchdog (Wait-TRDaemon) lo vigila.

LO QUE ESTOS TESTS PROTEGEN
1. Se late tambien sin grabar. Revision del 18/12/2026: con el latido en el
   ticker, que solo corre grabando, el watchdog habria matado a Noted un minuto
   despues de cada llamada, transcribiendola.
2. Grabando, solo si el ticker de la grabacion ha dado señal hace poco: es lo
   que se congelo.
3. Un fallo del disco no rompe nada.
4. El hilo del latido arranca con la app, y el ticker da señal en cada vuelta.
"""
import inspect
import os
import time

import pytest

import tray_app as ta

pytestmark = pytest.mark.unit


def latido_tocado(tray) -> bool:
    latido = ta.PROJECT_DIR / '.heartbeat'
    if latido.exists():
        os.utime(latido, (1, 1))
    tray._beat()
    return latido.exists() and latido.stat().st_mtime > 1


def test_sin_grabar_se_late(tray, tr_dirs):
    tray._recording_start = None
    assert latido_tocado(tray)
    assert latido_tocado(tray), "en cada vuelta del hilo"


def test_grabando_late_mientras_el_ticker_da_señal(tray, tr_dirs):
    tray._recording_start = time.time()
    tray._last_tick = time.monotonic()
    assert latido_tocado(tray)


def test_grabando_con_el_ticker_parado_no_se_late(tray, tr_dirs):
    tray._recording_start = time.time()
    tray._last_tick = time.monotonic() - ta.TICKER_STALE_S - 1
    assert not latido_tocado(tray)
    tray._recording_start = None
    assert latido_tocado(tray), "al dejar de grabar, vuelve a latir"


def test_un_fallo_del_disco_no_rompe_nada(tray, tr_dirs, monkeypatch):
    monkeypatch.setattr(ta, 'PROJECT_DIR', tr_dirs / 'no-existe')
    tray._recording_start = None
    tray._beat()                                    # FileNotFoundError, tragado


def test_el_hilo_del_latido_arranca_con_la_app():
    cuerpo = inspect.getsource(ta.TrayApp.__init__)
    assert "target=self._heartbeat_loop" in cuerpo and "name='Heartbeat'" in cuerpo


def test_el_ticker_da_señal_en_cada_vuelta(tray, monkeypatch):
    llamadas = []
    tray._disk_next_check = float('inf')
    tray._last_tick = 0.0

    def estado(self):
        llamadas.append(self._last_tick)
        self._ticker_stop.set()

    monkeypatch.setattr(ta.TrayApp, '_write_status', estado)
    monkeypatch.setattr(ta.TrayApp, '_check_pending_notification', lambda self: None)
    tray._ticker()
    assert llamadas and llamadas[0] > 0
