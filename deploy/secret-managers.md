# Supplying credentials from a secret manager

Digital Brain reads every secret from a file, never from an environment variable
or the database. So a secret manager plugs in without any change to the
product: something you run writes the value into a file, and the platform
reads that file the next time it needs the credential.

This guide covers Vault, AWS Secrets Manager and Azure Key Vault for the Docker
Compose deployment in `README.md`.

## The rules a file must meet

| Rule | Why |
|---|---|
| One value per file, nothing else in it | `read_secret` takes the whole file, with surrounding whitespace removed |
| Named `<credential>_<application id>`, for example `claude_6f0c…` or `jira_6f0c…` | The name is how an application finds its own credential. Settings → Credentials shows each file name |
| Mode `0600`, owned by uid `10001` (the `brain` user) | A file anyone else can read is refused |
| Written into `/run/secrets` inside the `app` container | That is `secret_directory`. A file there always wins over one typed into the browser |

The platform's own secrets (`django_secret_key`, `database_password`,
`redis_password`) go in the `platform-secrets` volume instead, as `README.md`
§4 says.

## How a change takes effect

- **Application credentials** (model providers, Jira, GitHub, ServiceNow, AWX)
  are read again on every use. Replacing the file rotates the credential with
  no restart.
- **Platform secrets** are read at start. Replace them in `platform-secrets`
  and deploy again. For the signing key, keep the old value beside it as
  `django_secret_key_previous`, as `README.md` describes.
- In the split deployment (`docker-compose.scale.yaml`), `app` mounts
  `/run/secrets` writable, and `worker` and `sandbox` read the same volume. A
  file written through `app` reaches all three at once.

Settings → Credentials shows how long ago each file changed, and marks one
unchanged for 90 days **Rotate**. It reads the file's modification time, never
its value, so a secret manager that replaces the file resets the count.

## Writing a file safely

Write to a temporary name, then rename. A reader then sees either the old value
or the new one, never half a file:

```bash
write_secret() {  # usage: write_secret <file name>   (value on standard input)
  docker compose exec -T app sh -c \
    "umask 077 && cat > /run/secrets/.$1.new && mv /run/secrets/.$1.new /run/secrets/$1"
}
```

`docker compose exec` runs as the container's user (uid 10001), and `umask 077`
gives mode 0600, so both permission rules hold without a `chown`.

## Vault

Run Vault Agent on the host with a template per credential. The agent
re-renders the file when the secret changes. Point `destination` at a host
folder, then add that folder to the `app` service as a bind mount at
`/run/secrets` in place of the `platform-secrets` volume:

```hcl
template {
  contents    = "{{ with secret \"secret/data/digital-brain/claude\" }}{{ .Data.data.value }}{{ end }}"
  destination = "/srv/digital-brain/secrets/claude_<application id>"
  perms       = "0600"
}
```

The folder's files must be owned by uid 10001. Run the agent as that uid, or
`chown` the folder once and let the agent keep ownership. If you would rather
keep the volume, render to a staging folder and copy each file in with
`write_secret`.

## AWS Secrets Manager

Fetch on a schedule (a systemd timer or cron) and write with `write_secret`:

```bash
aws secretsmanager get-secret-value \
  --secret-id digital-brain/claude \
  --query SecretString --output text \
  | write_secret "claude_<application id>"
```

Give the host's role `secretsmanager:GetSecretValue` on those secrets only.

## Azure Key Vault

```bash
az keyvault secret show \
  --vault-name <vault> --name digital-brain-claude \
  --query value -o tsv \
  | write_secret "claude_<application id>"
```

Sign the host in with a managed identity that can only read secrets
(`Key Vault Secrets User`).

## What this does not do

- The platform never connects to a secret manager itself. A second place a
  secret could live would weaken the "secrets live in files" rule, so the
  manager writes the files.
- Nothing here rotates a credential in the system it belongs to (a new Jira
  token, a new API key). Make the new value there, store it in the manager,
  and the next sync writes it.
- Removing a file from the manager does not remove it from `/run/secrets`.
  Delete the file too, or the last value keeps working.
