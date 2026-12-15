"""Modal de renombrar reunión (web/app.js).

REGRESION (20/10/2026): al pulsar "Guardar" el modal se cerraba pero el nombre
no cambiaba. confirmRenameModal() llamaba a closeRenameModal(), que pone
_renameCallback a null, y DESPUES comprobaba `if (_renameCallback)`: el callback
que invoca rename_meeting() no se ejecutaba nunca. El backend estaba bien
(tests/test_app_window_edits.py); el fallo era solo del front.

No hay framework de tests de JS en el repo: se ejecutan las funciones reales
extraídas de app.js con un DOM mínimo, y el test se salta si no hay Node.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

APP_JS = Path(__file__).resolve().parent.parent / 'web' / 'app.js'
NODE = shutil.which('node')

_HARNESS = r"""
const src = require('fs').readFileSync(process.argv[1], 'utf8');
const code = src.slice(src.indexOf('let _renameCallback = null;'),
                       src.indexOf('// ── Modal de confirmación genérico'));
const els = {
  'rename-modal-input': { value: '', select() {} },
  'rename-modal': { classList: { remove() {}, add() {} } },
};
const fn = new Function('document', 'setTimeout', code +
  '; return {openRenameModal, confirmRenameModal};')({ getElementById: id => els[id] }, () => {});
const scenario = process.argv[2];
let called = [];
fn.openRenameModal('Viejo', async (v) => { called.push(v); });
els['rename-modal-input'].value = scenario === 'vacio' ? '   ' : '  Nombre Nuevo ';
fn.confirmRenameModal().then(() => console.log(JSON.stringify(called)));
"""


def _run(scenario: str) -> str:
    r = subprocess.run([NODE, '-e', _HARNESS, str(APP_JS), scenario],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.mark.skipif(NODE is None, reason='Node no está instalado')
def test_guardar_ejecuta_el_callback_con_el_nombre_recortado():
    assert _run('normal') == '["Nombre Nuevo"]'


@pytest.mark.skipif(NODE is None, reason='Node no está instalado')
def test_un_nombre_vacio_no_ejecuta_el_callback():
    assert _run('vacio') == '[]'


# ── El menú de la izquierda sigue al título (20/11/2026) ─────────────────────
# REGRESION: al renombrar, el callback llamaba a renderSidebar() SIN lista, lanzaba
# un TypeError y el menú lateral se quedaba con el título viejo.

_HARNESS_SIDEBAR = r"""
const src = require('fs').readFileSync(process.argv[1], 'utf8');
const code = src.slice(src.indexOf('function _samePath'), src.indexOf('// ── Vistas'));
const title = { textContent: 'Viejo' };
const allMeetings = [{ path: 'C:/m/a.md', title: 'Viejo' }, { path: 'C:/m/b.md', title: 'Otra' }];
let pintado = null;
const renderSidebar = (lista) => { pintado = lista.map(m => m.title); };
// _rerenderSidebar (repinta respetando la busqueda) vive mas abajo en app.js.
const _rerenderSidebar = () => renderSidebar(allMeetings);
const fn = new Function('allMeetings', 'renderSidebar', '_rerenderSidebar', 'currentPath', 'document',
  code + '; return applyMeetingTitle;')(
  allMeetings, renderSidebar, _rerenderSidebar, 'c:/m/a.md', { getElementById: () => title });
fn('C:/m/a.md', 'Nuevo');
console.log(JSON.stringify({ pintado, detalle: title.textContent, lista: allMeetings[0].title }));
"""


@pytest.mark.skipif(NODE is None, reason='Node no está instalado')
def test_renombrar_repinta_el_menu_lateral_con_el_titulo_nuevo():
    r = subprocess.run([NODE, '-e', _HARNESS_SIDEBAR, str(APP_JS)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == '{"pintado":["Nuevo","Otra"],"detalle":"Nuevo","lista":"Nuevo"}'
