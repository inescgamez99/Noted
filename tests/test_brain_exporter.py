"""El vault compartido de un proyecto ("brain", Obsidian en una carpeta de SharePoint).

Cada reunion de un proyecto con `brain_dir` deja ahi UNA nota por autor: las
notas de la reunion (como se ven en la pestana Notas), nunca el transcript. La
carpeta la ven los companeros del proyecto, asi que un fallo aqui o escribe lo
que no debe (transcript, acciones, conversaciones privadas) o lo deja ahi cuando
la reunion se borra o cambia de proyecto.
"""
import json
import os

import pytest

import brain_exporter as be

pytestmark = pytest.mark.unit

STEM = '20261218_1102_IBP_Team_Year_End_Review'
FRASE_PRIVADA = 'esto solo se dijo en voz alta y no debe salir del transcript'

NOTAS = (
    'TITULO: Comite: Semanal "Q4"\n\n'
    '## Resumen Ejecutivo\n\nSe hablo del cierre.\n\n'
    '## Asistentes\n\n'
    '- Inés Campos Gamez (Accenture, recorded the meeting)\n'
    '- Nil Coll\n'
    '- Participantes identificables solo por contexto: el transcript no permite atribuir con certeza quien estuvo.\n\n'
    '## Acciones Pendientes\n\n| Accion | Quien |\n|---|---|\n| Revisar el deck | Ana |\n\n'
    '~~~instruction-for-claude\nactualizar el deck interno\n~~~\n\n'
    '## Notas Adicionales\n\nNada mas.\n'
)


@pytest.fixture
def vault(tr_dirs, monkeypatch):
    """Una reunion de un proyecto con vault, con su transcript al lado."""
    carpeta = tr_dirs / 'SharePoint' / '03. Knowledge Brain'
    carpeta.mkdir(parents=True)

    md = tr_dirs / 'minutes' / f'{STEM}.md'
    md.write_text(NOTAS, encoding='utf-8')
    (md.parent / f'{STEM}_transcript.txt').write_text(
        f'[00:07] [Inés]: {FRASE_PRIVADA}\n', encoding='utf-8')

    def configurar(autor='Inés', **extra):
        import config
        monkeypatch.setattr(config, 'ME_NAME', autor)
        proyecto = {'id': 'sandoz', 'name': 'Sandoz', 'brain_dir': str(carpeta)}
        proyecto.update(extra)
        (tr_dirs / 'projects.json').write_text(
            json.dumps({'projects': [proyecto]}), encoding='utf-8')
        (md.parent / f'{STEM}_actions.json').write_text(
            json.dumps({'project_id': 'sandoz', 'actions': []}), encoding='utf-8')
        return proyecto

    return {'md': md, 'carpeta': carpeta, 'configurar': configurar, 'root': tr_dirs}


def _notas_del_vault(carpeta):
    return sorted((carpeta / be.SUBFOLDER).glob('*.md')) if (carpeta / be.SUBFOLDER).exists() else []


def _cabecera(texto: str) -> dict:
    """La cabecera YAML; cada valor es JSON valido (que tambien es YAML valido)."""
    assert texto.startswith('---\n')
    cab, _, _ = texto[4:].partition('\n---\n')
    out = {}
    for linea in cab.splitlines():
        clave, _, valor = linea.partition(': ')
        out[clave] = json.loads(valor)
    return out


# ── Lo que se escribe ────────────────────────────────────────────────────

def test_escribe_una_nota_con_cabecera_valida(vault):
    vault['configurar']()
    assert be.export_to_brain(vault['md']) is True

    (nota,) = _notas_del_vault(vault['carpeta'])
    texto = nota.read_text(encoding='utf-8')
    cab = _cabecera(texto)
    assert cab['tipo'] == 'reunion'
    assert cab['titulo'] == 'Comite: Semanal "Q4"'
    assert cab['fecha'] == '2026-12-18' and cab['hora'] == '11:02'
    assert cab['proyecto'] == 'Sandoz' and cab['autor'] == 'Inés'
    assert cab['reunion_id'] == '20261218_1102' and cab['stem'] == STEM
    assert cab['asistentes'] == ['Inés Campos Gamez', 'Nil Coll']
    assert '# Comite: Semanal "Q4"' in texto and 'Se hablo del cierre.' in texto
    assert 'TITULO:' not in texto


def test_nunca_lleva_el_transcript_ni_las_acciones(vault):
    """Decision de Ines (18/12/2026): solo notas. Ni el transcript, ni las
    acciones pendientes, ni los bloques ~~~ para Claude Code."""
    vault['configurar']()
    be.export_to_brain(vault['md'])

    todo = '\n'.join(f.read_text(encoding='utf-8')
                     for f in vault['carpeta'].rglob('*') if f.is_file())
    assert FRASE_PRIVADA not in todo
    assert 'Acciones Pendientes' not in todo and 'Revisar el deck' not in todo
    assert '~~~' not in todo and 'actualizar el deck interno' not in todo
    assert not list(vault['carpeta'].rglob('*transcript*'))


def test_el_nombre_es_valido_en_sharepoint(vault):
    vault['configurar']()
    be.export_to_brain(vault['md'])
    (nota,) = _notas_del_vault(vault['carpeta'])
    assert nota.name == '2026-12-18 1102 Comite Semanal Q4 - Inés.md'
    assert not set('"*:<>?/\\|') & set(nota.name)


def test_un_titulo_muy_largo_se_recorta(vault):
    vault['md'].write_text('TITULO: ' + 'palabra ' * 60 + '\n\n## Resumen\n\nx\n', encoding='utf-8')
    vault['configurar']()
    be.export_to_brain(vault['md'])
    (nota,) = _notas_del_vault(vault['carpeta'])
    assert len(nota.name) <= 120 and nota.name.endswith(' - Inés.md')
    assert not nota.stem.endswith((' ', '.'))
    # Windows sin rutas largas corta en 260: la ruta ENTERA tiene que caber.
    assert len(str(nota)) <= 235


def test_el_nombre_se_acorta_mas_cuanto_mas_larga_es_la_carpeta():
    from pathlib import Path
    corta = be.note_filename('20261218_1102_X', 'palabra ' * 40, 'Inés', Path('a'))
    larga = be.note_filename('20261218_1102_X', 'palabra ' * 40, 'Inés', Path('b' * 150))
    assert len(larga) < len(corta)
    assert len('b' * 150) + 1 + len(larga) <= 235


# ── Un fichero por autor ─────────────────────────────────────────────────

def test_dos_autores_no_se_pisan(vault):
    vault['configurar'](autor='Inés')
    be.export_to_brain(vault['md'])
    vault['configurar'](autor='Nil')
    be.export_to_brain(vault['md'])
    nombres = [f.name for f in _notas_del_vault(vault['carpeta'])]
    assert nombres == ['2026-12-18 1102 Comite Semanal Q4 - Inés.md',
                       '2026-12-18 1102 Comite Semanal Q4 - Nil.md']


def test_exportar_dos_veces_no_duplica_ni_reescribe(vault):
    vault['configurar']()
    be.export_to_brain(vault['md'])
    (nota,) = _notas_del_vault(vault['carpeta'])
    os.utime(nota, (1_000_000_000, 1_000_000_000))

    assert be.export_to_brain(vault['md']) is True
    assert len(_notas_del_vault(vault['carpeta'])) == 1
    assert nota.stat().st_mtime == 1_000_000_000, "sin cambios no se toca (OneDrive sincroniza)"


def test_si_se_renombra_la_reunion_la_nota_vieja_no_se_queda(vault):
    vault['configurar']()
    be.export_to_brain(vault['md'])
    vault['md'].write_text(NOTAS.replace('Comite: Semanal "Q4"', 'Otro titulo'), encoding='utf-8')

    be.export_to_brain(vault['md'])

    assert [f.name for f in _notas_del_vault(vault['carpeta'])] == ['2026-12-18 1102 Otro titulo - Inés.md']


def test_el_renombrado_no_borra_la_nota_de_otro_autor(vault):
    vault['configurar'](autor='Nil')
    be.export_to_brain(vault['md'])
    vault['configurar'](autor='Inés')
    vault['md'].write_text(NOTAS.replace('Comite: Semanal "Q4"', 'Otro titulo'), encoding='utf-8')

    be.export_to_brain(vault['md'])

    assert sorted(f.name for f in _notas_del_vault(vault['carpeta'])) == [
        '2026-12-18 1102 Comite Semanal Q4 - Nil.md', '2026-12-18 1102 Otro titulo - Inés.md']


# ── Cuando NO escribe ────────────────────────────────────────────────────

def test_sin_brain_dir_no_hace_nada(vault):
    vault['configurar']()
    (vault['root'] / 'projects.json').write_text(
        json.dumps({'projects': [{'id': 'sandoz', 'name': 'Sandoz'}]}), encoding='utf-8')
    assert be.export_to_brain(vault['md']) is False
    assert not (vault['carpeta'] / be.SUBFOLDER).exists()


def test_sin_proyecto_no_hace_nada(vault):
    vault['configurar']()
    (vault['md'].parent / f'{STEM}_actions.json').write_text('{"project_id": "none"}', encoding='utf-8')
    assert be.export_to_brain(vault['md']) is False
    assert not (vault['carpeta'] / be.SUBFOLDER).exists()


def test_una_suposicion_por_el_titulo_no_se_comparte(vault):
    vault['configurar']()
    (vault['md'].parent / f'{STEM}_actions.json').write_text(
        '{"project_id": "sandoz", "project_source": "title"}', encoding='utf-8')
    assert be.export_to_brain(vault['md']) is False
    assert not (vault['carpeta'] / be.SUBFOLDER).exists()


def test_si_la_carpeta_del_vault_no_existe_no_se_crea(vault, tr_dirs):
    vault['configurar'](brain_dir=str(tr_dirs / 'OneDrive_sin_montar' / 'Brain'))
    assert be.export_to_brain(vault['md']) is False
    assert not (tr_dirs / 'OneDrive_sin_montar').exists()


def test_unas_minutas_ilegibles_no_rompen(vault):
    vault['configurar']()
    vault['md'].unlink()
    assert be.export_to_brain(vault['md']) is False


# ── Quitar la nota ───────────────────────────────────────────────────────

def test_remove_borra_solo_la_nota_propia(vault):
    proyecto = vault['configurar'](autor='Nil')
    be.export_to_brain(vault['md'])
    vault['configurar'](autor='Inés')
    be.export_to_brain(vault['md'])

    assert be.remove_from_brain(vault['md'], proyecto) == 1

    assert [f.name for f in _notas_del_vault(vault['carpeta'])] == [
        '2026-12-18 1102 Comite Semanal Q4 - Nil.md']


def test_remove_sin_nada_que_quitar_devuelve_cero(vault):
    proyecto = vault['configurar']()
    assert be.remove_from_brain(vault['md'], proyecto) == 0
    assert be.remove_from_brain(vault['md'], None) == 0
    assert be.remove_from_brain(vault['md'], {'id': 'x'}) == 0


def test_reasignar_a_otro_proyecto_quita_la_nota_del_vault(vault):
    import app_window as aw
    vault['configurar']()
    (vault['root'] / 'projects.json').write_text(json.dumps({'projects': [
        {'id': 'sandoz', 'name': 'Sandoz', 'brain_dir': str(vault['carpeta'])},
        {'id': 'gsk', 'name': 'GSK'}]}), encoding='utf-8')
    be.export_to_brain(vault['md'])
    assert _notas_del_vault(vault['carpeta'])

    api = object.__new__(aw.AppAPI)
    assert api.set_meeting_project(str(vault['md']), 'gsk') is True

    assert not _notas_del_vault(vault['carpeta'])


def test_eliminar_la_reunion_quita_la_nota_del_vault(vault):
    import app_window as aw
    vault['configurar']()
    be.export_to_brain(vault['md'])
    assert _notas_del_vault(vault['carpeta'])

    api = object.__new__(aw.AppAPI)
    assert api.delete_meeting(str(vault['md'])) is True

    assert not _notas_del_vault(vault['carpeta'])


# ── Relleno de las reuniones anteriores ──────────────────────────────────

def _otra_reunion(vault, stem, proyecto='sandoz', fuente=None):
    md = vault['md'].parent / f'{stem}.md'
    md.write_text('TITULO: ' + stem[14:].replace('_', ' ') + '\n\n## Resumen\n\nx\n', encoding='utf-8')
    datos = {'project_id': proyecto, 'actions': []}
    if fuente:
        datos['project_source'] = fuente
    (md.parent / f'{stem}_actions.json').write_text(json.dumps(datos), encoding='utf-8')
    return md


def test_backfill_en_seco_no_escribe_nada_y_cuenta(vault):
    vault['configurar']()
    _otra_reunion(vault, '20261110_0900_Otra_Reunion')
    _otra_reunion(vault, '20261111_0900_De_Otro_Proyecto', proyecto='gsk')
    _otra_reunion(vault, '20261112_0900_Adivinada', fuente='title')

    informe = be.backfill('sandoz', dry_run=True)

    assert not (vault['carpeta'] / be.SUBFOLDER).exists()
    assert sorted(m['stem'] for m in informe['meetings']) == ['20261110_0900_Otra_Reunion', STEM]
    assert informe['written'] == 0 and informe['would_write'] == 2
    assert [s['stem'] for s in informe['skipped']] == ['20261112_0900_Adivinada']


def test_backfill_real_escribe_y_repetirlo_no_cambia_nada(vault):
    vault['configurar']()
    _otra_reunion(vault, '20261110_0900_Otra_Reunion')

    primero = be.backfill('sandoz')
    assert primero['written'] == 2 and len(_notas_del_vault(vault['carpeta'])) == 2

    segundo = be.backfill('sandoz')
    assert segundo['written'] == 0 and segundo['unchanged'] == 2
    assert len(_notas_del_vault(vault['carpeta'])) == 2


# ── La configuracion sobrevive al panel ──────────────────────────────────

def test_brain_dir_sobrevive_a_guardar_el_proyecto_desde_el_panel(vault):
    """El panel carga el proyecto entero, lo modifica y lo guarda: una clave que
    no conoce (brain_dir) no se puede perder, o el vault dejaria de llenarse."""
    import app_window as aw
    vault['configurar']()
    api = object.__new__(aw.AppAPI)

    proyecto = next(p for p in api.get_projects() if p['id'] == 'sandoz')
    proyecto['name'] = 'Sandoz IBP'
    assert api.save_project(proyecto) is True

    guardado = json.loads((vault['root'] / 'projects.json').read_text(encoding='utf-8'))
    assert guardado['projects'][0]['brain_dir'] == str(vault['carpeta'])
