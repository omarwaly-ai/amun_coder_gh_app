# Zero In-Memory PEM Signing — phase 1 Implementation Plan (byGLM)

## Summary (150 words)

Current `build_app_jwt` reads the PEM into Python (`read_text`), passes it to PyJWT, and deletes its reference. This creates 3 unerasable key copies inside the Hermes process: the plugin's `str`, PyJWT's internal `bytes`, and the parsed key inside cryptography. This plan removes PyJWT from signing entirely. The JWT is built by hand (header + claims, base64url), and the RSA-SHA256 signature is produced by the system `openssl` binary: the plugin passes only the key FILE PATH; the JWT signing input travels via stdin pipe; the signature returns via stdout pipe. The PEM bytes never enter Python memory. No key is ever read by the plugin, no temp files, no child scripts, no daemons — one standard system binary called exactly like the approved `git` wrapper already does. Result: ZERO key material in the Hermes process, ZERO new persistent copies, smaller dependency footprint.

## 1. Design rules respected

1. ZERO in-memory: PEM bytes never load into the Hermes Python process.
2. ZERO persistent: no temp files, no generated scripts, no caches, no daemons.
3. No new OS machinery: `openssl` via pipes = same pattern as existing `git_wrapper.py:144` (`subprocess.run`).
4. Existing behaviors unchanged: per-request JWT, per-request installation token, scrubbing, audit log, 0600 checks, path confinement to `$HERMES_HOME/secrets`.

## 2. How signing works after the change

1. Build claims: `{"iat": now-60, "exp": now+540, "iss": client_id}` (unchanged values).
2. Header: `{"alg": "RS256", "typ": "JWT"}`.
3. `signing_input = b64url(header) + "." + b64url(claims)` (no padding, ASCII).
4. Run: `openssl dgst -sha256 -sign <key_path>` with `input=signing_input`, capture stdout (raw ~256-byte signature). Key path only — never key contents.
5. Token = `signing_input + "." + b64url(signature)`. This is standard RS256; GitHub App PEMs (PKCS#1 or PKCS#8) are handled by openssl directly.
6. Re-validate key file (regular file, 0600, inside secrets) immediately before signing — without reading it.
7. Failure handling: timeout → error; stderr scrubbed through `scrub_text` before any error text surfaces; `openssl` missing → clear `ConfigurationError`.

## 3. File-by-file changes

### 3.1 EDIT `amun_coder_gh_app/auth.py`
1. Remove `import jwt`.
2. Add `import shutil, subprocess`.
3. Rewrite `build_app_jwt`: no PEM read, no `jwt.encode`, no `del pem` — claims + openssl pipe + assemble token (steps 2.1–2.7).
4. Everything else in the file (scrub, mask, audit, `GitHubAppAuth`) untouched.

### 3.2 EDIT `amun_coder_gh_app/config.py`
1. DELETE `read_private_key` (lines 120–129) — the plugin never reads the key again.
2. ADD `validate_key_file(config)` — re-checks existence, regular file, 0600, path inside secrets; raises `ConfigurationError`; performs no read.
3. Keep `_resolve_key_path`, `load_config`, dataclass, env loading untouched.

### 3.3 EDIT `plugin.yaml`
1. Remove `PyJWT[crypto]==2.15.1` from `python_dependencies`.
2. Keep `cryptography` (test-time only, for fake key generation).

### 3.4 EDIT `tests/test_auth.py`
1. Remove `import jwt`.
2. Rework JWT test: call `build_app_jwt`, split token, verify signature against the fake key's PUBLIC key using cryptography (RS256, PKCS1v15, SHA-256); assert exact claims.
3. Add test: missing `openssl` binary → `ConfigurationError`.
4. Add test: key chmod 0640 after config load → signing fails closed.
5. Keep scrubbing, masking, audit tests unchanged.

### 3.5 EDIT `tests/test_config.py`
1. Remove `read_private_key` import and its test (lines 12, 92–102).
2. Add `validate_key_file` tests: valid 0600 passes; 0640 raises; missing file raises.

### 3.6 EDIT `README.md`
1. Security section: replace "Private key loaded only for signing" with "Private key is never read by the plugin; openssl signs via stdin/stdout pipes using the key path only".
2. Dependencies note: PyJWT removed.

### 3.7 EDIT `amun_coder_gh_app/cli.py`
1. Update comment on line 44 only ("JWT signing reads and validates the 0600 PEM…" → openssl signing, key never read). No logic change.

### 3.8 VERIFY ONLY `amun_coder_gh_app/__init__.py`, `tools.py`, `prune.py`, `client.py`, `git_wrapper.py`
1. No code change expected; confirm no `jwt`/PEM usage (grep already clean).

### 3.9 DELETE stale bytecode (revert leftovers of the rejected signer build)
1. `amun_coder_gh_app/__pycache__/` (contains stale pre-revert `auth.cpython-314.pyc` with child-signer code).
2. `tests/__pycache__/` (stale pre-revert `test_auth.cpython-314.pyc`).
3. Regenerated automatically on next test run.

## 4. Test & verification plan

1. `python3 -m unittest discover -s tests -t .` from the plugin root — all green, no live GitHub calls.
2. Signature proof: token verified against the public key of the test key (RS256, exact claims).
3. Grep proof: `read_text|read_private_key|jwt.encode|import jwt` → zero hits in `amun_coder_gh_app/`.
4. Negative tests: openssl absent, bad permissions, invalid PEM → clean `ConfigurationError`, no traceback, no key material in output.

## 5. Out of scope

1. `git_wrapper.py` token handling (unchanged, already per your design).
2. Hardware/TPM signing, ssh-agent, kernel keyring — not used, not needed for this plan.

## 6. Nothing below executed without approval

1. No file is edited until you approve this plan.
