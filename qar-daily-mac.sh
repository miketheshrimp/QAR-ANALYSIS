#!/bin/bash
# qar-daily-mac.sh - daily 11:55 LaunchAgent: run QAR extraction in Win11.
# Starts VM if stopped (and stops it after, unless TRAINGO/JD is running).
# If VM was already running, leaves it running.

PRLCTL=/usr/local/bin/prlctl
PRLEXEC=/usr/local/bin/prlexec
VM_NAME="Windows 11"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*"; }

STATUS=$("$PRLCTL" list 2>/dev/null | grep -F "$VM_NAME" | awk '{print $2}')
STARTED_BY_US=0
if [ "$STATUS" != "running" ]; then
  log "VM status '${STATUS:-unknown}', starting..."
  "$PRLCTL" start "$VM_NAME" >/dev/null 2>&1
  STARTED_BY_US=1
  WAITED=0
  while [ "$WAITED" -lt 180 ]; do
    STATUS=$("$PRLCTL" list 2>/dev/null | grep -F "$VM_NAME" | awk '{print $2}')
    [ "$STATUS" = "running" ] && break
    sleep 5; WAITED=$((WAITED + 5))
  done
  log "VM status after start: ${STATUS:-unknown} (${WAITED}s)"
fi

# wait for prlexec readiness (guest tools + logon), up to 3 min
READY=0
WAITED=0
while [ "$WAITED" -lt 180 ]; do
  if "$PRLEXEC" cmd /c "echo ready" 2>/dev/null | grep -q ready; then
    READY=1; break
  fi
  sleep 10; WAITED=$((WAITED + 10))
done
log "prlexec ready=$READY after ${WAITED}s"
if [ "$READY" != "1" ]; then
  log "VM not ready, aborting run"
  exit 1
fi

log "running qar_daily.py..."
"$PRLEXEC" cmd /c "cd /d C:\Users\Administrator\qar-analysis && python qar_daily.py" 2>&1 | tail -30
log "qar_daily.py finished rc=$?"

# copy outputs to shared folder for pickup (external volume archive)
"$PRLEXEC" cmd /c "robocopy C:\Users\Administrator\qar-analysis\output X:\Applications\Muse\qar-daily\output /E /XF *.xlsx /NFL /NDL /NJH /NJS & echo copied" 2>/dev/null | tail -2
# second copy to internal disk: LaunchAgent cannot read the external volume
# (macOS TCC silently returns empty glob, 2026-12-30 site wipe; Gemini-reviewed)
"$PRLEXEC" cmd /c "robocopy C:\Users\Administrator\qar-analysis\output Y:\qar-daily-output /E /XF *.xlsx /NFL /NDL /NJH /NJS & echo copied-internal" 2>/dev/null | tail -2

# upload flight JSONs + index to qar.228311.xyz (restricted rrsync key,
# write-only into the site data dir; failure here must not fail the run,
# and a failed/empty build must NEVER reach rsync --delete)
log "uploading to qar site..."
if /usr/bin/python3 "$HOME/scripts/qar-build-index.py" \
     "$HOME/qar-daily-output" /tmp/qar-upload; then
  if rsync -az --delete -e "ssh -i $HOME/.ssh/id_ed25519_qarup -o BatchMode=yes -o ConnectTimeout=20" \
       /tmp/qar-upload/ root@107.175.234.43:; then
    log "qar site upload ok"
  else
    log "qar site upload FAILED (non-fatal)"
  fi
else
  log "qar site build FAILED, upload skipped (site left untouched)"
fi

if [ "$STARTED_BY_US" = "1" ]; then
  BUSY=$("$PRLEXEC" powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { (\$_.Name -eq 'python.exe' -and \$_.CommandLine -match 'traingo') -or (\$_.Name -eq 'powershell.exe' -and \$_.CommandLine -match 'jd-') } | Measure-Object | Select-Object -ExpandProperty Count" 2>/dev/null | tr -dc '0-9')
  if [ "${BUSY:-0}" -gt 0 ] 2>/dev/null; then
    log "TRAINGO/JD running ($BUSY), leaving VM up"
  else
    log "stopping VM (started by us, nothing else running)"
    "$PRLCTL" stop "$VM_NAME" >/dev/null 2>&1
    log "prlctl stop rc=$?"
  fi
else
  log "VM was already running, leaving it up"
fi
log "done"
