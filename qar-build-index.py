#!/usr/bin/env python3
"""Build qar.228311.xyz upload set from QAR daily output.

Scans <output>/<date>/*_data.json, copies them flat into <upload-dir>
and writes index.json there. Run on the Mac after robocopy from Win11.
"""
import glob
import json
import os
import shutil
import sys

OUT = sys.argv[1] if len(sys.argv) > 1 else \
    "/Volumes/WD_Ext/Applications/Muse/qar-daily/output"
UP = sys.argv[2] if len(sys.argv) > 2 else "/tmp/qar-upload"

os.makedirs(UP, exist_ok=True)
index = []
for path in sorted(glob.glob(os.path.join(OUT, "*", "*_data.json"))):
    name = os.path.basename(path)
    if name.startswith("._"):  # AppleDouble sidecar on the external volume
        continue
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"skip {name}: {e}")
        continue
    s = data.get("summary") or {}
    dest = os.path.join(UP, name)
    shutil.copy2(path, dest)
    os.chmod(dest, 0o644)  # Win11-origin files arrive 700; nginx must read
    index.append({
        "file": name,
        "flight": s.get("flightNo"),
        "segment": s.get("segment"),
        "acno": s.get("acno"),
        "date": s.get("flightDateUtc"),
        "summary": s,
    })
if not index:
    # Never publish an empty index: on 2026-12-30 the LaunchAgent could not
    # read the external volume (TCC), scanned 0 flights, and rsync --delete
    # wiped the site. Fail loudly instead; caller must skip the upload.
    print(f"ERROR: 0 flights scanned in {OUT}, refusing to write index",
          file=sys.stderr)
    sys.exit(2)
index.sort(key=lambda x: (x["date"] or "", x["flight"] or ""), reverse=True)
with open(os.path.join(UP, "index.json"), "w", encoding="utf-8") as f:
    json.dump(index, f, ensure_ascii=False)
print(f"index: {len(index)} flights -> {UP}")
