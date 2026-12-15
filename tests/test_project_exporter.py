"""Exportacion de la reunion a la carpeta del proyecto en disco.

Copia el transcript, el HTML de notas y el HTML de email a la carpeta que el
usuario configuro para ese proyecto. Las preferencias son POR PROYECTO, asi que
un fallo aqui escribe ficheros donde no toca, o deja de escribirlos sin avisar.

No se toca la rama PDF: lanza msedge.exe --headless y depende de rutas de
Program Files. Queda fuera a proposito (su default es False).
"""
import json

import pytest

import project_exporter as pe

pytestmark = pytest.mark.unit

STEM = '20260917_1616_Comite_Semanal'


@pytest.fixture(autouse=True)
def _blank_me_name(monkeypatch):
    """Aísla los tests de ME_NAME real del usuario: sin prefijo en el slug."""
    import config
    monkeypatch.setattr(config, 'ME_NAME', '', raising=False)


@pytest.fixture
def reunion(tr_dirs):
    """Una reunion con sus artefactos y un proyecto con carpeta configurada."""
    destino = tr_dirs / 'carpeta_del_proyecto'
    destino.mkdir()

    md = tr_dirs / 'minutes' / f'{STEM}.md'
    md.write_text('TITULO: Comite Semanal\n\n## Resumen\n\nSe hablo.\n', encoding='utf-8')
    md.with_suffix('.html').write_text('<html>notas</html>', encoding='utf-8')
    (md.parent / f'{STEM}_transcript.txt').write_text('texto transcrito',
                                                       encoding='utf-8')

    def configurar(**extra):
        proyecto = {'id': 'contoso', 'name': 'Contoso', 'directory': str(destino)}
        proyecto.update(extra)
        (tr_dirs / 'projects.json').write_text(
            json.dumps({'projects': [proyecto]}), encoding='utf-8')
        (md.parent / f'{STEM}_actions.json').write_text(
            json.dumps({'project_id': 'contoso', 'actions': []}), encoding='utf-8')

    return {'md': md, 'destino': destino, 'configurar': configurar}


# ── Localizar el proyecto de la reunion ──────────────────────────────────

def test_sin_actions_json_no_hay_proyecto(reunion):
    assert pe.get_meeting_project(reunion['md']) is None


def test_devuelve_el_proyecto_completo(reunion):
    reunion['configurar']()
    proyecto = pe.get_meeting_project(reunion['md'])
    assert proyecto['id'] == 'contoso'
    assert proyecto['directory'] == str(reunion['destino'])


@pytest.mark.parametrize('contenido', [
    '{roto',                                  # JSON corrupto
    '{"actions": []}',                        # sin project_id
    '{"project_id": "none"}',                 # desasignada
    '{"project_id": "inexistente"}',          # id que no esta en projects.json
])
def test_las_cuatro_rutas_a_none(reunion, tr_dirs, contenido):
    (tr_dirs / 'projects.json').write_text(
        json.dumps({'projects': [{'id': 'contoso', 'name': 'A'}]}), encoding='utf-8')
    (reunion['md'].parent / f'{STEM}_actions.json').write_text(contenido,
                                                                encoding='utf-8')
    assert pe.get_meeting_project(reunion['md']) is None


# ── Exportar ─────────────────────────────────────────────────────────────

def test_sin_proyecto_no_exporta(reunion):
    assert pe.export_to_project_folder(reunion['md']) is False


def test_sin_carpeta_configurada_no_exporta(reunion, tr_dirs):
    reunion['configurar'](directory='')
    assert pe.export_to_project_folder(reunion['md']) is False


def test_con_una_carpeta_en_blanco_no_exporta(reunion):
    reunion['configurar'](directory='   ')
    assert pe.export_to_project_folder(reunion['md']) is False


def test_si_la_carpeta_no_existe_no_se_crea(reunion, tr_dirs):
    """Crearla a ciegas dejaria carpetas sueltas por el disco si el usuario se
    equivoco al escribir la ruta."""
    inexistente = tr_dirs / 'no' / 'existe'
    reunion['configurar'](directory=str(inexistente))

    assert pe.export_to_project_folder(reunion['md']) is False
    assert not inexistente.exists()


def test_exporta_a_la_carpeta_que_guarda_la_ui(reunion):
    """La UI guarda la carpeta en 'output_dir', no en 'directory': hasta el
    10/12/2026 el exportador solo miraba 'directory' y nunca exportaba nada."""
    reunion['configurar'](directory=None, output_dir=str(reunion['destino']))

    assert pe.export_to_project_folder(reunion['md']) is True
    assert (reunion['destino'] / 'Noted' / f'{STEM}_transcript.txt').exists()


def test_se_exporta_a_output_dir_y_no_a_directory(reunion, tr_dirs):
    # (el otro test_output_dir_gana_a_directory, mas abajo, prueba project_folder)
    viejo = tr_dirs / 'carpeta_vieja'
    viejo.mkdir()
    reunion['configurar'](directory=str(viejo), output_dir=str(reunion['destino']))

    pe.export_to_project_folder(reunion['md'])

    assert (reunion['destino'] / 'Noted').exists()
    assert not (viejo / 'Noted').exists()


def test_exporta_las_tres_carpetas_por_defecto(reunion):
    """Los defaults son True para transcript, html y email; False para el PDF."""
    reunion['configurar']()

    assert pe.export_to_project_folder(reunion['md']) is True

    destino = reunion['destino']
    assert (destino / 'Noted' / f'{STEM}_transcript.txt').exists()
    assert (destino / 'Noted' / f'{STEM}.html').exists()
    assert (destino / 'Noted' / f'{STEM}_email.html').exists()


def test_el_transcript_se_lee_del_hermano_si_no_se_pasa(reunion):
    reunion['configurar']()
    pe.export_to_project_folder(reunion['md'])

    guardado = (reunion['destino'] / 'Noted' / f'{STEM}_transcript.txt')
    assert guardado.read_text(encoding='utf-8') == 'texto transcrito'


def test_el_transcript_pasado_por_argumento_gana(reunion):
    reunion['configurar']()
    pe.export_to_project_folder(reunion['md'], transcript_txt='texto de memoria')

    guardado = (reunion['destino'] / 'Noted' / f'{STEM}_transcript.txt')
    assert guardado.read_text(encoding='utf-8') == 'texto de memoria'


@pytest.mark.parametrize('flag, fichero', [
    ('export_save_transcript', f'{STEM}_transcript.txt'),
    ('export_save_html', f'{STEM}.html'),
    ('export_save_email', f'{STEM}_email.html'),
])
def test_desactivar_una_preferencia_no_crea_su_fichero(reunion, flag, fichero):
    """Son preferencias POR PROYECTO: un proyecto puede querer solo el email."""
    reunion['configurar'](**{flag: False})

    pe.export_to_project_folder(reunion['md'])

    assert not (reunion['destino'] / 'Noted' / fichero).exists()
    assert (reunion['destino'] / 'Noted').exists(), "las demas copias si salen"


def test_sin_ninguna_copia_no_se_crea_la_carpeta(reunion):
    reunion['configurar'](export_save_transcript=False, export_save_html=False,
                          export_save_email=False, export_save_pdf=False)

    assert pe.export_to_project_folder(reunion['md']) is False
    assert not (reunion['destino'] / 'Noted').exists()


def test_todo_va_a_una_sola_carpeta_sin_subcarpetas(reunion):
    reunion['configurar']()
    pe.export_to_project_folder(reunion['md'])

    hijos = list(reunion['destino'].iterdir())
    assert [h.name for h in hijos] == ['Noted']
    assert not [h for h in (reunion['destino'] / 'Noted').iterdir() if h.is_dir()]


def test_el_pdf_esta_desactivado_por_defecto(reunion):
    """Generar el PDF lanza msedge --headless: no debe pasar sin pedirlo."""
    reunion['configurar']()
    pe.export_to_project_folder(reunion['md'])
    assert not list(reunion['destino'].rglob('*.pdf'))


def test_el_markdown_esta_desactivado_por_defecto(reunion):
    """Un proyecto ya configurado no empieza a recibir una carpeta nueva sin pedirla."""
    reunion['configurar']()
    pe.export_to_project_folder(reunion['md'])
    assert not list(reunion['destino'].rglob('*.md'))


def test_el_markdown_lleva_las_minutas_sin_los_bloques_para_claude(reunion):
    reunion['md'].write_text(
        'TITULO: Comite\n\n## Resumen\n\nTexto.\n\n'
        '~~~instruction-for-claude\nactualizar el deck interno\n~~~\n\n## Cierre\n',
        encoding='utf-8')
    reunion['configurar'](export_save_md=True)

    pe.export_to_project_folder(reunion['md'])

    md = (reunion['destino'] / 'Noted' / f'{STEM}.md').read_text(encoding='utf-8')
    assert md.startswith('TITULO: Comite')
    assert '## Resumen' in md and '## Cierre' in md
    assert 'actualizar el deck interno' not in md
    assert '~~~' not in md


def test_con_solo_el_markdown_pedido_tambien_se_exporta(reunion):
    """Con el .md como unica copia pedida no se sale antes de tiempo (#58 salia
    si no habia transcript, html, email ni pdf)."""
    reunion['configurar'](export_save_md=True, export_save_transcript=False,
                          export_save_html=False, export_save_email=False)
    assert pe.export_to_project_folder(reunion['md']) is True
    assert (reunion['destino'] / 'Noted' / f'{STEM}.md').exists()


def test_reasignar_la_reunion_quita_tambien_su_markdown(reunion):
    reunion['configurar'](export_save_md=True)
    pe.export_to_project_folder(reunion['md'])
    copia = reunion['destino'] / 'Noted' / f'{STEM}.md'
    assert copia.exists()

    pe.remove_from_project_folder(reunion['md'], {'output_dir': str(reunion['destino'])})

    assert not copia.exists()


def test_un_html_de_notas_ausente_no_aborta_la_exportacion(reunion):
    """El resto de artefactos debe salir igual: media exportacion es mejor que
    ninguna."""
    reunion['configurar']()
    reunion['md'].with_suffix('.html').unlink()

    assert pe.export_to_project_folder(reunion['md']) is True
    assert (reunion['destino'] / 'Noted' / f'{STEM}_transcript.txt').exists()
    assert (reunion['destino'] / 'Noted' / f'{STEM}_email.html').exists()


# ── El HTML del email ────────────────────────────────────────────────────

def test_el_email_lleva_el_titulo_de_la_minuta(reunion):
    reunion['configurar']()
    pe.export_to_project_folder(reunion['md'])

    html = (reunion['destino'] / 'Noted' / f'{STEM}_email.html').read_text(
        encoding='utf-8')
    assert 'Comite Semanal' in html


def test_la_linea_TITULO_no_aparece_en_el_cuerpo_del_email(reunion):
    reunion['configurar']()
    pe.export_to_project_folder(reunion['md'])

    html = (reunion['destino'] / 'Noted' / f'{STEM}_email.html').read_text(
        encoding='utf-8')
    assert 'TITULO:' not in html


def test_los_bloques_de_acciones_para_claude_se_quitan_del_email(reunion):
    """Un email al cliente no debe llevar instrucciones tecnicas internas."""
    reunion['md'].write_text(
        'TITULO: Comite\n\n## Resumen\n\nTexto.\n\n'
        '~~~instruction-for-claude\nactualizar el deck interno\n~~~\n',
        encoding='utf-8')
    reunion['configurar']()

    pe.export_to_project_folder(reunion['md'])

    html = (reunion['destino'] / 'Noted' / f'{STEM}_email.html').read_text(
        encoding='utf-8')
    assert 'actualizar el deck interno' not in html


def test_la_fecha_del_email_sale_del_stem(reunion):
    reunion['configurar']()
    pe.export_to_project_folder(reunion['md'])

    html = (reunion['destino'] / 'Noted' / f'{STEM}_email.html').read_text(
        encoding='utf-8')
    assert '17/09/2026' in html


def test_un_stem_sin_fecha_no_rompe_el_email(reunion, tr_dirs):
    suelta = tr_dirs / 'minutes' / 'suelta.md'
    suelta.write_text('TITULO: Suelta\n\ncuerpo', encoding='utf-8')
    (tr_dirs / 'projects.json').write_text(json.dumps({'projects': [
        {'id': 'contoso', 'name': 'A', 'directory': str(reunion['destino'])}]}),
        encoding='utf-8')
    (tr_dirs / 'minutes' / 'suelta_actions.json').write_text(
        json.dumps({'project_id': 'contoso', 'actions': []}), encoding='utf-8')

    assert pe.export_to_project_folder(suelta) is True


# ── Conversion de markdown, con y sin la libreria ────────────────────────

def test_con_la_libreria_markdown_los_tags_llevan_estilos_inline():
    if not pe._HAS_MD:
        pytest.skip('la libreria markdown no esta instalada')

    html = pe._md_to_email_html('## Titulo\n\ntexto\n\n- uno\n')

    assert 'style=' in html
    assert '<h2 ' in html


def test_sin_la_libreria_el_fallback_sigue_produciendo_html(monkeypatch):
    """Degradacion elegante: markdown es opcional, y sin el el email no puede
    llegar en texto crudo."""
    monkeypatch.setattr(pe, '_HAS_MD', False)

    html = pe._md_to_email_html('## Titulo\n\n- uno\n- dos\n')

    assert '<h2' in html
    assert html.count('<li') == 2


def test_el_fallback_cierra_la_lista_al_llegar_una_linea_en_blanco(monkeypatch):
    monkeypatch.setattr(pe, '_HAS_MD', False)
    html = pe._md_to_email_html('- uno\n\nparrafo')
    assert html.count('<ul') == html.count('</ul>') == 1


def test_el_fallback_cierra_una_lista_que_acaba_el_texto(monkeypatch):
    """Sin ese cierre el HTML queda malformado y algunos clientes de correo se
    comen el resto del mensaje."""
    monkeypatch.setattr(pe, '_HAS_MD', False)
    html = pe._md_to_email_html('parrafo\n\n- uno\n- dos')
    assert html.count('<ul') == html.count('</ul>') == 1


# ── La carpeta como la guarda el panel (output_dir) ───────────────────────

def test_un_proyecto_creado_desde_el_panel_exporta(reunion):
    """El panel guarda la carpeta en 'output_dir' (app.js), no en 'directory'.
    Leyendo solo 'directory', esos proyectos no exportaban nunca."""
    reunion['configurar'](directory=None, output_dir=str(reunion['destino']))
    assert pe.export_to_project_folder(reunion['md']) is True
    assert list(reunion['destino'].rglob(f'{STEM}*'))


def test_output_dir_gana_a_directory(tmp_path):
    assert pe.project_folder({'output_dir': ' C:/nueva ', 'directory': 'C:/vieja'}) == 'C:/nueva'
    assert pe.project_folder({'directory': 'C:/vieja'}) == 'C:/vieja'
    assert pe.project_folder({'output_dir': '', 'directory': ''}) == ''
    assert pe.project_folder({}) == ''


def test_el_boton_exportar_del_panel_acepta_output_dir(reunion):
    import app_window as aw
    reunion['configurar'](directory=None, output_dir=str(reunion['destino']))
    api = object.__new__(aw.AppAPI)
    assert api.export_to_project(str(reunion['md'])) == ''


# ── PDF: la orden que recibe Edge (sin lanzarlo) ─────────────────────────

def test_el_pdf_se_pide_con_una_uri_valida_y_un_perfil_aparte(tmp_path, monkeypatch):
    """Con f'file:///{ruta}' una ruta con espacios o acentos no cargaba y el
    PDF no salia nunca; con el Edge del usuario abierto, chocaba con su perfil."""
    import os
    import subprocess
    carpeta = tmp_path / 'OneDrive - Accenture' / 'Reunión'
    carpeta.mkdir(parents=True)
    html = carpeta / 'notas.html'
    html.write_text('<html></html>', encoding='utf-8')
    pdf = carpeta / 'notas.pdf'
    ordenes = []

    def falso_run(cmd, **kw):
        ordenes.append(cmd)
        perfil = next(a.split('=', 1)[1] for a in cmd if a.startswith('--user-data-dir='))
        assert os.path.isdir(perfil), "el perfil existe mientras Edge imprime"
        pdf.write_bytes(b'%PDF')
    monkeypatch.setattr(subprocess, 'run', falso_run)

    pe._print_pdf('msedge.exe', html, pdf)

    cmd = ordenes[0]
    assert cmd[-1] == html.as_uri() and cmd[-1].startswith('file:///') and ' ' not in cmd[-1]
    assert f'--print-to-pdf={pdf}' in cmd
    perfil = next(a.split('=', 1)[1] for a in cmd if a.startswith('--user-data-dir='))
    assert not os.path.exists(perfil), "el perfil temporal se borra"


def test_con_el_pdf_activado_se_genera_en_su_carpeta(reunion, monkeypatch):
    llamadas = []
    monkeypatch.setattr(pe, '_print_pdf', lambda edge, src, dst: llamadas.append(dst) or dst.write_bytes(b'%PDF'))
    real_exists = pe.Path.exists
    monkeypatch.setattr(pe.Path, 'exists',
                        lambda self: True if 'msedge' in str(self) else real_exists(self))
    reunion['configurar'](export_save_pdf=True)
    assert pe.export_to_project_folder(reunion['md']) is True
    assert llamadas and llamadas[0].exists()


# ── Descargas en Markdown (notas y transcript) ───────────────────────────

MINUTA = ('TITULO: Comite\n'
          '**Fecha:** 2026-09-17 | **Inicio:** 16:14\n\n'
          '## Resumen\n\nTexto.\n\n'
          '## Acciones Pendientes\n\n| Accion | Quien |\n|---|---|\n| Revisar | Ana |\n\n'
          '~~~instruction-for-claude\nactualizar el deck interno\n~~~\n\n'
          '## Notas Adicionales\n\nNada mas.\n')


def test_las_notas_en_md_llevan_el_titulo_como_encabezado():
    md = pe.notes_markdown(MINUTA, 'Comite Semanal')
    assert md.startswith('# Comite Semanal\n\n**Fecha:**')
    assert 'TITULO:' not in md


def test_las_notas_en_md_son_las_de_la_pestana_sin_acciones():
    """La pestana Notas no muestra las acciones pendientes (estan en Acciones)."""
    md = pe.notes_markdown(MINUTA, 'Comite')
    assert '## Resumen' in md and '## Notas Adicionales' in md
    assert 'Acciones Pendientes' not in md
    assert '| Revisar | Ana |' not in md
    assert 'actualizar el deck interno' not in md


def test_el_transcript_en_md_separa_cada_intervencion():
    """Sin linea en blanco entre ellas, Markdown las junta en un solo parrafo."""
    md = pe.transcript_markdown(
        '[00:07] [Guille]: Buenos dias.\n[00:14] [Otros]: Hola.\n\n[00:20] sin etiqueta\n',
        'Onboarding', '2026-12-15 09:03')
    assert md == ('# Onboarding\n\n*2026-12-15 09:03*\n\n'
                  '**[00:07] Guille:** Buenos dias.\n\n'
                  '**[00:14] Otros:** Hola.\n\n'
                  '**[00:20]** sin etiqueta\n')


def test_una_linea_del_transcript_sin_hora_se_deja_tal_cual():
    md = pe.transcript_markdown('Nota suelta del usuario', '')
    assert md == 'Nota suelta del usuario\n'
