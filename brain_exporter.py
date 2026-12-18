"""El "brain" compartido de un proyecto: una carpeta de SharePoint abierta como vault
de Obsidian, con una nota por reunion y por autor.

Se activa con `brain_dir` en el proyecto (projects.json). Cada reunion del proyecto
deja en `<brain_dir>/50 Registro/Reuniones/` un .md con una cabecera de propiedades de Obsidian
y las notas de la reunion tal como se ven en la pestana Notas.

Lo que NUNCA entra (la carpeta la ve todo el equipo del proyecto):
  - el transcript, ni el audio, ni las capturas: este modulo no los lee;
  - la seccion de acciones pendientes ni los bloques ~~~ para Claude Code;
  - el Meeting Coach y las notas adhesivas (viven en .stickies.json, no en las minutas).

Un fichero por autor y reunion (el nombre lleva a quien graba): dos companeros que
graben la misma reunion no se pisan. Fusionarlos es un paso posterior; `reunion_id`
queda en la cabecera para eso.
"""
import glob
import json
import logging
import re
from pathlib import Path

import atomic_io

log = logging.getLogger(__name__)

# Misma numeracion que el vault de Andrés (00 Inicio, 10 Proyectos, 20 Personas,
# 30 Organizaciones, 40 Herramientas, 50 Registro, 90 Archivo, _sistema): los
# pasos siguientes (personas, organizaciones, glosario, correos, chats de Teams)
# ya tienen su sitio y las notas de reuniones no habra que moverlas despues.
SUBFOLDER = '50 Registro/Reuniones'
_MAX_NAME = 120          # tope del nombre del fichero
_MAX_PATH = 235          # ruta completa: Windows corta en 260 y se deja margen al sincronizador
_FORBIDDEN = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_STEM = re.compile(r'(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})')
_ATTENDEES_HEAD = re.compile(r'^##\s+(Asistentes|Attendees|Assistents)\b', re.IGNORECASE)
_PARENS = re.compile(r'\([^)]*\)')


# ── Configuracion ────────────────────────────────────────────────────────────

def brain_dir_of(project: dict | None) -> Path | None:
    raw = ((project or {}).get('brain_dir') or '').strip()
    return Path(raw) if raw else None


def _author() -> str:
    import config
    return (config.ME_NAME or '').strip() or 'sin autor'


def _load_project(project_id: str) -> dict | None:
    import config
    try:
        data = json.loads((config.PROJECT_DIR / 'projects.json').read_text(encoding='utf-8'))
    except Exception:
        return None
    return next((p for p in data.get('projects', []) if p.get('id') == project_id), None)


# ── Nombre y cabecera ────────────────────────────────────────────────────────

def _title(minutes_path: Path, md_text: str) -> str:
    first = md_text.splitlines()[0] if md_text else ''
    if first.startswith('TITULO:'):
        title = first.removeprefix('TITULO:').strip()
        if title:
            return title
    m = re.match(r'\d{8}_\d{4}_(.+)', minutes_path.stem)
    return m.group(1).replace('_', ' ') if m else minutes_path.stem


def _clean(text: str) -> str:
    """Un trozo de nombre de fichero valido en SharePoint."""
    text = _FORBIDDEN.sub('', text)
    return re.sub(r'\s+', ' ', text).strip(' .')


def _prefix(stem: str) -> str:
    """'2026-12-18 1102': la fecha y hora de la reunion, que no cambian si se
    renombra, y por las que se encuentra una nota ya exportada."""
    m = _STEM.match(stem)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}{m.group(5)}" if m else _clean(stem)[:20]


def note_filename(stem: str, title: str, author: str, folder: Path | None = None) -> str:
    """'2026-12-18 1102 Titulo - Autor.md'. Con `folder`, el nombre se recorta para
    que la ruta entera no pase de _MAX_PATH: Windows sin rutas largas (el caso de
    esta maquina) corta en 260, y a un companero con otro usuario le puede faltar
    algo mas de ruta."""
    prefix = _prefix(stem)
    tail = f" - {_clean(author) or 'sin autor'}.md"
    limit = _MAX_NAME if folder is None else min(_MAX_NAME, _MAX_PATH - len(str(folder)) - 1)
    room = max(limit, 40) - len(prefix) - 1 - len(tail)
    name = _clean(title)[:max(room, 10)].rstrip(' .')
    return f"{prefix} {name}{tail}"


def _attendees(md_text: str) -> list[str]:
    """Los nombres de la seccion de asistentes. Best-effort: las minutas las escribe
    Claude en el idioma de la reunion y a veces mete frases en vez de nombres; esas
    se descartan. Sin seccion o sin nombres, lista vacia."""
    out: list[str] = []
    inside = False
    for line in md_text.splitlines():
        if line.startswith('## '):
            inside = bool(_ATTENDEES_HEAD.match(line))
            continue
        if not inside:
            continue
        m = re.match(r'\s*[-*]\s+(.*)', line)
        if not m:
            continue
        name = _PARENS.sub('', m.group(1))
        name = re.split(r'\s[-–—]\s', name)[0].strip(' .,;')
        if not name or ':' in name or len(name.split()) > 4 or len(name) > 40:
            continue
        if not name[0].isalpha() or name in out:
            continue
        out.append(name)
    return out[:40]


def _front(fields: dict) -> str:
    """Cabecera de propiedades de Obsidian. Cada valor se escribe como JSON, que es
    YAML valido: los dos puntos o las comillas de un titulo no la rompen."""
    lines = [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in fields.items()]
    return '---\n' + '\n'.join(lines) + '\n---\n'


def _render(minutes_path: Path, md_text: str, project: dict, author: str) -> str:
    from project_exporter import notes_markdown
    title = _title(minutes_path, md_text)
    m = _STEM.match(minutes_path.stem)
    fields = {
        'tipo': 'reunion',
        'titulo': title,
        'fecha': f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else '',
        'hora': f"{m.group(4)}:{m.group(5)}" if m else '',
        'proyecto': project.get('name') or project.get('id') or '',
        'autor': author,
        'asistentes': _attendees(md_text),
        'reunion_id': f"{m.group(1)}{m.group(2)}{m.group(3)}_{m.group(4)}{m.group(5)}" if m else '',
        'stem': minutes_path.stem,
    }
    return _front(fields) + '\n' + notes_markdown(md_text, title)


# ── Escribir y quitar ────────────────────────────────────────────────────────

def _own_notes(folder: Path, stem: str, author: str) -> list[Path]:
    """Las notas de esta reunion y de ESTE autor en el vault, tengan el nombre que
    tengan (el titulo pudo cambiar). Se reconocen por la cabecera, no por el nombre."""
    if not folder.is_dir():
        return []
    marks = (f"\nstem: {json.dumps(stem, ensure_ascii=False)}\n",
             f"\nautor: {json.dumps(author, ensure_ascii=False)}\n")
    found = []
    for f in folder.glob(f"{glob.escape(_prefix(stem))} *.md"):
        try:
            head = f.read_text(encoding='utf-8')[:2000]
        except OSError:
            continue
        if all(mark in head for mark in marks):
            found.append(f)
    return found


def _export(minutes_path: Path, project: dict, dry_run: bool = False) -> tuple[str, Path | None, int]:
    """('written' | 'unchanged' | 'skip:<motivo>', ruta de la nota, bytes de la nota).
    Con dry_run 'written' significa "se escribiria"; no toca nada."""
    vault = brain_dir_of(project)
    if vault is None:
        return 'skip:el proyecto no tiene brain_dir', None, 0
    if not vault.is_dir():
        # OneDrive sin montar o ruta mal: no se inventa una carpeta en otro sitio.
        log.warning(f"brain_exporter: la carpeta del vault no existe: {vault}")
        return 'skip:la carpeta del vault no existe', None, 0
    try:
        md_text = minutes_path.read_text(encoding='utf-8')
    except OSError:
        return 'skip:sin minutas', None, 0

    author = _author()
    folder = vault / SUBFOLDER
    target = folder / note_filename(minutes_path.stem, _title(minutes_path, md_text), author, folder)
    text = _render(minutes_path, md_text, project, author)

    stale = [f for f in _own_notes(folder, minutes_path.stem, author) if f != target]
    try:
        same = target.exists() and target.read_text(encoding='utf-8') == text
    except OSError:
        same = False
    size = len(text.encode('utf-8'))
    if dry_run:
        return ('unchanged' if same and not stale else 'written'), target, size

    if not same:
        folder.mkdir(parents=True, exist_ok=True)
        atomic_io.write_text_atomic(target, text)
    for f in stale:     # la reunion se renombro: la nota con el titulo viejo sobra
        try:
            f.unlink()
        except OSError as e:
            log.warning(f"brain_exporter: no se pudo quitar {f.name}: {e}")
    return ('unchanged' if same else 'written'), target, size


def export_to_brain(minutes_path: Path) -> bool:
    """Deja la nota de la reunion en el vault de su proyecto. True si la nota esta
    en el vault al terminar (escrita ahora o ya igual); False si no toca o no se puede."""
    from project_exporter import get_meeting_project
    project = get_meeting_project(minutes_path)    # descarta las suposiciones por titulo
    if not project or brain_dir_of(project) is None:
        return False
    status, _, _ = _export(minutes_path, project)
    return not status.startswith('skip')


def remove_from_brain(minutes_path: Path, project: dict | None) -> int:
    """Quita del vault de `project` la nota PROPIA de esta reunion. Se usa al
    reasignarla a otro proyecto y al eliminarla: una reunion borrada no puede
    quedarse en una carpeta que ve todo el equipo. Las de otros autores no se tocan."""
    vault = brain_dir_of(project)
    if vault is None:
        return 0
    removed = 0
    for f in _own_notes(vault / SUBFOLDER, minutes_path.stem, _author()):
        try:
            f.unlink()
            removed += 1
        except OSError as e:
            log.warning(f"brain_exporter: no se pudo quitar {f.name}: {e}")
    return removed


# ── Relleno de las reuniones anteriores ──────────────────────────────────────

def backfill(project_id: str, dry_run: bool = False) -> dict:
    """Exporta al vault todas las reuniones ya existentes de un proyecto.

    Idempotente: repetirlo no duplica nada y solo reescribe lo que cambio (tambien
    sirve para refrescar notas editadas despues). Con dry_run no escribe nada.
    """
    import config
    project = _load_project(project_id)
    report = {'project': project_id, 'dest': '', 'meetings': [], 'skipped': [],
              'written': 0, 'would_write': 0, 'unchanged': 0, 'bytes': 0, 'error': ''}
    if project is None:
        report['error'] = f"no existe el proyecto '{project_id}'"
        return report
    vault = brain_dir_of(project)
    if vault is None:
        report['error'] = f"el proyecto '{project_id}' no tiene brain_dir"
        return report
    if not vault.is_dir():
        report['error'] = f"la carpeta del vault no existe: {vault}"
        return report
    report['dest'] = str(vault / SUBFOLDER)

    for md in sorted(config.MINUTES_DIR.glob('*.md')):
        ap = md.parent / f"{md.stem}_actions.json"
        try:
            data = json.loads(ap.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if data.get('project_id') != project_id:
            continue
        if data.get('project_source') == 'title':
            report['skipped'].append({'stem': md.stem,
                                      'reason': 'proyecto adivinado por el titulo, sin confirmar'})
            continue
        status, target, size = _export(md, project, dry_run=dry_run)
        if status.startswith('skip'):
            report['skipped'].append({'stem': md.stem, 'reason': status[5:]})
            continue
        try:
            title = _title(md, md.read_text(encoding='utf-8'))
        except OSError:
            title = md.stem
        report['meetings'].append({'stem': md.stem, 'title': title,
                                   'file': target.name if target else '', 'status': status})
        report['bytes'] += size
        if status == 'written':
            report['would_write' if dry_run else 'written'] += 1
        else:
            report['unchanged'] += 1
    return report
