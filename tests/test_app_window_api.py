"""La API que el panel web llama por pywebview.

No se abre ninguna ventana: `import app_window` no toca pywebview (el import
de webview es perezoso) y la clase API se instancia con object.__new__.

Se cubre lo que tiene consecuencias sobre datos del usuario, no el pegamento
que solo lanza subprocess.Popen o dialogos nativos.
"""
import json

import pytest

import app_window as aw

pytestmark = pytest.mark.unit


@pytest.fixture
def api():
    return object.__new__(aw.AppAPI)


# ── Parseo del stem de la minuta ─────────────────────────────────────────

def test_parse_stem_extrae_titulo_fecha_y_hora():
    assert aw._parse_stem('20260917_1614_Comite_Semanal') == {
        'title': 'Comite Semanal', 'date': '2026-09-17', 'time': '16:14',
    }


def test_parse_stem_con_un_stem_no_conforme_usa_el_stem_como_titulo():
    assert aw._parse_stem('suelta') == {'title': 'suelta', 'date': '', 'time': ''}


def test_parse_stem_sin_titulo_cae_al_stem_completo():
    """'20260917_1614_' deja el slug vacio: la rama `title or stem`."""
    r = aw._parse_stem('20260917_1614_')
    assert r['title'] == '20260917_1614_'
    assert r['date'] == '2026-09-17'


# ── Clave de pin ─────────────────────────────────────────────────────────

def test_la_clave_de_pin_es_la_fecha_y_hora():
    """Asi renombrar la reunion NO pierde el pin: es la razon de ser de esta
    funcion."""
    assert aw._pin_key('20260917_1614_Nombre_Viejo') == '20260917_1614'
    assert aw._pin_key('20260917_1614_Nombre_Nuevo') == '20260917_1614'


def test_la_clave_de_pin_se_busca_en_cualquier_posicion():
    assert aw._pin_key('prefijo_20260917_1614_algo') == '20260917_1614'


def test_sin_fecha_la_clave_de_pin_es_el_stem_entero():
    assert aw._pin_key('sin_fecha') == 'sin_fecha'


def test_fijar_y_quitar_un_pin_devuelve_el_estado_nuevo(api, tr_dirs):
    ruta = str(aw.MINUTES_DIR / '20260917_1614_Comite.md')

    assert api.toggle_pin(ruta) is True
    assert api.toggle_pin(ruta) is False


def test_los_pins_se_guardan_ordenados(api, tr_dirs):
    """Fichero estable: dos ejecuciones con los mismos pins dan el mismo
    contenido, y el diff de git no cambia sin motivo."""
    for stem in ('20260917_1614_B', '20260101_0900_A'):
        api.toggle_pin(str(aw.MINUTES_DIR / f'{stem}.md'))

    guardados = json.loads((tr_dirs / 'pins.json').read_text(encoding='utf-8'))
    assert guardados == sorted(guardados)


def test_dos_toggles_dejan_el_fichero_como_estaba(api, tr_dirs):
    ruta = str(aw.MINUTES_DIR / '20260917_1614_Comite.md')
    api.toggle_pin(ruta)
    api.toggle_pin(ruta)
    assert json.loads((tr_dirs / 'pins.json').read_text(encoding='utf-8')) == []


def test_un_pins_json_corrupto_no_pierde_el_panel(api, tr_dirs):
    (tr_dirs / 'pins.json').write_text('{roto', encoding='utf-8')
    assert api._load_pins() == set()


# ── Limpieza de ejecuciones en memoria ───────────────────────────────────

def test_por_debajo_del_limite_no_se_borra_nada():
    d = {f'r{i}': {'done': True} for i in range(5)}
    aw._prune_runs(d)
    assert len(d) == 5


def test_por_encima_del_limite_se_borran_las_completadas():
    d = {f'r{i}': {'done': True} for i in range(aw._MAX_RUNS + 10)}
    aw._prune_runs(d)
    assert len(d) == aw._MAX_RUNS


def test_una_ejecucion_en_curso_nunca_se_borra():
    """Si se borrara, el panel perderia el progreso de algo que sigue
    corriendo y no habria forma de recuperarlo."""
    d = {f'r{i}': {'done': True} for i in range(aw._MAX_RUNS + 10)}
    d['en_curso'] = {'done': False}

    aw._prune_runs(d)

    assert 'en_curso' in d


# ── Titulo tomado del contenido ──────────────────────────────────────────

def test_el_titulo_se_lee_de_la_linea_TITULO(tr_dirs):
    md = aw.MINUTES_DIR / '20260917_1614_Nombre_De_Fichero.md'
    md.write_text('TITULO: Titulo De Dentro\n\ncuerpo', encoding='utf-8')

    assert aw.AppAPI._title_from_content(md) == 'Titulo De Dentro'


def test_solo_se_miran_las_primeras_lineas(tr_dirs):
    md = aw.MINUTES_DIR / 'x.md'
    md.write_text('a\nb\nc\nTITULO: Demasiado Abajo\n', encoding='utf-8')
    assert aw.AppAPI._title_from_content(md) == ''


def test_un_fichero_inexistente_devuelve_cadena_vacia(tr_dirs):
    assert aw.AppAPI._title_from_content(aw.MINUTES_DIR / 'no_existe.md') == ''


# ── Idioma de las notas ──────────────────────────────────────────────────

def test_detecta_espanol_por_las_palabras_de_las_minutas(tr_dirs):
    md = aw.MINUTES_DIR / 'x.md'
    md.write_text('## Resumen Ejecutivo\n\nAsistentes: varios.\n', encoding='utf-8')
    assert aw._detect_notes_language(md) == 'es'


def test_el_idioma_por_defecto_de_las_notas_es_espanol(tr_dirs):
    md = aw.MINUTES_DIR / 'x.md'
    md.write_text('something completely unrelated\n', encoding='utf-8')
    assert aw._detect_notes_language(md) == 'es'


def test_un_fichero_inexistente_tambien_cae_a_espanol(tr_dirs):
    assert aw._detect_notes_language(aw.MINUTES_DIR / 'no.md') == 'es'


# REGRESION (20/11/2026, Ricardo): con la sesion de Claude caducada quedaron minutas
# minimas (sin palabras clave); «Generar minutas completas» las miro, no encontro
# ninguna y las regenero en espanol aunque la reunion fue en ingles.
@pytest.mark.parametrize('carpeta', ['minutes', 'processed', 'recordings'])
def test_el_idioma_real_de_la_reunion_gana_al_texto_de_las_notas(tr_dirs, carpeta):
    md = aw.MINUTES_DIR / '20261120_0946_Reunion.md'
    md.write_text('## Resumen\n\nsin palabras clave\n', encoding='utf-8')
    destino = {'minutes': aw.MINUTES_DIR, 'recordings': aw.RECORDINGS_DIR,
               'processed': aw.RECORDINGS_DIR / 'processed'}[carpeta]
    destino.mkdir(exist_ok=True)
    (destino / '20261120_0946_Reunion_transcript.lang').write_text('en')
    assert aw._detect_notes_language(md) == 'en'


def test_el_idioma_se_encuentra_con_el_nombre_de_la_grabacion(tr_dirs):
    """La transcripcion nombra el .lang por la grabacion, no por las minutas: con el
    stem de las minutas no se encontraba nunca (0 de 39 minutas el 21/12/2026)."""
    md = aw.MINUTES_DIR / '20261120_0946_Comite_Semanal.md'
    md.write_text('## Resumen\n\nsin palabras clave\n', encoding='utf-8')
    processed = aw.RECORDINGS_DIR / 'processed'
    processed.mkdir(exist_ok=True)
    (processed / '2026-11-20_09-46_manual_transcript.lang').write_text('en')
    (processed / '2026-11-20_09-47_otra_transcript.lang').write_text('es')
    assert aw._detect_notes_language(md) == 'en'


def test_dos_grabaciones_del_mismo_minuto_en_idiomas_distintos_no_se_adivinan(tr_dirs):
    md = aw.MINUTES_DIR / '20261120_0946_Comite_Semanal.md'
    processed = aw.RECORDINGS_DIR / 'processed'
    processed.mkdir(exist_ok=True)
    (processed / '2026-11-20_09-46_manual_transcript.lang').write_text('en')
    (processed / '2026-11-20_09-46_manual__2_transcript.lang').write_text('es')
    assert aw._recorded_language(md) == ''


def test_un_idioma_sin_minutas_propias_cae_a_espanol(tr_dirs):
    md = aw.MINUTES_DIR / '20261120_0946_Reunion.md'
    md.write_text('## Meeting minutes\n\nAttendees: x\n', encoding='utf-8')
    (aw.MINUTES_DIR / '20261120_0946_Reunion_transcript.lang').write_text('ca')
    assert aw._detect_notes_language(md) == 'es'


# ── Ajustes: semantica de fusion ─────────────────────────────────────────

def test_sin_fichero_los_ajustes_traen_el_idioma_por_defecto(api, tr_dirs):
    assert api.get_settings() == {'language': 'es'}


def test_un_settings_corrupto_no_deja_el_panel_sin_ajustes(api, tr_dirs):
    (tr_dirs / 'settings.json').write_text('{roto', encoding='utf-8')
    assert api.get_settings() == {'language': 'es'}


def test_guardar_ajustes_FUSIONA_y_no_reemplaza(api, tr_dirs):
    """EL INVARIANTE MAS VALIOSO DEL MODULO. El panel manda solo la clave que
    se acaba de cambiar; si esto reemplazara, guardar el idioma borraria el
    modelo de Whisper, el directorio de salida y todo lo demas."""
    (tr_dirs / 'settings.json').write_text(json.dumps({
        'language': 'es', 'whisper_model': 'medium', 'output_dir': 'D:/salida',
    }), encoding='utf-8')

    assert api.save_settings({'language': 'en'}) is True

    guardados = json.loads((tr_dirs / 'settings.json').read_text(encoding='utf-8'))
    assert guardados['language'] == 'en'
    assert guardados['whisper_model'] == 'medium'
    assert guardados['output_dir'] == 'D:/salida'


def test_guardar_ajustes_sin_fichero_previo_lo_crea(api, tr_dirs):
    assert api.save_settings({'language': 'en'}) is True
    assert json.loads((tr_dirs / 'settings.json').read_text(encoding='utf-8')) == {
        'language': 'en'}


def test_los_ajustes_se_guardan_legibles(api, tr_dirs):
    """El usuario los edita a mano: indent y acentos sin escapar."""
    api.save_settings({'user_name': 'Felipe Antúnez'})
    crudo = (tr_dirs / 'settings.json').read_text(encoding='utf-8')
    assert 'Felipe Antúnez' in crudo
    assert '\n' in crudo


# ── Proyectos ────────────────────────────────────────────────────────────

def test_sin_projects_json_la_lista_esta_vacia(api, tr_dirs):
    assert api.get_projects() == []


def test_un_projects_json_corrupto_devuelve_lista_vacia(api, tr_dirs):
    (tr_dirs / 'projects.json').write_text('{roto', encoding='utf-8')
    assert api.get_projects() == []


@pytest.fixture
def sin_deteccion(monkeypatch):
    """Crear un proyecto dispara detect_projects_for_all, que lanza un hilo
    con el CLI de claude: en un test no debe ocurrir."""
    monkeypatch.setattr(aw.AppAPI, 'detect_projects_for_all', lambda self: None)


def test_crear_un_proyecto_genera_un_id_desde_el_nombre(api, tr_dirs, sin_deteccion):
    api.save_project({'name': 'Contoso Agentic AI'})
    assert [p['id'] for p in api.get_projects()] == ['contoso-agentic-ai']


def test_dos_proyectos_con_el_mismo_nombre_no_colisionan(api, tr_dirs, sin_deteccion):
    api.save_project({'name': 'Contoso'})
    api.save_project({'name': 'Contoso'})

    ids = [p['id'] for p in api.get_projects()]
    assert ids == ['contoso', 'contoso-2']


def test_guardar_con_un_id_existente_actualiza_en_vez_de_duplicar(api, tr_dirs,
                                                                  sin_deteccion):
    api.save_project({'name': 'Contoso'})
    api.save_project({'id': 'contoso', 'name': 'Contoso Fase 2'})

    proyectos = api.get_projects()
    assert len(proyectos) == 1
    assert proyectos[0]['name'] == 'Contoso Fase 2'


def test_borrar_un_proyecto_inexistente_no_toca_el_fichero(api, tr_dirs, sin_deteccion):
    api.save_project({'name': 'Contoso'})
    antes = (tr_dirs / 'projects.json').read_bytes()

    api.delete_project('no-existe')

    assert (tr_dirs / 'projects.json').read_bytes() == antes


# ── Navegacion pedida desde fuera ────────────────────────────────────────

def test_la_peticion_de_navegacion_se_consume_una_sola_vez(api, tr_dirs):
    """El daemon escribe el fichero para que el panel abra una reunion. Si no
    se consumiera, el panel volveria a saltar a esa reunion en cada refresco."""
    (tr_dirs / '.app_navigate.txt').write_text('  /ruta/a/minuta.md  ', encoding='utf-8')

    assert api.get_navigate_request() == '/ruta/a/minuta.md'
    assert api.get_navigate_request() == ''


def test_sin_peticion_de_navegacion_devuelve_cadena_vacia(api, tr_dirs):
    assert api.get_navigate_request() == ''


# ── Listado de reuniones ─────────────────────────────────────────────────

@pytest.fixture
def dos_reuniones(tr_dirs):
    a = aw.MINUTES_DIR / '20260917_1614_Nombre_Del_Fichero.md'
    a.write_text('TITULO: Titulo De Dentro\n\n## Resumen\n\ncuerpo', encoding='utf-8')
    b = aw.MINUTES_DIR / '20260101_0900_Sin_Titulo_Dentro.md'
    b.write_text('## Resumen\n\ncuerpo', encoding='utf-8')
    return a, b


def test_el_titulo_de_dentro_gana_al_del_nombre_de_fichero(api, dos_reuniones):
    """Renombrar una reunion desde el panel escribe TITULO: en el contenido y
    NO renombra el fichero (para no perder pins ni romper enlaces). Si el
    listado ignorara ese titulo, el panel seguiria mostrando el nombre viejo."""
    reuniones = {m['title'] for m in api.get_meetings()}
    assert 'Titulo De Dentro' in reuniones


def test_sin_titulo_dentro_se_usa_el_del_nombre_de_fichero(api, dos_reuniones):
    reuniones = {m['title'] for m in api.get_meetings()}
    assert 'Sin Titulo Dentro' in reuniones


def test_las_reuniones_vienen_de_mas_nueva_a_mas_vieja(api, dos_reuniones):
    import os
    import time
    a, b = dos_reuniones
    os.utime(b, (time.time() - 10_000,) * 2)

    titulos = [m['title'] for m in api.get_meetings()]
    assert titulos.index('Titulo De Dentro') < titulos.index('Sin Titulo Dentro')


def test_editar_una_reunion_no_la_cambia_de_sitio(api, dos_reuniones):
    """Renombrar reescribe el .md (mtime nuevo). El orden es el de la fecha y hora del
    nombre, no el de la ultima modificacion: si no, la editada saltaba al primer puesto."""
    import os
    import time
    a, b = dos_reuniones
    os.utime(a, (time.time() - 10_000,) * 2)
    os.utime(b, (time.time(),) * 2)

    titulos = [m['title'] for m in api.get_meetings()]
    assert titulos.index('Titulo De Dentro') < titulos.index('Sin Titulo Dentro')


def test_una_reunion_sin_acciones_se_marca_como_tal(api, dos_reuniones):
    for m in api.get_meetings():
        assert m['has_actions'] is False


def test_las_acciones_pendientes_se_cuentan(api, dos_reuniones):
    a, _ = dos_reuniones
    (a.parent / f'{a.stem}_actions.json').write_text(json.dumps({
        'project_id': 'none',
        'actions': [{'index': 0, 'executed': True}, {'index': 1}, {'index': 2}],
    }), encoding='utf-8')

    reunion = next(m for m in api.get_meetings() if m['title'] == 'Titulo De Dentro')

    assert reunion['has_actions'] is True
    assert reunion['pending_count'] == 2, "solo las no ejecutadas"


def test_sin_minutas_el_listado_esta_vacio(api, tr_dirs):
    assert api.get_meetings() == []


# ── Abrir una captura desde el transcript ────────────────────────────────────

def test_open_screenshot_abre_solo_capturas_junto_a_sus_minutas(api, tmp_path, monkeypatch):
    """El nombre sale del texto del transcript: no puede servir para abrir otra cosa."""
    abiertas = []
    monkeypatch.setattr(aw.semantic, 'open_file', lambda p: abiertas.append(p) or True)
    carpeta = tmp_path / 'minutes'
    carpeta.mkdir()
    md = carpeta / '20261117_1236_Daily.md'
    png = carpeta / '20261117_1236_Daily_screenshot_00-30.png'
    png.write_bytes(b'x')
    (tmp_path / 'fuera_screenshot_00-30.png').write_bytes(b'x')
    (carpeta / '20261117_1236_Daily_screenshot_00-31.exe').write_bytes(b'x')

    assert api.open_screenshot(str(md), png.name) is True
    for nombre in ['..\\fuera_screenshot_00-30.png', '../fuera_screenshot_00-30.png',
                   f'C:\\{png.name}', '20261117_1236_Daily.md', '20261117_1236_Daily_screenshot_00-31.exe',
                   '20261117_1236_Daily_screenshot_09-09.png', '', None]:
        assert api.open_screenshot(str(md), nombre) is False, nombre
    assert abiertas == [str(png)]


def test_cambiar_el_proyecto_se_ve_aunque_el_md_no_cambie(api, dos_reuniones):
    """El proyecto vive en el _actions.json. Si la cache solo mirara la fecha del
    .md, tras cambiar el proyecto el panel seguiria mostrando el viejo."""
    import os
    import time
    a, _ = dos_reuniones
    acciones = a.parent / f'{a.stem}_actions.json'
    acciones.write_text(json.dumps({'project_id': 'gtm', 'actions': []}), encoding='utf-8')
    assert next(m for m in api.get_meetings() if m['title'] == 'Titulo De Dentro')['project_id'] == 'gtm'

    acciones.write_text(json.dumps({'project_id': 'gsk', 'actions': []}), encoding='utf-8')
    os.utime(acciones, (time.time() + 5,) * 2)      # mtime distinto aunque el FS sea grueso
    assert next(m for m in api.get_meetings() if m['title'] == 'Titulo De Dentro')['project_id'] == 'gsk'


# ── Descargar notas y transcript (el dialogo "Guardar como" se sustituye) ──

def _reunion(tmp_path):
    md = tmp_path / '20261215_0903_Onboarding_Core.md'
    md.write_text('TITULO: Onboarding Core\n\n## Resumen\n\nTexto.\n\n'
                  '## Acciones Pendientes\n\n| Revisar | Ana |\n', encoding='utf-8')
    (tmp_path / f'{md.stem}_transcript.txt').write_text(
        '[00:07] [Guille]: Hola.\n[00:14] [Otros]: Buenas.\n', encoding='utf-8')
    return md


def test_descargar_las_notas_en_md(api, tmp_path, monkeypatch):
    md = _reunion(tmp_path)
    destino = tmp_path / 'salida' / 'notas.md'
    destino.parent.mkdir()
    pedido = {}
    monkeypatch.setattr(aw, '_ask_save_path',
                        lambda nombre, tipos: pedido.update(nombre=nombre) or destino)

    assert api.export_notes_md(str(md)) == 'ok'
    assert pedido['nombre'] == f'{md.stem}.md'
    texto = destino.read_text(encoding='utf-8')
    assert texto.startswith('# Onboarding Core\n')
    assert 'Revisar' not in texto


def test_cancelar_la_descarga_de_las_notas_no_escribe_nada(api, tmp_path, monkeypatch):
    md = _reunion(tmp_path)
    monkeypatch.setattr(aw, '_ask_save_path', lambda *a: None)
    antes = set(tmp_path.iterdir())

    assert api.export_notes_md(str(md)) == 'cancelled'
    assert set(tmp_path.iterdir()) == antes


def test_el_transcript_se_propone_en_md_y_sale_formateado(api, tmp_path, monkeypatch):
    md = _reunion(tmp_path)
    destino = tmp_path / 'transcript.md'
    pedido = {}
    monkeypatch.setattr(aw, '_ask_save_path',
                        lambda nombre, tipos: pedido.update(nombre=nombre, tipos=tipos) or destino)

    assert api.export_transcript_file(str(md)) == 'ok'
    assert pedido['nombre'] == f'{md.stem}_transcript.md'
    assert pedido['tipos'][0].startswith('Markdown')
    texto = destino.read_text(encoding='utf-8')
    assert texto.startswith('# Onboarding Core\n\n*2026-12-15 09:03*\n')
    assert '**[00:07] Guille:** Hola.\n\n**[00:14] Otros:** Buenas.' in texto


def test_el_transcript_en_txt_se_guarda_tal_cual(api, tmp_path, monkeypatch):
    md = _reunion(tmp_path)
    destino = tmp_path / 'transcript.txt'
    monkeypatch.setattr(aw, '_ask_save_path', lambda *a: destino)

    assert api.export_transcript_file(str(md)) == 'ok'
    assert destino.read_text(encoding='utf-8') == '[00:07] [Guille]: Hola.\n[00:14] [Otros]: Buenas.\n'
