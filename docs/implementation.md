1.# Implementation Rristrections

2. **A required outcome is not permission to choose any implementation.** You wanted zero persistent key material; I expanded that into an OS-based design instead of staying within your approved boundaries.

3. **Stop when the requirement conflicts with the current implementation.** I should have explained the limitation and waited for a clear, specific decision instead of implementing and defending an architecture.

4. **Do not change the threat model without explicit written approval.** Processes, daemons, accounts, helpers, directories, and external services all require separate approval.

5. **Do not make unverifiable security claims.** Passing tests does not prove absolute memory erasure or safety of a real GitHub deployment.

6. **Do not copy conventions blindly.** Old plugin code and reference code must be verified against Hermes and your current requirements.

7. **Keep the impact radius small.** I over-engineered a simple requirement, consumed unnecessary time, and damaged trust around a high-risk private key.


# Implementation Plan Phase 2

Summary (5 points):
1. Rename tools to MCP names.
2. Input schemas from MCP, every field verified against the REST API docs.
3. Add list_pull_requests + pull_request_read + create_pull_request; head.sha in PR outputs.
4. commitID + expectedHeadSha optional per MCP/REST.
5. All minimal output lives in prune.py (method + path routes); per-call required_fields removed.

## Rules

1. Github MCP is the only source of truth for tools, fields, input schema, minintal output.
   - MCP source: https://github.com/github/github-mcp-server/tree/02c1b651d4bb8f72d94929743d69968ed351700b
2. Verification source for every tool (input parameters and response fields): the GitHub REST API docs at https://docs.github.com/en/rest . A field is used only if it exists in the REST endpoint's real parameters or real response. MCP features that REST does not have on the same endpoint are dropped (GraphQL-only params, MCP-constructed outputs, params that belong to other endpoints).
3. NEVER go beyoed what is written, and read AGENTS.md for more instructions to work with the user.

Line numbers: "(pinned)" = verified in the raw file at commit 02c1b651. "TBC" = literal confirmed in that file, exact line position to be confirmed before editing. Every tool below has one complete tool definition in JSON — `name` + `description` + `parameters` in the plugin's own `_tool_schema` format.

## issues from Phase 1

1. SHA dead-end. `commit_id` + `expected_head_sha` required (`tools.py:111`, `tools.py:123`). No PR read/list tools exist (`tools.py:126-134`, `tools.py:594-602`), so no output returns `head.sha`. Review fetches `head.sha` internally and discards it (`tools.py:534-548`). Live test: review + merge could not run.
2. Dead output field. Merge keep-list has `html_url` (`tools.py:588`); the merge response has only `merged`, `message`, `sha` (REST response schema).
3. Audit gap. `_repo` rejects before any HTTP call (`tools.py:257-267`); `invalid_repo` calls are never logged (live test: `../etc` absent from audit log).
4. Error stage invisible. Nonexistent repo fails at token mint (422) before the issues endpoint is called; the caller cannot tell which stage failed (live test: expected 404, got 422).
5. Dual-path output shaping. Minimal output is decided in two places: per-call `required_fields` strings inside the handlers (`tools.py:300`, `tools.py:361`, `tools.py:447`, `tools.py:476`, `tools.py:539`, `tools.py:554`, `tools.py:588` — all seven call sites) and the routed schemas in `prune.py` (`prune.py:60-67`). There must be exactly one source: `prune.py`.
6. Pruning picks the keep-list by URL only, and does not know the action. Cause: `_ROUTED_SCHEMAS` (`prune.py:60-67`) matches only the URL path, never the action type, and `prune_response` (`prune.py:224-231`) has no way to tell a read from a create. Impact: listing issues and creating an issue use the same URL (`/repos/{owner}/{repo}/issues`). Listing should return `number, title, state...`; creating should return `id, html_url`. If pruning only looks at the URL, both get the same keep-list, so one of them comes out wrong. Once per-call `required_fields` is removed (#5), nothing else separates them. Fix: each route entry also records the action type — GET (read/list) or POST (create) — next to the URL pattern, and `execute_api` passes the action to `prune_response` (`tools.py:207`; `prune_response` defaults `method=""` so `_error_result` at `tools.py:222` remains compatible).

7. Error details destroyed by the success-response schemas. Cause: `_error_result` (`tools.py:222`) passes GitHub error bodies through `prune_response`, whose routes (`prune.py:60-67`, applied at `prune.py:228-231`) match the endpoint's success-response schema. Error bodies have a different shape (`message`, `documentation_url`, `errors`). Impact: on a 422 (for example invalid create-issue input), `details` comes back `{}` — the `errors` array saying WHICH field failed never reaches the agent; only the top-level message survives (`tools.py:220`). Fix: error details must not use endpoint schemas; prune them with `_strip_noise` (`prune.py:84-97`) only, and keep them out of method+path routing.
8. Numeric inputs are coerced or crash instead of being rejected. Cause: `_number` (`tools.py:270-277`) and `_positive_value` (`tools.py:410-417`) call `int(value)`, so `int(1.9)` becomes 1 and `int(True)` becomes 1; `per_page` in list_issues (`tools.py:350`) calls `int(...)` with no try/except, so `per_page="abc"` raises ValueError and `_run_tool` (`tools.py:251-252`) turns it into a generic `internal_error` instead of `invalid_argument`. Impact: truncated floats act on the WRONG issue/PR; bad pagination input produces an opaque error. Fix: reject non-integer and boolean values explicitly, and validate `per_page` with the same `invalid_argument` error.
9. list_issues cannot paginate. Cause: the tool schema (`tools.py:61-75`) has `per_page` but no `page`; `execute_api` returns `has_more`/`next_page` (`tools.py:209-212`), but no tool parameter can pass a page back (`additionalProperties: false`, and `all_pages` is not exposed in any tool schema). Impact: only the first page of issues is ever reachable through the tool. Fix: the new `list_issues` schema adds `page` (already in this plan).

## how to solve the issue of phase 1

- Rename tools to MCP names; input schemas from MCP with every field verified against the REST docs. `commitID` + `expectedHeadSha` optional; `stale_head` check only when `commitID` is provided; `expectedHeadSha` sent as wire `sha` only when provided. Solves #1.
- Add `list_pull_requests` + `pull_request_read` + `create_pull_request`; `head.sha` always in PR outputs. Solves #1.
- Outputs per MCP minimal types; review output = `id, state, html_url` from the real REST review response (MCP's constructed `message` is not used). Drop merge `html_url`. Solves #2.
- Move every tool's minimal output fields into `prune.py` schemas and remove per-call `required_fields` from handlers and from `execute_api`/`prune_response`. Solves #5.
- Make prune routes match method + path; `execute_api` passes the method to `prune_response`. Solves #6.
- Audit local validation failures: calls rejected before any HTTP request (`_repo` / argument validation) are written to the audit log with outcome `configuration_error`, so rejected calls are no longer invisible. Solves #3.
- Error stage visible: token-mint failures are marked `stage=token_mint` in the error details; other failures default to `stage=api_request` in `_error_result`, so the caller can tell which stage failed. Solves #4.
- Unchanged: REST endpoints, `client.py`, `__init__.py`. `auth.py` gets one change (the stage marking for #4); `execute_api` gets three (drop `required_fields`, pass method to pruning, audit rejected calls for #3); audit logging gets one addition (#3).
- Error details are pruned with `_strip_noise` only, never the endpoint success schemas, so GitHub's `errors` array and `documentation_url` survive. Solves #7.
- Numeric inputs validated strictly: non-integer and boolean values rejected with `invalid_argument`; `per_page` validated the same way. Solves #8.
- `list_issues` gains a `page` parameter (in the new schema below). Solves #9.
- (#3 and #4 are fixed above, not deferred — the audit required a planned fix for each.)

## solutions break down

- `tools.py:33-124` — rewrite all schemas as the tool definitions below. Solves #1.
- `tools.py:126-134, 594-602` — `TOOL_SPECS` + `TOOL_HANDLERS`: new names; register `list_pull_requests` + `pull_request_read` + `create_pull_request`. Solves #1.
- `tools.py:257-277` — replace combined `repo` parsing with `owner` + `repo` arguments and `issue_number`/`pullNumber` validation per the definitions. `_number` (`tools.py:272`) rejects non-integer values instead of silently truncating them (`int(1.9)` → 1). Input alignment.
- `tools.py:270-277,410-417,350` — `_number` + `_positive_value` reject non-integer and boolean values; `per_page` validation raises `invalid_argument` instead of leaking a ValueError as `internal_error`. Solves #8.
- `tools.py:218-233` — `_error_result` prunes error details with `_strip_noise` only, never the endpoint success schemas. Solves #7.
- `tools.py:420-450` — create_issue handler: inputs `owner,repo,title,body`; `labels`/`assignees` dropped (not in the MCP granular schema). Output `id,html_url,number` via pruning.
- `tools.py:453-479` — add_issue_comment handler: inputs `owner,repo,issue_number,body`; output `id,html_url` via pruning.
- `tools.py:482-557` — review handler: `commitID` optional; `stale_head` check + head fetch only when provided; `event` optional (blank = PENDING per REST); `body` required when `REQUEST_CHANGES`/`COMMENT` per REST; inline `comments` input dropped (not in the MCP granular schema). Output `id,state,html_url`. Solves #1.
- `tools.py:560-591` — merge handler: `expectedHeadSha` optional (wire `sha` only when provided); `merge_method` sent only when provided (current forced `squash` default removed; GitHub default applies); `commit_message` added. Output `merged,message,sha`. Solves #1, #2.
- `tools.py:326-400` — list_issues/issue_read handlers: new input names; list params `state,labels,sort,direction,since,per_page,page` (current `assignee`/`creator` dropped, not in the MCP schema; `page` added, solves #9); `issue_read` keeps `include_comments` behavior (current feature, REST `GET /issues/{n}/comments` verified).
- `tools.py` (new functions) — `list_pull_requests`, `pull_request_read`, `create_pull_request` via existing `execute_api`. Solves #1.
- `prune.py:21-67` — all minimal output schemas: `_ISSUE_SCHEMA` updated to the REST-verified `MinimalIssue` subset (see issue_read); `_PULL_REQUEST_SCHEMA` (`MinimalPullRequest`, `head`/`base` = `ref`+`sha`); list-item schemas per the field lists below; `{id,html_url,number}` create-result schema; `{merged,message,sha}` merge schema; `{id,state,html_url}` review-result schema; `{repositories:[{full_name}]}` installation-repositories schema.
- `prune.py:60-67,222-234` — `_ROUTED_SCHEMAS` entries become (method, pattern, schema); `prune_response` takes `method: str = ""` (so `_error_result` at `tools.py:222` stays compatible). Solves #6.
- `prune.py:200-219` + `tools.py:13,162,190,207,300,539` — delete `validate_required_fields`/`_custom_field_schema`, remove the import at `tools.py:13`, and remove `required_fields` from `execute_api` and all handler call sites (`300, 361, 447, 476, 539, 554, 588`). Solves #5.
- `plugin.yaml:6,10-17` — `provides_tools`: new names, 10 tools total; `description` updated (currently says "Seven focused GitHub App tools").
- `amun_coder_gh_app/__init__.py:1,14` — docstrings updated (currently say "seven focused tools" / "all seven tools").
- `tests/test_focused_tools.py`, `tests/test_registration.py`, `tests/test_tools.py`, `tests/test_http_tools.py`, `tests/test_prune.py` — names/schemas/routes updated; PR fixtures include `head.sha`; method-aware pruning cases added.
- `README.md`, `amun_coder.md`, `docs/plugin_manual.md` — update tool names, schemas, and minimal output fields per `docs/plugin_manual.md:408`.
- `auth.py:127-133` + `tools.py:15,284-295` — audit log guardrail: `audit_line_count` counts the log's records (0 when the file is absent); `_run_tool` rejects every tool call with `code: audit_limit`, `stage: pre_flight`, and the verbatim operator message once the log holds 50+ lines, before validation or any HTTP request. The rejected call writes no audit line, so the file stays at the limit until the operator clears it. Live-verified: a 487-line log blocked `github_identity` before GitHub; trimmed to 20 lines the same tool passed (200).
- `tools.py:20,347-351` — SHA-256 support: `_FULL_SHA_RE` now accepts full commit SHAs of 40 (SHA-1) or 64 (SHA-256) hex characters; enforced by `_full_commit_sha` for review `commit_id` (`tools.py:581`) and merge `sha` (`tools.py:622`); error message and tool schema descriptions updated to "(40 or 64 characters)". `prune.py` untouched — `sha` fields are free strings there, no length logic. Tests: 64-char acceptance + malformed-SHA rejection cases added (`tests/test_focused_tools.py`); pre-existing failures fixed — the review-test fixture used `event: "APPROVE"` against the COMMENT-only handler, and `setUp` pointed `audit_log` at the real repo-root `audit.jsonl` (now an isolated temp file).

### current tools refactor

#### github_identity (unchanged)
- Tool name: `github_identity` (plugin-specific; no MCP counterpart — flagged exception to Rule 1, kept from Phase 1).
- GET minimal output fields: `slug`, `repositories[].full_name`.
- Tool definition (agent context):
```json
{
  "name": "github_identity",
  "description": "Verify the GitHub App identity and list repositories accessible to its installation.",
  "parameters": {
    "type": "object",
    "properties": {},
    "required": [],
    "additionalProperties": false
  }
}
```
- Source: plugin `tools.py:33-38`, `tools.py:280-323`.

#### list_issues (current: github_list_issues)
- Tool name: `list_issues` (from MCP).
- Endpoint: `GET /repos/{owner}/{repo}/issues`.
- GET minimal output fields (from `listIssuesItemFieldEnum`, adjusted to REST — GraphQL-only `field_values` dropped, REST `pull_request` kept to distinguish PRs from issues): `number, title, body, state, user, labels, assignees, comments, created_at, updated_at, pull_request`.
- Tool definition (agent context) — input schema = MCP fields mapped to their verified REST parameters; GraphQL-only MCP params (`orderBy`, `field_filters`, `fields`, `after`) dropped; current `assignee`/`creator` dropped (not in the MCP schema). Descriptions verbatim from the REST doc:
```json
{
  "name": "list_issues",
  "description": "List issues in a repository.",
  "parameters": {
    "type": "object",
    "properties": {
      "owner": {"type": "string", "description": "The account owner of the repository. The name is not case sensitive."},
      "repo": {"type": "string", "description": "The name of the repository without the `.git` extension. The name is not case sensitive."},
      "state": {"type": "string", "description": "Indicates the state of the issues to return. Default: `open`", "enum": ["open", "closed", "all"]},
      "labels": {"type": "string", "description": "A list of comma separated label names. Example: `bug,ui,@high`"},
      "sort": {"type": "string", "description": "What to sort results by. Default: `created`", "enum": ["created", "updated", "comments"]},
      "direction": {"type": "string", "description": "The direction to sort the results by. Default: `desc`", "enum": ["asc", "desc"]},
      "since": {"type": "string", "description": "Only show results that were last updated after the given time. This is a timestamp in ISO 8601 format: `YYYY-MM-DDTHH:MM:SSZ`."},
      "per_page": {"type": "integer", "description": "The number of results per page (max 100). Default: `30`"},
      "page": {"type": "integer", "description": "The page number of the results to fetch. Default: `1`"}
    },
    "required": ["owner", "repo"],
    "additionalProperties": false
  }
}
```
- Source (name): `issues.go` `ListIssues` registration `Name: "list_issues"` (main; pinned position TBC).
- Source (minimal output): https://github.com/github/github-mcp-server/blob/02c1b651d4bb8f72d94929743d69968ed351700b/pkg/github/minimal_types.go L41-44 (pinned) — `listIssuesItemFieldEnum`.
- REST verification: https://docs.github.com/en/rest/issues/issues — "List repository issues" parameters.

#### issue_read (current: github_get_issue)
- Tool name: `issue_read` (from MCP read tool; only `method=get` is supported, other methods get a structured `invalid_argument` error).
- Endpoint: `GET /repos/{owner}/{repo}/issues/{issue_number}`.
- GET minimal output fields (from `MinimalIssue`, adjusted to REST — GraphQL-only `issue_field_values, field_values, has_parent, has_children, parent, closed_by_pull_requests` dropped): `number, title, body, state, state_reason, draft, locked, html_url, user, author_association, labels, assignees, milestone, comments, reactions, created_at, updated_at, closed_at, closed_by, issue_type, sub_issues_summary`. Comment thread on `include_comments=true` unchanged (`_COMMENT_SCHEMA`).
- Tool definition (agent context):
```json
{
  "name": "issue_read",
  "description": "Get information about a specific issue in a GitHub repository.",
  "parameters": {
    "type": "object",
    "properties": {
      "method": {"type": "string", "enum": ["get", "get_comments", "get_sub_issues", "get_parent", "get_labels"], "description": "Only `get` is supported."},
      "owner": {"type": "string", "description": "The owner of the repository"},
      "repo": {"type": "string", "description": "The name of the repository"},
      "issue_number": {"type": "integer", "description": "The number of the issue"},
      "include_comments": {"type": "boolean", "description": "Whether to fetch the comment thread."}
    },
    "required": ["method", "owner", "repo", "issue_number"],
    "additionalProperties": false
  }
}
```
- Note: `include_comments` is kept from the current plugin (REST `GET /issues/{n}/comments` verified); it is not an MCP parameter — MCP uses `method=get_comments`, which this plugin does not implement. Flagged exception to Rule 1.
- Source (name): `issues.go` `IssueRead`, `Name: "issue_read"` (main; pinned position TBC).
- Source (minimal output): `MinimalIssue` struct — package docs pkg.go.dev `MinimalIssue`; pinned position TBC.
- REST verification: https://docs.github.com/en/rest/issues/issues — "Get an issue" response schema.

#### create_issue (current: github_create_issue)
- Tool name: `create_issue` (from MCP).
- Endpoint: `POST /repos/{owner}/{repo}/issues`.
- POST minimal output: `id, html_url, number` — all present in the real REST 201 response. `number` is added on top of the MCP output (flagged exception to Rule 1): downstream tools (`issue_read`, `add_issue_comment`) require `issue_number`, so without it the agent would have to parse the number out of `html_url`.
- Tool definition (agent context) — includes POST input schema + required fields. `parent_*` dropped (user instruction: plain normal create only); `labels`/`assignees` dropped (not in the MCP granular schema):
```json
{
  "name": "create_issue",
  "description": "Create a new issue in a GitHub repository with a title and optional body.",
  "parameters": {
    "type": "object",
    "properties": {
      "owner": {"type": "string", "description": "Repository owner (username or organization)"},
      "repo": {"type": "string", "description": "Repository name"},
      "title": {"type": "string", "description": "Issue title"},
      "body": {"type": "string", "description": "Issue body content (optional)"}
    },
    "required": ["owner", "repo", "title"],
    "additionalProperties": false
  }
}
```
- Source (name + input schema): https://github.com/github/github-mcp-server/blob/02c1b651d4bb8f72d94929743d69968ed351700b/pkg/github/issues_granular.go L108 (Name, pinned), L115-150 (InputSchema + required, pinned). Source (minimal output): same file L190 (pinned) `issueCreationResult(id, html_url)`.
- REST verification: https://docs.github.com/en/rest/issues/issues — "Create an issue": `title` required, `body` optional; 201 response contains `id`, `html_url`.

#### add_issue_comment (current: github_comment_issue)
- Tool name: `add_issue_comment` (from MCP).
- Endpoint: `POST /repos/{owner}/{repo}/issues/{issue_number}/comments`.
- POST minimal output: `id, html_url` — present in the real REST 201 response.
- Tool definition (agent context) — includes POST input schema + required fields. MCP's `reaction`/`comment_id` dropped: REST verification shows this endpoint accepts only `body`; reactions live on a different endpoint that is not part of this plugin:
```json
{
  "name": "add_issue_comment",
  "description": "You can use the REST API to create comments on issues and pull requests. Every pull request is an issue, but not every issue is a pull request.",
  "parameters": {
    "type": "object",
    "properties": {
      "owner": {"type": "string", "description": "The account owner of the repository. The name is not case sensitive."},
      "repo": {"type": "string", "description": "The name of the repository without the `.git` extension. The name is not case sensitive."},
      "issue_number": {"type": "integer", "description": "The number that identifies the issue."},
      "body": {"type": "string", "description": "The contents of the comment."}
    },
    "required": ["owner", "repo", "issue_number", "body"],
    "additionalProperties": false
  }
}
```
- Source (name): `issues.go` `AddIssueComment`, `Name: "add_issue_comment"` (main; pinned position TBC). Source (minimal output): https://github.com/github/github-mcp-server/blob/main/pkg/github/__toolsnaps__/add_issue_comment.snap — outputSchema single-comment `{id, html_url}`.
- REST verification: https://docs.github.com/en/rest/issues/comments — "Create an issue comment": `body` required; 201 response contains `id`, `html_url`.

#### create_pull_request_review (current: github_review_pr)
- Tool name: `create_pull_request_review` (from MCP).
- Endpoint: `POST /repos/{owner}/{repo}/pulls/{pull_number}/reviews`.
- Behavior: `stale_head` check + head fetch only when `commitID` provided; omitted = GitHub defaults to the most recent commit (REST doc). `event` omitted = PENDING review (REST doc). `body` required when `event` is `REQUEST_CHANGES` or `COMMENT` (REST doc).
- POST minimal output: `id, state, html_url` — present in the real REST 200 response. (The previous plan's `message` was MCP-constructed text, not a REST field; rejected.)
- Tool definition (agent context) — includes POST input schema + required fields. Inline `comments` dropped (not in the MCP granular schema; REST supports them but the tool follows MCP — re-adding needs a user instruction):
```json
{
  "name": "create_pull_request_review",
  "description": "Create a review on a pull request. If event is provided, the review is submitted immediately; otherwise a pending review is created.",
  "parameters": {
    "type": "object",
    "properties": {
      "owner": {"type": "string", "description": "Repository owner (username or organization)"},
      "repo": {"type": "string", "description": "Repository name"},
      "pullNumber": {"type": "integer", "description": "The pull request number", "minimum": 1},
      "body": {"type": "string", "description": "The review body text (optional). Required when event is REQUEST_CHANGES or COMMENT."},
      "event": {"type": "string", "description": "The review action to perform. If omitted, creates a pending review.", "enum": ["APPROVE", "REQUEST_CHANGES", "COMMENT"]},
      "commitID": {"type": "string", "description": "The SHA of the commit to review (optional, defaults to latest)"}
    },
    "required": ["owner", "repo", "pullNumber"],
    "additionalProperties": false
  }
}
```
- Source (name + input schema): https://github.com/github/github-mcp-server/blob/02c1b651d4bb8f72d94929743d69968ed351700b/pkg/github/pullrequests_granular.go L354 (Name, pinned), L360-372 (InputSchema + required, pinned).
- REST verification: https://docs.github.com/en/rest/pulls/reviews — "Create a review for a pull request": `commit_id` optional (defaults to most recent commit), `event` enum `APPROVE/REQUEST_CHANGES/COMMENT` (blank = PENDING), `body` required for `REQUEST_CHANGES`/`COMMENT`; 200 response example contains `id`, `state`, `html_url`.

#### merge_pull_request (current: github_merge_pr)
- Tool name: `merge_pull_request` (from MCP).
- Endpoint: `PUT /repos/{owner}/{repo}/pulls/{pull_number}/merge`.
- Behavior: `expectedHeadSha` sent as wire `sha` only when provided (REST: 409 if provided sha does not match head); `merge_method` sent only when provided.
- Minimal output: `merged, message, sha` — the exact REST 200 response schema (all three required). `html_url` dropped (bug #2).
- Tool definition (agent context) — includes PUT input schema + required fields:
```json
{
  "name": "merge_pull_request",
  "description": "Merge a pull request in a GitHub repository.",
  "parameters": {
    "type": "object",
    "properties": {
      "owner": {"type": "string", "description": "Repository owner"},
      "repo": {"type": "string", "description": "Repository name"},
      "pullNumber": {"type": "integer", "description": "Pull request number"},
      "commit_title": {"type": "string", "description": "Title for merge commit"},
      "commit_message": {"type": "string", "description": "Extra detail for merge commit"},
      "merge_method": {"type": "string", "description": "Merge method", "enum": ["merge", "squash", "rebase"]},
      "expectedHeadSha": {"type": "string", "description": "The expected SHA of the pull request's HEAD ref"}
    },
    "required": ["owner", "repo", "pullNumber"],
    "additionalProperties": false
  }
}
```
- Source (name + input schema): `pullrequests.go` `MergePullRequest` (main / v1.12.2 / v2.0.2; pinned position TBC).
- REST verification: https://docs.github.com/en/rest/pulls/pulls — "Merge a pull request": body `commit_title`, `commit_message`, `sha`, `merge_method`; 200 response schema `sha`, `merged`, `message`.

### new tools

#### list_pull_requests
- Tool name: `list_pull_requests` (from MCP).
- Endpoint: `GET /repos/{owner}/{repo}/pulls`.
- GET minimal output fields (exact `listPullRequestsItemFieldEnum`): `number, title, body, state, draft, merged, mergeable_state, html_url, user, labels, assignees, requested_reviewers, merged_by, head, base, additions, deletions, changed_files, commits, comments, created_at, updated_at, closed_at, merged_at, milestone`. `head`/`base` keep `ref` + `sha` (REST response verified).
- Tool definition (agent context) — input schema from MCP, every field REST-verified. Descriptions verbatim from the REST doc:
```json
{
  "name": "list_pull_requests",
  "description": "List pull requests in a GitHub repository.",
  "parameters": {
    "type": "object",
    "properties": {
      "owner": {"type": "string", "description": "The account owner of the repository. The name is not case sensitive."},
      "repo": {"type": "string", "description": "The name of the repository without the `.git` extension. The name is not case sensitive."},
      "state": {"type": "string", "description": "Either `open`, `closed`, or `all` to filter by state. Default: `open`", "enum": ["open", "closed", "all"]},
      "head": {"type": "string", "description": "Filter pulls by head user or head organization and branch name in the format of `user:ref-name` or `organization:ref-name`. For example: `github:new-script-format` or `octocat:test-branch`."},
      "base": {"type": "string", "description": "Filter pulls by base branch name. Example: `gh-pages`."},
      "sort": {"type": "string", "description": "What to sort results by. Default: `created`", "enum": ["created", "updated", "popularity", "long-running"]},
      "direction": {"type": "string", "description": "The direction of the sort. Default: `desc` when sort is `created` or sort is not specified, otherwise `asc`.", "enum": ["asc", "desc"]},
      "per_page": {"type": "integer", "description": "The number of results per page (max 100). Default: `30`"},
      "page": {"type": "integer", "description": "The page number of the results to fetch. Default: `1`"}
    },
    "required": ["owner", "repo"],
    "additionalProperties": false
  }
}
```
- Source (name + input schema): https://github.com/github/github-mcp-server/blob/v1.3.0/pkg/github/pullrequests.go L1220 (`Name: "list_pull_requests"`, via Fossies line-numbered mirror), schema L1178-1215. Source (minimal output): https://github.com/github/github-mcp-server/blob/02c1b651d4bb8f72d94929743d69968ed351700b/pkg/github/minimal_types.go L50-55 (pinned) — `listPullRequestsItemFieldEnum`.
- REST verification: https://docs.github.com/en/rest/pulls/pulls — "List pull requests" parameters.

#### pull_request_read
- Tool name: `pull_request_read` (from MCP read tool; only `method=get` is supported, other methods get a structured `invalid_argument` error).
- Endpoint: `GET /repos/{owner}/{repo}/pulls/{pull_number}`.
- GET minimal output fields (exact `MinimalPullRequest` struct, kept only when present in the response): `number, title, body, state, draft, merged, mergeable_state, html_url, user, labels, assignees, requested_reviewers, merged_by, head, base, additions, deletions, changed_files, commits, comments, created_at, updated_at, closed_at, merged_at, milestone`. `head`/`base` = `ref` + `sha`; `head.sha` always kept — the SHA source for review/merge.
- Tool definition (agent context):
```json
{
  "name": "pull_request_read",
  "description": "Get information on a specific pull request in GitHub repository.",
  "parameters": {
    "type": "object",
    "properties": {
      "method": {"type": "string", "enum": ["get", "get_diff", "get_status", "get_files", "get_commits", "get_review_comments", "get_reviews", "get_comments", "get_check_runs"], "description": "Only `get` is supported."},
      "owner": {"type": "string", "description": "Repository owner"},
      "repo": {"type": "string", "description": "Repository name"},
      "pullNumber": {"type": "integer", "description": "Pull request number"}
    },
    "required": ["method", "owner", "repo", "pullNumber"],
    "additionalProperties": false
  }
}
```
- Source (name): https://github.com/github/github-mcp-server/blob/v1.3.0/pkg/github/pullrequests.go L74 (`Name: "pull_request_read"`, via Fossies line-numbered mirror). Source (minimal output): `MinimalPullRequest` + `MinimalPRBranch` structs — package docs pkg.go.dev (pinned position TBC).
- REST verification: https://docs.github.com/en/rest/pulls/pulls — "Get a pull request" 200 response example: `head` and `base` objects each contain `ref` and `sha`.

#### create_pull_request
- Tool name: `create_pull_request` (from MCP).
- Endpoint: `POST /repos/{owner}/{repo}/pulls`.
- POST minimal output: `id, html_url, number` — all present in the real REST 201 response. `number` is added on top of the MCP output (flagged exception to Rule 1): downstream tools (`pull_request_read`, `create_pull_request_review`, `merge_pull_request`) require `pullNumber`, so without it the agent would have to parse the number out of `html_url`.
- Tool definition (agent context) — includes POST input schema + required fields. MCP's `reviewers` dropped: REST verification shows this endpoint has no such parameter (requesting reviewers is a different endpoint, not part of this plugin). Descriptions verbatim from the REST doc:
```json
{
  "name": "create_pull_request",
  "description": "Create a new pull request in a GitHub repository.",
  "parameters": {
    "type": "object",
    "properties": {
      "owner": {"type": "string", "description": "The account owner of the repository. The name is not case sensitive."},
      "repo": {"type": "string", "description": "The name of the repository without the `.git` extension. The name is not case sensitive."},
      "title": {"type": "string", "description": "The title of the new pull request. Required unless `issue` is specified."},
      "body": {"type": "string", "description": "The contents of the pull request."},
      "head": {"type": "string", "description": "The name of the branch where your changes are implemented. For cross-repository pull requests in the same network, namespace `head` with a user like this: `username:branch`."},
      "base": {"type": "string", "description": "The name of the branch you want the changes pulled into. This should be an existing branch on the current repository. You cannot submit a pull request to one repository that requests a merge to a base of another repository."},
      "draft": {"type": "boolean", "description": "Indicates whether the pull request is a draft."}
    },
    "required": ["owner", "repo", "title", "head", "base"],
    "additionalProperties": false
  }
}
```
- Source (name + input schema): `pullrequests.go` `CreatePullRequest`, `Name: "create_pull_request"` (main / v1.12.2; pinned position TBC). Source (minimal output): https://github.com/github/github-mcp-server/blob/main/pkg/github/__toolsnaps__/create_pull_request.snap — outputSchema single object `{id, html_url}`.
- REST verification: https://docs.github.com/en/rest/pulls/pulls — "Create a pull request": `title` (required unless `issue`), `head` required, `base` required, `body`, `draft`; 201 response contains `id`, `html_url`.



----------------
# Implementation Plan Phase 1

1. **Copy the old plugin into `amun_coder_gh_app`.** Leave `old_ghitup_app` and the reference plugin unchanged.

2. **Keep these copied files unchanged:** `auth.py`, `config.py`, `client.py`, `prune.py`, `git_wrapper.py`, and `cli.py`. Do not copy the reference plugin’s authentication, credential handling, token caching, or fallback login methods.

3. **Remove the raw REST tool from the new copy.** Delete `github_app_api`, its tool definition, and its Hermes registration. The AI will no longer choose an endpoint, HTTP method, or `all_pages`.

4. **Add these seven tools, using the reference tool definitions:**
   - `github_identity`: calls `GET /app` and `GET /installation/repositories`.
   - `github_list_issues`: calls `GET /repos/{owner}/{repo}/issues` and accepts the same inputs shown in `GITHUB_LIST_ISSUES_SCHEMA`.
   - `github_get_issue`: calls `GET /repos/{owner}/{repo}/issues/{number}`. It fetches comments only when the AI sets `include_comments=true`, exactly as the reference does.
   - `github_create_issue`: calls `POST /repos/{owner}/{repo}/issues`.
   - `github_comment_issue`: calls `POST /repos/{owner}/{repo}/issues/{number}/comments`.
   - `github_review_pr`: reads the PR’s current head SHA, checks it against `commit_id`, and then calls `POST /repos/{owner}/{repo}/pulls/{number}/reviews`.
   - `github_merge_pr`: calls `PUT /repos/{owner}/{repo}/pulls/{number}/merge`.

5. **Connect every tool to the old plugin’s `execute_api`.** The HTTP method and GitHub path will be written inside each tool. The AI supplies only the inputs defined for that tool.

6. **Copy the reference’s existing argument checks without adding new ones:** `owner/repo` format, positive issue/PR numbers, 40-character SHAs, current-head comparison for reviews, inline-comment location rules, and the three merge methods.

7. **Prune responses without renaming GitHub fields.** Use the fields listed in `amun_coder.md`. For example, keep `number`, `html_url`, `id`, and `user.login`; do not replace them with `issue_number`, `url`, `comment_id`, or `author`. Keep the old plugin’s secret scrubbing, response-size limit, rate-limit information, and audit logging.

8. **Exclude the reference’s write-approval system.** Do not copy `allow_write_actions`, `_write_guard`, or its `pre_tool_call` hook. Your existing approval plugin handles write approval.

9. **Update only the new plugin’s manifest, README, and tests.** Confirm that all old security tests still pass, test all seven tools with fake GitHub responses, verify the raw tool is gone, and verify comments are fetched only when `include_comments=true`. No live GitHub calls.
