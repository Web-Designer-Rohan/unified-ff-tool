# memory.md — Guild_Glory_Bot

**Snapshot:** 2026-11-28  
**Workspace:** `/root/Guild_Glory_Bot`  
**Purpose of this file:** durable project memory for the next session. It records what exists, what was verified, what is still risky, and what remains. It does not replace `AUDIT.md`.

---

## 1. Project Overview & Current Progress

### 1.1 Goal

Build a unified Free Fire tool that combines:

1. **Guest account registration** — the flow currently implemented in `guest_account_creator/main.py`:
   guest register → token grant → MajorRegister → account record.
2. **Team/lobby session cycling** — the flow currently implemented in `free-fire-guild-bot-tcp/app.py` and supporting modules:
   authenticate → connect online/chat → join team → start match → wait in lobby → leave squad → repeat.

The unified package is `unified_ff/`. Legacy files are reference material and are intentionally untouched so far.

### 1.2 Phase status

| Phase | Status | Artifacts |
|---|---|---|
| Phase 1 — Audit & dependency baseline | **Complete** | `AUDIT.md`, root `requirements.txt` |
| Phase 2 — Account persistence | **Complete** | `unified_ff/account_store.py`, `tests/test_account_store.py` |
| Phase 3 — Config, guest generation, HTTP mock | **Complete** | `unified_ff/config.py`, `unified_ff/account_generator.py`, `tests/mock_garena_http.py`, `tests/test_account_generator.py` |
| Phase 4 — Protocol, connector, team cycler | **Remaining** | `unified_ff/protocol.py`, `unified_ff/connector.py`, `unified_ff/team_cycler.py` |
| Phase 5 — TCP mock, end-to-end test, CLI, runner | **Remaining** | `tests/mock_game_tcp.py`, `tests/test_end_to_end_mock.py`, `unified_ff/cli.py`, `run.py` |

> Note: the original task outline listed Phase 3 as remaining, but the repository already contains the Phase 3 files and their tests pass. This memory reflects the actual state.

### 1.3 Verification snapshot

- Full suite: `python3 -m pytest tests -q` → **14 passed**.
- Phase 3 suite: `python3 -m pytest tests/test_account_generator.py -v` → **5 passed**.
- Phase 2 suite: `python3 -m pytest tests/test_account_store.py -v` → **9 passed**.
- `python3 -m pyflakes unified_ff tests` → no findings.
- Legacy sub-repository working tree is clean.
- `pycryptodome` was missing in the environment and was installed to run the tests. It is listed in root `requirements.txt`.

### 1.4 Current file layout

```text
/root/Guild_Glory_Bot/
├── AUDIT.md
├── requirements.txt
├── memory.md
├── unified_ff/
│   ├── __init__.py
│   ├── account_store.py
│   ├── config.py
│   └── account_generator.py
├── tests/
│   ├── mock_garena_http.py
│   ├── test_account_store.py
│   └── test_account_generator.py
├── free-fire-guild-bot-tcp/        # legacy git sub-repository
│   ├── app.py
│   ├── xC4.py
│   ├── xHeaders.py
│   ├── Pb2/
│   ├── APIS/insta.py
│   ├── accounts.json
│   ├── guest100067.txt
│   └── ...
└── guest_account_creator/          # legacy standalone generator
    ├── main.py
    ├── README.md
    ├── requirements.txt
    └── setup.sh
```

---

## 2. Architecture & Completed Modules

### 2.1 `unified_ff/account_store.py` — Phase 2

**Responsibility:** persist accounts while keeping the existing `accounts.json` consumer contract.

**On-disk format**

- Primary format remains a JSON **list** of objects:
  ```json
  [{"uid": "3975596788", "password": "..."}]
  ```
- Optional metadata is preserved when present:
  `garena_uid`, `game_id`, `name`, `region`, `created_at`.
- Existing consumers that read only `uid` and `password` keep working because extra keys are additive.

**Public functions**

| Function | Behavior |
|---|---|
| `normalize_account(record)` | Returns a canonical dict or `None`. Requires a non-empty string/int `uid` and a non-empty string `password`. Converts `uid` to string, keeps optional fields, converts `datetime` `created_at` to ISO. |
| `load_accounts(accounts_path="accounts.json")` | Missing file → `[]`; empty list → `[]`; malformed JSON → `ValueError` with path/context; non-list top level → `ValueError`; invalid record → `ValueError` with index. |
| `create_backup(accounts_path, backup_dir="backups")` | Copies an existing file to `backups/accounts_YYYYMMDD_HHMMSS.json` with `shutil.copy2`; returns `str` or `None` if the source does not exist. |
| `merge_accounts(new_accounts, accounts_path="accounts.json", backup_dir="backups")` | Loads existing records, validates incoming records, skips duplicate `uid`s without overwriting, backs up before writing, writes atomically, and returns a summary. |

**`merge_accounts` summary**

```python
{
    "added": int,
    "skipped_duplicates": int,
    "invalid": int,
    "total": int,
    "backup_path": str | None,
}
```

**Atomic write**

1. `tempfile.mkstemp(prefix=".<name>.", suffix=".tmp", dir=<target dir>)`
2. write JSON, `flush()`, `os.fsync()`
3. `os.replace(temp_path, target_path)`
4. on failure, unlink the temp file and re-raise.

**Behavior details**

- A backup is created only when at least one record is added (no write → no backup).
- Duplicate detection covers duplicates already on disk and duplicates within `new_accounts`.
- Existing records are preserved exactly (after normalization); incoming metadata never replaces an existing record.
- `total` is the resulting record count.
- If the target file does not exist and valid records are added, the file is created with no backup (`backup_path=None`).

### 2.2 `tests/test_account_store.py` — Phase 2

Nine tests:

1. Loads existing `accounts.json` format and normalizes metadata.
2. Missing and empty files are clean.
3. Malformed JSON raises a clear error; non-list top level raises.
4. Timestamped backup copies content.
5. Merge backs up before writing.
6. Merge skips duplicate UIDs without overwriting existing passwords/metadata.
7. Invalid records are counted; missing target is handled.
8. Atomic replace failure leaves the original file intact and removes temp files.
9. Malformed existing file raises and is left untouched.

### 2.3 `unified_ff/config.py` — Phase 3

**Responsibility:** one place for protocol constants and testable overrides.

**Constants**

- `APP_ID = 100067`, `CLIENT_TYPE = 2`, `SDK_VERSION = "2.0.0"`, `RELEASE_VERSION = "OB55"`.
- `TIMEOUT = 8.0`, `BATCH_DELAY = 0.5`.
- `HEX_KEY`, `API_KEY`, `AES_KEY`, `AES_IV`, `GGRE_TOKEN`.
- Endpoints:
  - `GUEST_REGISTER_URL`
  - `TOKEN_GRANT_URL`
  - `TOKEN_GRANT_FALLBACK_URL`
  - `MAJOR_REGISTER_URL`
- Region maps:
  - `REGIONS`: `IND`, `BD`, `PK`, `ID`, `VN`, `TH`, `BR`, `ME`, `CIS`, `SAC`, `TW` → labels.
  - `REGION_CHOICES`: legacy `1`–`11` → region code.

**`resolve_region(value)`**

- Accepts a region code (`IND`, case-insensitive) or a legacy numeric choice (`1`).
- Raises `ValueError` for unknown values.

**`Settings` dataclass**

Mutable, so tests can override individual fields:

```python
Settings(
    guest_register_url=...,
    token_grant_url=...,
    token_grant_fallback_url=...,
    major_register_url=...,
    api_key=...,
    aes_key=...,
    aes_iv=...,
    ggre_token=...,
    timeout=...,
    batch_delay=...,
    release_version=...,
    app_id=...,
    client_type=...,
    sdk_version=...,
    regions=...,
)
```

`DEFAULT_SETTINGS` is the production default.

### 2.4 `unified_ff/account_generator.py` — Phase 3

**Responsibility:** the legacy guest flow as a library, without the CLI/anti-tamper behavior.

**Extracted flow**

1. `register_account(password, session, settings)` → `(uid, password, rate_limited)`.
2. `get_access_token(uid, password, session, settings)` → `(access_token, open_id)`.
   - Tries the JSON token endpoint first.
   - Falls back to the form-encoded endpoint.
3. `major_register(access_token, open_id, name, session, settings)` → decoded protobuf dict.
4. `create_account(...)` → normalized record + rate-limit flag.

**Removed from the legacy script**

- `verify_script_integrity()` and hash-based `sys.exit`.
- YouTube subscription gate and marker files.
- `am`, `termux-open-url`, `xdg-open`, `webbrowser` calls.
- `clear_screen()` / ANSI UI.
- Blocking `input()` prompts.
- Public-IP detection and output-file writing.

**Record shape**

```python
{
    "uid": str,            # OAuth/guest UID
    "password": str,
    "garena_uid": str,
    "game_id": str,        # MajorRegister field 3
    "name": str,           # MajorRegister field 9, else generated name
    "region": str,         # canonical code
    "created_at": str,     # ISO 8601, UTC
}
```

`uid` and `garena_uid` are both the guest/OAuth UID so `merge_accounts()` can dedupe and re-authenticate.

**`generate_bulk`**

```python
generate_bulk(
    count,
    region="IND",
    name_prefix="kaddu_yt",
    pass_prefix="kaddu_yt",
    delay_sec=0.0,
    config=None,
    session=None,
)
```

Returns `GenerationResult`, a `dict` subclass with attribute access:

```python
{
    "accounts": list[dict],
    "attempted": int,
    "succeeded": int,
    "failed": int,
    "rate_limited": bool,
}
```

- `attempted = succeeded + failed`.
- Stops immediately on HTTP `429` or JSON `code == 1006`.
- On rate limit, the rate-limited attempt counts as `failed`, `rate_limited=True`, and all prior accounts are returned.
- Other failures increment `failed` and continue to the next attempt.
- `count` is coerced with `int()` and clamped to `>= 0`.
- `delay_sec=None` uses `Settings.batch_delay`; the explicit default `0.0` means no delay.
- A caller-provided `session` is not closed; a generated session is closed in `finally`.

**Crypto/protobuf helpers**

- `create_vr`, `create_variant`, `create_length`, `create_proto`.
- `decode_varint`, `decode_protobuf`.
- `aes_encrypt`.
- `generate_password`, `generate_name`.

### 2.5 `tests/mock_garena_http.py` — Phase 3

Local `ThreadingHTTPServer` on `127.0.0.1:0`.

**Endpoints**

- `POST /api/v2/oauth/guest:register`
- `POST /api/v2/oauth/guest/token:grant`
- `POST /oauth/guest/token/grant` (fallback)
- `POST /MajorRegister`

**Behavior**

- Register returns `{"code": 0, "data": {"uid": "1000000001"}}` with an incrementing UID.
- Token returns `token-<uid>` / `open-<uid>`; primary uses a `data` wrapper, fallback uses top-level keys.
- MajorRegister decrypts the AES-CBC request, decodes protobuf field 1 as the name, and responds with fields 3 (game ID) and 9 (name).
- `server.settings()` returns a `Settings` pointed at the mock.

**Failure/rate-limit injection**

- `rate_limit_after=N` — allow N registrations, then limit.
- `rate_limit_mode="429"` — HTTP 429.
- `rate_limit_mode="1006"` — HTTP 200 with `code: 1006`.
- `fail_register`, `fail_token`, `fail_major` — HTTP 500 paths.
- Counters: `register_calls`, `token_calls`, `major_calls`; records `passwords`, `names`, `requests`.

**Lifecycle**

- Thread starts in `__init__`.
- Use as a context manager or call `close()`; `close()` calls `shutdown()`, `server_close()`, and joins the thread.

### 2.6 `tests/test_account_generator.py` — Phase 3

Five tests:

1. Bulk generation against the mock verifies counts, UIDs, game IDs, password/name prefixes, region, and ISO timestamps.
2. Rate-limit early stop for HTTP 429.
3. Rate-limit early stop for `code == 1006`.
4. Non-rate-limit token failures are counted without setting `rate_limited`.
5. Generated accounts merge into `AccountStore` end-to-end with a timestamped backup and duplicate preservation.

### 2.7 How the completed pieces fit

```text
generate_bulk()
  -> register_account() -> POST guest:register
  -> get_access_token() -> POST token:grant (or fallback)
  -> major_register()   -> POST MajorRegister
  -> normalized records
  -> merge_accounts()   -> load existing -> dedupe -> backup -> atomic write
```

---

## 3. Key Technical Findings & Known Risks from `AUDIT.md`

These are legacy issues, not regressions in `unified_ff/`. They must be addressed or isolated before the unified tool depends on the legacy code.

### 3.1 Protobuf gencode/runtime mismatch — **P0**

`Pb2/*_pb2.py` is split across two generator versions:

| Files | Gencode | Consequence |
|---|---|---|
| `DEcwHisPErMsG_pb2.py`, `GenWhisperMsg_pb2.py`, `MajoRLoGinrEs_pb2.py`, `PorTs_pb2.py`, `Team_msg_pb2.py`, `sQ_pb2.py` | **6.30.0** | Call `runtime_version.ValidateProtobufRuntimeVersion(6, 30, 0, ...)`; fail on older runtimes |
| `Fo_pb2.py`, `MajoRLoGinrEq_pb2.py` | **4.25.1** | Old descriptor style |

Verified in this environment with protobuf **4.21.12**:

```text
from Pb2 import MajoRLoGinrEs_pb2
ImportError: cannot import name 'runtime_version' from 'google.protobuf'
```

**Fix direction:** regenerate all `Pb2/` with one `protoc`/`grpcio-tools` version and pin the matching runtime (`protobuf>=6.30,<7` or `==4.25.1`). Do not ship mixed gencode.

### 3.2 `MultiAccountManager` scoping and schema mismatch — **P0**

- `create_account_join_packet` is indented inside `create_authenticated_join`, not a class method; `self.create_account_join_packet(...)` raises `AttributeError`.
- `load_accounts` exists only as a method, but `real_multi_account_join` and `/fastmultijoin` call a global `load_accounts()` → `NameError`.
- `accounts.json` is a **list**, but both callers use `.items()` → `AttributeError: 'list' object has no attribute 'items'`.
- `create_authenticated_join` ignores its account/token arguments and uses the bot's normal invite path, so “multi-account” joins are not actually authenticated per account.

### 3.3 Missing `await` on async helpers — **P0/P1**

- `xHeaders.py` embeds `EnC_AEs(...)` / `EnC_Uid(...)` coroutines inside f-strings and passes them to `bytes.fromhex()` → `TypeError`.
- `xC4.SPam_Room` uses async `ArA_CoLor()` / `xBunnEr()` without `await`.
- `app.send_title_msg` calls async `encrypt_packet` / `nmnmmmmn` without `await`, uses an undefined `self`, and references undefined helpers.

### 3.4 Global writer mutation/closure hazards — **P0**

- `TcPOnLine` sets both `online_writer` and `whisper_writer` to `None` at startup, clobbering the chat task.
- `TcPChaT` closes `whisper_writer` after every command and sets it to `None`; later sends fail.
- Both tasks close writers they do not own; reconnect loops can replace a writer between `write()` and `drain()`.
- `GetLoginData` mutates the global `Hr` Authorization header, so concurrent accounts can overwrite each other.

**Fix direction:** one connection/writer owner, `asyncio.Lock`, `is_closed` checks, one reconnect supervisor, no cross-task closes.

### 3.5 Guest generator CLI/anti-tamper blockers — **P0 for headless use**

- `verify_script_integrity()` hard-exits via `sys.exit(1)` on a YouTube-URL hash mismatch.
- `check_first_time_subscription()` opens browsers/OS handlers and blocks on `input()`; EOF exits the process.
- `main()` uses blocking `input()` for region, count, name prefix, and password prefix.
- `session.verify = False` disables TLS verification.

Phase 3 removes all of these from the library path.

### 3.6 Backup collision risk — **new code, minor**

`create_backup` uses second-resolution names (`accounts_YYYYMMDD_HHMMSS.json`). Two merges within the same second overwrite the earlier backup. The filename format is specified, so the current implementation keeps it. If this matters, add microseconds or a collision suffix when the file already exists.

### 3.7 Other legacy risks worth tracking

- Hardcoded guest UID/password in `app.py:3792`, matching `guest100067.txt`.
- `accounts.json` (200 credential pairs) and `guest100067.txt` are committed in the legacy repo.
- Command dispatch uses independent `if`s with overlapping prefixes (`/joinroom` also runs `/join`, `/exit` also runs `/e`, etc.).
- External Flask/Instagram API and third-party token/panel endpoints are availability, privacy, and supply-chain risks.
- `xHeaders.ToK` starts an import-time daemon thread and writes `token.txt`.
- Several packet builders hardcode fixed UIDs/names/timestamps.

---

## 4. Remaining Roadmap (Phases 4–5)

### Phase 4 — Protocol, connector, team cycler

**`unified_ff/protocol.py`**

- Extract the packet encode/decode layer from `xC4.py` and `app.py`.
- Prefer explicit `key`/`iv` arguments over module globals.
- Make packet type/region explicit; remove hardcoded identities.
- Keep only the packet builders needed for: auth, online connect, team join, match start, lobby/status, squad leave.
- Add unit tests for varint, length-delimited fields, AES round-trip, and packet type selection.

**`unified_ff/connector.py`**

- Async connection manager for online/chat sockets.
- Single writer owner, `asyncio.Lock`, `is_closed` checks, one reconnect supervisor.
- Timeouts and cancellation; no import-time network side effects.
- Reuse `Settings` for endpoints/timeouts.
- Tests with a local TCP mock (Phase 5).

**`unified_ff/team_cycler.py`**

- Scoped state machine: **join team → start match → wait in lobby → leave squad → repeat**.
- Explicit states, retry/backoff, stop conditions, cancellation.
- No spam/emote/reject/lag features from the legacy command set.
- Unit tests for state transitions and failure/retry paths.

### Phase 5 — TCP mock, end-to-end test, CLI, runner

**`tests/mock_game_tcp.py`**

- Local TCP server that speaks the minimal login/online/chat/team packet subset.
- Configurable responses for join success/failure, match start, lobby wait, and leave.

**`tests/test_end_to_end_mock.py`**

- Generate accounts against `tests/mock_garena_http.py`.
- Merge into a temporary `AccountStore`.
- Connect through `connector` to `mock_game_tcp`.
- Run one or more team cycles and assert join/start/lobby/leave sequence.

**`unified_ff/cli.py`**

- Non-interactive commands, e.g.:
  - `generate --count N --region IND`
  - `merge --accounts PATH`
  - `cycle --team-code CODE --cycles N`
- No `input()`; exit codes and clear errors.

**`run.py`**

- Small entrypoint that dispatches to `unified_ff.cli`.

### Cross-cutting work

- Regenerate/pin `Pb2/` before any legacy protocol reuse.
- Decide whether to adapt or isolate `APIS/insta.py` and third-party info APIs.
- Keep legacy files untouched until the replacement path is tested.
- Update `requirements.txt` and documentation after each phase.

---

## 5. Git & Secret Hygiene Check

### 5.1 Repository state

**Workspace root `/root/Guild_Glory_Bot` is not a Git repository.**

```text
fatal: not a git repository (or any of the parent directories): .git
```

Therefore `AUDIT.md`, `requirements.txt`, `memory.md`, `unified_ff/`, and `tests/` are currently outside version control.

**Legacy sub-repository `free-fire-guild-bot-tcp/`**

```text
On branch subhajit-maji
Your branch is up to date with 'origin/subhajit-maji'.
nothing to commit, working tree clean
```

- Remote:
  ```text
  origin  https://github.com/subhajit-maji/free-fire-guild-bot-tcp.git (fetch)
  origin  https://github.com/subhajit-maji/free-fire-guild-bot-tcp.git (push)
  ```
- Local branches: `subhajit-maji`.
- Remote branches: `origin/HEAD -> origin/subhajit-maji`, `origin/subhajit-maji`, plus 12 `origin/copilot/*` branches.
- Latest commit: `bdff2e4 Update accounts.json`.

### 5.2 `.gitignore` state

| Location | Contents |
|---|---|
| `/root/Guild_Glory_Bot/.gitignore` | **Missing** |
| `free-fire-guild-bot-tcp/.gitignore` | `__pycache__/`, `*.pyc` only |
| `guest_account_creator/.gitignore` | **Missing** |

Not ignored today: `.pytest_cache/`, `accounts.json`, `guest100067.txt`, `token.txt`, `backups/`, generated `kaddu yt/` output, `.env`, temp files.

### 5.3 Files containing credentials, tokens, or large account lists

| Path | Contents | Git status | Recommendation |
|---|---|---|---|
| `free-fire-guild-bot-tcp/accounts.json` | 200 `{uid, password}` pairs (10-digit UIDs, 64-char hex passwords) | **Tracked** in legacy repo | Remove from tracking/history; rotate if repo was public |
| `free-fire-guild-bot-tcp/guest100067.txt` | One guest account (`com.garena.msdk.guest_uid`, `...guest_password`) | **Tracked** in legacy repo | Remove from tracking/history; rotate |
| `free-fire-guild-bot-tcp/app.py` | Hardcoded guest UID/password at line 3792 (same as `guest100067.txt`) | **Tracked** | Move to env/config; rotate; do not ship |
| `unified_ff/config.py` | Protocol secrets: `API_KEY`, `AES_KEY`, `AES_IV`, `GGRE_TOKEN` | Not in Git (root not a repo) | Keep out of public commits or treat as sensitive protocol material |
| `guest_account_creator/main.py` | Same protocol secrets and flow constants | Not in Git (root not a repo) | Same as above |
| `token.txt` | Runtime bearer token written by legacy `xHeaders.ToK` | **Not present** | Ignore it before it appears |
| `backups/` | Account backups created by `merge_accounts` | **Not present** | Ignore; never commit |
| `kaddu yt/` | Legacy generator output (`accounts.txt`, `accounts_<REGION>_<timestamp>.json`) | **Not present** | Ignore; never commit |
| `.pytest_cache/` | Local pytest cache | Present, untracked | Add to `.gitignore` |

### 5.4 Pre-push hygiene checklist

Do **not** run `git push` yet. Before publishing:

1. Decide repository layout. The unified tool lives at the workspace root; the legacy code is a separate Git repo. Initialize the root repo only after adding a `.gitignore`.
2. Rotate the guest credentials in `guest100067.txt` and all 200 passwords in `accounts.json` if the legacy repo has ever been public.
3. Remove tracked secrets from the legacy repo:
   ```bash
   git -C free-fire-guild-bot-tcp rm --cached accounts.json guest100067.txt
   ```
   Then rewrite history (`git filter-repo` or BFG) before pushing, because `git rm --cached` alone leaves the old blobs in history.
4. Add ignores for:
   ```text
   __pycache__/
   *.pyc
   .pytest_cache/
   accounts.json
   guest100067.txt
   token.txt
   backups/
   kaddu yt/
   .env
   *.tmp
   ```
5. Keep `unified_ff/config.py` and `guest_account_creator/main.py` out of public releases, or move protocol constants to a non-committed config/env file.
6. Never commit `backups/` or generated account outputs.
7. Confirm `git status` is clean and `git diff --cached` contains no secrets before the first push.
8. If the root becomes a repo, add the legacy sub-repo as a submodule or vendor it deliberately; do not accidentally commit its `.git/` directory.

---

## 6. Continue Here

- **Objective:** complete the unified tool without modifying legacy sources.
- **Done:** Phase 1 audit/deps, Phase 2 account store, Phase 3 config/generator/mock/tests (14 tests passing).
- **Next:** Phase 4 — `unified_ff/protocol.py`, `unified_ff/connector.py`, `unified_ff/team_cycler.py`.
- **Blocker:** protobuf gencode/runtime mismatch must be resolved before reusing `Pb2/` or legacy login packets.
- **Security blocker before any push:** tracked `accounts.json` / `guest100067.txt` and hardcoded credentials in `app.py`; rotate and scrub history.
- **Do not push yet.** Create/verify `.gitignore`, remove tracked secrets, then ask for approval.
