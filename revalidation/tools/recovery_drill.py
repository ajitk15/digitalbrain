"""Point-in-time recovery, failover, restart and rollback on PostgreSQL (tracker D4, D5).

    python revalidation/tools/recovery_drill.py <parent folder> [--json FILE]

Docker and this repository's environment are all it needs. It makes a PostgreSQL
16 with WAL archiving, a streaming standby, synthetic data and everything else of
its own - containers, volumes, a network, a folder inside the one named, a git
worktree - and removes what it made except the folder. It never connects to a
database it did not start.

- **Point in time**: a base backup, more work, the moment recorded, then a change
  nobody wanted. A new server is recovered to that moment and compared with the
  manifest `verify_restore` recorded there: the later work is in it, the unwanted
  change is not.
- **Lost server**: the primary is killed as it stands, and a new server is built
  from the base backup and the archive alone. How far behind the last write it is
  is the recovery point, measured by a row written every second.
- **Failover**: the running application reaches its database through one address.
  The primary is killed, the standby promoted, the address moved. The application
  is not restarted; how long it was not ready is measured from outside it.
- **Restart**: the database server restarts under the running application.
- **Rollback**: the release before this one's newest migration runs on the schema
  this one made - adds, finds, builds, opens its screens - and this one reads what
  it left.

What it proves is that the procedure and the code work on PostgreSQL 16. What it
does not: the time a restore takes with a deployment's own data, on its own
storage, by the people who would do it. For that, run the same steps in staging
and write the same figures with `"environment": "staging"`; `gates.json` accepts
nothing else.
"""

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from restore_drill import allocate

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable
IMAGE = "pgvector/pgvector:pg16"
DATA = "/var/lib/postgresql/data"
#: How long the primary may hold a WAL segment before it is archived: the most a
#: lost server can cost when nothing but the archive is left.
ARCHIVE_SECONDS = 60


def sh(*command, check=True, **more):
    done = subprocess.run(command, capture_output=True, text=True, timeout=900, **more)
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(command[:4])} ...: {done.stderr.strip()[-800:]}")
    return done


def free_port():
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return found.getsockname()[1]


def until(test, seconds, what):
    began = time.monotonic()
    while time.monotonic() - began < seconds:
        if test():
            return time.monotonic() - began
        time.sleep(0.2)
    raise RuntimeError(f"{what} did not happen within {seconds} s")


class Address:
    """One local port that forwards to whichever server is the primary now."""

    def __init__(self, target):
        self.target, self.open = target, set()
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            try:
                server = socket.create_connection(("127.0.0.1", self.target), 5)
            except OSError:
                client.close()
                continue
            server.settimeout(None)
            self.open |= {client, server}
            for a, b in ((client, server), (server, client)):
                threading.Thread(target=self.copy, args=(a, b), daemon=True).start()

    def copy(self, a, b):
        try:
            while data := a.recv(65536):
                b.sendall(data)
        except OSError:
            pass
        for end in (a, b):
            self.open.discard(end)
            try:
                end.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            end.close()

    def move(self, target):
        """As a virtual address or a proxy does: new connections go to `target`."""
        self.target = target
        for end in list(self.open):
            try:
                end.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class Servers:
    """The PostgreSQL containers, volumes and network of one drill."""

    def __init__(self):
        self.tag = f"drill-{secrets.token_hex(4)}"
        self.password = secrets.token_urlsafe(24)
        self.ports, self.volumes = {}, []
        sh("docker", "network", "create", self.tag)

    def volume(self, name):
        full = f"{self.tag}-{name}"
        if full not in self.volumes:
            sh("docker", "volume", "create", full)
            self.volumes.append(full)
        return full

    def tool(self, script, *volumes, user="root"):
        """A shell in the image, over some of the drill's volumes."""
        mounts = [part for name, at in volumes for part in ("-v", f"{self.volume(name)}:{at}")]
        return sh("docker", "run", "--rm", "--network", self.tag, "--user", user,
                  "-e", f"PGPASSWORD={self.password}", *mounts, "--entrypoint", "bash",
                  IMAGE, "-euc", script)

    def start(self, name, *settings):
        self.ports[name] = free_port()
        options = [part for setting in settings for part in ("-c", setting)]
        sh("docker", "run", "-d", "--name", f"{self.tag}-{name}", "--network", self.tag,
           "--network-alias", name, "-p", f"127.0.0.1:{self.ports[name]}:5432",
           "-e", "POSTGRES_USER=brain", "-e", f"POSTGRES_PASSWORD={self.password}",
           "-e", "POSTGRES_DB=digitalbrain", "-v", f"{self.volume(name)}:{DATA}",
           "-v", f"{self.volume('archive')}:/archive", IMAGE, "postgres", *options)

    def sql(self, name, query, check=True):
        done = sh("docker", "exec", f"{self.tag}-{name}", "psql", "-h", "127.0.0.1", "-U", "brain",
                  "-d", "digitalbrain", "-v", "ON_ERROR_STOP=1", "-Atc", query, check=check)
        return done.stdout.strip() if done.returncode == 0 else None

    def primary(self, name, seconds=180):
        """Wait until `name` takes writes."""
        return until(lambda: self.sql(name, "SELECT pg_is_in_recovery()", check=False) == "f",
                     seconds, f"{name} taking writes")

    def recover(self, name, *lines):
        """A server from the base backup and the archive, told by `lines` where to stop."""
        wanted = "\n".join(("restore_command = 'cp /archive/wal/%f %p'", *lines))
        self.tool(
            f"cp -a /archive/base/. {DATA}/ && touch {DATA}/recovery.signal\n"
            f"cat >> {DATA}/postgresql.auto.conf <<'END'\n{wanted}\nEND\n"
            f"chown -R postgres:postgres {DATA} && chmod 700 {DATA}",
            (name, DATA), ("archive", "/archive"),
        )
        self.start(name)
        self.primary(name, 600)

    def remove(self):
        for name in self.ports:
            sh("docker", "rm", "-f", "-v", f"{self.tag}-{name}", check=False)
        for volume in self.volumes:
            sh("docker", "volume", "rm", "-f", volume, check=False)
        sh("docker", "network", "rm", self.tag, check=False)


class Drill:
    def __init__(self, base):
        self.base, self.steps, self.figures = base, {}, {}
        self.root = base / "app"
        self.secrets = base / "secrets"
        for folder in (self.root, self.secrets):
            folder.mkdir(mode=0o700)

    def keep(self, name, text):
        path = self.secrets / name
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)

    def config(self, name, port):
        """A configuration that names one server, the password in its secret file."""
        path = self.base / f"{name}.toml"
        path.write_text(
            'mode = "development"\nhosts = ["127.0.0.1", "testserver"]\n'
            f'secret_directory = "{self.secrets.as_posix()}"\n\n[database]\n'
            f'name = "digitalbrain"\nuser = "brain"\nhost = "127.0.0.1"\nport = {port}\n',
            encoding="utf-8",
        )
        return path

    def environment(self, config, code=ROOT, **more):
        return {
            **os.environ, **{key: str(value) for key, value in more.items()},
            "DRILL_ROOT": str(self.root), "DIGITAL_BRAIN_CONFIG": str(config),
            "DJANGO_SETTINGS_MODULE": "drill_settings",
            "PYTHONPATH": os.pathsep.join([str(code), str(ROOT / "revalidation/tools")]),
        }

    def run(self, label, config, *args, code=ROOT, step=False, want=0, **more):
        """One command in a process of its own. Returns the JSON a step printed."""
        script = [str(ROOT / "revalidation/tools/drill_steps.py")] if step else [
            str(code / "manage.py")]
        began = time.monotonic()
        done = subprocess.run([PY, *script, *args], env=self.environment(config, code, **more),
                              cwd=code, capture_output=True, text=True, timeout=900)
        lines = [line for line in done.stdout.splitlines() if not line.startswith('{"timestamp')]
        good = (done.returncode == 0) == (want == 0)
        self.steps[label] = {
            "command": " ".join(args), "exit": done.returncode, "as_expected": good,
            "seconds": round(time.monotonic() - began, 2), "said": lines[-25:],
            **({} if good else {"stderr": done.stderr.splitlines()[-12:]}),
        }
        took = self.steps[label]["seconds"]
        print(f"{'ok  ' if good else 'FAIL'} {label} ({took} s)", flush=True)
        if step:
            return next((json.loads(line) for line in reversed(lines) if line[:1] == "{"), {})
        return {}


def beat(servers, stop, sent):
    """A row a second, so what a recovery lost can be read off the last one there."""
    while not stop.is_set():
        at = datetime.now(UTC)
        if servers.sql("primary", f"INSERT INTO drill_beat VALUES ('{at.isoformat()}')",
                       check=False) is not None:
            sent.append(at)
        stop.wait(1)


def last_beat(servers, name):
    found = servers.sql(name, "SELECT max(at) AT TIME ZONE 'UTC' FROM drill_beat")
    return datetime.fromisoformat(found).replace(tzinfo=UTC)


def ready(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health/ready", timeout=8) as answer:
            return answer.status == 200
    except (urllib.error.URLError, OSError):
        return False


def recover_after(port, act, limit=180, notice=30):
    """Seconds the application was not ready, from `act` until it is again.

    Watched from before `act`, not after it: promoting a standby returns once the
    standby is serving, so a watch begun afterwards saw no outage and waited for one.
    The outage must be seen - a check that never failed proves nothing.
    """
    seen, stop = [], threading.Event()

    def watch():
        while not stop.is_set():
            good = ready(port)
            seen.append((time.monotonic(), good))
            stop.wait(0.1)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        began = time.monotonic()
        act()
        done = time.monotonic()
        while time.monotonic() - done < limit:
            so_far = [(at, good) for at, good in list(seen) if at >= began]
            failed = [at for at, good in so_far if not good]
            if failed and so_far[-1][1] and so_far[-1][0] > done:
                back = next(at for at, good in so_far if good and at > failed[-1])
                return round(back - began, 1)
            if not failed and time.monotonic() - done > notice:
                raise RuntimeError("the application never noticed the database going away")
            time.sleep(0.05)
        raise RuntimeError("the application did not become ready again")
    finally:
        stop.set()
        watcher.join(10)


def previous_release():
    """The commit before the one that last changed the schema."""
    newest = sh("git", "log", "-1", "--format=%H", "--", "platform_core/migrations",
                cwd=ROOT).stdout.strip()
    return sh("git", "rev-parse", f"{newest}^", cwd=ROOT).stdout.strip()


def drill(base, servers, d):
    out = {}
    d.keep("database_password", servers.password)
    d.keep("django_secret_key", secrets.token_urlsafe(64))
    servers.tool("mkdir -p /archive/wal /archive/base && chown -R postgres:postgres /archive",
                 ("archive", "/archive"))
    archiving = (
        "wal_level=replica", "archive_mode=on", f"archive_timeout={ARCHIVE_SECONDS}",
        "archive_command=test ! -f /archive/wal/%f && cp %p /archive/wal/%f",
    )
    servers.start("primary", *archiving)
    servers.primary("primary")
    main = d.config("primary", servers.ports["primary"])
    d.run("migrate", main, "apply_migrations")
    d.run("seed", main, "seed", step=True)
    servers.sql("primary", "CREATE TABLE drill_beat (at timestamptz PRIMARY KEY)")

    # The image lets other hosts in with a password, but not to replicate.
    sh("docker", "exec", f"{servers.tag}-primary", "bash", "-c",
       f"echo 'host replication all all scram-sha-256' >> {DATA}/pg_hba.conf")
    servers.sql("primary", "SELECT pg_reload_conf()")
    began = time.monotonic()
    servers.tool("pg_basebackup -h primary -U brain -D /archive/base -X stream -c fast",
                 ("archive", "/archive"), user="postgres")
    d.figures["base_backup_seconds"] = round(time.monotonic() - began, 1)
    servers.tool(f"pg_basebackup -h primary -U brain -D {DATA} -X stream -c fast -R -C -S standby",
                 ("standby", DATA), user="postgres")
    servers.start("standby", "hot_standby=on")

    # Point in time: work after the backup, the moment, and a change to undo.
    manifest = base / "manifest.json"
    d.run("work_after_the_backup", main, "write", "Written after the backup", step=True)
    d.run("record_manifest", main, "verify_restore", "--record", str(manifest))
    moment = servers.sql("primary", "SELECT clock_timestamp()")
    time.sleep(2)
    d.run("unwanted_change", main, "write", "Written by mistake", step=True)
    servers.sql("primary", "SELECT pg_switch_wal()")
    until(lambda: servers.sql("primary", "SELECT last_archived_wal IS NOT NULL AND "
                              "last_archived_time > now() - interval '30 seconds' "
                              "FROM pg_stat_archiver") == "t", 120, "archiving the last segment")
    began = time.monotonic()
    servers.recover("restored", f"recovery_target_time = '{moment}'",
                    "recovery_target_action = 'promote'")
    restored = d.config("restored", servers.ports["restored"])
    d.run("restored_matches_the_moment", restored, "verify_restore", "--compare", str(manifest))
    d.figures["point_in_time_restore_seconds"] = round(time.monotonic() - began, 1)
    has = d.run("restored_holds", restored, "holds", "Written after the backup",
                "Written by mistake", step=True)
    d.run("restored_works", restored, "validate", step=True, DRILL_ADDED=1)
    out["point_in_time"] = (
        has == {"Written after the backup": True, "Written by mistake": False}
        and d.steps["restored_matches_the_moment"]["exit"] == 0
        and d.steps["restored_works"]["exit"] == 0
    )

    # Failover, under the running application.
    address = Address(servers.ports["primary"])
    live, port = d.config("live", address.port), free_port()
    sent, stop = [], threading.Event()
    beating = threading.Thread(target=beat, args=(servers, stop, sent), daemon=True)
    beating.start()
    log = (base / "server.log").open("w", encoding="utf-8")
    app = subprocess.Popen(
        [PY, str(ROOT / "scripts/serve.py"), "--port", str(port), "--instance", "recovery-drill",
         "--no-worker"], env=d.environment(live), cwd=ROOT, stdout=log, stderr=log)
    try:
        until(lambda: ready(port), 120, "the application starting")
        time.sleep(ARCHIVE_SECONDS + 15)  # At least one segment archived by its timeout.
        until(lambda: servers.sql("primary", "SELECT count(*) = 1 FROM pg_stat_replication "
                                  "WHERE state = 'streaming'") == "t", 60, "the standby streaming")

        def fail_over():
            sh("docker", "kill", "-s", "KILL", f"{servers.tag}-primary")
            servers.sql("standby", "SELECT pg_promote(true, 60)")
            address.move(servers.ports["standby"])

        d.figures["failover_seconds"] = recover_after(port, fail_over)
        stop.set()
        beating.join(30)
        lost = (sent[-1] - last_beat(servers, "standby")).total_seconds()
        d.figures["failover_lost_seconds"] = round(max(0, lost), 1)
        d.run("write_after_failover", live, "write", "Written after the failover", step=True)
        d.run("whole_after_failover", live, "verify_restore")
        out["failover"] = (ready(port) and app.poll() is None
                           and d.steps["write_after_failover"]["exit"] == 0
                           and d.steps["whole_after_failover"]["exit"] == 0)

        d.figures["restart_seconds"] = recover_after(
            port, lambda: sh("docker", "restart", f"{servers.tag}-standby"))
        servers.primary("standby")
        d.run("write_after_restart", live, "write", "Written after the restart", step=True)
        out["restart"] = (ready(port) and app.poll() is None
                          and d.steps["write_after_restart"]["exit"] == 0)
    finally:
        stop.set()
        app.terminate()
        app.wait(30)
        log.close()

    # The primary is gone: a server from the backup and the archive, nothing else.
    began = time.monotonic()
    servers.recover("rebuilt")
    rebuilt = d.config("rebuilt", servers.ports["rebuilt"])
    d.run("rebuilt_is_whole", rebuilt, "verify_restore")
    d.figures["lost_server_restore_seconds"] = round(time.monotonic() - began, 1)
    behind = (sent[-1] - last_beat(servers, "rebuilt")).total_seconds()
    d.figures["lost_server_lost_seconds"] = round(max(0, behind), 1)
    out["lost_server"] = d.steps["rebuilt_is_whole"]["exit"] == 0

    # The release before this one, on this one's schema.
    commit = previous_release()
    old = base / "previous"
    sh("git", "worktree", "add", "--detach", str(old), commit, cwd=ROOT)
    try:
        d.run("previous_release_static", live, "collectstatic", "--noinput", code=old)
        found = d.run("previous_release_works", live, "old_release", code=old, step=True)
        d.run("this_release_after_it", live, "verify_restore")
        out["rollback"] = (found.get("old_release_ok") is True
                           and d.steps["this_release_after_it"]["exit"] == 0)
    finally:
        sh("git", "worktree", "remove", "--force", str(old), cwd=ROOT, check=False)
    d.figures["previous_release"] = commit[:12]
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description="Recovery drill on PostgreSQL containers.")
    parser.add_argument("parent", help="Folder to make this run's own folder in")
    parser.add_argument("--json", metavar="FILE", help="Keep the report here too; must not exist")
    given = parser.parse_args(argv)
    if given.json and Path(given.json).exists():
        raise SystemExit(f"{given.json} exists. Evidence is never written over.")
    base = allocate(given.parent)
    servers, d = Servers(), Drill(base)
    report = {"environment": "containers made for the drill", "image": IMAGE,
              # Said to be changed when the files are not exactly that commit's.
              "revision": sh("git", "rev-parse", "HEAD", cwd=ROOT).stdout.strip() + (
                  "-changed" if sh("git", "status", "--porcelain", "-uno", cwd=ROOT).stdout.strip()
                  else ""),
              "at": datetime.now(UTC).isoformat(timespec="seconds"), "outcome": {}}
    try:
        report["outcome"] = drill(base, servers, d)
    except Exception as failure:
        report["stopped_by"] = f"{type(failure).__name__}: {failure}"
    finally:
        servers.remove()
    if report.get("stopped_by") and (base / "server.log").exists():
        # Why, from the application's own log: this server and its records are made up.
        log = (base / "server.log").read_text(encoding="utf-8", errors="replace")
        report["server_said"] = [line[:400] for line in log.splitlines()[-15:]]
    f = d.figures
    if "lost_server_restore_seconds" in f:
        report["restore_minutes"] = round(
            max(f["point_in_time_restore_seconds"], f["lost_server_restore_seconds"]) / 60, 2)
        report["recovery_point_minutes"] = round(f["lost_server_lost_seconds"] / 60, 2)
    report["figures"], report["steps"] = f, d.steps
    report["passed"] = (
        set(report["outcome"]) == {"point_in_time", "failover", "restart", "lost_server",
                                   "rollback"}
        and all(report["outcome"].values())
        and all(step["as_expected"] for step in d.steps.values())
    )
    text = json.dumps(report, indent=1)
    (base / "report.json").write_text(text, encoding="utf-8")
    if given.json:
        Path(given.json).write_text(text, encoding="utf-8")
    print(json.dumps({key: report.get(key) for key in (
        "outcome", "figures", "restore_minutes", "recovery_point_minutes", "stopped_by",
        "passed")}, indent=1))
    for label, step in d.steps.items():
        if not step["as_expected"]:
            print(label, *step["said"][-8:], *step.get("stderr", []), sep="\n    ")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
