# Amun Coder GitHub App (`amun_coder_gh_app`)

GitHub App integration for Hermes Agent: ten focused tools with per-request repository-scoped tokens and compact responses. No raw REST tool.

## Tools

| Tool | GitHub request |
|---|---|
| `github_identity` | `GET /app`, `GET /installation/repositories` |
| `list_issues` | `GET /repos/{owner}/{repo}/issues` |
| `issue_read` | `GET /repos/{owner}/{repo}/issues/{issue_number}` (only `method=get`) |
| `create_issue` | `POST /repos/{owner}/{repo}/issues` |
| `add_issue_comment` | `POST /repos/{owner}/{repo}/issues/{issue_number}/comments` |
| `create_pull_request_review` | `POST /repos/{owner}/{repo}/pulls/{pullNumber}/reviews` (`GET .../pulls/{pullNumber}` first only when `commitID` is given) |
| `merge_pull_request` | `PUT /repos/{owner}/{repo}/pulls/{pullNumber}/merge` |
| `list_pull_requests` | `GET /repos/{owner}/{repo}/pulls` |
| `pull_request_read` | `GET /repos/{owner}/{repo}/pulls/{pullNumber}` (only `method=get`) |
| `create_pull_request` | `POST /repos/{owner}/{repo}/pulls` |

`issue_read` fetches comments only when the AI sets `include_comments=true`. For a pull request these are the conversation comments, not reviews.

Output fields are listed in `amun_coder.md`.

## Setup

Hermes sets `HERMES_HOME`; it defaults to `~/.hermes`.

### 1. Copy the plugin into the plugins folder

```bash
mkdir -p "$HERMES_HOME/plugins"
cp -R /home/hermes/projects/github-apps/amun_coder_gh_app "$HERMES_HOME/plugins/amun_coder_gh_app"
```

### 2. Copy the private key file into the secrets folder

`$HERMES_HOME/secrets` is an absolute location, not a variable you need to set. For the default profile it is exactly `/home/hermes/.hermes/secrets/`. The plugin refuses anything outside it:

```bash
mkdir -p /home/hermes/.hermes/secrets
cp /path/to/amun-coder.pem /home/hermes/.hermes/secrets/amun-coder.pem
```

### 3. Enable the plugin

```bash
hermes plugins enable amun_coder_gh_app
```

### 4. Set the plugin variables

```bash
hermes plugins config amun_coder_gh_app
```

Hermes prompts for the values declared in the manifest:

- `AMUN_CODER_GH_APP_CLIENT_ID` — the App client ID.
- `AMUN_CODER_GH_APP_INSTALLATION_ID` — the installation ID.
- `AMUN_CODER_GH_APP_PRIVATE_KEY_PATH` — `amun-coder.pem` (a file name resolves to `$HERMES_HOME/secrets/`; absolute paths are accepted only inside `$HERMES_HOME/secrets`).

### 5. Check

```bash
hermes amun_coder_gh_app check --repo OWNER/REPO
```

## Reviews and merges

- `create_pull_request_review`: `commitID` is optional; when given (full commit SHA — 40 characters for SHA-1 repos, 64 for SHA-256 repos), the live PR head is checked first and a mismatch is refused with `stale_head`. When omitted, GitHub reviews the latest head. `event` is required and must be `COMMENT` — the only supported review action; `body` is required.
- `merge_pull_request`: `expectedHeadSha` is optional and sent as `sha` only when given; `merge_method` (`squash`, `merge`, `rebase`) is sent only when given, so GitHub's default applies otherwise.
- Write approval is handled by your existing approval plugin.

## Security

- Fresh RS256 App JWT and repository-scoped installation token per request; no token cache.
- The private key is never read by the plugin: signing runs through the system `openssl` binary via stdin/stdout pipes, passing only the key path. No key bytes enter the Hermes process.
- JWTs, PEM blocks, and GitHub credentials are scrubbed from results, errors, and audit records; responses are capped at 20,000 characters.
- API, token, and Git actions are audited in `$HERMES_HOME/logs/github_app_audit.jsonl`.
- Audit log guardrail: before every tool call the plugin counts the log's lines. At 50 or more the call is refused before any GitHub request with a clear error asking to clear the log; nothing is appended while blocked, so the log stays until you clear it.
- No Python crypto dependency at runtime; signing uses the preinstalled `openssl` CLI.

## Operator commands

```bash
hermes amun_coder_gh_app check --repo OWNER/REPO
hermes amun_coder_gh_app git clone https://github.com/OWNER/REPO.git
hermes amun_coder_gh_app git push origin main
```

The Git helper authenticates with a fresh App token and sets the commit identity to the App's bot account. These commands are not agent tools.

## Tests

From this directory:

```bash
python3 -m unittest discover -s tests -v
```

Tests use local fake GitHub responses and do not contact GitHub.
