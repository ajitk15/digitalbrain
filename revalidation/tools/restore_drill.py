"""Isolated backup-and-restore drill on SQLite (tracker D1-D3).

    .venv/Scripts/python.exe revalidation/tools/restore_drill.py C:/dbt/drill

Each step is a separate process with DRILL_ROOT naming its own folder, so the
drill never touches .runtime/. Writes revalidation/evidence/D-restore-drill.json.
What it does not show: a PostgreSQL base backup with WAL replay (PITR), failover,
or a restore's time on production-sized data - those need the staging service.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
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
        "stdout_tail": [line for line in done.stdout.splitlines() if not line.startswith("{\"timestamp")][-25:],
        "stderr_tail": [line for line in done.stderr.splitlines() if "Traceback" in line or "Error" in line][-5:],
    }


def backup(source, target):
    """SQLite's online backup API for the database, a file copy for originals."""
    target.mkdir(parents=True)
    with sqlite3.connect(source / "db.sqlite3") as live, sqlite3.connect(target / "db.sqlite3") as copy:
        live.backup(copy)
    if (source / ".runtime/documents").exists():
        shutil.copytree(source / ".runtime/documents", target / ".runtime/documents")


def main(base):
    base = Path(base)
    if base.exists():
        shutil.rmtree(base)
    source, vault, restored, tampered = (base / n for n in ("source", "backup", "restored", "tampered"))
    source.mkdir(parents=True)
    report = {"steps": {}}
    s = report["steps"]
    s["migrate_source"] = run(source, "migrate", "--noinput")
    s["seed"] = run(source, step="seed")
    s["verify_source"] = run(source, "verify_restore")
    started = time.monotonic()
    s["record_manifest"] = run(source, "verify_restore", "--record", str(base / "manifest.json"))
    backup(source, vault)
    report["backup_seconds"] = round(time.monotonic() - started, 2)
    # Work after the backup: it must not appear in the restore (recovery point).
    s["write_after_backup"] = run(source, "shell", "-c",
        "from django.contrib.auth import get_user_model as U; from platform_core.models import Application as A; "
        "from platform_core.workbench import add_knowledge as k; "
        "k(U().objects.get(username='drill-owner'), A.objects.get().pk, 'Added after backup', 'Written after the backup was taken.')")
    started = time.monotonic()
    shutil.copytree(vault, restored)
    s["verify_restored_against_manifest"] = run(restored, "verify_restore", "--compare", str(base / "manifest.json"))
    report["restore_and_verify_seconds"] = round(time.monotonic() - started, 2)
    s["validate_restored"] = run(restored, step="validate")
    s["interrupted_job_in_restored"] = run(restored, step="interrupted_job")
    # D1: the same verifier must fail on an inconsistent copy.
    shutil.copytree(vault, tampered)
    with sqlite3.connect(tampered / "db.sqlite3") as db:
        db.execute("UPDATE platform_core_knowledgeentry SET content = content || ' edited' WHERE title = 'Retention policy'")
        db.execute("DELETE FROM platform_core_graphelement WHERE rowid IN (SELECT rowid FROM platform_core_graphelement LIMIT 1)")
    for original in (tampered / ".runtime/documents").rglob("*.quarantine"):
        original.write_bytes(b"not what was uploaded")
    s["verify_tampered_must_fail"] = run(tampered, "verify_restore", "--compare", str(base / "manifest.json"))
    s["verify_source_after_change_must_differ"] = run(source, "verify_restore", "--compare", str(base / "manifest.json"))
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
    out = ROOT / "revalidation/evidence/D-restore-drill.json"
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report["outcome"], indent=1), "passed:", report["passed"])
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "C:/dbt/drill"))
