"""The development log and the restore drill never lose what they are handed."""

import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase

from digitalbrain import local_logging

ROOT = Path(__file__).resolve().parents[2]

WRITER = """
import logging, sys, time
from digitalbrain.local_logging import ProcessLogHandler
from platform_core.observability import SafeJsonFormatter
folder, who, count, start = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4])
handler = ProcessLogHandler(folder + "/events.jsonl", maxBytes=20000, backupCount=200)
handler.setFormatter(SafeJsonFormatter())
log = logging.getLogger("drill")
log.setLevel("INFO")
log.propagate = False
log.addHandler(handler)
time.sleep(max(0, start - time.time()))
for index in range(count):
    log.info("secret words", extra={"event": "drill", "request_id": f"{who}-{index:05d}"})
"""


class LocalLogTests(SimpleTestCase):
    def test_processes_rotating_together_lose_nothing(self):
        """Three processes, each made to rotate dozens of times: every event is
        kept and no rotation fails. One shared file lost 339 of 6,000."""
        with tempfile.TemporaryDirectory() as folder:
            start = str(time.time() + 1.5)
            running = [
                subprocess.Popen(
                    [sys.executable, "-c", WRITER, folder, who, "2000", start],
                    cwd=ROOT,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for who in "abc"
            ]
            errors = "".join(process.communicate(timeout=120)[1] for process in running)
            files = list(Path(folder).glob("events-*.jsonl*"))
            text = "".join(path.read_text(encoding="utf-8") for path in files)
        self.assertEqual(errors, "")
        self.assertGreater(len(files), 30)  # it did rotate
        self.assertEqual(len(set(re.findall(r"[abc]-\d{5}", text))), 6000)
        self.assertNotIn("secret words", text)  # the formatter's redaction holds

    def test_development_logs_through_it_redacted(self):
        handler = settings.LOGGING["handlers"]["rotating"]
        self.assertEqual(handler["class"], "digitalbrain.local_logging.ProcessLogHandler")
        self.assertEqual(handler["formatter"], "safe_json")

    def test_nothing_is_opened_until_something_is_logged(self):
        with tempfile.TemporaryDirectory() as folder:
            handler = local_logging.ProcessLogHandler(Path(folder, "logs/events.jsonl"))
            handler.close()
            self.assertEqual(os.listdir(folder), [])

    def test_old_files_go_and_this_process_keeps_its_own(self):
        with tempfile.TemporaryDirectory() as folder:
            now = time.time()
            old = now - (local_logging.KEEP_DAYS + 1) * 86400

            def file(name, changed):
                path = Path(folder, name)
                path.write_text("x", encoding="utf-8")
                os.utime(path, (changed, changed))
                return path

            mine = file(f"events-{os.getpid()}.jsonl", old)
            # Ids past any the system hands out, so none is a running process.
            stale = file("events-99999999.jsonl.1", old)
            recent = [
                file(f"events-{90000000 + index}.jsonl", now - index)
                for index in range(local_logging.KEEP_FILES + 3)
            ]
            other = file("notes.jsonl", old)
            self.assertEqual(local_logging.prune(folder, now), 4)
            self.assertFalse(stale.exists())
            self.assertTrue(mine.exists() and other.exists())
            self.assertEqual([path.exists() for path in recent[-3:]], [False] * 3)
            self.assertTrue(all(path.exists() for path in recent[:-3]))


def drill():
    spec = importlib.util.spec_from_file_location(
        "restore_drill", ROOT / "revalidation/tools/restore_drill.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def seeded(root, *args, step=None):
    """Stands in for each step's process: a source with the rows a drill edits."""
    if args and args[0] == "migrate":
        with sqlite3.connect(root / "db.sqlite3") as db:
            db.execute("CREATE TABLE platform_core_knowledgeentry (title, content)")
            db.execute("CREATE TABLE platform_core_graphelement (key)")
        db.close()
    failed = args[:1] == ("verify_restore",) and "tampered" in str(root)
    return {"exit": 1 if failed or "--compare" in args and root.name == "source" else 0}


class DrillTests(SimpleTestCase):
    """The drill used to delete the folder it was given before it began."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(holder.cleanup)
        self.parent = Path(holder.name)
        self.sentinel = self.parent / "keep.txt"
        self.sentinel.write_text("kept", encoding="utf-8")
        inside = self.parent / "source"
        inside.mkdir()
        self.inside = inside / "keep.txt"
        self.inside.write_text("kept", encoding="utf-8")
        self.drill = drill()

    def kept(self):
        for path in (self.sentinel, self.inside):
            self.assertEqual(path.read_text(encoding="utf-8"), "kept")

    def runs(self):
        return [path for path in self.parent.iterdir() if path.name.startswith("drill-")]

    def test_a_run_that_passes_and_the_next_keep_what_was_there(self):
        with patch.object(self.drill, "run", seeded), patch("builtins.print"):
            self.assertEqual(self.drill.main(self.parent), 0)
            self.assertEqual(self.drill.main(self.parent), 0)
        self.kept()
        self.assertEqual(len(self.runs()), 2)
        for run in self.runs():
            report = json.loads((run / "report.json").read_text(encoding="utf-8"))
            self.assertTrue(report["passed"])

    def test_a_run_that_fails_keeps_what_was_there(self):
        with patch.object(self.drill, "run", side_effect=RuntimeError), self.assertRaises(
            RuntimeError
        ):
            self.drill.main(self.parent)
        self.kept()

    def test_a_file_is_not_a_folder_to_drill_in(self):
        with self.assertRaises(SystemExit):
            self.drill.main(self.sentinel)
        self.kept()

    def test_signed_off_evidence_is_never_written_over(self):
        with patch.object(self.drill, "run", seeded), patch("builtins.print"):
            self.drill.main(self.parent, self.parent / "signed.json")
            before = (self.parent / "signed.json").read_bytes()
            with self.assertRaises(SystemExit):
                self.drill.main(self.parent, self.parent / "signed.json")
        self.assertEqual((self.parent / "signed.json").read_bytes(), before)
        self.assertEqual(len(self.runs()), 1)  # refused before it began
