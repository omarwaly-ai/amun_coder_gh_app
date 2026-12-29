# Amun Coder GitHub App — Phase 1 Plugin Manual

Complete technical reference for `amun_coder_gh_app`, a Hermes Agent plugin that exposes ten focused GitHub App tools. Read this document and you can develop, customize, or update the plugin without reading the full source.

## Index

1. [Overview](#1-overview)
2. [Repository layout](#2-repository-layout)
3. [Plugin manifest](#3-plugin-manifest)
4. [Registration flow](#4-registration-flow)
5. [Configuration and credentials](#5-configuration-and-credentials)
6. [Authentication chain](#6-authentication-chain)
7. [HTTP transport](#7-http-transport)
8. [Tool reference](#8-tool-reference)
9. [Request pipeline](#9-request-pipeline)
10. [Response pruning](#10-response-pruning)
11. [Git wrapper](#11-git-wrapper)
12. [Operator CLI](#12-operator-cli)
13. [Audit logging](#13-audit-logging)
14. [Security model](#14-security-model)
15. [Testing](#15-testing)
16. [Customization guide](#16-customization-guide)
17. [Deployment](#17-deployment)
18. [Dependencies and limitations](#18-dependencies-and-limitations)
19. [Maintenance](#19-maintenance)

## 1. Overview

1. The plugin integrates a GitHub App with Hermes Agent.
2. It exposes exactly ten tools to the AI. There is no raw REST tool; the AI cannot choose arbitrary endpoints or methods.
3. Every request authenticates with a fresh installation token minted through a fresh RS256 App JWT. Nothing is cached.
4. The private key never enters the Hermes process. Signing is delegated to the system `openssl` binary through stdin/stdout pipes.
5. All outputs are pruned, size-capped at 20,000 characters, and scrubbed of secrets before reaching the AI.
6. Package name: `amun_coder_gh_app`. Toolset name: `amun_coder_gh_app`.

### 1.1 Request flow (one tool call)

1. Hermes dispatches the tool with a JSON arguments object.
2. The tool handler validates arguments and builds one API operation.
3. `GitHubAppAuth.request()` mints an installation token (JWT signed by openssl, then POST to GitHub).
4. `UrllibClient` sends the API request with the token as `Authorization: Bearer`.
5. `prune_response()` reduces the response to allowed fields.
6. The wrapper scrubs secrets and returns compact JSON to the AI.

## 2. Repository layout

| Path | Purpose |
|---|---|
| `plugin.yaml` | Manifest Hermes reads at load time. |
| `__init__.py` | Root marker; exposes the package. |
| `amun_coder_gh_app/__init__.py` | `register(ctx)`: registers the CLI command and the ten tools. |
| `amun_coder_gh_app/config.py` | Environment loading, key path validation, config dataclass. |
| `amun_coder_gh_app/auth.py` | JWT signing, installation tokens, secret scrubbing, audit writer. |
| `amun_coder_gh_app/client.py` | HTTPS transport: redirects, pagination, size cap, rate limits. |
| `amun_coder_gh_app/tools.py` | Tool schemas, argument validation, tool handlers. |
| `amun_coder_gh_app/prune.py` | Field allowlists, noise stripping, 20,000-character clamp. |
| `amun_coder_gh_app/git_wrapper.py` | Operator `git` command with App-token authentication. |
| `amun_coder_gh_app/cli.py` | Operator `check` and `git` commands. |
| `tests/` | 97 unit tests with a local fake GitHub server. No live API calls. |
| `docs/plugin_manual.md` | This document. |

## 3. Plugin manifest

File: `plugin.yaml`.

1. `name: amun_coder_gh_app`, `version: 1.0.0`, `manifest_version: 2`, `api_version: 1`.
2. `kind: standalone`; `provides_tools` lists the ten tool names (toolset = `amun_coder_gh_app`, set in code).
3. `python_dependencies`: `cryptography==50.0.2`. Used by tests only at present; the runtime needs no Python crypto because signing uses `openssl`.
4. `requires_env` declares three variables. Hermes prompts for them during install and through `hermes plugins config <name>`; all three are stored in the profile's `.env`.

| Variable | Secret flag | Meaning |
|---|---|---|
| `AMUN_CODER_GH_APP_CLIENT_ID` | false | JWT issuer (the App's Client ID). |
| `AMUN_CODER_GH_APP_INSTALLATION_ID` | false | Numeric installation ID. |
| `AMUN_CODER_GH_APP_PRIVATE_KEY_PATH` | true | PEM file name or absolute path inside `$HERMES_HOME/secrets`. |

## 4. Registration flow

File: `amun_coder_gh_app/__init__.py`. Hermes calls `register(ctx)` when the plugin loads.

1. Register one CLI command named `amun_coder_gh_app` (operator only, never an agent tool) with subcommands `check` and `git`.
2. Register all ten tools into toolset `amun_coder_gh_app` — unconditionally.
3. Credentials are NOT read or validated at registration. Every handler loads and validates the config when it runs, so enabling the plugin and fixing configuration never requires a session restart.
4. An unconfigured or misconfigured tool call returns a structured `configuration_error` result; the next call after fixing the config succeeds.
5. `env` and `home` parameters exist for test injection only; production registration ignores them.

## 5. Configuration and credentials

File: `amun_coder_gh_app/config.py`.

1. `load_github_env()` reads the three variables through Hermes' secret scope (`agent.secret_scope.get_secret`), falling back to `os.environ`. Only this plugin's prefixed names are read.
2. Legacy unprefixed `GITHUB_APP_*` variables are ignored. Inline key (`AMUN_CODER_GH_APP_PRIVATE_KEY`) and command-based key (`..._PRIVATE_KEY_CMD`) are rejected with `ConfigurationError` if present.
3. `_installation_id()` accepts positive ASCII digits only.
4. `_resolve_key_path(raw_path, secrets_dir)`:
   1. Rejects `..` segments.
   2. Resolves relative names against `$HERMES_HOME/secrets`.
   3. Requires the resolved path to stay inside `secrets`.
   4. Requires a regular file (follows symlinks; rejects missing paths).
5. `load_config()` returns `GitHubAppConfig(client_id, installation_id, private_key_path, secrets_dir)`. The dataclass holds paths only, never key material.
6. `validate_key_file(config)` re-runs the path checks before every signing, without reading the file.
7. `hermes_home()` resolves the active profile home (`hermes_constants.get_hermes_home()`, then `HERMES_HOME`, then `~/.hermes`).

## 6. Authentication chain

File: `amun_coder_gh_app/auth.py`. Two token layers, both fresh per operation.

### 6.1 App JWT via openssl

`build_app_jwt(config, now=None)`:

1. `validate_key_file(config)` re-checks the key path.
2. Build header `{"alg":"RS256","typ":"JWT"}` and claims `{"iat": now-60, "exp": now+540, "iss": client_id}`.
3. Base64url-encode both without padding (`_b64url`, RFC 7515) and join as `header.claims`.
4. Locate `openssl` with `shutil.which`; missing openssl raises `ConfigurationError`.
5. Run `openssl dgst -sha256 -sign <key_path>` with the signing input on stdin and `timeout=10`. The key crosses the boundary as a path only; its bytes never enter Python.
6. On failure: timeout or non-zero exit raise `GitHubAuthError`; stderr passes through `scrub_text` first.
7. Append `_b64url(signature)` to produce the final JWT string.

Security properties of this design:

1. Zero key bytes in the Hermes process at any time.
2. Zero new persistent copies: no temp files, no signer scripts, no caches.
3. PyJWT was removed from the runtime; its in-process copies of the key were the vulnerability this design eliminates.
4. The only transient copy lives inside the short-lived `openssl` process, which the kernel erases on exit.

### 6.2 Installation tokens

`GitHubAppAuth` (per-request object, no state retained):

1. `mint_installation_token(owner=None, repo=None)`:
   1. `build_app_jwt()` signs a fresh JWT.
   2. `POST /app/installations/{installation_id}/access_tokens` with the JWT; body `{"repositories": [repo]}` when a repo is given, else `{}`.
   3. Validates the response contains a non-empty `token` string.
   4. Returns `InstallationToken(token, expires_at, installation_id, repo_label)`.
2. `app_request(method, endpoint)`: app-level request authenticated with the JWT itself (used for `GET /app`).
3. `request(method, endpoint, ...)`: the standard path. Extracts `owner/repo` from the endpoint (or accepts explicit routing), mints a repo-scoped token, performs the API call, audits the result, and deletes the token in a `finally` block.
4. Error audit records are written on both success and failure paths. A token-mint failure is marked with `stage: token_mint` in the error details; other request failures default to `stage: api_request` in `_error_result`, so the caller can tell which stage failed.

## 7. HTTP transport

File: `amun_coder_gh_app/client.py`. Class `UrllibClient`, stdlib only.

1. Base URL fixed to `https://api.github.com`; `validate_api_base()` rejects credentials, query strings, fragments, backslashes, and percent-signs in the host.
2. `validate_endpoint()` requires a path starting with `/`, rejects full URLs, schemes, fragments, traversal segments, and control characters.
3. Standard headers: `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, `User-Agent: hermes-github-app/1.0.0`, plus `Authorization: Bearer <token>` when a token is supplied.
4. Redirects are blocked (`_NoRedirectHandler` raises on any 3xx) with one exception: `GET .../actions/.../logs` 302s are followed to an HTTPS location without credentials (`_download_log`), never to a non-HTTPS or credentialed URL.
5. `GET` requests get `per_page` normalized to 15 unless the caller sets it (clamped 1-100).
6. Response bodies are hard-capped at 5 MB (`max_response_bytes`); larger responses raise `response_too_large`.
7. Every response captures `Retry-After`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, and `X-RateLimit-Resource` into `HttpResponse.rate_limit`; these propagate to tool output.
8. `next_page` is parsed from the `Link` header and re-validated against the API origin (no open redirects through pagination).
9. HTTP errors raise `GitHubError` carrying GitHub's message, status code, prunable details, and rate-limit info.

## 8. Tool reference

File: `amun_coder_gh_app/tools.py`. Schemas in `TOOL_SPECS`, handlers in `TOOL_HANDLERS`. Every handler returns a scrubbed JSON string.

Common argument rules:

1. `owner` and `repo` are separate arguments; both match `[A-Za-z0-9_.-]+`; `.` and `..` are rejected (`invalid_repo`).
2. `issue_number` and `pullNumber` must be positive integers. Booleans, floats (including `1.9`), and non-numeric strings are rejected with `invalid_argument`; digit strings are accepted. `per_page` and `page` follow the same rule.
3. SHAs (`commitID`, `expectedHeadSha`) are optional; when given they must be exactly 40 hex characters.
4. Unknown arguments are rejected (`additionalProperties: false` plus an explicit allowlist).

### 8.1 github_identity

1. Inputs: none.
2. Calls `GET /app` for the slug, mints an installation token (its response carries the App's granted `permissions` object), then `GET /installation/repositories?per_page=100`.
3. Output: `result.slug`, `result.permissions` (the App's granted permission set, verbatim from the token mint; omitted when empty), `result.repositories[].full_name`, plus `has_more`/`next_page` when present. No `rate_limit` — it belongs to operational calls only.

### 8.2 list_issues

1. Inputs: `owner`, `repo` (required); optional `state` (open/closed/all, default open), `labels` (comma-separated string, example `bug,ui` — arrays are rejected), `sort` (created/updated/comments), `direction` (asc/desc), `since` (ISO 8601), `per_page` (1-100, default 30), `page`.
2. Calls `GET /repos/{owner}/{repo}/issues`.
3. Output fields per issue: `number, title, body, state, user.login, labels[].name/description, assignees[].login, comments, created_at, updated_at, pull_request`.
4. `has_more`/`next_page` indicate further pages; `page` fetches a specific page; the tool never auto-paginates.

### 8.3 issue_read

1. Inputs: `method`, `owner`, `repo`, `issue_number` (required); `include_comments` (boolean, default false). Only `method=get` is supported; other methods return `invalid_argument`.
2. Calls `GET /repos/{owner}/{repo}/issues/{issue_number}`; output is the REST-verified MinimalIssue subset (number, title, body, state, state_reason, draft, locked, html_url, user.login, author_association, labels, assignees, milestone.title, comments, reactions, created_at, updated_at, closed_at, closed_by.login, issue_type, sub_issues_summary), kept only when present.
3. With `include_comments=true`, additionally calls `GET .../issues/{issue_number}/comments?per_page=100` and returns `{"issue": ..., "comments": ...}`.
4. For pull requests this returns conversation comments only, not reviews.

### 8.4 create_issue

1. Inputs: `owner`, `repo`, `title` (required); optional `body`.
2. Calls `POST /repos/{owner}/{repo}/issues`.
3. Output fields: `id, html_url, number`.

### 8.5 add_issue_comment

1. Inputs: `owner`, `repo`, `issue_number`, `body` (required, non-empty).
2. Calls `POST /repos/{owner}/{repo}/issues/{issue_number}/comments` (works on issues and PRs).
3. Output fields: `id, html_url`.

### 8.6 create_pull_request_review

1. Inputs: `owner`, `repo`, `pullNumber` (required); optional `body`, `commitID` (full 40-char SHA).
2. `event` is required and must be `COMMENT` — the only supported review action. `body` is required.
3. Safety gate, only when `commitID` is given: first `GET /repos/{owner}/{repo}/pulls/{pullNumber}` and compare its live `head.sha` (case-insensitive) with `commitID`. Any mismatch raises `stale_head` and nothing is submitted. When `commitID` is omitted, no head fetch happens and GitHub reviews the latest head.
4. Calls `POST /repos/{owner}/{repo}/pulls/{pullNumber}/reviews`.
5. Output fields: `id, state, html_url`.

### 8.7 merge_pull_request

1. Inputs: `owner`, `repo`, `pullNumber` (required); optional `merge_method` (squash/merge/rebase, sent only when given), `commit_title`, `commit_message`, `expectedHeadSha` (full 40-char SHA, sent as `sha` only when given).
2. Calls `PUT /repos/{owner}/{repo}/pulls/{pullNumber}/merge`; when `sha` is given, GitHub itself refuses a stale head with 409.
3. Output fields: `merged, message, sha`.

### 8.8 list_pull_requests

1. Inputs: `owner`, `repo` (required); optional `state`, `head`, `base`, `sort` (created/updated/popularity/long-running), `direction`, `per_page`, `page`.
2. Calls `GET /repos/{owner}/{repo}/pulls`.
3. Output fields per PR: the MinimalPullRequest set, including `head.ref` + `head.sha` and `base.ref` + `base.sha`.

### 8.9 pull_request_read

1. Inputs: `method`, `owner`, `repo`, `pullNumber` (required). Only `method=get` is supported; other methods return `invalid_argument`.
2. Calls `GET /repos/{owner}/{repo}/pulls/{pullNumber}`; output is the MinimalPullRequest set. `head.sha` is the value to pass as `commitID` (review) or `expectedHeadSha` (merge).

### 8.10 create_pull_request

1. Inputs: `owner`, `repo`, `title`, `head`, `base` (required); optional `body`, `draft`.
2. Calls `POST /repos/{owner}/{repo}/pulls`.
3. Output fields: `id, html_url, number`.

## 9. Request pipeline

`execute_api()` in `tools.py` is the single funnel every tool uses.

1. Validate the argument shape: only `endpoint, method, params, body, all_pages` are accepted.
2. `method` must be GET, POST, PUT, PATCH, or DELETE.
3. `all_pages` is boolean and GET-only. When true, it follows `next_page` links, merging list results, with loop detection via a `seen` set. Merging requires every page to be a list (or a dict with a matching list field).
4. `body` may be a dict or a JSON-encoded string.
5. `prune_response(data, endpoint, method)` receives the HTTP method so each route can pair an action with a path; there is no per-call field selection.
6. Result envelope: `{"success": true, "status_code": ..., "result": <pruned>, "has_more": ..., "next_page": ..., "rate_limit": ...}`.
7. `_run_tool()` wraps every handler: builds config/client/audit-log lazily, converts exceptions through `_error_result()` into structured errors (`invalid_argument`, `invalid_repo`, `stale_head`, `configuration_error`, `authentication_error`, `internal_error`, or GitHub's own code), clamps the whole envelope with `clamp_context()`, and scrubs the final JSON string.

## 10. Response pruning

File: `amun_coder_gh_app/prune.py`. Three layers, applied in order.

### 10.1 Field allowlists

Every endpoint's minimal output lives in `prune.py` and nowhere else. `_ROUTED_SCHEMAS` entries are `(method, pattern, schema)` triples; a route applies only when both the action and the path match:

1. `GET /installation/repositories` → `repositories[].full_name`.
2. `GET .../issues` → issue list-item schema (number, title, body, state, user.login, labels, assignees, comments, created_at, updated_at, pull_request).
3. `POST .../issues` → `id, html_url, number`.
4. `GET .../issues/{n}` → issue schema (REST-verified MinimalIssue subset).
5. `GET .../issues/{n}/comments` → `id, user.login, body, created_at, updated_at`.
6. `POST .../issues/{n}/comments` → `id, html_url`.
7. `GET .../issues/{n}/timeline` → timeline event schema.
8. `GET .../pulls` and `GET .../pulls/{n}` → MinimalPullRequest schema (`head`/`base` keep `ref` + `sha`).
9. `POST .../pulls` → `id, html_url, number`.
10. `PUT .../pulls/{n}/merge` → `merged, message, sha`.
11. `POST .../pulls/{n}/reviews` → `id, state, html_url`.
12. `GET .../pulls/{n}/reviews` → review schema (`id, user.login, state, body, submitted_at, commit_id`).
13. `GET .../pulls/{n}/comments` → review-comment schema.
14. `GET .../commits/{sha}/check-runs` → check-run schema.

Unmatched endpoints and error bodies (empty method) fall through to `_strip_noise()`, so GitHub's `errors` array and `documentation_url` survive in error results.

### 10.2 Noise stripping

`_strip_noise()` removes `_BANNED_KEYS` (`node_id`, `_links`, `avatar_url`, all `*_url` boilerplate, `reactions`, `body_html`, `body_text`, ...) and collapses actor objects (`user`, `sender`, `author`, `assignee`, `actor`, `closed_by`) to their `login` string.

### 10.3 Size clamp

`_clamp_size()` enforces a 20,000-character serialized ceiling (target 19,500):

1. Lists: binary-search the largest prefix that fits, append `_notice` with kept/total counts.
2. Dicts: clamp the largest list field the same way.
3. Objects: iteratively truncate the longest string value, then fall back to truncated serialized text under `data`, always with a `_notice`.

`clamp_context()` applies the same ceiling to the entire tool envelope, so no tool output can exceed the limit regardless of origin.

## 11. Git wrapper

File: `amun_coder_gh_app/git_wrapper.py`. Implements `hermes amun_coder_gh_app git <args...>` (operator command, not an agent tool).

1. Repository detection: a GitHub HTTPS URL argument, else `git config --get remote.<name>.url` (name defaults to `origin`; `-C`, `--git-dir`, `--work-tree`, `--namespace`, `-c` prefixes are preserved).
2. Remote must be `https://github.com` with no embedded credentials and exactly `owner/repo` in the path.
3. Bot identity: `GET /app` for the slug, then `GET /users/{slug}[bot]` for the numeric ID; commits are authored as `{slug}[bot] <id>+{slug}[bot]@users.noreply.github.com`.
4. Authentication: mint a fresh repo-scoped installation token, base64 it as `x-access-token:<token>`, and inject `GIT_CONFIG_KEY_{n}=http.https://github.com/.extraheader` / `GIT_CONFIG_VALUE_{n}=AUTHORIZATION: basic <b64>` into the child environment. The token never appears on argv.
5. Child hardening: `GIT_TERMINAL_PROMPT=0`, all git trace/verbose variables off, `GIT_ASKPASS`/`SSH_ASKPASS` removed from the child environment.
6. Output scrubbing: stdout and stderr pass through `scrub_text` plus explicit replacement of the basic-auth string and raw token with `[redacted]`.
7. Cleanup: the token is deleted from the parent's environment copy in a `finally` block.

## 12. Operator CLI

File: `amun_coder_gh_app/cli.py`. Registered as `hermes amun_coder_gh_app`.

1. `check [--repo OWNER/REPO]`: loads config, performs `GET /app`, mints an installation token, optionally probes `GET /repos/{owner}/{repo}`. Prints a JSON verdict (`success`, `configuration`, `private_key: "valid PEM"`, `app.slug`, `installation_id`, token mask, repository access). Exit code 0 on success, 1 on failure with a scrubbed one-line error.
2. `git <args...>`: forwards to the git wrapper (section 11).
3. All errors print scrubbed, single-line messages; unexpected exceptions print only the exception class name.

## 13. Audit logging

File: `amun_coder_gh_app/auth.py`, `append_audit()`.

1. Destination: `$HERMES_HOME/logs/github_app_audit.jsonl` (overridable in tests).
2. One JSON object per line: `ts, pid, uid, action (api|token|git), method, endpoint path, installation_id, repo, token_mask, status_code, outcome`.
3. Every line passes through `scrub_text` before writing.
4. Write hardening: `O_APPEND|O_CREAT|O_NOFOLLOW`, mode `0600`, regular-file check via `fstat`, `flock` exclusive lock, short-write retry loop via `memoryview`.
5. Token masks use `mask_secret()`: first 4 and last 4 characters for values of length 10 or more, otherwise `****`.
6. Calls rejected before any HTTP request (`invalid_argument`, `invalid_repo`, or a configuration error) are also recorded by `_run_tool()` with `action: tool_validation`, `method: LOCAL`, and `outcome: configuration_error`, so rejected calls are not invisible in the log.

## 14. Security model

### 14.1 Key material lifecycle

1. The PEM exists only as the operator's file under `$HERMES_HOME/secrets` (any mode; no enforcement).
2. The plugin resolves and validates the path but never opens the file.
3. `openssl` reads the file, signs, and exits; the kernel reclaims its memory.
4. Nothing derived from the key persists anywhere.

### 14.2 Secret scrubbing

`scrub_text()` (`auth.py`) removes, in order:

1. Complete PEM blocks (`-----BEGIN ... PRIVATE KEY-----` through the END marker).
2. GitHub tokens `gh[opsur]_...` and `github_pat_...`.
3. JWT-shaped strings (`eyJ...` three segments).
4. Bare `-----BEGIN ... PRIVATE KEY-----` headers.

Applied to: tool results, tool errors, git stdout/stderr, audit lines, CLI output, and openssl stderr before it enters an error message.

### 14.3 Network hardening

1. HTTPS only; redirects blocked except the credential-free Actions log case.
2. Pagination and log-redirect targets must stay on the API origin or be clean HTTPS.
3. 5 MB response cap; 20,000-character output cap.

### 14.4 Trust boundaries

1. Tools are agent-callable; `check` and `git` are operator-only.
2. The plugin registers no write-approval hook; the operator's existing approval plugin governs write actions.
3. Write tools (`create_issue`, `add_issue_comment`, `create_pull_request_review`, `merge_pull_request`, `create_pull_request`) are guarded by argument validation; reviews and merges additionally check the head SHA when one is supplied.

## 15. Testing

Location: `tests/`. Run from the plugin root:

```bash
python3 -m unittest discover -s tests -v
```

1. `https_server.py`: local threaded fake GitHub (fixtures, auth verification, redirects).
2. `test_auth.py`: RS256 signature verified against the public key, exact claim times, openssl-absent and deleted-key fail-closed paths, masking, audit writer (symlink rejection, non-regular file, short writes).
3. `test_config.py`: env parsing, path containment, invalid installation IDs, prohibited key sources, `validate_key_file`.
4. `test_client.py`, `test_http_tools.py`: transport behavior, redirects, pagination.
5. `test_tools.py`, `test_focused_tools.py`: per-tool argument validation, field selection, audit-log contents.
6. `test_git_wrapper.py`: remote parsing, bot identity, header injection, scrubbing (uses a fake git executable).
7. `test_cli.py`, `test_registration.py`: CLI wiring and plugin registration gating.
8. No test contacts github.com.

## 16. Customization guide

### 16.1 Add a new tool

1. Define a schema in `tools.py` with `_tool_schema(name, description, properties, required)`; set `additionalProperties: false`.
2. Add the handler function following the existing pattern: validate arguments, call `execute_api()` with an endpoint, method, and optional body.
3. Register it in both `TOOL_SPECS` and `TOOL_HANDLERS`.
4. Add the name to `provides_tools` in `plugin.yaml`.
5. Add the endpoint's output fields as a `(method, pattern, schema)` entry in `_ROUTED_SCHEMAS` in `prune.py`.
6. Add tests; run the suite.

### 16.2 Change output fields

1. All selection lives in `prune.py`: edit the schema dict in `_ROUTED_SCHEMAS` (matched by method + path).
2. Noise keys: extend `_BANNED_KEYS`; actor collapsing: extend `_ACTOR_KEYS`.

### 16.3 Naming rules for sibling plugins

1. Tool names are unique per Hermes profile. A second plugin registering an existing name is refused with a warning unless it sets `override=True` plus operator consent (`plugins.entries.<id>.allow_tool_override: true`), which replaces, never duplicates.
2. Prefix every tool name with the plugin identity (for example `amun_reviewer_review_pr`) when another GitHub App plugin may live in the same profile.
3. Separate profiles are fully isolated: own registry, own `.env`, own `plugins/` and `secrets/` folders. Cross-profile installs need no renaming.
4. Keep `requires_env` names prefixed with the plugin name for the same reason.

### 16.4 Port to another GitHub App

1. Duplicate the plugin directory.
2. Global-replace the package name, the env prefix `AMUN_CODER_GH_APP_`, the toolset name, and the CLI command name.
3. Keep the seven-step flow in section 6 intact; only names change.

## 17. Deployment

1. Copy the plugin into the profile's plugins folder:

```bash
mkdir -p "$HERMES_HOME/plugins"
cp -R /home/hermes/projects/github-apps/amun_coder_gh_app "$HERMES_HOME/plugins/amun_coder_gh_app"
```

2. Put the private key in place (Hermes does not create `secrets/`; the plugin requires it there):

```bash
mkdir -p "$HERMES_HOME/secrets"
cp /path/to/amun-coder.pem "$HERMES_HOME/secrets/amun-coder.pem"
```

3. Enable and configure (Hermes prompts for the three `requires_env` values and writes them to the profile's `.env` itself):

```bash
hermes plugins enable amun_coder_gh_app
hermes plugins config amun_coder_gh_app
```

4. Verify:

```bash
hermes amun_coder_gh_app check --repo OWNER/REPO
```

5. Multi-profile deployment: repeat per profile. Each profile keeps its own `.env`, `plugins/`, and `secrets/`; the key file must be copied into each profile's `secrets/`.

## 18. Dependencies and limitations

1. Runtime Python dependencies: none for crypto; `cryptography` is declared for the test suite.
2. System dependency: `openssl` CLI must be on PATH; the plugin fails closed without it.
3. Only github.com HTTPS is supported; no GitHub Enterprise endpoints.
4. Issue and PR listing return one page per call; use the `page` parameter or follow `next_page`.
5. The 20,000-character output ceiling is absolute; large payloads arrive truncated with `_notice` markers.
6. No webhook, no Actions triggering, no release or file-content tools; the ten tools are the entire surface.
7. Tools are always registered; only their per-call results depend on valid credentials.

## 19. Maintenance

1. The plugin directory is tracked in git from baseline commit `91400b4`.
2. Revert the openssl-signing change: `git revert 68a37d9`.
3. Revert the 0600-permission removal: `git revert 6ded727`.
4. Regenerate bytecode implicitly on next run; never commit `__pycache__`.
5. After any change: run the test suite (section 15) and update this manual plus `README.md` in the same commit.
