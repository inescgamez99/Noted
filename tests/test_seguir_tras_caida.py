"""Seguir grabando tras una caida de Noted, si es la misma reunion (18/12/2026).

Ese dia Noted se cayo en plena llamada. Al volver recupero lo grabado, pero para
la llamada en curso salia el aviso de grabar, y sin respuesta en 30 s no se
graba (decision del 19/10/2026: con clientes hace falta su permiso).

LO QUE ESTOS TESTS PROTEGEN
1. Se sabe que Noted murio grabando: .recording_active con el PID de un proceso
   que ya no es un Python vivo.
2. La grabacion cortada es la escrita por ultima vez (por cualquiera de sus dos
   pistas), hace menos de 15 min, con nombre de reunion conocido y que no se
   hubiera parado ya: una parada que se cae mientras se guarda deja
   <stem>.stopped, y esa no se sigue.
3. Se busca al arrancar, por los .part, sin esperar a recuperarlos. Se ofrece
   seguir SOLO si su reunion esta abierta (la ventana con el boton de salir lleva
   su nombre, o esta minimizada porque se presenta). Solo decide la primera
   llamada que se avisa tras reiniciar: despues ya no se ofrece.
4. Al seguir, la parte recuperada y la nueva van a unas mismas minutas si aun se
   puede (recuperada, en la cola y sin minutas cerradas); si no, la nueva va
   aparte y nada se queda esperando.
5. main: el aviso de seguir, sin respuesta, sigue, pero solo si sigue la misma
   llamada; "No" no graba y vale para la llamada; sin cortada, el aviso de
   siempre (sin respuesta, no graba).
"""
import os
import threading
import time

import numpy as np
import pytest
import soundfile as sf

import audio_recorder
import inbox_watcher
import main
import popup
import storage
import teams_detector as td
import tray_app as ta
from audio_recorder import AudioRecorder
from config import SAMPLE_RATE

pytestmark = pytest.mark.unit

STEM = '2026-12-18_10-33_manual'


def _part(path, data):
    with sf.SoundFile(str(path), mode='w', samplerate=SAMPLE_RATE, channels=1,
                      format='WAV', subtype='FLOAT') as f:
        f.write(np.asarray(data, dtype=np.float32))


# ── 1. Murio grabando ────────────────────────────────────────────────────────

def test_sin_marca_o_con_la_del_propio_proceso_no_murio_grabando(tr_dirs):
    assert ta.TrayApp._died_recording() is False
    (tr_dirs / '.recording_active').write_text(str(os.getpid()), encoding='utf-8')
    assert ta.TrayApp._died_recording() is False


def test_con_la_marca_de_un_proceso_que_ya_no_existe_murio_grabando(tr_dirs):
    (tr_dirs / '.recording_active').write_text('99999999', encoding='utf-8')
    assert ta.TrayApp._died_recording() is True


# ── 2. La grabacion cortada ──────────────────────────────────────────────────

@pytest.fixture
def tras_caida(tray, tr_dirs, monkeypatch):
    tray._maybe_resume = False
    tray._resume = None
    tray._recovery_done = threading.Event()
    tray._recovery_done.set()
    tray._recovered_queued = frozenset({STEM})
    wav = ta.RECORDINGS_DIR / f'{STEM}.wav'
    wav.write_bytes(b'RIFF')
    (ta.RECORDINGS_DIR / f'{STEM}.title').write_text('Comite Semanal', encoding='utf-8')
    teams = {'abierta': 'button', 'preguntas': []}

    def abierta(name):
        teams['preguntas'].append(name)
        return teams['abierta']

    monkeypatch.setattr(td, 'meeting_open', abierta)
    return tray, wav, teams


def _cortada(tray, wav, hace=60):
    tray._resume = tray._cut_recording({wav.stem: time.time() - hace}, set())
    tray._maybe_resume = tray._resume is not None
    return tray._resume


def test_la_cortada_es_la_mas_reciente_con_nombre(tras_caida):
    tray, wav, _ = tras_caida
    ahora = time.time()
    cand = tray._cut_recording({'2026-12-18_09-00_Daily': ahora - 600, wav.stem: ahora - 60}, set())
    assert cand['wav'] == wav and cand['name'] == 'Comite Semanal'
    assert cand['deadline'] == pytest.approx(ahora - 60 + ta.RESUME_WINDOW_S)


@pytest.mark.parametrize('hace, titulo', [(ta.RESUME_WINDOW_S + 60, 'Comite Semanal'), (60, None)])
def test_ni_vieja_ni_sin_nombre(tras_caida, hace, titulo):
    """Sin nombre no se puede comprobar que sea la misma reunion."""
    tray, wav, _ = tras_caida
    if titulo is None:
        (ta.RECORDINGS_DIR / f'{STEM}.title').unlink()
    assert _cortada(tray, wav, hace) is None


def test_una_grabacion_ya_parada_no_se_sigue(tras_caida):
    """Parada a mano (o al colgar) y Noted cayendose mientras la guardaba: no
    estaba grabando, y seguirla grabaria contra lo que se decidio."""
    tray, wav, _ = tras_caida
    assert tray._cut_recording({wav.stem: time.time() - 60}, {wav.stem}) is None


def test_se_busca_al_arrancar_antes_de_recuperar_sus_part(tras_caida):
    """Al arrancar no hay que esperar a que se recupere el audio: la cortada se
    sabe por sus .part y su .title (el WAV aun no existe)."""
    tray, wav, _ = tras_caida
    wav.unlink()
    (ta.RECORDINGS_DIR / f'{STEM}.loop.part').write_bytes(b'x')
    cand = tray._find_cut_recording()
    assert cand and cand['wav'] == wav and cand['name'] == 'Comite Semanal'


def test_buscarla_nunca_tumba_el_arranque(tras_caida, monkeypatch):
    tray, _wav, _ = tras_caida

    def falla():
        raise OSError('disco')

    monkeypatch.setattr(ta.TrayApp, '_parts_before_recovery', staticmethod(falla))
    assert tray._find_cut_recording() is None


def test_antes_de_recuperar_cuenta_la_pista_mas_reciente_y_las_paradas(tras_caida):
    """Con el micro caido solo avanza la pista del sistema: la fecha del corte es
    la de la pista escrita por ultima vez."""
    d = ta.RECORDINGS_DIR
    mic, loop = d / f'{STEM}.mic.part', d / f'{STEM}.loop.part'
    mic.write_bytes(b'x')
    loop.write_bytes(b'x')
    os.utime(mic, (1000, 1000))
    os.utime(loop, (2000, 2000))
    (d / 'otra.mic.part').write_bytes(b'x')
    (d / 'otra.stopped').write_bytes(b'')
    (d / 'nada.part').write_bytes(b'x')                 # no es una pista
    mtimes, paradas = ta.TrayApp._parts_before_recovery()
    assert mtimes[STEM] == 2000
    assert set(mtimes) == {STEM, 'otra'} and paradas == {'otra'}


def test_al_recuperar_se_apunta_lo_que_va_a_la_cola_y_se_avisa(tras_caida, monkeypatch):
    tray, wav, _ = tras_caida
    tray._recovery_done = threading.Event()
    tray._recovered_queued = frozenset()
    tray._recorder = type('R', (), {'recover_orphan_parts': lambda self, d: [wav]})()
    monkeypatch.setattr(ta.time, 'sleep', lambda _s: None)
    tray._recover_pending()
    assert tray._recovery_done.is_set()
    assert tray._recovered_queued == {STEM}


def test_si_falla_la_recuperacion_tambien_se_avisa_que_termino(tras_caida, monkeypatch, caplog):
    """Si no, seguir esperaria RESUME_RECOVERY_WAIT_S en vano."""
    tray, _wav, _ = tras_caida
    tray._recovery_done = threading.Event()

    def falla(_d):
        raise OSError('disco')

    tray._recorder = type('R', (), {'recover_orphan_parts': lambda self, d: falla(d)})()
    monkeypatch.setattr(ta.time, 'sleep', lambda _s: None)
    tray._recover_pending()
    assert tray._recovery_done.is_set()
    assert 'No se pudieron recuperar' in caplog.text


# ── 2b. La marca de parada, en el grabador ───────────────────────────────────

def test_parar_deja_la_marca_y_guardar_la_quita(tr_dirs):
    d = tr_dirs / 'recordings'
    rec = AudioRecorder()
    out = d / f'{STEM}.wav'
    rec._recording, rec._output_path = True, out
    rec._tmp_mic, rec._tmp_loop = d / f'{STEM}.mic.part', None
    rec._close_inputs = lambda: None
    rec._mic_pad_to_now = lambda: None
    rec._detach_writers = lambda: []
    rec._process_and_save = lambda *a: None
    rec.stop()
    assert (d / f'{STEM}.stopped').exists()

    _part(d / f'{STEM}.mic.part', np.full(800, 0.3, dtype=np.float32))
    AudioRecorder._process_and_save(rec, d / f'{STEM}.mic.part', None, out, [])
    assert out.exists() and not (d / f'{STEM}.stopped').exists()


def test_si_el_guardado_falla_la_marca_se_queda_con_sus_part(tr_dirs):
    d = tr_dirs / 'recordings'
    mic, out = d / 'roto.mic.part', d / 'roto.wav'
    mic.write_bytes(b'esto no es un wav' * 400)
    (d / 'roto.stopped').write_bytes(b'')
    AudioRecorder()._process_and_save(mic, None, out, [])
    assert mic.exists() and (d / 'roto.stopped').exists()


def test_al_recuperar_una_parada_se_quita_su_marca(tr_dirs):
    d = tr_dirs / 'recordings'
    _part(d / f'{STEM}.mic.part', np.full(800, 0.3, dtype=np.float32))
    (d / f'{STEM}.stopped').write_bytes(b'')
    assert AudioRecorder().recover_orphan_parts(d) == [d / f'{STEM}.wav']
    assert not (d / f'{STEM}.stopped').exists()


# ── 3. Se ofrece solo si es la misma reunion, y solo la primera llamada ──────

def test_misma_reunion_se_ofrece_y_solo_la_primera_vez(tras_caida):
    tray, wav, teams = tras_caida
    _cortada(tray, wav)
    cand = tray.resume_candidate()
    assert cand and cand['name'] == 'Comite Semanal' and cand['wav'] == wav
    assert teams['preguntas'] == ['Comite Semanal']
    assert tray.resume_candidate() is cand, "mirar no la toma"
    assert tray.claim_resume(cand) is cand
    assert tray.claim_resume(cand) is None, "una sola vez"
    assert tray.resume_candidate() is None


def test_otra_reunion_no_se_ofrece(tras_caida):
    tray, wav, teams = tras_caida
    _cortada(tray, wav)
    teams['abierta'] = None
    assert tray.resume_candidate() is None


@pytest.mark.parametrize('llamada, se_ofrece', [
    (None, True), ('Barra de control de uso compartido', True), ('Comite Semanal', True),
    ('Daily', False)])
def test_minimizada_vale_salvo_que_la_llamada_sea_otra_reunion(tras_caida, llamada, se_ofrece):
    """Presentando, la reunion esta minimizada. Pero si el detector ve otra
    llamada con nombre propio, la minimizada puede ser la ventana que Teams deja
    al salir de la cortada, o su chat."""
    tray, wav, teams = tras_caida
    _cortada(tray, wav)
    teams['abierta'] = 'minimized'
    assert (tray.resume_candidate(llamada) is not None) is se_ofrece


def test_la_primera_llamada_decide_aunque_no_fuera_la_misma(tras_caida):
    """Un aviso normal (otra reunion) se la lleva: si luego se vuelve a una con el
    mismo nombre, puede ser otra sesion de una reunion que se repite."""
    tray, wav, teams = tras_caida
    _cortada(tray, wav)
    teams['abierta'] = None
    assert tray.claim_resume(tray.resume_candidate()) is None
    teams['abierta'] = 'button'
    assert tray.resume_candidate() is None


def test_si_el_aviso_se_reintenta_vuelve_a_ofrecerse(tras_caida):
    tray, wav, _ = tras_caida
    cand = _cortada(tray, wav)
    assert tray.claim_resume(tray.resume_candidate()) is cand
    tray.release_resume(cand)
    assert tray.resume_candidate() is cand


def test_pasado_el_plazo_no_se_ofrece(tras_caida):
    tray, wav, _ = tras_caida
    _cortada(tray, wav)['deadline'] = time.time() - 1
    assert tray.resume_candidate() is None


def test_si_no_murio_grabando_ni_se_pregunta_a_teams(tras_caida):
    tray, _wav, teams = tras_caida
    assert tray.resume_candidate() is None and teams['preguntas'] == []


# ── 4. Unir lo recuperado y lo nuevo ─────────────────────────────────────────

def test_al_seguir_lo_recuperado_y_lo_nuevo_van_a_unas_minutas(tras_caida):
    tray, wav, _ = tras_caida
    cand = _cortada(tray, wav)
    assert tray.join_resumed(cand) is True
    assert wav.stem in tray._session['transcripts'], "la parte recuperada abre la sesion"
    tray.request_continuation()
    nueva = ta.RECORDINGS_DIR / '2026-12-18_11-00_Comite_Semanal.wav'
    tray._register_part_recorded(nueva)
    assert tray._session['parts'] == [wav, nueva]


def test_si_ya_se_transcribio_no_se_vuelve_a_meter(tras_caida):
    tray, wav, _ = tras_caida
    cand = _cortada(tray, wav)
    tray._register_part_recorded(wav)
    sesion = tray._session
    assert tray.join_resumed(cand) is True
    assert tray._session is sesion and sesion['parts'] == [wav]


def test_si_sus_minutas_ya_se_cerraron_la_nueva_va_aparte(tras_caida):
    """Unirla a una sesion nueva la dejaria esperando una transcripcion que ya se
    hizo: sin minutas y con el pipeline ocupado para siempre."""
    tray, wav, _ = tras_caida
    cand = _cortada(tray, wav)
    tray._register_part_recorded(wav)
    tray._session['finalized'] = True
    sesion = tray._session
    assert tray.join_resumed(cand) is False
    assert tray._session is sesion


def test_si_ya_paso_a_procesadas_la_nueva_va_aparte(tras_caida):
    tray, wav, _ = tras_caida
    cand = _cortada(tray, wav)
    (ta.RECORDINGS_DIR / 'processed').mkdir(exist_ok=True)
    wav.rename(ta.RECORDINGS_DIR / 'processed' / wav.name)
    assert tray.join_resumed(cand) is False
    assert tray._session is None


def test_si_no_llego_a_la_cola_la_nueva_va_aparte(tras_caida):
    """No se va a transcribir (p. ej. unas minutas de otra reunion del mismo minuto
    hicieron que _recover_pending no la encolara): nadie llenaria su parte."""
    tray, wav, _ = tras_caida
    cand = _cortada(tray, wav)
    tray._recovered_queued = frozenset()
    assert tray.join_resumed(cand) is False
    assert tray._session is None


def test_si_la_recuperacion_no_termina_la_nueva_va_aparte(tras_caida, monkeypatch):
    tray, wav, _ = tras_caida
    cand = _cortada(tray, wav)
    tray._recovery_done = threading.Event()
    monkeypatch.setattr(ta, 'RESUME_RECOVERY_WAIT_S', 0.01)
    assert tray.join_resumed(cand) is False
    assert tray._session is None


# ── 4b. El aviso: sin respuesta, lo que se le diga ───────────────────────────

@pytest.mark.parametrize('timeout_yes, esperado', [(True, 'si'), (False, 'no')])
def test_sin_respuesta_el_aviso_hace_lo_que_se_le_diga(monkeypatch, timeout_yes, esperado):
    monkeypatch.setattr(popup, 'run_in_tk', lambda fn: fn())
    hecho = threading.Event()
    respuesta = []
    p = popup.RecordingPopup(on_yes=lambda: (respuesta.append('si'), hecho.set()),
                             on_no=lambda: (respuesta.append('no'), hecho.set()),
                             timeout=1, timeout_yes=timeout_yes)
    p._top = type('Top', (), {'destroy': lambda self: None, 'after': lambda self, *a: None})()
    p._remaining = 1
    p._tick()
    assert hecho.wait(5) and respuesta == [esperado]


# ── 5. main ──────────────────────────────────────────────────────────────────

class Grabador:
    def __init__(self):
        self.is_recording = False
        self.empezadas = []

    def arm_loopback(self):
        pass

    def disarm_loopback(self):
        pass

    def start(self, path):
        self.empezadas.append(path)
        self.is_recording = True
        return True


class Detector:
    def __init__(self):
        self.call_generation = 1
        self.call_declined = False
        self.in_call = True
        self.on_call_started = None
        self.on_call_ended = None
        self.is_active_recording = None

    def start(self):
        pass

    def set_declined(self):
        self.call_declined = True


class Bandeja:
    def __init__(self, cortada, se_une=True, la_toma=True, al_unir=None):
        self.cortada = cortada
        self.se_une = se_une
        self.la_toma = la_toma
        self.al_unir = al_unir
        self.llamadas = []

    def has_pending_session(self, _meeting):
        return False

    def resume_candidate(self, nombre=None):
        self.llamadas.append(('resume_candidate', (nombre,)))
        return self.cortada

    def claim_resume(self, cand):
        self.llamadas.append(('claim_resume', (cand,)))
        return cand if self.la_toma else None

    def join_resumed(self, cand):
        self.llamadas.append(('join_resumed', (cand,)))
        if self.al_unir:
            self.al_unir()
        return self.se_une

    def start(self):
        pass

    def __getattr__(self, nombre):
        return lambda *a, **_k: self.llamadas.append((nombre, a))


def _arrancar(monkeypatch, tmp_path, bandeja, declinada=False, grabando=False, aviso_falla=False,
              en_llamada=True, reintentos=0):
    grabador, detector = Grabador(), Detector()
    grabador.is_recording = grabando
    detector.call_declined = declinada
    detector.in_call = en_llamada
    avisos = []

    def aviso(**k):
        if aviso_falla:
            raise RuntimeError('sin Tk')
        return type('P', (), {'show': lambda self: avisos.append(k)})()

    monkeypatch.setattr(main, '_BS_LOG', tmp_path / 'startup.log')
    monkeypatch.setattr(main, '_check_single_instance', lambda: True)
    monkeypatch.setattr(main, '_start_cli_listener', lambda *_a: None)
    monkeypatch.setattr(main, '_POPUP_MAX_RETRIES', reintentos)
    monkeypatch.setattr(main, '_POPUP_RETRY_DELAY', 3600.0)
    monkeypatch.setattr(storage, 'ensure_directories', lambda: None)
    monkeypatch.setattr(storage, 'cleanup_old_recordings', lambda *_a, **_k: None)
    monkeypatch.setattr(storage, 'cleanup_old_minutes', lambda: None)
    monkeypatch.setattr(audio_recorder, 'AudioRecorder', lambda: grabador)
    monkeypatch.setattr(td, 'TeamsCallDetector', lambda: detector)
    monkeypatch.setattr(td, 'get_current_meeting_name', lambda: 'Comite Semanal')
    monkeypatch.setattr(ta, 'TrayApp', lambda _r, _d: bandeja)
    monkeypatch.setattr(inbox_watcher, 'InboxWatcher',
                        lambda **_k: type('W', (), {'start': lambda self: None})())
    monkeypatch.setattr(popup, 'RecordingPopup', aviso)
    main.main()
    assert detector.on_call_started is not None, 'main() no llego a conectar el detector'
    detector.on_call_started()
    return grabador, detector, avisos


CORTADA = {'wav': None, 'name': 'Comite Semanal Contoso Planificacion'}


def _nombres(bandeja):
    return [n for n, _a in bandeja.llamadas]


def test_main_ofrece_seguir_y_sin_respuesta_sigue_como_continuacion(monkeypatch, tmp_path):
    bandeja = Bandeja(CORTADA)
    grabador, _detector, avisos = _arrancar(monkeypatch, tmp_path, bandeja)
    assert len(avisos) == 1 and avisos[0]['timeout_yes'] is True
    assert '«Comite Semanal Contoso…»' in avisos[0]['subtitle'], "el nombre, recortado"
    assert grabador.empezadas == [], "aun no: espera la respuesta"
    avisos[0]['on_yes']()
    assert len(grabador.empezadas) == 1
    assert _nombres(bandeja).index('join_resumed') < _nombres(bandeja).index('request_continuation')


def test_main_si_ya_no_se_puede_unir_graba_aparte(monkeypatch, tmp_path):
    bandeja = Bandeja(CORTADA, se_une=False)
    grabador, _detector, avisos = _arrancar(monkeypatch, tmp_path, bandeja)
    avisos[0]['on_alt']()
    assert len(grabador.empezadas) == 1
    assert 'request_continuation' not in _nombres(bandeja)
    assert ('set_recording', (True, grabador.empezadas[0])) in bandeja.llamadas


def test_main_no_seguir_no_graba_y_vale_para_la_llamada(monkeypatch, tmp_path):
    bandeja = Bandeja(CORTADA)
    grabador, detector, avisos = _arrancar(monkeypatch, tmp_path, bandeja)
    avisos[0]['on_no']()
    assert grabador.empezadas == [] and detector.call_declined
    assert 'join_resumed' not in _nombres(bandeja)


def test_main_la_ofrece_aunque_antes_se_rechazara_grabar(monkeypatch, tmp_path):
    _grabador, _detector, avisos = _arrancar(monkeypatch, tmp_path, Bandeja(CORTADA), declinada=True)
    assert len(avisos) == 1 and avisos[0]['timeout_yes'] is True


@pytest.mark.parametrize('la_toma, cortada', [(True, None), (False, CORTADA)],
                         ids=['sin cortada', 'otro hilo la tomo'])
def test_main_sin_cortada_pregunta_como_siempre(monkeypatch, tmp_path, la_toma, cortada):
    bandeja = Bandeja(cortada, la_toma=la_toma)
    grabador, _detector, avisos = _arrancar(monkeypatch, tmp_path, bandeja)
    assert len(avisos) == 1 and not avisos[0].get('timeout_yes')
    assert grabador.empezadas == []
    assert _nombres(bandeja).count('claim_resume') == 1, "la primera llamada la olvida"


def test_main_si_ya_se_graba_la_cortada_se_olvida(monkeypatch, tmp_path):
    bandeja = Bandeja(CORTADA)
    _grabador, _detector, avisos = _arrancar(monkeypatch, tmp_path, bandeja, grabando=True)
    assert avisos == []
    assert ('claim_resume', (None,)) in bandeja.llamadas


def test_main_si_cuelga_durante_el_aviso_no_se_graba_nada(monkeypatch, tmp_path):
    """Sin respuesta sigue, pero no sin llamada: la grabacion no pararia nunca y
    la siguiente reunion se uniria a la cortada."""
    bandeja = Bandeja(CORTADA)
    grabador, detector, avisos = _arrancar(monkeypatch, tmp_path, bandeja)
    detector.in_call = False
    avisos[0]['on_yes']()
    assert grabador.empezadas == []
    assert 'join_resumed' not in _nombres(bandeja)


def test_main_si_cuelga_mientras_espera_a_lo_recuperado_no_se_graba(monkeypatch, tmp_path):
    estado = {}
    bandeja = Bandeja(CORTADA, al_unir=lambda: setattr(estado['detector'], 'in_call', False))
    grabador, detector, avisos = _arrancar(monkeypatch, tmp_path, bandeja)
    estado['detector'] = detector
    avisos[0]['on_yes']()
    assert grabador.empezadas == []


def test_main_le_pasa_el_nombre_de_la_llamada(monkeypatch, tmp_path):
    bandeja = Bandeja(CORTADA)
    _arrancar(monkeypatch, tmp_path, bandeja)
    assert ('resume_candidate', ('Comite Semanal',)) in bandeja.llamadas


def test_main_si_otra_llamada_empezo_durante_el_aviso_no_se_sigue(monkeypatch, tmp_path):
    bandeja = Bandeja(CORTADA)
    grabador, detector, avisos = _arrancar(monkeypatch, tmp_path, bandeja)
    detector.call_generation += 1
    avisos[0]['on_yes']()
    assert grabador.empezadas == []


def test_main_si_ya_no_hay_llamada_no_se_ofrece_seguir(monkeypatch, tmp_path):
    bandeja = Bandeja(CORTADA)
    _grabador, _detector, avisos = _arrancar(monkeypatch, tmp_path, bandeja, en_llamada=False)
    assert len(avisos) == 1 and not avisos[0].get('timeout_yes')


def test_main_si_el_aviso_falla_y_se_reintenta_la_cortada_vuelve_a_esperar(monkeypatch, tmp_path):
    bandeja = Bandeja(CORTADA)
    _arrancar(monkeypatch, tmp_path, bandeja, aviso_falla=True, reintentos=1)
    assert ('release_resume', (CORTADA,)) in bandeja.llamadas


def test_main_si_el_aviso_falla_sin_reintento_la_cortada_no_vuelve(monkeypatch, tmp_path):
    """Sin reintento, devolverla la dejaria para una llamada posterior."""
    bandeja = Bandeja(CORTADA)
    _arrancar(monkeypatch, tmp_path, bandeja, aviso_falla=True)
    assert 'release_resume' not in _nombres(bandeja)


def test_main_si_la_llamada_acaba_antes_del_reintento_no_se_ofrece_nada(monkeypatch, tmp_path):
    """El reintento del aviso, a los 5 s: si la llamada ya acabo, ni el aviso ni la
    cortada (que ya no seria de la primera llamada)."""
    programados = []

    class Temporizador:
        def __init__(self, _s, fn):
            self.fn = fn
            programados.append(self)
        daemon = True

        def start(self):
            pass

    monkeypatch.setattr(main.threading, 'Timer', Temporizador)
    bandeja = Bandeja(CORTADA)
    _grabador, detector, avisos = _arrancar(monkeypatch, tmp_path, bandeja, aviso_falla=True,
                                            reintentos=1)
    reintento = next(t for t in programados if t.fn.__name__ == '_retry')
    detector.in_call = False
    antes = _nombres(bandeja).count('resume_candidate')
    reintento.fn()
    assert _nombres(bandeja).count('resume_candidate') == antes, "no se vuelve a avisar"
    assert bandeja.llamadas[-1] == ('claim_resume', (None,)), "la cortada se olvida"

