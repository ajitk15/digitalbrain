# Setup

## 1. First-time install

| Step | Do this |
|---|---|
| 1 | *(Optional)* Install and start **Docker Desktop** - see section 3 |
| 2 | Open the project folder and **double-click `start-all.cmd`** (or run it in a terminal) |
| 3 | The window names each of its four steps and how long it took. The first one downloads Python and the packages, so it needs the internet once and takes a few minutes |
| 4 | Name prompt: press **Enter** for `siteadmin@db.com`, type your own, or type **LATER** to finish setup another time |
| 5 | Password prompt: type a strong password twice (hidden, never saved to a file). A mistake is asked again, up to three times |
| 6 | Your browser opens **http://127.0.0.1:8000** when it is ready. Sign in |
| 7 | First sign-in only: have your phone ready, add an authenticator app and keep the ten recovery codes. An administrator account needs one |
| 8 | Choose **Start with my notes** for your own notes and files, or **Explore the sample** |

Searching your own notes needs no AI and no key, so setup does not ask for one. To add AI
answers later, use **More -> AI settings**, or run `start-all.cmd -ConfigureAI`.

If a step fails, the window says which one and why. Press **Enter** to try again or **Q** to
close it. Nothing you had is changed by either.

Use `start-all.cmd`, not `start-all.ps1` - Windows blocks `.ps1` files by default.
Nothing needs to be installed first: setup installs `uv` and builds `.venv` itself.

### For your own notes

**Start with my notes** makes a private, empty workspace. Write a note, ask about it, open
the source. It needs no AI key, no Docker and no network. If you already have other
workspaces, the same two choices are on **Overview**.

### For a demonstration

**Explore the sample** (also in the workspace menu at the top) starts with three made-up
notes and shows nothing else of yours until **Exit demo**. The page shows the next step of a
five-minute walk and has a script. **Restart sample** clears only the sample. Stop sharing
your screen before **Exit demo**: it brings your own workspaces back.

## 2. All options

| Command | Use it when |
|---|---|
| `start-all.cmd` | First run, and every normal start |
| `start-all.cmd -Install` | Setup must run again (e.g. no administrator was created) |
| `start-all.cmd -Install -Demo` | First run **with** the CarePath demo data |
| `start-all.cmd -Demo` | Add or refresh the demo on an existing setup (safe to repeat). Restarts the site if it is running |
| `start-all.cmd -ConfigureAI` | Add or change the AI provider: **Claude** (this machine's Claude Code login, or an API key or `claude setup-token` token) or **OpenAI**. Restarts the site if it is running |
| `start-all.cmd -NoBrowser` | Start without opening a browser |
| `start-all.cmd -NoDocker` | Run on SQLite even though Docker is running |
| `start-all.cmd -Mode enterprise` | Switch this machine to enterprise settings and restart: no reset, no code written or tests run here, no extra agent tools, two people for every change |
| `start-all.cmd -Mode demo` | Switch back, with every setting as it was |
| `start-all.cmd -Port 8123` | Port 8000 is already in use |
| `stop-all.cmd` | Stop the server (data is kept; Docker containers keep running) |
| `uninstall.cmd` | Remove everything this checkout made, so the next start is a first run - see section 6 |
| `uninstall.cmd -Reinstall` | Remove everything, then install fresh from the same code (add `-Demo` for the demo) |

Options can be combined: `start-all.cmd -Install -Demo -Port 8123`.

**The demo** creates `siteadmin@db.com` and `acmeadmin`, both with the development
password `demo123456789`, so `-Install -Demo` does not ask for a sign-in or password.
CarePathDev reads `documentation/demo/docs` and CarePathOps reads
`documentation/demo/carepathops-runbooks`, plus four automations from
`documentation/demo/demo-kit/automations.csv` (no credential needed). When a Claude credential or this machine's
Claude Code login could be charged, it asks **Build with AI? [y/N]** before loading
anything: yes types the documents and builds the graphs with the model; no (or Enter)
builds without AI and leaves the AI tasks off.

Jira and ServiceNow credentials are not asked for. The demo prints where each file
goes - by default `C:\DigitalBrain\secrets\jira` (an Atlassian API token) and
`C:\DigitalBrain\secrets\servicenow` (a password), one line each; the folder is
`connector_secret_directory` in `config/local.toml` - and marks a missing one
`MISSING`. Everything else still builds; add the file and run
`start-all.cmd -Demo` again to import those tickets.

## 3. Local Docker installation

Docker is optional. With it you get PostgreSQL, Redis and a virus scanner, the same as
production. Without it the platform uses SQLite.

| Step | Do this |
|---|---|
| 1 | Install **Docker Desktop** for Windows from docker.com and start it |
| 2 | Wait until Docker Desktop says *Engine running* |
| 3 | Run `start-all.cmd` - it starts the containers itself |
| 4 | Check them: `docker compose -f docker-compose.dev.yaml -p digitalbrain-dev ps` |

| Container | Port | Purpose |
|---|---|---|
| `postgres` | 127.0.0.1:5442 | Database |
| `redis` | 127.0.0.1:6390 | Streaming answers (TLS) |
| `clamd` | 127.0.0.1:3310 | Virus scanning (the first start downloads signatures for several minutes) |

| Task | Command |
|---|---|
| Stop the containers | `docker compose -f docker-compose.dev.yaml -p digitalbrain-dev stop` |
| Start them without the server | `docker compose -f docker-compose.dev.yaml -p digitalbrain-dev up -d postgres redis clamd` |
| Uploads refused as "stale" on the first start | `docker compose -f docker-compose.dev.yaml -p digitalbrain-dev restart clamd` |

If you already used the project without Docker, the first Docker start copies your
SQLite data into PostgreSQL once and keeps the SQLite file as a backup.

## 4. Forgot the siteadmin password

Run these in PowerShell from the project folder. Use your own sign-in ID if it is not
`siteadmin@db.com`.

| Your setup | Command |
|---|---|
| With Docker (containers running - start them with `start-all.cmd` or section 3) | `.venv\Scripts\python.exe manage.py changepassword siteadmin@db.com` |
| Without Docker | `$env:DIGITAL_BRAIN_CONFIG="config/local.nodocker.toml"; .venv\Scripts\python.exe manage.py changepassword siteadmin@db.com` |
| Never used Docker (no `config/local.nodocker.toml`) | `.venv\Scripts\python.exe manage.py changepassword siteadmin@db.com` |
| Hosted VPS | `docker compose exec app python manage.py changepassword siteadmin@db.com` |

You are asked for the new password twice (hidden). Then, if needed:

| Problem | Command (add the same prefix as above) |
|---|---|
| Locked out after too many wrong passwords | `.venv\Scripts\python.exe manage.py axes_reset_username siteadmin@db.com` |
| Lost the authenticator app | `.venv\Scripts\python.exe manage.py remove_authenticator siteadmin@db.com` |

Other users' passwords: sign in as siteadmin, **Administration -> People**, issue a reset link.

## 5. If something goes wrong

| Message | Fix |
|---|---|
| Port 8000 is already in use | `start-all.cmd -Port 8123` |
| Digital Brain is already running | Open the printed URL, or `stop-all.cmd` first |
| Nobody can sign in yet | Double-click `start-all.cmd` again: it asks for a name and a password. Nothing has to be stopped first |
| Digital Brain stopped at step N of 4 | Read the reason under it, then press Enter to try again. `.runtime\start.log` holds the details |
| AI provider setup did not complete | `start-all.cmd -ConfigureAI` |
| The demo did not finish | `start-all.cmd -Demo` again; it picks up where it stopped |
| Docker is not running, so starting without it | Start Docker Desktop, then `stop-all.cmd` and `start-all.cmd` |
| Startup failed | Read `.runtime\server-error.log` |

## 6. Uninstall or start fresh

| Step | Do this |
|---|---|
| 1 | *(If you use Docker)* Start **Docker Desktop** and wait for *Engine running* |
| 2 | Open the project folder and **double-click `uninstall.cmd`** (or run it in a terminal) |
| 3 | Read the list of what will be removed, then type **`UNINSTALL`** (capitals) and press Enter |
| 4 | For a fresh install, run `start-all.cmd -Install` (or use `uninstall.cmd -Reinstall` to do both at once) |

Anything other than `UNINSTALL` at step 3 cancels, and nothing is removed. **Every
application, document, user and conversation is gone afterwards** - there is no undo.
Copy anything you want to keep first (for example `.runtime\local.sqlite3` and
`.runtime\secrets` without Docker; with Docker the data lives in the
`digitalbrain-dev` volumes).

**What it removes**

| What | Where |
|---|---|
| The running server | stopped first, as `stop-all.cmd` would |
| Docker containers **and their data volumes** | the `digitalbrain-dev` project: PostgreSQL data, Redis, ClamAV signatures, the dev CA |
| Database, uploaded originals, logs, scorecard cache | `.runtime` (the SQLite database when there is no Docker) |
| AI key, signing key, generated passwords | `.runtime\secrets` (kept with `-KeepSecrets`) |
| Python environment and collected static files | `.venv`, `staticfiles` |
| Generated configuration | `config\local.toml`, `config\local.runtime.toml`, `config\local.nodocker.toml`, `.env` |

**What it keeps**

| What | Where | To remove it as well |
|---|---|---|
| The code and git history | the project folder | delete the folder after uninstalling |
| Connector credentials (Jira, GitHub, ServiceNow...) | `C:\DigitalBrain\secrets` (`connector_secret_directory`) | delete the folder; a reinstall then needs them again |
| Downloaded packages | `.runtime\uv-cache` | delete it; a reinstall downloads them again |
| Docker images | `digital-brain-postgres:16-pgvector` (built from `postgres:16-alpine`), `redis:7.4-alpine`, `clamav/clamav:1.4`, `alpine:3.20` | `docker image rm digital-brain-postgres:16-pgvector postgres:16-alpine redis:7.4-alpine clamav/clamav:1.4 alpine:3.20` |
| `uv` and the Python 3.12 it downloaded | installed for your user by setup | `uv python uninstall 3.12`, then `winget uninstall --id astral-sh.uv -e` |
| Your Claude Code login | `~\.claude` | not this project's - leave it |

**Options**

| Option | Effect |
|---|---|
| `-KeepSecrets` | Keep `.runtime\secrets`, so a reinstall does not ask for the AI key again |
| `-Reinstall` | Run `start-all.cmd -Install` straight after; `-Demo`, `-NoDocker` and `-Port` are passed on |
| `-SkipDocker` | Leave Docker's containers and volumes (only if Docker is installed but you won't start it) |
| `-Yes` | Skip the typed confirmation (for scripts) |

Examples: `uninstall.cmd -Reinstall -Demo` (fresh demo), `uninstall.cmd -KeepSecrets -Reinstall`
(fresh install, same AI key).

| Message | Fix |
|---|---|
| Docker is installed but not running | Start Docker Desktop and run it again. Its old database volume would not open with a new install's password. Use `-SkipDocker` only if you are not reinstalling with Docker |
| Uninstall did not finish | Read the message above it in the window; nothing after the failing step was removed |
| A file could not be removed (in use) | Close editors or terminals using `.venv` or `.runtime`, run `stop-all.cmd`, then uninstall again |

More detail: [`README.md`](README.md) (local) and [`deploy/README.md`](deploy/README.md) (VPS).
