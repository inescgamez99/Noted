"""Capturar lo que el usuario presenta en Teams (30/11/2026).

Presentando, la ventana de la reunion solo dice que se comparte ("Invite people
to join you"), o Teams la minimiza si esta en el monitor compartido: "Capturar"
guardaba eso o avisaba de "minimizada". Medido ese dia: Teams pinta un borde
alrededor de lo compartido, una ventana suya sin titulo de clase
ScreenBorderWindow cuyo marco es el monitor compartido o el de la ventana
compartida, y sus ventanas (borde, barra, vista compacta) no salen en ninguna
captura.

LO QUE ESTOS TESTS PROTEGEN
1. Sin borde, nada: se captura la reunion, como siempre (tambien cuando presenta
   otro, que en este PC no pinta borde).
2. Borde siempre encima (topmost): esa pantalla, no por su tamano (una ventana a
   pantalla completa mide lo que el monitor). Si no, la ventana de justo debajo
   del borde, que tiene que tener su marco (tambien de Teams; se saltan las sin
   titulo y las capas de Teams que no salen en capturas): dos maximizadas en un
   monitor tienen el mismo marco. Si no es ella, nada: ni se busca mas abajo ni
   se copia una zona a ciegas. Un fallo al buscar no impide capturar la reunion.
3. La ventana compartida se captura sola (PrintWindow), recortada a su marco; si
   sale negra, la pantalla solo si se ve ella; si tambien, bloqueada.
4. "Capturar" mira primero si se presenta, y lo dice en el aviso.
"""
import sys
import types

import pytest
from PIL import Image

import screen_capture as sc
import teams_detector as td
import tray_app as ta

pytestmark = pytest.mark.unit

# La funcion real: conftest la sustituye en todos los tests (sin_ui_automation_de_verdad).
TEAMS_FAMILY_PIDS = td._teams_family_pids

TEAMS, OTRO = 10, 20
BORDE, NOTED, CHAT, TAPADA, COMPACTA = 1, 2, 3, 4, 5
MONITOR = (0, 0, 1920, 1200)
MARCO_NOTED = (0, 0, 1920, 1128)


def imagen(size=(40, 30), color=(200, 120, 40)):
    return Image.new('RGB', size, color)


@pytest.fixture
def pantalla(monkeypatch):
    """Ventanas visibles en orden Z: hwnd -> (pid, clase, titulo, minimizada), y el
    marco DWM de cada una."""
    estado = {'ventanas': {}, 'marcos': {}, 'ocultas': set(), 'encima': set()}
    v = lambda h: estado['ventanas'][h]  # noqa: E731
    gui = types.SimpleNamespace(
        IsWindowVisible=lambda h: True,
        GetClassName=lambda h: v(h)[1],
        GetWindowText=lambda h: v(h)[2],
        IsIconic=lambda h: v(h)[3],
        GetWindowLong=lambda h, idx: 0x8 if idx == -20 and h in estado['encima'] else 0,
        EnumWindows=lambda cb, extra: [cb(h, extra) for h in list(estado['ventanas'])])
    proc = types.SimpleNamespace(GetWindowThreadProcessId=lambda h: (0, v(h)[0]))
    monkeypatch.setitem(sys.modules, 'win32gui', gui)
    monkeypatch.setitem(sys.modules, 'win32process', proc)
    monkeypatch.setattr(td, '_teams_family_pids', lambda: {TEAMS})
    monkeypatch.setattr(sc, 'frame_rect', lambda h: estado['marcos'].get(h))
    monkeypatch.setattr(sc, 'excluded_from_capture', lambda h: h in estado['ocultas'])
    return estado


def ventana(p, hwnd, pid, clase='Chrome_WidgetWin_1', titulo='x', minimizada=False, marco=None):
    p['ventanas'][hwnd] = (pid, clase, titulo, minimizada)
    if marco:
        p['marcos'][hwnd] = marco


def borde(p, marco, encima=False):
    """encima: siempre encima (WS_EX_TOPMOST), como al compartir una pantalla."""
    ventana(p, BORDE, TEAMS, clase='ScreenBorderWindow', titulo='', marco=marco)
    if encima:
        p['encima'].add(BORDE)


# ── 1-2. Que se esta presentando ─────────────────────────────────────────────

def test_sin_borde_no_se_presenta(pantalla):
    ventana(pantalla, NOTED, OTRO, titulo='Noted', marco=MARCO_NOTED)
    ventana(pantalla, 7, TEAMS, clase='TeamsWebView', titulo='Comite | Microsoft Teams', marco=MONITOR)
    assert td.shared_area() is None


def test_compartiendo_una_pantalla_el_borde_va_siempre_encima(pantalla):
    """Medido: el borde de una pantalla compartida es topmost y mide el monitor."""
    borde(pantalla, (-208, -960, 1499, 0), encima=True)
    ventana(pantalla, NOTED, OTRO, titulo='Noted', marco=MARCO_NOTED)
    assert td.shared_area() == ('screen', None, (-208, -960, 1499, 0))


def test_una_ventana_a_pantalla_completa_no_es_la_pantalla(pantalla):
    """Revision del 30/11/2026: el modo diapositivas compartido como ventana mide
    lo que el monitor. Copiar el monitor guardaria lo que se le ponga delante."""
    ventana(pantalla, CHAT, OTRO, titulo='Outlook, delante', marco=MONITOR)
    borde(pantalla, MONITOR)
    ventana(pantalla, NOTED, OTRO, titulo='Presentacion de PowerPoint', marco=MONITOR)
    assert td.shared_area() == ('window', NOTED, MONITOR)


def test_el_marco_de_una_ventana_es_esa_ventana(pantalla):
    """Medido: compartiendo la ventana de Noted, maximizada, el borde tenia su marco
    exacto (0, 0, 1920, 1128); la vista compacta de Teams, encima."""
    ventana(pantalla, COMPACTA, TEAMS, clase='TeamsWebView', titulo='Meeting compact view | Microsoft Teams',
            marco=MARCO_NOTED)
    borde(pantalla, MARCO_NOTED)
    ventana(pantalla, NOTED, OTRO, titulo='Noted', marco=(1, 0, 1919, 1129))     # +-2 px
    ventana(pantalla, CHAT, OTRO, titulo='Otra', marco=(100, 100, 900, 700))
    assert td.shared_area() == ('window', NOTED, MARCO_NOTED)


def test_es_la_de_justo_debajo_del_borde_aunque_otras_tengan_su_marco(pantalla):
    """EL CASO (30/11/2026): compartiendo el calendario de Teams, maximizado arriba,
    Edge tambien estaba maximizado ahi, con el mismo marco, y se cogio Edge, que los
    asistentes no veian. Teams pone el borde justo encima de lo que comparte."""
    ventana(pantalla, 8, OTRO, titulo='Encima, mismo marco', marco=MARCO_NOTED)
    borde(pantalla, MARCO_NOTED)
    ventana(pantalla, CHAT, TEAMS, clase='TeamsWebView', titulo='Calendar | Microsoft Teams', marco=MARCO_NOTED)
    ventana(pantalla, NOTED, OTRO, titulo='Edge, debajo, mismo marco', marco=MARCO_NOTED)
    assert td.shared_area() == ('window', CHAT, MARCO_NOTED), "y puede ser una ventana de Teams"


def test_se_saltan_las_sin_titulo_y_las_capas_de_teams(pantalla):
    borde(pantalla, MARCO_NOTED)
    ventana(pantalla, COMPACTA, TEAMS, clase='TeamsWebView', titulo='Meeting compact view', marco=MARCO_NOTED)
    pantalla['ocultas'].add(COMPACTA)
    ventana(pantalla, 9, OTRO, titulo='', marco=MARCO_NOTED)                  # sin titulo
    ventana(pantalla, NOTED, OTRO, titulo='Noted', marco=MARCO_NOTED)
    assert td.shared_area() == ('window', NOTED, MARCO_NOTED)


@pytest.mark.parametrize('primera', ['minimizada', 'otro marco'])
def test_si_la_de_debajo_no_es_ella_no_se_busca_mas_abajo(pantalla, primera):
    """Revision del 30/11/2026: saltarla y seguir bajando volvia a dar otra con el
    mismo marco (la compartida minimizada, y Outlook maximizado mas abajo)."""
    borde(pantalla, MARCO_NOTED)
    ventana(pantalla, TAPADA, OTRO, titulo='Edge', minimizada=primera == 'minimizada',
            marco=(5, 5, 600, 400) if primera == 'otro marco' else MARCO_NOTED)
    ventana(pantalla, NOTED, OTRO, titulo='Outlook', marco=MARCO_NOTED)
    assert td.shared_area() is None


def test_sin_ventana_que_coincida_no_se_captura_a_ciegas(pantalla, caplog):
    """Copiar la zona guardaria lo que haya delante, que los asistentes no ven."""
    ventana(pantalla, NOTED, OTRO, titulo='Encima', marco=(10, 10, 800, 600))
    borde(pantalla, (10, 10, 800, 600))
    ventana(pantalla, CHAT, OTRO, titulo='Otra', marco=MARCO_NOTED)
    assert td.shared_area() is None
    assert 'no se sabe cual, y no se captura' in caplog.text


@pytest.mark.parametrize('marco', [None, (5, 5, 5, 400)])
def test_un_borde_sin_marco_valido_no_cuenta(pantalla, marco):
    ventana(pantalla, BORDE, TEAMS, clase='ScreenBorderWindow', titulo='', marco=marco)
    assert td.shared_area() is None


def test_sin_teams_o_sin_pywin32_nada(pantalla, monkeypatch):
    borde(pantalla, MONITOR)
    monkeypatch.setitem(sys.modules, 'win32gui', None)
    assert td.shared_area() is None
    monkeypatch.setattr(td, '_teams_family_pids', lambda: set())
    assert td.shared_area() is None


def test_los_procesos_de_teams_incluyen_el_de_las_llamadas(monkeypatch):
    import psutil
    procs = [types.SimpleNamespace(pid=i, info={'name': n}) for i, n in
             enumerate(['ms-teams.exe', 'ms-teams_modulehost.exe', 'msedgewebview2.exe', None, 'Teams.exe'])]
    monkeypatch.setattr(psutil, 'process_iter', lambda attrs: procs)
    assert TEAMS_FAMILY_PIDS() == {0, 1, 4}


# ── 3. La captura ────────────────────────────────────────────────────────────

@pytest.fixture
def gui_ventana(monkeypatch):
    gui = types.SimpleNamespace(GetWindowText=lambda h: 'Noted', GetWindowRect=lambda h: (-7, -7, 1927, 1135))
    monkeypatch.setitem(sys.modules, 'win32gui', gui)


def test_la_pantalla_compartida_es_esa_zona(monkeypatch):
    cajas = []
    monkeypatch.setattr(sc, '_screen_grab', lambda box: cajas.append(box) or imagen())
    shot = sc.capture_shared('screen', None, MONITOR)
    assert (shot.method, shot.title, cajas) == ('shared_screen', '', [MONITOR])


def test_la_ventana_compartida_sola_y_recortada_a_su_marco(gui_ventana, monkeypatch):
    """GetWindowRect suma 7 px de bordes invisibles por lado: salian bandas negras."""
    pedidas = []
    monkeypatch.setattr(sc, '_print_window', lambda h, w, hh: pedidas.append((h, w, hh)) or imagen((w, hh)))
    monkeypatch.setattr(sc, '_screen_grab', lambda box: pytest.fail('no hacia falta la pantalla'))
    shot = sc.capture_shared('window', NOTED, MARCO_NOTED)
    assert pedidas == [(NOTED, 1934, 1142)]
    assert shot.image.size == (1920, 1128) and (shot.method, shot.title) == ('shared_window', 'Noted')


@pytest.mark.parametrize('se_ve, esperado', [(True, 'shared_window'), (False, 'covered')])
def test_si_la_ventana_sale_negra_la_pantalla_solo_si_se_ve(gui_ventana, monkeypatch, se_ve, esperado):
    monkeypatch.setattr(sc, '_print_window', lambda h, w, hh: imagen((w, hh), (0, 0, 0)))
    monkeypatch.setattr(sc, '_shows_window', lambda h, box: se_ve)
    monkeypatch.setattr(sc, '_screen_grab', lambda box: imagen())
    if esperado == 'covered':
        with pytest.raises(sc.CaptureError) as e:
            sc.capture_shared('window', NOTED, MARCO_NOTED)
        assert e.value.reason == 'covered'
    else:
        assert sc.capture_shared('window', NOTED, MARCO_NOTED).method == esperado


def test_una_ventana_sin_hwnd_no_copia_la_zona(monkeypatch):
    monkeypatch.setattr(sc, '_screen_grab', lambda box: pytest.fail('podria ser otra ventana'))
    with pytest.raises(sc.CaptureError) as e:
        sc.capture_shared('window', None, MARCO_NOTED)
    assert e.value.reason == 'failed'


def test_negra_tambien_en_pantalla_es_bloqueada(monkeypatch):
    monkeypatch.setattr(sc, '_screen_grab', lambda box: imagen(color=(0, 0, 0)))
    with pytest.raises(sc.CaptureError) as e:
        sc.capture_shared('screen', None, MONITOR)
    assert e.value.reason == 'blocked'


# ── 4. El boton ──────────────────────────────────────────────────────────────

REC = '2026-11-30_14-00_Comite_Semanal'


@pytest.fixture
def avisos(tray, monkeypatch):
    vistos = []
    monkeypatch.setattr(tray, '_notify', lambda titulo, msg: vistos.append((titulo, msg)))
    monkeypatch.setattr(ta, 'get_ui_language', lambda: 'es')
    return vistos


def test_presentando_se_captura_lo_que_se_presenta(tray, avisos, tr_dirs, monkeypatch):
    wav = ta.RECORDINGS_DIR / f'{REC}.wav'
    pedidas = []
    monkeypatch.setattr(td, 'shared_area', lambda: ('window', NOTED, MARCO_NOTED))
    monkeypatch.setattr(td, 'find_meeting_window', lambda name: pytest.fail('presentando, no la reunion'))
    monkeypatch.setattr(sc, 'capture_shared', lambda *a: pedidas.append(a) or sc.Shot(imagen(), 'shared_window', 'Noted'))
    monkeypatch.setattr(ta.time, 'time', lambda: 1000.0 + 754)
    png = tray._take_screenshot(wav, 1000.0)
    assert png.exists() and pedidas == [('window', NOTED, MARCO_NOTED)]
    assert avisos == [('Noted', 'Captura de lo que presentas guardada en el minuto 12:34.')]
    [entrada] = sc.read_log(wav)
    assert (entrada['method'], entrada['window_title']) == ('shared_window', 'Noted')


def test_sin_presentar_se_captura_la_reunion(tray, avisos, tr_dirs, monkeypatch):
    wav = ta.RECORDINGS_DIR / f'{REC}.wav'
    monkeypatch.setattr(td, 'shared_area', lambda: None)
    monkeypatch.setattr(td, 'find_meeting_window', lambda name: 7)
    monkeypatch.setattr(sc, 'capture', lambda hwnd: sc.Shot(imagen(), 'window', 'Comite Semanal | Microsoft Teams'))
    monkeypatch.setattr(sc, 'capture_shared', lambda *a: pytest.fail('no se presenta'))
    assert tray._take_screenshot(wav, None).exists()
    assert avisos == [('Noted', 'Captura guardada en el minuto 00:00.')]


@pytest.mark.parametrize('motivo, clave', [
    ('covered', 'cap_shared_covered'), ('blocked', 'cap_shared_blocked'), ('failed', 'cap_failed')])
def test_si_lo_presentado_no_se_puede_capturar_se_dice_por_que(tray, avisos, tr_dirs, monkeypatch, motivo, clave):
    """Con su propio aviso: "pon la reunion delante" no sirve para lo que se presenta."""
    def no(*a):
        raise sc.CaptureError(motivo)

    monkeypatch.setattr(td, 'shared_area', lambda: ('window', NOTED, MARCO_NOTED))
    monkeypatch.setattr(sc, 'capture_shared', no)
    assert tray._take_screenshot(ta.RECORDINGS_DIR / f'{REC}.wav', None) is None
    assert [m for _t, m in avisos] == [ta._STR['es'][clave]]


def test_si_no_se_sabe_si_se_presenta_se_captura_la_reunion(tray, avisos, tr_dirs, monkeypatch, caplog):
    """Revision del 30/11/2026: un fallo de Windows al buscar lo compartido mataba la
    captura sin aviso ni log."""
    def roto():
        raise OSError('pantalla cambiando')

    monkeypatch.setattr(td, 'shared_area', roto)
    monkeypatch.setattr(td, 'find_meeting_window', lambda name: 7)
    monkeypatch.setattr(sc, 'capture', lambda hwnd: sc.Shot(imagen(), 'window', 'Comite Semanal | Microsoft Teams'))
    assert tray._take_screenshot(ta.RECORDINGS_DIR / f'{REC}.wav', None).exists()
    assert 'No se pudo saber si se esta presentando' in caplog.text
    assert avisos == [('Noted', 'Captura guardada en el minuto 00:00.')]
