# Test data safety audit — work in progress

**Do not treat the suite as safe for developer machines yet.** This document
records evidence and gaps, not a security approval. Run the suite in a disposable
copy with a synthetic home until the outstanding boundaries are resolved.

| Boundary | Reachable operation and tests | Current isolation and evidence | Remaining gap |
| --- | --- | --- | --- |
| `comms_config.json`, `contacts.json`, `calendar.json` beside `comms_agent.py` | Comms helpers read and can write all three. Gmail setup, WhatsApp and calendar tests call them. | Collection paths and per-test paths redirected in `tests/conftest.py`; Gmail setup also has a module fixture. `test_comms_isolation.py` tests seeded and absent copies. | Fresh children inherit the per-test override paths; seeded and absent regressions are in `test_startup_and_child_isolation.py`. A child can still discard its environment or use native APIs; there is no OS subprocess file boundary. |
| OS keyring / Windows Credential Manager | `comms_agent` reads and `setup_gmail_keyring` reads/writes/deletes credentials. | Bundled fake is loaded before application test imports, and reset per test. A subprocess regression places an instrumented candidate package ahead of site packages and verifies it is not imported. Preloaded keyring fails closed. | Pytest plugins start before conftest; subprocesses that bypass the inherited path or use native APIs need further proof. Tests cannot establish what an unrelated preloaded plugin did before the guard. |
| Gmail / API credentials | Gmail environment variables and Groq, Gemini and Telegram keys can reach network clients. | Those named variables are removed before app imports and restored after pytest; tests inject synthetic values. | Other environment variables, dotenv/config readers and external processes have not been exhaustively guarded. |
| `nova_memory.db` | Import initializes SQLite; `rt_brain._save_mem` writes conversations. | `NOVA_MEMORY_DB` is set before collection and per test, inherited by children. `test_memory_isolation.py` and `test_rt_brain_stale_pending_ttl_expiry` exercise it. A seeded disposable database remained byte-identical. | Preloaded application modules now abort collection, but this cannot undo an earlier side effect. Use the launcher with plugin autoload disabled from process startup, in a disposable VM. |
| `reminders.json` | Import reads reminders; watcher and tools write them. | `NOVA_REMINDERS_PATH` is set before first import and per test; state is reset. Disposable-copy seeded/absent, child and mutation tests are in `test_reminders_isolation.py`. A preloaded module causes a fail-closed error. | A plugin may have imported reminders before conftest; an error cannot undo a prior read. |
| `identity.json` | `identity.get_name()` reads; identity changes write. `test_continuous_mode_survives_exception` and `test_rt_main_barge_in_audio_becomes_next_turn` previously read the real default. | `tests/conftest.py` redirects collection and per-test paths. Synthetic seeded/absent checks in `test_comms_isolation.py`. | Fresh child interpreters inherit `NOVA_IDENTITY_PATH`; children can still discard it. See child seeded/absent and mutation tests. |
| Home, Downloads, screenshots, voice models, config and caches | `tools`, `app_control`, `voice_id`, `semantic_memory` and `creation_agent` reference HOME-derived paths; screenshot and voice APIs can create files or capture private data. | HOME, USERPROFILE, APPDATA, LOCALAPPDATA, XDG_CONFIG_HOME, TEMP, TMP and TMPDIR are redirected before application imports. Existing flow tests use UI doubles. | No comprehensive guard against native screenshot, voice, file or desktop APIs; cached paths from preloaded modules and child processes remain to be reviewed. No complete voice-profile sentinel regression. |
| Other local state | `emotion.py` uses `mood_history.json`; `voice_id.py` uses `boss_voice.npy` (and migrates an old `boss_voice.pkl` to it, renaming that to `boss_voice.pkl.migrated`); `tests/conftest.py` redirects all three paths to temporary files for every test; `main.py` can append `nova_crash.log`. | A disposable full-run audit seeded these filenames and observed unchanged hashes. | File-write paths are not centrally redirected, and byte equality does not prove absence of reads. |
| External network / messaging | SMTP, IMAP, HTTP, LLM, WhatsApp and Telegram paths may communicate externally. | Existing flows use doubles; API secrets are removed. `nova_test_safety` denies Python socket and DNS entry points in pytest, and a `sitecustomize` guard applies to Python children inheriting PYTHONPATH. `test_network_isolation.py` checks parent, child and a disabled-child-guard mutation. Exception: a connect to a loopback literal (127.0.0.1 / ::1) is allowed only inside `socket.socketpair()` in the same thread, because Windows builds asyncio's self-pipe that way; loopback outside socketpair stays denied. | Native network APIs, executables and children that drop the environment or use isolated Python flags can bypass this boundary. It is not proof that all network access is impossible. |
| Subprocess / desktop actions | Tools can launch apps, open browsers, send keystrokes, capture screens, or issue OS commands. | The WhatsApp `--call-probe` CLI test was changed to stub the diagnostic before execution; it previously could focus a window and print OCR/title/config data. Known test subprocess invocations were inspected. | No general process, browser, GUI or native-API deny boundary. Some Windows-native DPI tests intentionally exercise process/thread APIs. |
| Test artifacts | pytest caches, Python bytecode, temp files and nested pytest child processes write on disk. | Tests use temporary paths; collection redirects temp environment to its own temporary directory. | Cache locations and interactions with local plugins have not been fully instrumented. |

## Recorded disposable-run evidence

At checkpoint `ccaf7127bb72fb9dd83a770c17c3471e6a5b58eb`, the suite had
788 passes and 3 skips in reversed order and in deterministic randomized order
(seed 246). The randomized run began with ten production-default files absent
and left them absent. A seeded run after the identity fix left all ten synthetic
file hashes unchanged. An initial seeded audit found two reads of synthetic
`identity.json`; those paths have since been redirected. Python audit hooks have
important blind spots: subprocesses can drop instrumentation; `dir_fd` operations
can appear under misleading paths; and native APIs can bypass Python events.
Therefore these observations do **not** prove complete isolation.

Security and independent code reviews, complete mutation testing, comprehensive
subprocess/network blocking, and post-merge verification remain outstanding.


## Controlled startup and OS boundary

The supported command **inside a disposable, isolated VM only** is
`python test_support/run_tests.py tests/`. It starts a fresh Python interpreter,
sets `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` before pytest starts, clears
`PYTEST_PLUGINS` and `PYTEST_ADDOPTS`, and relies on pytest's built-in plugins.
`tests/conftest.py` rejects already-loaded memory, reminders, comms, identity,
keyring and other application modules; this abort does not undo prior access.
Do not explicitly load third-party plugins. Python startup hooks, inherited
`PYTHONPATH`, and arbitrary test code can run before or bypass these guards.

A practical safe boundary requires a disposable VM or equivalent isolated
machine: create a fresh virtual disk and synthetic user, preinstall dependencies
from a trusted offline source, transfer a source-only copy (no `.git`, secrets,
user data, or host directories), disconnect all network adapters at the
hypervisor, disable shared folders, clipboard, device passthrough and host GUI,
and run tests there. Destroy the VM after inspection. Native commands and
subprocesses are then limited to disposable VM state, not made safe by the
Python guards. Do not use production accounts or credentials in the VM.

In the current Arena environment, Linux user/mount/network `unshare` succeeded,
but the mounted namespace initially retained access to the host filesystem; no
complete isolation setup was established or validated. Docker, Podman and
Bubblewrap were not found. This checkout and its filesystem therefore are not
a verified OS sandbox. GitHub-hosted Windows runners are disposable, but the
workflow does not enforce a network-disabled VM and is not evidence of a
complete execution boundary.

The SQLite `_conn()` conversion was inspected: every production use is a
`with _conn() as c` statement in `memory.py`; no caller expects a raw return.
Regression tests cover commit, rollback and handle closure.
