"""Isolated backup-and-restore drill on SQLite (tracker D1-D3).

    .venv/Scripts/python.exe revalidation/tools/restore_drill.py C:/dbt
    .venv/Scripts/python.exe revalidation/tools/restore_drill.py C:/dbt --sign-off evidence.json

The folder named is a parent: every run makes a new `drill-...` folder inside it
and removes nothing, whatever it finds there. It used to delete the folder it was
given. The run's report is `report.json` in that new folder; `--sign-off` also
keeps it as evidence, in a file that must not exist yet.

Each step is a separate process with DRILL_ROOT naming its own folder, so the
drill never touches .runtime/.
What it does not show: a PostgreSQL base backup with WAL replay (PITR), failover,
or a restore's time on production-sized data - those need the staging service.
"""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable


def run(root, *args, step=None):
    env = {
        **os.environ,
        "DRILL_ROOT": str(root),
        "DJANGO_SETTINGS_MODULE": "drill_settings",
        "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "revalidation/tools")]),
    }
    command = [PY, str(ROOT / "revalidation/tools/drill_steps.py"), step] if step else [
        PY, str(ROOT / "manage.py"), *args]
    started = time.monotonic()
    done = subprocess.run(command, env=env, cwd=ROOT, capture_output=True, text=True, timeout=900)
    return {
        "command": " ".join(Path(c).name if i == 0 else str(c) for i, c in enumerate(command)),
        "exit": done.returncode,
        "seconds": round(time.monotonic() - started, 2),
        "stdout_tail": [line for line in done.stdout.splitlines()
                        if not line.startswith("{\"timestamp")][-25:],
        "stderr_tail": [line for line in done.stderr.splitlines()
                        if "Traceback" in line or "Error" in line][-5:],
    }


def backup(source, target):
    """SQLite's online backup API for the database, a file copy for originals."""
    target.mkdir(parents=True)
    with (
        sqlite3.connect(source / "db.sqlite3") as live,
        sqlite3.connect(target / "db.sqlite3") as copy,
    ):
        live.backup(copy)
    if (source / ".runtime/documents").exists():
        shutil.copytree(source / ".runtime/documents", target / ".runtime/documents")


def allocate(parent):
    """A new folder for one run, inside `parent`. Nothing already there is touched."""
    parent = Path(parent)
    if parent.exists() and not parent.is_dir():
        raise SystemExit(f"{parent} is a file. Name a folder to make the drill's own folder in.")
    parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=time.strftime("drill-%Y%m%d-%H%M%S-"), dir=parent))


def main(parent, sign_off=None):
    # Refused before the drill runs, not after it: signed-off evidence is kept.
    if sign_off is not None and Path(sign_off).exists():
        raise SystemExit(f"{sign_off} exists. Evidence is never written over; name a new file.")
    base = allocate(parent)
    source, vault, restored, tampered = (
        base / n for n in ("source", "backup", "restored", "tampered"))
    source.mkdir(parents=True)
    report = {"steps": {}}
    s = report["steps"]
    s["migrate_source"] = run(source, "migrate", "--noinput")
    s["seed"] = run(source, step="seed")
    s["verify_source"] = run(source, "verify_restore")
    started = time.monotonic()
    manifest = str(base / "manifest.json")
    s["record_manifest"] = run(source, "verify_restore", "--record", manifest)
    backup(source, vault)
    report["backup_seconds"] = round(time.monotonic() - started, 2)
    # Work after the backup: it must not appear in the restore (recovery point).
    s["write_after_backup"] = run(source, "shell", "-c",
        "from django.contrib.auth import get_user_model as U; "
        "from platform_core.models import Application as A; "
        "from platform_core.workbench import add_knowledge as k; "
        "k(U().objects.get(username='drill-owner'), A.objects.get().pk, "
        "'Added after backup', 'Written after the backup was taken.')")
    started = time.monotonic()
    shutil.copytree(vault, restored)
    s["verify_restored_against_manifest"] = run(
        restored, "verify_restore", "--compare", manifest)
    report["restore_and_verify_seconds"] = round(time.monotonic() - started, 2)
    s["validate_restored"] = run(restored, step="validate")
    s["interrupted_job_in_restored"] = run(restored, step="interrupted_job")
    # D1: the same verifier must fail on an inconsistent copy.
    shutil.copytree(vault, tampered)
    with sqlite3.connect(tampered / "db.sqlite3") as db:
        db.execute("UPDATE platform_core_knowledgeentry SET content = content || ' edited' "
                   "WHERE title = 'Retention policy'")
        db.execute("DELETE FROM platform_core_graphelement WHERE rowid IN "
                   "(SELECT rowid FROM platform_core_graphelement LIMIT 1)")
    for original in (tampered / ".runtime/documents").rglob("*.quarantine"):
        original.write_bytes(b"not what was uploaded")
    s["verify_tampered_must_fail"] = run(tampered, "verify_restore", "--compare", manifest)
    s["verify_source_after_change_must_differ"] = run(
        source, "verify_restore", "--compare", manifest)
    report["outcome"] = {
        "seeded": s["seed"]["exit"] == 0,
        "source_consistent": s["verify_source"]["exit"] == 0,
        "restored_matches_manifest": s["verify_restored_against_manifest"]["exit"] == 0,
        "restored_validates": s["validate_restored"]["exit"] == 0,
        "interrupted_job_recovers_once": s["interrupted_job_in_restored"]["exit"] == 0,
        "tampered_copy_detected": s["verify_tampered_must_fail"]["exit"] != 0,
        "post_backup_change_detected": s["verify_source_after_change_must_differ"]["exit"] != 0,
    }
    report["passed"] = all(report["outcome"].values())
    text = json.dumps(report, indent=1)
    (base / "report.json").write_text(text, encoding="utf-8")
    if sign_off is not None:
        with open(sign_off, "x", encoding="utf-8") as kept:
            kept.write(text)
    print(json.dumps(report["outcome"], indent=1), "passed:", report["passed"])
    print("Report:", base / "report.json")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Isolated backup-and-restore drill on SQLite.")
    parser.add_argument("parent", help="Folder to make this run's own folder in")
    parser.add_argument("--sign-off", help="Also keep the report here; must not exist")
    given = parser.parse_args()
    sys.exit(main(given.parent, given.sign_off))
