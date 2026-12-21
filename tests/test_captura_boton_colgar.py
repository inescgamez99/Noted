"""La ventana de la reunion se reconoce por su boton de salir (30/11/2026).

Ese dia, en una grabacion manual, las 17 capturas fallaron con "no hay ventana de
reunion" con la reunion visible: su .title tenia el nombre de un chat, el de la
ventana de Teams de mas arriba, y se buscaba una ventana con ese nombre. En el
Teams nuevo un chat y una reunion tienen titulos con la misma forma; solo la
reunion tiene el boton de salir (AutomationId 'hangup-button', medido en una
reunion de prueba).

LO QUE ESTOS TESTS PROTEGEN
1. La ventana con el boton de salir gana al nombre, y sin nombre tambien se
   encuentra. Si hay varias, la que lleva el nombre o la mas grande que no sea la
   principal de Teams (la barra de compartir y la vista compacta son pequenas).
2. Sin boton a la vista, solo una minimizada que lleve el nombre (la captura
   avisa); sin UI Automation, la que lleve el nombre, como antes. Nunca la
   principal, la barra de compartir ni "la de mas arriba". Si no hay ninguna,
   el log dice que ventanas habia.
3. Las minimizadas no se preguntan (tardan 1,3-2 s), COM queda como estaba y una
   ventana que falla al preguntar no rompe nada.
"""
import sys
import types

import pytest

import teams_detector as td

pytestmark = pytest.mark.unit

MEETING, CHAT, BAR, MAIN = 1, 2, 3, 4
CHAT_TITLE = 'Comunidades y espacio propio | Gil, Ana | Microsoft Teams'
MEETING_TITLE = 'Comite Semanal | Microsoft Teams'


@pytest.fixture
def teams(monkeypatch):
    """Ventanas falsas de Teams en orden Z: hwnd -> (titulo, minimizada, ancho,
    alto). 'botones' son las que tienen el boton de salir (None: sin UI
    Automation); 'preguntadas', a cuales se pregunto."""
    estado = {'ventanas': {}, 'botones': set(), 'preguntadas': []}

    def rect(h):
        _t, _i, w, hh = estado['ventanas'][h]
        return (0, 0, w, hh)

    gui = types.SimpleNamespace(
        IsWindowVisible=lambda h: True,
        GetWindowText=lambda h: estado['ventanas'][h][0],
        IsIconic=lambda h: estado['ventanas'][h][1],
        GetWindowRect=rect,
        EnumWindows=lambda cb, extra: [cb(h, extra) for h in list(estado['ventanas'])])
    proc = types.SimpleNamespace(GetWindowThreadProcessId=lambda h: (0, 10))
    monkeypatch.setitem(sys.modules, 'win32gui', gui)
    monkeypatch.setitem(sys.modules, 'win32process', proc)
    monkeypatch.setattr(td, '_teams_pids', lambda: [10])

    def con_boton(hwnds):
        estado['preguntadas'].append(list(hwnds))
        if estado['botones'] is None:
            return None
        return [h for h in hwnds if h in estado['botones']]

    monkeypatch.setattr(td, '_with_hangup_button', con_boton)
    return estado


def ventana(teams, hwnd, titulo, minimizada=False, ancho=1200, alto=800, boton=False):
    teams['ventanas'][hwnd] = (titulo, minimizada, ancho, alto)
    if boton:
        teams['botones'].add(hwnd)


# ── 1. El boton de salir ─────────────────────────────────────────────────────

def test_el_caso_el_chat_delante_y_el_nombre_del_chat(teams, caplog):
    ventana(teams, CHAT, CHAT_TITLE)
    ventana(teams, MEETING, MEETING_TITLE, boton=True)
    assert td.find_meeting_window('Comunidades y espacio propio') == MEETING
    assert 'Ventana de la reunion: «Comite Semanal | Microsoft Teams» (por el boton de salir)' in caplog.text


def test_sin_nombre_tambien_se_encuentra(teams):
    """Una grabacion manual sin .title, o en "Union a la reunion": antes no se
    capturaba nada."""
    ventana(teams, CHAT, CHAT_TITLE)
    ventana(teams, MEETING, MEETING_TITLE, boton=True)
    assert td.find_meeting_window(None) == MEETING


def test_con_la_barra_de_compartir_se_coge_la_reunion(teams):
    ventana(teams, BAR, 'Barra de control de uso compartido | Microsoft Teams', ancho=400, alto=60, boton=True)
    ventana(teams, MEETING, 'Otra reunion | Microsoft Teams', boton=True)
    assert td.find_meeting_window(None) == MEETING


def test_si_varias_tienen_boton_gana_la_que_lleva_el_nombre(teams):
    ventana(teams, BAR, 'Otra reunion | Microsoft Teams', boton=True)
    ventana(teams, MEETING, MEETING_TITLE, ancho=300, alto=200, boton=True)
    assert td.find_meeting_window('Comite Semanal') == MEETING


def test_la_principal_de_teams_no_gana_por_grande(teams):
    """Por si la ventana principal llegara a tener el boton (el chat de la reunion
    abierto en ella): es la mas grande, pero no es la reunion."""
    ventana(teams, MAIN, 'Chat | Comite Semanal | Microsoft Teams', ancho=1900, alto=1100, boton=True)
    ventana(teams, MEETING, MEETING_TITLE, ancho=1000, alto=700, boton=True)
    assert td.find_meeting_window(None) == MEETING


def test_ni_la_principal_ni_la_barra_aunque_sean_las_unicas_con_boton(teams):
    """Revision del 30/11/2026: con la reunion minimizada (al presentar, Teams la
    minimiza), la unica con boton era la barra de compartir o la principal, y se
    habria guardado como captura de la reunion."""
    ventana(teams, MAIN, 'Chat | Comite Semanal | Microsoft Teams', boton=True)
    ventana(teams, BAR, 'Barra de control de uso compartido | Microsoft Teams', ancho=500, alto=60, boton=True)
    ventana(teams, MEETING, MEETING_TITLE, minimizada=True, boton=True)
    assert td.find_meeting_window(None) is None
    assert td.find_meeting_window('Comite Semanal') == MEETING, \
        "por su nombre, la minimizada: la captura avisa de que esta minimizada"


def test_con_dos_que_llevan_el_nombre_la_mas_grande(teams):
    """Un chat de la reunion sacado a su ventana podria llevar el mismo titulo."""
    ventana(teams, CHAT, MEETING_TITLE, ancho=500, alto=700, boton=True)
    ventana(teams, MEETING, MEETING_TITLE, ancho=1400, alto=900, boton=True)
    assert td.find_meeting_window('Comite Semanal') == MEETING


# ── 2. Sin boton a la vista, el nombre ───────────────────────────────────────

def test_con_ui_automation_una_visible_sin_boton_no_vale_aunque_lleve_el_nombre(teams):
    """Revision del 30/11/2026: puede ser la reunion con un dialogo abierto, o un
    chat con el mismo titulo (una grabacion automatica se llama como la ventana de
    mas arriba al empezar). Mejor el aviso que la captura de un chat."""
    ventana(teams, CHAT, CHAT_TITLE)
    ventana(teams, MEETING, MEETING_TITLE)
    assert td.find_meeting_window('Comunidades y espacio propio') is None
    assert td.find_meeting_window('Comite Semanal') is None


def test_sin_ui_automation_vale_el_nombre_y_nunca_la_de_arriba(teams, caplog):
    teams['botones'] = None
    ventana(teams, CHAT, CHAT_TITLE)
    ventana(teams, MEETING, MEETING_TITLE)
    assert td.find_meeting_window('Comite Semanal') == MEETING
    assert td.find_meeting_window('Kickoff Orion') is None
    assert td.find_meeting_window(None) is None
    assert f'Ventanas de Teams: «{CHAT_TITLE}»; «{MEETING_TITLE}»' in caplog.text, \
        "el log dice que ventanas habia: el 30/11/2026 hicieron falta tres lecturas"


def test_las_ventanas_sin_titulo_no_cuentan(teams):
    """Teams tiene ventanas ocultas sin titulo (IME, GDI+): no se preguntan."""
    ventana(teams, 9, '', boton=True)
    ventana(teams, MEETING, MEETING_TITLE, boton=True)
    assert td.find_meeting_window(None) == MEETING
    assert teams['preguntadas'] == [[MEETING]]


def test_sin_teams_o_sin_pywin32_no_hay_ventana(teams, monkeypatch):
    assert td.find_meeting_window('Comite Semanal') is None
    ventana(teams, MEETING, MEETING_TITLE, boton=True)
    monkeypatch.setitem(sys.modules, 'win32gui', None)
    assert td.find_meeting_window('Comite Semanal') is None


# ── 3. Las minimizadas, y el nombre para el .title ───────────────────────────

def test_las_minimizadas_no_se_preguntan_pero_se_encuentran_por_nombre(teams):
    """Preguntar a una minimizada tarda 1,3-2 s. Encontrada por su nombre, la
    captura dice que esta minimizada, que es lo util."""
    ventana(teams, CHAT, CHAT_TITLE)
    ventana(teams, MEETING, MEETING_TITLE, minimizada=True, boton=True)
    assert td.find_meeting_window('Comite Semanal') == MEETING
    assert teams['preguntadas'] == [[CHAT]]


@pytest.mark.parametrize('botones, esperado', [
    ({MEETING}, ('found', 'Comite Semanal')),
    (set(), ('missing', None)),
    (None, ('no_uia', None)),
])
def test_el_nombre_de_la_ventana_de_la_reunion(teams, botones, esperado):
    ventana(teams, CHAT, CHAT_TITLE)
    ventana(teams, MEETING, MEETING_TITLE)
    teams['botones'] = botones
    assert td.meeting_window_name() == esperado


def test_el_nombre_puede_ser_el_pasajero_y_lo_decide_quien_llama(teams):
    ventana(teams, MEETING, 'Unión a la reunión | Reunión con Gil, Ana | Microsoft Teams', boton=True)
    assert td.meeting_window_name() == ('found', 'Unión a la reunión')


# ── 3b. Si una reunion esta abierta (seguir tras una caida, 18/12/2026) ──────

def test_abierta_si_la_ventana_con_el_boton_lleva_su_nombre(teams):
    ventana(teams, CHAT, CHAT_TITLE)
    ventana(teams, MEETING, MEETING_TITLE, boton=True)
    assert td.meeting_open('Comite Semanal') == 'button'
    assert td.meeting_open('Comunidades y espacio propio') is None, "el chat no es la reunion"


def test_otra_reunion_con_el_boton_gana_a_una_minimizada_con_el_nombre(teams):
    ventana(teams, MEETING, 'Daily | Microsoft Teams', boton=True)
    ventana(teams, 9, MEETING_TITLE, minimizada=True)
    assert td.meeting_open('Comite Semanal') is None


def test_presentando_vale_la_reunion_minimizada(teams):
    """Al presentar, Teams minimiza la reunion y deja la barra de compartir (con
    el boton, pero pequena)."""
    ventana(teams, BAR, 'Barra de control de uso compartido', alto=60, boton=True)
    ventana(teams, MEETING, MEETING_TITLE, minimizada=True)
    assert td.meeting_open('Comite Semanal') == 'minimized'


@pytest.mark.parametrize('botones', [None, set()], ids=['sin UI Automation', 'sin boton'])
def test_una_visible_sin_boton_no_cuenta(teams, botones):
    """Puede ser el chat de la reunion, que lleva su nombre."""
    ventana(teams, MEETING, MEETING_TITLE)
    teams['botones'] = botones
    assert td.meeting_open('Comite Semanal') is None


def test_sin_ventanas_o_sin_nombre_no_hay_reunion(teams):
    assert td.meeting_open('Comite Semanal') is None
    ventana(teams, MEETING, MEETING_TITLE, boton=True)
    assert td.meeting_open('') is None


# ── 4. Preguntar a UI Automation ─────────────────────────────────────────────

class _Uia:
    """Doble del cliente: ElementFromHandle(h).FindFirst encuentra el boton en las
    ventanas de 'con_boton'; en 'rota' falla."""
    def __init__(self, con_boton, rota=()):
        self.con_boton, self.rota, self.condiciones = con_boton, rota, []

    def CreatePropertyCondition(self, prop, value):
        self.condiciones.append((prop, value))
        return 'cond'

    def ElementFromHandle(self, hwnd):
        if hwnd in self.rota:
            raise OSError('ventana cerrada')
        uia = self
        return types.SimpleNamespace(
            FindFirst=lambda scope, cond: object() if hwnd in uia.con_boton and cond == 'cond' else None)


@pytest.fixture
def com(monkeypatch):
    llamadas = []
    fake = types.SimpleNamespace(
        COINIT_MULTITHREADED=0,
        CoInitializeEx=lambda flags: llamadas.append('init'),
        CoUninitialize=lambda: llamadas.append('uninit'))
    monkeypatch.setitem(sys.modules, 'pythoncom', fake)
    return llamadas


UIAC = types.SimpleNamespace(UIA_AutomationIdPropertyId=30011, TreeScope_Descendants=4)


def test_pregunta_por_el_automation_id_y_deja_com_como_estaba(com, monkeypatch):
    uia = _Uia(con_boton={2}, rota={3})
    monkeypatch.setattr(td, '_uia_client', lambda: (UIAC, uia))
    assert td._with_hangup_button([1, 2, 3]) == [2]
    assert uia.condiciones == [(30011, 'hangup-button')]
    assert com == ['init', 'uninit']


def test_si_el_hilo_ya_tiene_com_en_otro_modo_no_lo_deshace(com, monkeypatch):
    def otro_modo(flags):
        raise OSError('RPC_E_CHANGED_MODE')

    monkeypatch.setattr(sys.modules['pythoncom'], 'CoInitializeEx', otro_modo)
    monkeypatch.setattr(td, '_uia_client', lambda: (UIAC, _Uia(con_boton={1})))
    assert td._with_hangup_button([1]) == [1]
    assert com == []


def test_sin_cliente_de_ui_automation_es_none(com, caplog):
    """conftest deja _uia_client sin cliente."""
    assert td._with_hangup_button([1]) is None
    assert 'UI Automation no disponible' in caplog.text
    assert com == ['init', 'uninit']
    assert td._with_hangup_button([]) == [], "sin ventanas no hay nada que preguntar"
