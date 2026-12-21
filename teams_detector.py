import logging
import threading
import time
from typing import NamedTuple

import win_power
from config import TEAMS_POLL_INTERVAL, TEAMS_REQUIRED_CONFIRMATIONS

log = logging.getLogger(__name__)

_TEAMS_PROCESSES = {'ms-teams.exe', 'teams.exe', 'msteams.exe'}

# Teams classic keywords
CALL_TITLE_KEYWORDS = [
    'microsoft teams meeting', 'teams meeting',
    'in a call', 'en llamada', 'teams call', 'en curso',
]

# Pages that appear in Teams 2.0 title bar when NOT in a call
_TEAMS_GENERIC_PAGES = {
    'microsoft teams', 'teams', 'calendar', 'chat', 'activity',
    'calls', 'files', 'apps', 'help', '', 'copilot',
    # Teams app tabs that trigger false positives
    'amethyst', 'planner', 'tasks', 'viva', 'loop', 'whiteboard',
    'sharepoint', 'forms', 'power apps', 'power bi', 'stream',
    'wiki', 'notes', 'shifts', 'approvals', 'praise',
}


def _teams_pids() -> list[int]:
    try:
        import psutil
        return [p.pid for p in psutil.process_iter(['name'])
                if (p.info['name'] or '').lower() in _TEAMS_PROCESSES]
    except Exception:
        return []


def _title_kind(raw: str) -> tuple[str | None, str | None]:
    """('classic' | 'teams2' | None, nombre de la reunion o None) de un titulo de
    ventana de Teams. Las reglas, en un solo sitio: las usan la deteccion de la
    llamada y la busqueda de la ventana que se captura (find_meeting_window)."""
    if any(kw in raw.lower() for kw in CALL_TITLE_KEYWORDS):
        # Teams classic: keyword match — very reliable.
        # Guard: if the first pipe-segment is a generic page name
        # (e.g. "Chat | Teams meeting | ..."), the keyword comes from
        # a tab label, not a live call — no match, and no fall through to the
        # teams2 path either (as before).
        if '|' not in raw:
            return 'classic', None
        first = raw.split('|')[0].strip()
        if first.lower() in _TEAMS_GENERIC_PAGES:
            return None, None
        return 'classic', first
    # Teams 2.0: "<Meeting> | Microsoft Teams" (1 pipe, reuniones rápidas/personales)
    # o "<Meeting> | <Org> [| email] | Microsoft Teams" (2+ pipes, reuniones formales).
    # Propenso a falsos positivos con tabs de apps — el caller exige audio activo.
    if raw.endswith('Microsoft Teams') and '|' in raw:
        first = raw.split('|')[0].strip()
        if first.lower() not in _TEAMS_GENERIC_PAGES:
            return 'teams2', first
    return None, None


# storage._slugify corta el nombre de la grabacion a 60 caracteres: un nombre de
# ese largo puede ser solo el principio del titulo de la reunion.
_RECORDING_NAME_MAX = 60


def _bare(s: str) -> str:
    return ''.join(ch for ch in s.casefold() if ch.isalnum())


def _same_name(title: str, name: str) -> bool:
    """El titulo de una ventana y el nombre de una grabacion son la misma reunion,
    sin contar signos, espacios ni mayusculas: la grabacion pierde los signos del
    titulo ("Comite / Ventas Q4" se graba como Comite_Ventas_Q4). Si el nombre
    llego cortado, basta con que el titulo empiece igual."""
    t, n = _bare(title), _bare(name)
    if not n:
        return False
    return t.startswith(n) if len(name) >= _RECORDING_NAME_MAX else t == n


# El boton de salir de la reunion, visto por UI Automation: su AutomationId sale
# del id del HTML de Teams y no depende del idioma. Solo lo tiene la ventana de
# una reunion en curso; la principal (con un chat o el calendario) no (medido el
# 17 y el 30/11/2026 en el Teams nuevo, en castellano y en ingles, 70-600 ms por
# ventana), ni la que Teams deja abierta al salir. Mientras la reunion tiene un
# dialogo abierto ("Invitar a otros") el dialogo oculta el resto de la ventana y
# el boton no se ve.
HANGUP_AUTOMATION_ID = 'hangup-button'
# Ventanas con el boton que no son la vista de la reunion: la barra de compartir
# pantalla, de unos 60 px de alto mientras se presenta (Teams minimiza entonces
# la reunion). Por debajo de esta altura no se capturan.
_MIN_MEETING_HEIGHT = 200


class _Window(NamedTuple):
    hwnd: int
    title: str          # el titulo entero de la ventana
    iconic: bool
    width: int
    height: int

    @property
    def area(self) -> int:
        return self.width * self.height


def _teams_windows() -> list[_Window] | None:
    """Las ventanas visibles y con titulo de Teams, en orden Z (la primera es la de
    arriba). None sin pywin32."""
    pids = _teams_pids()
    if not pids:
        return []
    try:
        import win32gui
        import win32process
    except ImportError:
        return None
    found: list[_Window] = []

    def cb(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid not in pids:
                return
            title = win32gui.GetWindowText(hwnd) or ''
            if not title:
                return
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            found.append(_Window(hwnd, title, bool(win32gui.IsIconic(hwnd)),
                                 max(0, right - left), max(0, bottom - top)))
        except Exception:
            pass

    win32gui.EnumWindows(cb, None)
    return found


def _uia_client():
    """(modulo UIAutomationClient de comtypes, cliente IUIAutomation). Lanza si no
    se puede crear. Como teams_chat.send_recording_notice."""
    import comtypes.client
    comtypes.client.GetModule('UIAutomationCore.dll')
    from comtypes.gen import UIAutomationClient as uiac
    return uiac, comtypes.client.CreateObject(uiac.CUIAutomation, interface=uiac.IUIAutomation)


def _query_hangup(hwnds: list[int]) -> list[int] | None:
    # Aparte de _with_hangup_button para que el cliente COM se libere al volver,
    # antes de CoUninitialize.
    try:
        uiac, uia = _uia_client()
        cond = uia.CreatePropertyCondition(uiac.UIA_AutomationIdPropertyId, HANGUP_AUTOMATION_ID)
    except Exception as e:
        log.info(f"UI Automation no disponible ({e}): la ventana de la reunion se busca por su nombre")
        return None
    found = []
    for hwnd in hwnds:
        try:
            if uia.ElementFromHandle(hwnd).FindFirst(uiac.TreeScope_Descendants, cond):
                found.append(hwnd)
        except Exception:       # ventana cerrada a mitad, o Teams no responde
            pass
    return found


def _with_hangup_button(hwnds: list[int]) -> list[int] | None:
    """De esas ventanas, las que tienen el boton de salir de la reunion. None si UI
    Automation no esta disponible. Inicializa COM en el hilo que llama (la captura
    y el titulo van en hilos propios) y lo deja como estaba."""
    if not hwnds:
        return []
    initialized = False
    try:
        import pythoncom
        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
        initialized = True
    except Exception:           # sin pywin32, o el hilo ya tiene COM en otro modo: sirve
        pass
    try:
        return _query_hangup(hwnds)
    finally:
        if initialized:
            pythoncom.CoUninitialize()


def _is_main_window(title: str) -> bool:
    """La ventana principal de Teams: su titulo empieza por la pagina abierta
    ("Chat | ...", "Calendar | ...")."""
    return title.split('|')[0].strip().lower() in _TEAMS_GENERIC_PAGES


def _carries(window: _Window, name: str | None) -> bool:
    _kind, title = _title_kind(window.title)
    return bool(title and name) and _same_name(title, name)


def _pick(candidates: list[_Window], name: str | None) -> _Window | None:
    """De las ventanas con el boton de salir, la reunion: ni la principal de Teams
    ni una pequena (la barra de compartir); de las que quedan, la mas grande de las
    que llevan su nombre, o la mas grande. Ninguna si no queda ninguna."""
    pool = [w for w in candidates
            if not _is_main_window(w.title) and w.height >= _MIN_MEETING_HEIGHT]
    named = [w for w in pool if _carries(w, name)]
    return max(named or pool, key=lambda w: w.area, default=None)


def _meeting_window(name: str | None, explain: bool = False) -> tuple[str, _Window | None]:
    """('button', ventana) si una ventana de reunion tiene el boton de salir. Si
    no: con UI Automation, ('name', ventana) solo si una MINIMIZADA lleva el nombre
    (no se le pregunta, y la captura avisa de que esta minimizada); una visible sin
    el boton puede ser un chat con el mismo titulo. Sin UI Automation, la que
    lleva el nombre, como antes. Si no hay ninguna, ('missing', None) o ('no_uia',
    None). Con explain, el log dice que ventanas habia: el 30/11/2026 hicieron
    falta tres lecturas para saber por que fallaba."""
    windows = _teams_windows()
    if windows is None:
        return 'no_uia', None
    with_button = _with_hangup_button([w.hwnd for w in windows if not w.iconic])
    picked = _pick([w for w in windows if w.hwnd in (with_button or ())], name)
    if picked:
        return 'button', picked
    hit = next((w for w in windows
                if (with_button is None or w.iconic) and _carries(w, name)), None)
    if hit:
        return 'name', hit
    if explain and windows:
        seen = '; '.join(f"«{w.title}»{' minimizada' if w.iconic else ''}" for w in windows)
        log.info(f"Ventana de la reunion no encontrada: ninguna con el boton de salir "
                 f"ni con el nombre {name!r}. Ventanas de Teams: {seen}")
    return ('no_uia' if with_button is None else 'missing'), None


def find_meeting_window(name: str | None) -> int | None:
    """La ventana de la reunion que se graba, para capturarla: la que tiene el boton
    de salir, y si no, la que lleva su nombre con las reglas de _meeting_window.
    Nunca la de mas arriba: puede ser la ventana principal de Teams o un chat, que
    tienen titulos con la misma forma que una reunion. EL CASO (30/11/2026): el
    .title de una grabacion manual tenia el nombre de un chat, y las 17 capturas
    fallaron con la reunion visible."""
    if name is not None and not _bare(name):
        name = None
    how, window = _meeting_window(name, explain=True)
    if window:
        log.info(f"Ventana de la reunion: «{window.title}» (por el "
                 f"{'boton de salir' if how == 'button' else 'nombre'})")
    return window.hwnd if window else None


def meeting_window_name() -> tuple[str, str | None]:
    """El nombre de reunion que lleva en su titulo la ventana con el boton de
    salir: ('found', nombre o None), ('missing', None) si UI Automation funciona y
    ninguna ventana lo tiene, ('no_uia', None) si no se puede preguntar. El nombre
    puede ser uno pasajero ("Union a la reunion"): lo decide quien llama."""
    how, window = _meeting_window(None)
    if how == 'button':
        return 'found', _title_kind(window.title)[1]
    return how, None


def meeting_open(name: str) -> str | None:
    """Si la reunion `name` esta abierta en Teams: 'button' si la ventana con el
    boton de salir lleva su nombre; 'minimized' si ninguna de reunion lo tiene a la
    vista y una minimizada lleva el nombre (mientras se presenta, Teams minimiza la
    reunion y solo queda la barra de compartir; quien llama decide si le basta);
    None si no. Sin UI Automation no se afirma: una ventana visible con el nombre
    puede ser el chat de la reunion."""
    windows = _teams_windows()
    if not windows or not _bare(name or ''):
        return None
    with_button = _with_hangup_button([w.hwnd for w in windows if not w.iconic])
    if with_button is None:
        return None
    picked = _pick([w for w in windows if w.hwnd in with_button], name)
    if picked:
        return 'button' if _carries(picked, name) else None
    return 'minimized' if any(w.iconic and _carries(w, name) for w in windows) else None


# Mientras el usuario presenta, Teams pinta un borde alrededor de lo que comparte:
# una ventana suya sin titulo de esta clase, cuyo marco es el monitor compartido o
# el de la ventana compartida (medido el 30/11/2026 en el Teams nuevo). No esta
# documentada: si Teams la cambia, shared_area no ve nada y se captura la reunion.
_SHARE_BORDER_CLASS = 'ScreenBorderWindow'
_FRAME_TOLERANCE = 2


def _teams_family_pids() -> set[int]:
    """Los procesos de Teams, tambien ms-teams_modulehost.exe, que lleva las
    llamadas desde enero de 2026 (MC1189656)."""
    try:
        import psutil
        return {p.pid for p in psutil.process_iter(['name'])
                if (name := (p.info['name'] or '').lower()) in _TEAMS_PROCESSES or name.startswith('ms-teams')}
    except Exception:
        return set()


def _same_rect(a, b) -> bool:
    return all(abs(x - y) <= _FRAME_TOLERANCE for x, y in zip(a, b, strict=True))


_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x8


def _first_below(win32gui, win32process, screen_capture, order: list[int], pids: set[int]) -> int | None:
    """La primera ventana de verdad debajo del borde: se saltan las que no tienen
    titulo y las de Teams que no salen en las capturas (su barra, su vista
    compacta). Ninguna otra: si la compartida esta minimizada o no es la de justo
    debajo, buscar mas abajo daria otra con el mismo marco."""
    for hwnd in order:
        try:
            if not win32gui.GetWindowText(hwnd):
                continue
            if (win32process.GetWindowThreadProcessId(hwnd)[1] in pids
                    and screen_capture.excluded_from_capture(hwnd)):
                continue
        except Exception:
            continue
        return hwnd
    return None


def shared_area() -> tuple[str, int | None, tuple[int, int, int, int]] | None:
    """Lo que el usuario esta presentando en Teams, o None si no presenta (o no se
    sabe que): ('screen', None, rect) si comparte un monitor; ('window', hwnd,
    rect) si comparte una ventana. En pixeles reales. Cuando otro presenta no hay
    borde: la ventana de la reunion ya lo muestra.

    Pantalla si el borde va siempre encima (topmost). Si no, la ventana compartida
    es la de justo DEBAJO del borde en orden Z (_first_below), y tiene que tener
    su marco: Teams lo pone encima de ella. Por el marco solo no basta: dos
    ventanas maximizadas en un monitor tienen el mismo. EL CASO (30/11/2026):
    compartiendo el calendario de Teams, el marco tambien era el de Edge, que
    estaba detras, y se habria guardado Edge, que los asistentes no veian. Puede
    ser una ventana de Teams. Si no es ella, None: no se copia una zona a ciegas."""
    pids = _teams_family_pids()
    if not pids:
        return None
    try:
        import win32gui
        import win32process

        import screen_capture
    except ImportError:
        return None
    order: list[int] = []
    border: list[int] = []

    def cb(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return
            if (not border and win32gui.GetClassName(hwnd) == _SHARE_BORDER_CLASS
                    and win32process.GetWindowThreadProcessId(hwnd)[1] in pids):
                border.append(hwnd)
            elif border:
                order.append(hwnd)                  # las que estan debajo del borde
        except Exception:
            pass

    previous = screen_capture._thread_dpi_aware()
    try:
        win32gui.EnumWindows(cb, None)              # en orden Z: la primera es la de arriba
        if not border:
            return None
        rect = screen_capture.frame_rect(border[0])
        if not rect or rect[2] <= rect[0] or rect[3] <= rect[1]:
            return None
        # Compartiendo una pantalla, el borde va siempre encima de todo; con una
        # ventana, justo encima de ella (medido). Por el tamano no se sabe: una
        # ventana a pantalla completa (el modo diapositivas) mide lo que el monitor,
        # y copiar el monitor guardaria lo que se le ponga delante.
        if win32gui.GetWindowLong(border[0], _GWL_EXSTYLE) & _WS_EX_TOPMOST:
            return 'screen', None, rect
        shared = _first_below(win32gui, win32process, screen_capture, order, pids)
        if shared is not None and not win32gui.IsIconic(shared):
            frame = screen_capture.frame_rect(shared)
            if frame and _same_rect(rect, frame):
                return 'window', shared, rect
        log.info(f"Se presenta una ventana {rect}, pero la de debajo del borde no es ella: "
                 "no se sabe cual, y no se captura")
        return None
    finally:
        screen_capture._restore_dpi(previous)


def _check_window_titles(pids: list[int]) -> tuple[bool, bool, str | None, list[str]]:
    """Returns (classic_match, teams2_match, meeting_name, candidates).
    classic_match: keyword found ('in a call', etc.) — reliable alone.
    teams2_match: pipe-format title found — requires audio to avoid false
                  positives from Teams app tabs (Planner, Amethyst, etc.).
    candidates: todos los nombres con formato de reunión, en orden Z. El caller
                los necesita para descartar ventanas de reuniones ya terminadas
                que Teams deja abiertas y que dan nombre a la grabación
                equivocada."""
    try:
        import win32gui
        import win32process

        meeting_name = None
        classic_match = False
        teams2_match = False
        candidates: list[str] = []

        def cb(hwnd, _):
            nonlocal classic_match, teams2_match, meeting_name
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if pid not in pids:
                    return
                raw = win32gui.GetWindowText(hwnd)
                if not raw:
                    return
                kind, name = _title_kind(raw)
                if kind == 'classic':
                    classic_match = True
                    if name:
                        meeting_name = name
                        if name not in candidates:
                            candidates.append(name)
                elif kind == 'teams2':
                    teams2_match = True
                    if name not in candidates:
                        candidates.append(name)
                    if meeting_name is None:
                        meeting_name = name
            except Exception:
                pass

        win32gui.EnumWindows(cb, None)
        return classic_match, teams2_match, meeting_name, candidates
    except Exception:
        return False, False, None, []


def _check_audio_session(pids: list[int]) -> bool:
    """Detecta si Teams tiene sesión de audio activa (State=1)."""
    try:
        from pycaw.pycaw import AudioUtilities
        apids = _teams_audio_pids(pids)
        for s in AudioUtilities.GetAllSessions():
            if s.ProcessId and s.ProcessId in apids and s.State == 1:
                return True
        return False
    except Exception:
        return False


def _check_mic_session(pids: list[int]) -> bool:
    """Detecta si Teams está capturando micrófono activamente.
    Más fiable que la sesión de render para Teams 2.0 (WebRTC usa WASAPI para captura aunque no para playback)."""
    try:
        from pycaw.pycaw import (AudioUtilities, IAudioSessionManager2, AudioSession,
                                 IAudioSessionControl2)
        from comtypes import CLSCTX_ALL
        mic = AudioUtilities.GetMicrophone()
        interface = mic.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None)
        manager = interface.QueryInterface(IAudioSessionManager2)
        enumerator = manager.GetSessionEnumerator()
        apids = _teams_audio_pids(pids)
        for i in range(enumerator.GetCount()):
            try:
                # GetSession devuelve IAudioSessionControl; AudioSession necesita
                # IAudioSessionControl2 (GetProcessId). Sin el QueryInterface cada
                # sesion lanzaba AttributeError, el except la saltaba y la
                # deteccion de micro devolvia siempre False.
                ctl = enumerator.GetSession(i).QueryInterface(IAudioSessionControl2)
                s = AudioSession(ctl)
                if s.ProcessId and s.ProcessId in apids and s.State == 1:
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return False


_k32 = None
_ntdll = None


def _parent_pid(pid: int) -> int | None:
    """PID del proceso padre, consultando solo ese proceso.

    No psutil: Process.ppid() y children() en Windows recorren la tabla completa
    de procesos (_ppid_map). Un primer arreglo que listaba los hijos de Teams
    con psutil dos veces cada 3 s tumbo el daemon dos veces con un
    desbordamiento de pila dentro de ese escaneo.
    """
    import ctypes
    from ctypes import wintypes
    global _k32, _ntdll
    if _k32 is None:
        _k32 = ctypes.WinDLL('kernel32', use_last_error=True)
        _k32.OpenProcess.restype = wintypes.HANDLE
        _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        _k32.CloseHandle.argtypes = [wintypes.HANDLE]
        _ntdll = ctypes.WinDLL('ntdll')
        _ntdll.NtQueryInformationProcess.restype = ctypes.c_long
        _ntdll.NtQueryInformationProcess.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong)]

    class PBI(ctypes.Structure):          # PROCESS_BASIC_INFORMATION (64 bits)
        _fields_ = [('ExitStatus', ctypes.c_void_p), ('PebBaseAddress', ctypes.c_void_p),
                    ('AffinityMask', ctypes.c_void_p), ('BasePriority', ctypes.c_void_p),
                    ('UniqueProcessId', ctypes.c_void_p),
                    ('InheritedFromUniqueProcessId', ctypes.c_void_p)]

    h = _k32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        pbi = PBI()
        n = ctypes.c_ulong()
        if _ntdll.NtQueryInformationProcess(h, 0, ctypes.byref(pbi), ctypes.sizeof(pbi),
                                            ctypes.byref(n)) != 0:
            return None
        return pbi.InheritedFromUniqueProcessId or None
    finally:
        _k32.CloseHandle(h)


class _TeamsTree:
    """`pid in arbol` es True si pid es Teams o desciende de Teams.

    Teams 2.0 reproduce y captura el audio desde subprocesos msedgewebview2.exe
    hijos de ms-teams.exe. En vez de listar todos los descendientes (escaneo de
    la tabla de procesos), se sube por los padres del pid que interesa (pocas
    sesiones de audio, pocos niveles).
    """

    _MAX_DEPTH = 8

    def __init__(self, pids):
        self._teams = set(pids)
        self._memo: dict[int, bool] = {}

    def __contains__(self, pid) -> bool:
        if not pid:
            return False
        if pid in self._teams:
            return True
        if pid in self._memo:
            return self._memo[pid]
        found, cur, seen = False, pid, set()
        for _ in range(self._MAX_DEPTH):
            if not cur or cur in seen:
                break
            seen.add(cur)
            cur = _parent_pid(cur)
            if cur in self._teams:
                found = True
                break
        self._memo[pid] = found
        return found


def _teams_audio_pids(pids: list[int]) -> _TeamsTree:
    """Conjunto (perezoso) de PIDs que pueden tener la sesión de audio de Teams."""
    return _TeamsTree(pids)


def get_current_meeting_name() -> str | None:
    pids = _teams_pids()
    if not pids:
        return None
    _, _, name, _ = _check_window_titles(pids)
    return name


class TeamsCallDetector:
    def __init__(self, poll_interval=TEAMS_POLL_INTERVAL, required_confirmations=TEAMS_REQUIRED_CONFIRMATIONS):
        self._poll = poll_interval
        self._required          = required_confirmations              # polls para detectar inicio (2 = 6s)
        self._required_end      = max(required_confirmations * 5, 10)  # polls fin conservador (10 = 30s)
        self._required_end_fast = 5   # polls fin rápido cuando título es genérico (5 = 15s)
        # Polls con título de llamada pero sin audio NI micrófono antes de dejar
        # de creer al título (15 = 45s). Teams deja abiertas ventanas de
        # reuniones ya terminadas con el mismo formato de título, y sin este
        # límite una de ellas mantenía la grabación en marcha indefinidamente.
        self._required_end_silent = 15
        self._no_audio_streak = 0
        # Un título de reunión visto tantos polls seguidos SIN llamada es una
        # ventana que Teams dejó abierta de una reunión ya terminada (20 = 60s).
        # No debe dar nombre a la siguiente grabación. El margen deja fuera el
        # caso normal de abrir la reunión y unirse acto seguido.
        self._stale_title_polls = 20
        self._idle_title_counts: dict[str, int] = {}
        self._stale_titles: set[str] = set()
        self._stale_logged: set[str] = set()
        self._required_name_chg = max(required_confirmations * 5, 10)  # polls cambio de reunión (10 = 30s)
        self._in_call = False
        self._call_streak = 0
        self._call_streak_has_title = False  # True si algún poll del streak tuvo título
        self._no_call_streak = 0
        self._current_meeting_name: str | None = None
        self._name_change_candidate: str | None = None
        self._name_change_streak = 0
        self._title_went_generic = False  # título volvió a genérico mientras en llamada
        self._call_generation = 0
        self._call_declined = False
        self._declined_generation: int | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()

        self.on_call_started = None
        self.on_call_ended = None
        # Si está definido, se llama sin args y debe devolver bool.
        # Cuando devuelve True los cambios de nombre no disparan eventos (se absorben silenciosamente).
        self.is_active_recording = None

    @property
    def in_call(self) -> bool:
        return self._in_call

    @property
    def current_meeting_name(self) -> str | None:
        """El nombre de la reunion de la llamada en curso, ya sin titulos
        residuales de reuniones terminadas. None si no hay llamada."""
        return self._current_meeting_name if self._in_call else None

    @property
    def call_generation(self) -> int:
        return self._call_generation

    @property
    def call_declined(self) -> bool:
        if not self._call_declined:
            return False
        # Solo bloquea si seguimos en la misma llamada (generación) que fue rechazada
        return self._call_generation == self._declined_generation

    def set_declined(self):
        self._call_declined = True
        self._declined_generation = self._call_generation

    def start(self):
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name='TeamsDetector')
        self._thread.start()
        log.info("TeamsCallDetector iniciado")

    def stop(self):
        self._stop_event.set()


    def _loop(self):
        from prio import boost_current_thread
        boost_current_thread()   # detectar llamadas aunque el PC vaya cargado
        _com_initialized = False
        try:
            import pythoncom
            pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
            _com_initialized = True
        except Exception:
            pass

        try:
            while not self._stop_event.is_set():
                try:
                    pids = _teams_pids()
                    detected_name = None
                    # Sin Teams no hay ventanas. Sin esto, el contador de
                    # residuales leia la variable sin asignar (error cada poll)
                    # o la del ultimo poll con Teams (seguia contando titulos).
                    title_candidates = []
                    audio_active = False
                    title_active = False
                    if pids:
                        audio_active = _check_audio_session(pids)
                        (classic_match, teams2_match, detected_name,
                         title_candidates) = _check_window_titles(pids)
                        # Para INICIAR detección: teams2_match requiere mic activo para evitar
                        # falsos positivos de tabs de apps (Planner, Amethyst…).
                        # Para MANTENER una llamada ya detectada: no exigimos mic (pycaw puede
                        # perderlo momentáneamente con WebRTC) para evitar cortes falsos.
                        if self._in_call:
                            # El título mantiene la llamada viva, pero no para
                            # siempre: si no hay ni reproducción ni captura
                            # durante _required_end_silent polls, el título es de
                            # una ventana de reunión ya terminada y se ignora.
                            mic_active = _check_mic_session(pids)
                            if audio_active or mic_active:
                                self._no_audio_streak = 0
                            else:
                                self._no_audio_streak += 1
                                if self._no_audio_streak == self._required_end_silent:
                                    log.info(
                                        "Título de llamada sin audio ni micrófono durante "
                                        f"{int(self._required_end_silent * self._poll)}s: se ignora "
                                        "(ventana de una reunión ya terminada)"
                                    )
                            title_active = ((classic_match or teams2_match)
                                            and self._no_audio_streak < self._required_end_silent)
                        else:
                            self._no_audio_streak = 0
                            # 298b90a quito esta confirmacion con microfono, por
                            # considerar que el formato exacto del titulo ya basta.
                            # Se mantiene a proposito: una ventana que Teams deja
                            # abierta al colgar cumple ese formato exacto
                            # ("<Reunion> | <Persona> | Microsoft Teams") sin que haya
                            # ninguna llamada, y sin confirmacion arranca una grabacion
                            # de una reunion que no existe. Pasó de verdad: una call se
                            # guardo con el nombre de una reunion de dos horas antes.
                            # Tampoco sirve apoyarse en _stale_titles aqui: marcar un
                            # titulo como residual exige observarlo 20 polls, y la
                            # deteccion arranca en 2.
                            mic_active = _check_mic_session(pids) if teams2_match else False
                            title_active = classic_match or (teams2_match and (mic_active or audio_active))

                    # Para INICIAR: título O audio. Audio solo cubre llamadas 1:1 en
                    # Teams 2.0 donde el título siempre es genérico. Para evitar falsos
                    # positivos por notificaciones (< 18s) se exige 6 polls cuando es
                    # audio sin título, vs 2 polls cuando hay título confirmado.
                    # Para MANTENER: audio O título es suficiente.
                    #
                    # Cuando hay título en formato pipe (teams2_match), NO dejamos
                    # que audio solo arranque la detección: carpetas y canales de Teams
                    # cumplen el formato pipe Y pueden tener audio activo (notificaciones,
                    # vídeos en el canal). Solo el audio SIN título pipe cubre 1:1 calls.
                    if not self._in_call:
                        active = title_active or (audio_active and not teams2_match)
                    else:
                        active = title_active or audio_active

                    # Un título de reunión que sigue ahí sin ninguna señal de
                    # llamada es una ventana que Teams no cerró al colgar. Se
                    # cuentan los polls que lleva así; pasado el umbral deja de
                    # servir para nombrar grabaciones. Los contadores solo se
                    # tocan fuera de llamada, así que durante una reunión la
                    # lista de residuales queda congelada.
                    if not active and not self._in_call:
                        seen = set(title_candidates)
                        for known in list(self._idle_title_counts):
                            if known not in seen:
                                # DECAE, no se borra. Borrar de golpe hacia que un
                                # titulo que parpadea un solo poll perdiera los 20
                                # polls de evidencia y volviera a parecer nuevo
                                # durante 60s. En esa ventana basto con que sonara
                                # audio para grabar una reunion que no existia
                                # (22/09/2026, 10s de "Communities and storyline").
                                restante = self._idle_title_counts[known] - 1
                                if restante <= 0:
                                    del self._idle_title_counts[known]
                                else:
                                    self._idle_title_counts[known] = restante
                        for name in seen:
                            self._idle_title_counts[name] = self._idle_title_counts.get(name, 0) + 1
                    self._stale_titles = {
                        name for name, n in self._idle_title_counts.items()
                        if n >= self._stale_title_polls
                    }
                    # Olvidar el aviso de los títulos que ya no están, para que
                    # si el mismo nombre reaparece se vuelva a avisar una vez.
                    self._stale_logged &= self._stale_titles

                    # Mejor sin nombre que con el de otra reunión: el fichero de
                    # audio acababa llamándose como una reunión de horas antes.
                    titulo_residual = False
                    if detected_name and detected_name in self._stale_titles:
                        fresh = [c for c in title_candidates if c not in self._stale_titles]
                        if fresh:
                            detected_name = fresh[0]
                        else:
                            # Una vez por título, no en cada poll: una ventana de
                            # Teams abierta toda la tarde escribía una línea cada
                            # 3s (3,7 MB de log) y tapaba todo lo demás.
                            if detected_name not in self._stale_logged:
                                self._stale_logged.add(detected_name)
                                log.info(f"Ignorando título residual '{detected_name}' "
                                         "(ventana de una reunión ya terminada)")
                            detected_name = None
                            titulo_residual = True

                    # Detectar cuándo el título vuelve a ser genérico (señal fuerte de fin)
                    if self._in_call and not title_active:
                        self._title_went_generic = True

                    if active:
                        self._call_streak += 1
                        # Un titulo residual NO cuenta como titulo para acortar la
                        # confirmacion: con via rapida bastan 2 polls (6s) y una
                        # ventana que Teams dejo abierta arranca una grabacion en
                        # cuanto suena cualquier audio. Sin el, hacen falta 6 polls
                        # (18s), que un falso positivo no aguanta.
                        if title_active and not titulo_residual:
                            self._call_streak_has_title = True
                        self._no_call_streak = 0
                    else:
                        self._no_call_streak += 1
                        self._call_streak = 0
                        self._call_streak_has_title = False
                        detected_name = None

                    required_now = self._required if self._call_streak_has_title else self._required * 3
                    if not self._in_call and self._call_streak >= required_now:
                        self._call_generation += 1
                        self._in_call = True
                        # En llamada, la transcripcion de la reunion anterior no va por
                        # encima de Teams, se grabe esta o no (win_power).
                        win_power.set_in_call(True)
                        self._title_went_generic = False
                        self._call_streak_has_title = False
                        self._current_meeting_name = detected_name
                        log.info("Llamada Teams detectada")
                        if self.on_call_started:
                            threading.Thread(target=self.on_call_started, daemon=True,
                                             name='TeamsCallStarted').start()

                    elif (self._in_call and active
                          and detected_name and self._current_meeting_name
                          and detected_name != self._current_meeting_name):
                        # Nombre diferente — confirmar durante N polls antes de tratarlo como reunión nueva.
                        # Si el título ya fue genérico (llamada anterior terminó brevemente), confirmar
                        # más rápido: la reunión anterior terminó y empezó una nueva.
                        required_chg = (max(self._required, 2)
                                        if self._title_went_generic
                                        else self._required_name_chg)
                        if detected_name == self._name_change_candidate:
                            self._name_change_streak += 1
                        else:
                            self._name_change_candidate = detected_name
                            self._name_change_streak = 1
                        if self._name_change_streak >= required_chg:
                            recording_active = self.is_active_recording and self.is_active_recording()
                            if recording_active and not self._title_went_generic:
                                # Cambio de título dentro de la misma reunión (compartir pantalla, etc.)
                                log.info(f"Nombre actualizado (grabando): '{self._current_meeting_name}' → '{detected_name}'")
                            else:
                                log.info(f"Cambio de reunión confirmado: '{self._current_meeting_name}' → '{detected_name}'")
                                if self.on_call_ended:
                                    threading.Thread(target=self.on_call_ended, daemon=True,
                                                     name='TeamsCallEnded').start()
                                time.sleep(0.5)
                                if self.on_call_started:
                                    threading.Thread(target=self.on_call_started, daemon=True,
                                                     name='TeamsCallStarted').start()
                            self._current_meeting_name = detected_name
                            self._title_went_generic = False
                            self._name_change_candidate = None
                            self._name_change_streak = 0

                    else:
                        # Nombre estable — resetear cualquier candidato de cambio pendiente
                        self._name_change_candidate = None
                        self._name_change_streak = 0

                    # Fin rápido: título claramente genérico + sin audio por _required_end_fast polls (15s)
                    # Cubre el caso de colgar y llamar rápido a otra persona (el streak largo nunca llegaría).
                    fast_end = (self._title_went_generic and not audio_active
                                and self._no_call_streak >= self._required_end_fast)
                    slow_end = self._no_call_streak >= self._required_end

                    if self._in_call and (fast_end or slow_end):
                        self._in_call = False
                        win_power.set_in_call(False)
                        self._call_declined = False
                        self._declined_generation = None
                        self._title_went_generic = False
                        self._no_audio_streak = 0
                        self._current_meeting_name = None
                        self._name_change_candidate = None
                        self._name_change_streak = 0
                        # Reset stale-title tracking so the next call starts clean.
                        # Without this, titles from meetings seen before this call
                        # remain permanently blacklisted for the whole session.
                        self._idle_title_counts.clear()
                        self._stale_titles = set()
                        log.info(f"Llamada Teams finalizada ({'rapido' if fast_end else 'normal'})")
                        if self.on_call_ended:
                            threading.Thread(target=self.on_call_ended, daemon=True,
                                             name='TeamsCallEnded').start()

                except Exception as e:
                    log.warning(f"TeamsDetector error: {e}")

                self._stop_event.wait(self._poll)
        finally:
            if _com_initialized:
                try:
                    import pythoncom
                    pythoncom.CoUninitialize()
                except Exception:
                    pass
