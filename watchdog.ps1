# Noted Watchdog — reinicia el daemon si se cae

# ── Resolución robusta del directorio de instalación ─────────────────────────
# $PSScriptRoot es la variable más fiable (PowerShell 3+, establecida por el
# engine al cargar el archivo). Usamos varias fuentes en cascada para cubrir
# escenarios donde Task Scheduler no establece $MyInvocation correctamente.
$dir = $null
# Split-Path -Parent sobre una cadena vacia lanza error en PowerShell 5.1 y
# abortaba la construccion de la lista antes de probar ningun candidato (con lo
# que $dir quedaba nulo y el watchdog salia sin escribir en el log). Por eso cada
# fuente se convierte en candidato solo si no esta vacia.
$sources = @($PSCommandPath, $MyInvocation.MyCommand.Path, $MyInvocation.ScriptName)
$parents = foreach ($s in $sources) {
    if (-not [string]::IsNullOrWhiteSpace($s)) { Split-Path -Parent $s }
}
foreach ($candidate in @($PSScriptRoot) + @($parents)) {
    if (-not [string]::IsNullOrWhiteSpace($candidate) -and
        (Test-Path (Join-Path $candidate 'tr_env.ps1'))) {
        $dir = $candidate
        break
    }
}

# Último recurso: config guardada por tr_env.ps1 (Save-TRRoot)
if (-not $dir) {
    $savedCfg = Join-Path $env:LOCALAPPDATA 'Noted\install_path.txt'
    if (Test-Path $savedCfg) {
        $saved = (Get-Content $savedCfg -Raw -ErrorAction SilentlyContinue).Trim()
        if (-not [string]::IsNullOrWhiteSpace($saved) -and
            (Test-Path (Join-Path $saved 'tr_env.ps1'))) {
            $dir = $saved
        }
    }
}

# Exploración de ubicaciones conocidas
if (-not $dir) {
    foreach ($cand in @(
        (Join-Path $env:USERPROFILE 'Documents\Noted'),
        (Join-Path $env:USERPROFILE 'repos\noted'),
        (Join-Path $env:USERPROFILE 'source\repos\noted'),
        (Join-Path $env:USERPROFILE 'git\noted'),
        (Join-Path $env:USERPROFILE 'Noted')
    )) {
        if (Test-Path (Join-Path $cand 'tr_env.ps1')) {
            $dir = $cand
            break
        }
    }
}

$mainpy = Join-Path $dir "main.py"
$lockf  = Join-Path $dir ".lock"
$logf   = Join-Path $dir "noted.log"

# Log definido antes de cargar tr_env.ps1 para capturar cualquier fallo de arranque
function Log($msg) {
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    Add-Content -Path $logf -Value "$ts WATCHDOG: $msg" -Encoding UTF8
}

if (-not $dir) {
    # Sin $logf válido no podemos escribir en el log; escribir al menos al EventLog
    try {
        $src = 'Noted'
        if (-not [System.Diagnostics.EventLog]::SourceExists($src)) {
            [System.Diagnostics.EventLog]::CreateEventSource($src, 'Application')
        }
        [System.Diagnostics.EventLog]::WriteEntry($src,
            'Watchdog no pudo determinar el directorio de instalacion. Abortando.',
            [System.Diagnostics.EventLogEntryType]::Error)
    } catch {}
    exit 1
}

# El padre dice por donde arranco: wscript es el Explorador o el inicio de
# sesion; un powershell es Start-TRDaemon lanzandolo como hijo de quien reinicia.
$padre = Get-CimInstance Win32_Process -Filter "ProcessId=$PID" -ErrorAction SilentlyContinue
$padreNombre = if ($padre) { (Get-Process -Id $padre.ParentProcessId -ErrorAction SilentlyContinue).ProcessName }
Log "Watchdog iniciado (PID $PID, padre $($padre.ParentProcessId) $padreNombre) desde dir=$dir"

try {
    . (Join-Path $dir "tr_env.ps1")
} catch {
    Log "ERROR cargando tr_env.ps1: $_"
    exit 1
}

# Actualizar install_path.txt con la ruta correcta encontrada en este arranque.
# Evita que un install_path.txt obsoleto (p.ej. tras renombrar el directorio)
# rompa el fallback en el siguiente arranque sin $PSScriptRoot.
Save-TRRoot $dir

$pyEnv = Get-TRPython -Root $dir
if (-not $pyEnv) { Log "ERROR: no se encontro python"; exit 1 }

# Salir si ya hay otro watchdog corriendo para esta instalacion. Se queda el
# mas antiguo: si dos arrancan casi a la vez, cada uno ve al otro, y con "sal
# si hay otro" salian los dos. Pasa si Start-TRDaemon lanza el suyo justo
# cuando llega tarde el que le pidio al Explorador.
$todos = @(Get-TRWatchdogProcess -Root $dir)
$yo = $todos | Where-Object { $_.ProcessId -eq $PID } | Select-Object -First 1
$existing = @($todos | Where-Object {
    $_.ProcessId -ne $PID -and (-not $yo -or $_.CreationDate -lt $yo.CreationDate -or
        ($_.CreationDate -eq $yo.CreationDate -and $_.ProcessId -lt $PID))
})
if ($existing.Count -gt 0) {
    Log "Otro watchdog ya corre (PIDs: $($existing.ProcessId -join ', ')). Saliendo."
    exit 0
}

$python = $pyEnv.Pythonw
Log "Python: $python (origen: $($pyEnv.Source))"

# Segundos sin latido para dar el daemon por colgado (Wait-TRDaemon), y si se le
# mata o solo se apunta. Primero se observa (desde el 18/12/2026): con los datos
# de los paros reales se decide si matar, y con que umbral.
$hangSeconds = 60
if ($env:NOTED_HANG_SECONDS -match '^\d+$' -and [int]$env:NOTED_HANG_SECONDS -ge 15) {
    $hangSeconds = [int]$env:NOTED_HANG_SECONDS
}
$hangKill = $env:NOTED_HANG_KILL -eq '1'

while ($true) {
    # Limpiar lock huerfano
    if (Test-Path $lockf) {
        # Get-TRLivePid solo da por vivo un PID que sea Python: un PID muerto o
        # reciclado por otro programa (tras reiniciar el PC) no cuenta.
        $pid_in_lock = Get-TRLivePid $lockf
        $raw_lock = (Get-Content $lockf -ErrorAction SilentlyContinue)
        if ($raw_lock) {
            $alive = if ($pid_in_lock) { Get-Process -Id $pid_in_lock -ErrorAction SilentlyContinue }
            if (-not $alive) {
                Remove-Item $lockf -Force -ErrorAction SilentlyContinue
                Log "Lock huerfano o con PID reciclado eliminado (contenido: $raw_lock)"
            } else {
                Log "Lock valido — daemon PID $pid_in_lock ya corre. Watchdog en espera pasiva."
                # No lanzar otro daemon; esperar a que el existente muera.
                # WaitForExit() puede lanzar excepcion si el proceso no fue iniciado
                # por este watchdog (no tenemos el handle). Fallback: polling cada 5s.
                try {
                    $alive.WaitForExit()
                } catch {
                    Log "WaitForExit fallo (sin handle); usando polling cada 5s: $_"
                    while (Get-Process -Id $pid_in_lock -ErrorAction SilentlyContinue) {
                        Start-Sleep -Seconds 5
                    }
                }
                Log "Daemon PID $pid_in_lock termino (exit $($alive.ExitCode)). Reiniciando en 5s..."
                Start-Sleep -Seconds 5
                continue
            }
        }
    }

    $startTime = Get-Date
    Log "Iniciando daemon... (pythonw=$python)"
    $proc = Start-Process -FilePath $python `
        -ArgumentList "`"$mainpy`"" `
        -PassThru `
        -WorkingDirectory $dir
    if (-not $proc) {
        Log "ERROR: Start-Process no devolvio un objeto de proceso. Reintentando en 15s..."
        Start-Sleep -Seconds 15
        continue
    }
    Log "Daemon arrancado PID=$($proc.Id)"
    # Se espera a que termine, mirando su latido (Wait-TRDaemon).
    $fin = Wait-TRDaemon -Process $proc -Heartbeat (Join-Path $dir '.heartbeat') `
        -StartTime $startTime -HangSeconds $hangSeconds -Kill:$hangKill `
        -Report { param($msg) Log $msg }
    if ($fin.Result -eq 'hung') {
        Log "Daemon PID=$($proc.Id) colgado: sin latido desde hace $($fin.Age)s. Se ha matado."
    }
    $exitCode = $proc.ExitCode
    $elapsed  = [int]((Get-Date) - $startTime).TotalSeconds
    Log "Daemon PID=$($proc.Id) termino tras ${elapsed}s (exit $exitCode). Reiniciando en 5s..."
    Start-Sleep -Seconds 5
}
