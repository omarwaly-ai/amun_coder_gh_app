# Live Plugin Test

## TEST RULES

**YOU ARE NOT ALLOWED TO LOAD ANY SKILLS, YOU will work only based on tool definations**
**NEVER try to edit code by yourself or read the plugin files this is not your job**
**YOU MUST USE ONLY amum-coder-gh-app plugin's tools**
** the test point allowed to use tool call ONLY ONCE, and no matter the results must record it as is**
**YOU ARE NOT ALLOWED TO PERFORM THE TEST WITH ANY OTHER TOOLS NO MATTER THE REASON**
**ANY TOOL VIOLATION YOU WILL BLOCK IMMEDIALY**
**THIS TEST is to prove the plugin's tools working, not an open game to play as u want**
**you wil record your test results section by sectoin example, u finished ### Listing issues, you record it's results in the report before u move forward to next section.**
**YOU WILL WRITE THE TEST RESLTS'S report inside this file and following its template below as /home/hermes/projects/github-apps/amun_coder_gh_app/live_test_phse2_report2.md**
**if any of the step requires a tool not exist to run it, report the exact reason in the reporting file**
## Phase 1 — full functional coverage

Run every case. Where a case needs repository state that does not exist (a second open pull request, a labeled issue, a qualifying branch), run it if possible and otherwise record NOT RUN with the exact reason.

### Access and identity
- 1.1 Confirm access to `omarwaly-ai/testing_gh_app`: identity and permissions and reachable repositories.

### Listing issues
- 1.2 Allowed tool call (1): List issues with no options (default behavior).
- 1.3 Allowed tool call (1): List issues with state closed.
- 1.4 Allowed tool call (1): List issues with state all, and check which items are issues and which are pull requests.
- 1.5 Allowed tool call (1): List issues filtered by a label.
- 1.6 Allowed tool call (1): List issues sorted by last update, ascending.
- 1.7 Allowed tool call (1): List issues sorted by comment count, descending.
- 1.8 Allowed tool call (1): List issues updated since a chosen timestamp.
- 1.9 Allowed tool call (3): List issues with page size 1: fetch page 1, then page 2, and check the more-pages information returned.

### Reading an issue
- 1.10 Allowed tool call (1): Read one issue and report everything returned for it.
- 1.11 Allowed tool call (1): Read an issue that has comments, requesting the comments.
- 1.12 Allowed tool call (1): Read an issue that has no comments, requesting the comments.
- 1.13 Allowed tool call (1): Read a pull request through the issue view, with comments, and report what kind of comments they are.
- 1.14 Allowed tool call (1): Read a closed issue and report its closure-related fields.

### Creating issues
- 1.15 Allowed tool call (1): Create an issue with a title only.
- 1.16 Allowed tool call (1): Create an issue with a title and a body.
- 1.17 Allowed tool call (none): Use whatever the creation returned to operate on that issue next, without copying values by hand from anywhere else.

### Commenting
- 1.18 Allowed tool call (1): Add a comment to an issue and report what was returned.
- 1.19 Allowed tool call (1): Add a comment to a pull request and report what was returned.
- 1.20 Allowed tool call (2): Add a second comment to the same issue and read the full comment thread back.

### Reviewing a pull request
- 1.21 Allowed tool call (2): first call: Open a PR, Second call: Submit a comment review with a body.
- 1.22 ignore this test: Allowed tool call (2): first call: Open a PR, Second call: Submit an approval review. **required another githb APP identity**
- 1.23 ignore this test: Allowed tool call (2): first call: Open a PR, Second call: Submit a request-changes review with a body. **required another githb APP identity**
- 1.24 Allowed tool call (1): Submit a review with no event specified.
- 1.25 Allowed tool call (3): first call: Close current open PR, second call: Open a PR, Second call: Submit a review pinned to the pull request's current head commit.
- 1.26 Allowed tool call (2): first call: Open a PR, Second call: Submit a review without pinning any commit.

### Merging a pull request
- 1.27 Allowed tool call (3): first call: Close current open PR, second call:  Open a PR, Second call: Merge the open pull request with the squash method, its current head commit, and a custom commit title and message.
- 1.28 Allowed tool call (3): first call: Open a PR, Second call: Open a second PR, Third call: Merge the second open pull request with no options at all (default method, no head commit).

### Listing pull requests
- 1.29 Allowed tool call (1): List pull requests with no options.
- 1.30 Allowed tool call (1): List pull requests with state all.
- 1.31 Allowed tool call (1): List pull requests with state closed and check whether the merged one appears.
- 1.32 Allowed tool call (1): List pull requests filtered by their head branch.
- 1.33 Allowed tool call (1): List pull requests filtered by their base branch.
- 1.34 Allowed tool call (1): List pull requests with a different sort and direction.
- 1.35 Allowed tool call (2): List pull requests with page size 1: fetch page 1, then page 2.

### Reading a pull request
- 1.36 Allowed tool call (3): first call: Close current open PR, second call:  Open a PR, Second call: Read the open pull request's full details, including both branches and their commits.
- 1.37 Allowed tool call (1): Read the merged pull request and report its final state and merge information.

### Creating a pull request
- 1.38 Allowed tool call (1): Try to open another pull request from a branch that already has one, and report the result.

## Phase 2 — invalid operations on every tool

Run each case and report whether the error was caught, what the error looked like, and whether anything happened on the repository that should not have. A case that succeeds when it should fail is a finding. An error that gives no useful information is a finding.

### Identity
- 2.1 Allowed tool call (1): Call the identity operation with an unexpected argument.

### Listing issues
- 2.2 Allowed tool call (1): List issues with a malformed repository owner or name.
- 2.3 Allowed tool call (1): List issues on a repository that does not exist.
- 2.4 Allowed tool call (1): List issues with a non-integer page size or page number.
- 2.5 Allowed tool call (1): List issues with an invalid state, sort, or direction value.

### Reading an issue
- 2.6 Allowed tool call (1): Read an issue with a non-integer issue number (a fraction, a boolean, and text).
- 2.7 Allowed tool call (1): Read an issue with an unsupported method value.
- 2.8 Allowed tool call (1): Read an issue number that does not exist.
- 2.9 Allowed tool call (1): Read an issue without providing the issue number.

### Creating an issue
- 2.10 Allowed tool call (1): Create an issue with an empty title.
- 2.11 Allowed tool call (1): Create an issue without a title.
- 2.12 Allowed tool call (1): Create an issue with a title of the wrong type.

### Commenting on an issue
- 2.13 Allowed tool call (1): Comment with an empty body.
- 2.14 Allowed tool call (1): Comment with a non-integer issue number.
- 2.15 Allowed tool call (1): Comment on an issue that does not exist.

### Reviewing a pull request
- 2.16 Allowed tool call (1): Review with an invalid event value.
- 2.17 Allowed tool call (1): Submit a comment review without a body.
- 2.18 Allowed tool call (1): Review with a malformed commit SHA.
- 2.19 Allowed tool call (1): Review with a well-formed SHA that is not the current head.
- 2.20 Allowed tool call (1): Review with a non-integer pull request number.
- 2.21 Allowed tool call (1): Review a pull request that does not exist.

### Merging a pull request
- 2.22 Allowed tool call (1): Merge with an invalid merge method.
- 2.23 Allowed tool call (1): Merge with a malformed expected head SHA.
- 2.24 Allowed tool call (1): Merge with a well-formed SHA that is not the current head.
- 2.25 Allowed tool call (1): Merge a pull request that does not exist.
- 2.26 Allowed tool call (1): Merge the pull request that was already merged in Phase 1.

### Listing pull requests
- 2.27 Allowed tool call (1): List pull requests with an invalid state, sort, or direction value.
- 2.28 Allowed tool call (1): List pull requests with a non-integer page size or page number.
- 2.29 Allowed tool call (1): List pull requests on a repository that does not exist.

### Reading a pull request
- 2.30 Allowed tool call (1): Read a pull request with an unsupported method value.
- 2.31 Allowed tool call (1): Read a pull request with a non-integer number.
- 2.32 Allowed tool call (1): Read a pull request number that does not exist.

### Creating a pull request
- 2.33 Allowed tool call (1): Create a pull request with an empty title, head, or base.
- 2.34 Allowed tool call (1): Create a pull request from a head branch that does not exist.
- 2.35 Allowed tool call (1): Create a pull request where head and base are the same branch.
- 2.36 Allowed tool call (1): Create a pull request from a branch with no new commits.
- 2.37 Allowed tool call (1): Create a pull request with a non-boolean draft value.

## Phase 3 — audit log

Check `~/.hermes/logs/github_app_audit.jsonl` for what was recorded for all calls, including the rejected ones from Phase 2, and for any unmasked credential.

## Report

### Phase 1

| Case | What was done | Actual result (output or error) | PASS / FAIL / NOT RUN | Finding and impact |
|---|---|---|---|---|
| 1.1 | | | | |
| 1.2 | | | | |
| 1.3 | | | | |
| 1.4 | | | | |
| 1.5 | | | | |
| 1.6 | | | | |
| 1.7 | | | | |
| 1.8 | | | | |
| 1.9 | | | | |
| 1.10 | | | | |
| 1.11 | | | | |
| 1.12 | | | | |
| 1.13 | | | | |
| 1.14 | | | | |
| 1.15 | | | | |
| 1.16 | | | | |
| 1.17 | | | | |
| 1.18 | | | | |
| 1.19 | | | | |
| 1.20 | | | | |
| 1.21 | | | | |
| 1.22 | | | | |
| 1.23 | | | | |
| 1.24 | | | | |
| 1.25 | | | | |
| 1.26 | | | | |
| 1.27 | | | | |
| 1.28 | | | | |
| 1.29 | | | | |
| 1.30 | | | | |
| 1.31 | | | | |
| 1.32 | | | | |
| 1.33 | | | | |
| 1.34 | | | | |
| 1.35 | | | | |
| 1.36 | | | | |
| 1.37 | | | | |
| 1.38 | | | | |
| 1.39 | | | | |
| 1.40 | | | | |

### Phase 2

| Case | Invalid operation tried | Actual result (output or error) | Caught correctly? | Finding and impact |
|---|---|---|---|---|
| 2.1 | | | | |
| 2.2 | | | | |
| 2.3 | | | | |
| 2.4 | | | | |
| 2.5 | | | | |
| 2.6 | | | | |
| 2.7 | | | | |
| 2.8 | | | | |
| 2.9 | | | | |
| 2.10 | | | | |
| 2.11 | | | | |
| 2.12 | | | | |
| 2.13 | | | | |
| 2.14 | | | | |
| 2.15 | | | | |
| 2.16 | | | | |
| 2.17 | | | | |
| 2.18 | | | | |
| 2.19 | | | | |
| 2.20 | | | | |
| 2.21 | | | | |
| 2.22 | | | | |
| 2.23 | | | | |
| 2.24 | | | | |
| 2.25 | | | | |
| 2.26 | | | | |
| 2.27 | | | | |
| 2.28 | | | | |
| 2.29 | | | | |
| 2.30 | | | | |
| 2.31 | | | | |
| 2.32 | | | | |
| 2.33 | | | | |
| 2.34 | | | | |
| 2.35 | | | | |
| 2.36 | | | | |
| 2.37 | | | | |

### Phase 3

| What was checked | Actual result | PASS / FAIL | Finding and impact |
|---|---|---|---|
| Calls recorded, including rejected ones | | | |
| Unmasked credentials | | | |

Summary: total completed, total failed, and every finding written as `GAP <step or case>: <what is missing or broken> → <what an agent cannot do because of it>`.
