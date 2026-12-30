---
status: accepted
date: 2026-12-29
amends: "0040, 0048, 0049, 0056, 0064"
---

# Harden Environment Scanning, Add `SecretDirSource`, and Close Public Ergonomics Gaps

## Context and Problem Statement

Two rounds of live comparative usability studies (covering Typer CLIs, async live reload, flat 12-factor APIs, containerized `/run/secrets/` deployments, and a five-mistake debugging gauntlet) surfaced six concrete product and API gaps:

1. **Ambient `os.environ` ingestion hazard and unprefixed 12-factor friction.**
   - `EnvSource("")` previously scanned every variable in `os.environ` (130+ host OS variables such as `PATH`, `HOME`, `USER`, and ambient credentials), silently polluting `SchemalessConfig`, colliding with schema fields like `user` or `host`, and failing `ConfigDict(extra="forbid")`.
   - Flat 12-factor apps using unprefixed variables (`DATABASE_URL`, `PORT`) had to invent a fake prefix (`EnvSource("API", aliases=...)`) to stop `EnvSource` from scanning `os.environ`.
   - In `flat_to_nested()`, keys claimed by `aliases` were still emitted by the convention scan when `prefix=""`, producing duplicate extra keys that broke `extra="forbid"` and risked duplicating aliased secrets under unmasked names.
2. **No built-in source for file-mounted container secrets (`/run/secrets/`).**
   - Docker Swarm, Docker Compose, and Kubernetes Secret volume mounts write one secret value per file (with Kubernetes rotating secrets through symlinks into dot-prefixed `..data` / `..2026_*` directories). Users had to write ~80 lines of custom filesystem, symlink, newline-stripping, and error-wrapping glue.
3. **Unexported sync-source type alias.**
   - `load()`, `explain()`, `LazyConfig`, and `LazyConfig.bind()` accept `Sequence[SyncCapable]` (`SyncSource | BindingSource`), so CLI binding sources work alongside sync sources while `AsyncSource` remains a static type error. Because the alias was private, strict-typed users building mixed file/env/CLI source lists hit repeated `basedpyright` errors.
4. **Testing `EnvSource` without distorting its contract.**
   - One study trial wanted an optional `environ: Mapping[str, str] | None = None` override on `EnvSource` to avoid mutating `os.environ` in tests.
5. **Boilerplate lookup on `Explanation`.**
   - Both cold users and `confiq`'s own test suite repeatedly constructed `{entry.path: entry for entry in report.entries}` or linear `next(...)` scans to look up one field's `FieldOrigin`.
6. **Private `_UnboundConfigError` leaking in tracebacks.**
   - Dereferencing an unbound `LazyConfig` proxy raised private `confiq._lazy._UnboundConfigError(AttributeError)`, which did not inherit `ConfiqError` despite `confiq` documenting `ConfiqError` as the base for all runtime errors.

## Decision Drivers

- **Never ingest ambient host `os.environ` accidentally.** Reading the full process environment is a security and correctness hazard and must not be reachable through `EnvSource`.
- **Keep each source honest about its backing boundary.** `EnvSource` reads `os.environ`; `FileSource`, `DotenvSource`, and `SecretDirSource` read filesystem paths; in-memory tests use `MemorySource`, `MutableMemorySource`, or `LazyConfig.bound_to()` / `override()`.
- **Stay zero-extra-dependency in core.** `SecretDirSource` needs only stdlib `pathlib` and `codecs`.
- **Preserve exact dotted-key support and static sync/async safety.**

## Considered Options

### Unprefixed environment variables on `EnvSource`

- **Option A (chosen): Reject `prefix=""`, default `prefix: str | None = None` (positional or keyword), and support explicit aliases-only mode (`EnvSource(aliases=...)`).** Also exclude aliased source names from the convention scan in `flat_to_nested()`.
- **Option B: Option A plus a third `allow` / `from_vars(...)` selector.** Reduces repetition for flat 12-factor apps, but introduces a third selection mechanism alongside `prefix` and `aliases`.
- **Option C: Schema-driven unprefixed mode probing declared schema fields in `os.environ`.** Still suffers accidental collisions with ambient OS variables (`USER`, `HOME`, `PATH`, `HOST`), silently ignores env typos under `extra="forbid"`, and couples `EnvSource` to schema inspection.

### Testing `EnvSource` (`environ=` vs. pure/impure boundary)

- **Option A (chosen): Keep `EnvSource` strictly bound to `os.environ` (no `environ=` parameter and no `os.environ`-mutating helper).** Keep flat-to-nested translation pure in `_env_mapping.flat_to_nested()` (unit-tested with plain dicts) and keep `EnvSource.fetch()` a thin shell tested at the real `os.environ` boundary with `monkeypatch.setenv`.
- **Option B: Add keyword-only `environ: Mapping[str, str] | None = None` to `EnvSource`.** Helps in-process multi-threaded tests of env-var wiring, but turns `EnvSource` into a hybrid of OS-env reader and flat memory source solely for testing.

### File-mounted secrets (`/run/secrets/`)

- **Option A (chosen): Ship `SecretDirSource` in core `confiq` (stdlib `pathlib`, zero extra deps).**
- **Option B: Document a custom `SyncSource` recipe instead of shipping a built-in source.** Forces every Docker/Kubernetes user to re-implement symlink handling, `..data` exclusion, CRLF stripping without `.strip()` corruption, and safe decode error handling.

### Public type alias, `Explanation` lookup, and `UnboundConfigError`

- Rename `SyncCapable` to `SyncCapableSource` (`SyncSource | BindingSource`) and export it from `confiq` and `confiq.source`.
- Add `__getitem__`, `get`, and `__contains__` to `Explanation`, indexed by exact `FieldOrigin.path` (without dot-splitting, so literal dotted mapping keys such as `labels.app.kubernetes.io/env` work verbatim).
- Promote `_UnboundConfigError` to public `UnboundConfigError(AttributeError, ConfiqError)` in `confiq.exceptions` and `confiq`.

## Decision Outcome

Chosen options: **Option A** on all items.

1. **`EnvSource` hardening and aliases-only mode (`src/confiq/source/_env.py`, `_env_mapping.py`):**
   - `EnvSource.__init__` takes `(prefix: str | None = None, delimiter: str = "__", *, aliases: Mapping[str, str] | None = None, profile: str | None = None)`.
   - `EnvSource("")` and `EnvSource("", aliases=...)` raise `ValueError`.
   - `EnvSource()` / `EnvSource(None)` without aliases raises `ValueError`.
   - When `prefix is None`, `EnvSource.name` is `"env:aliases"` and `fetch()` looks up only the exact variable names declared in `aliases` from `os.environ`, never iterating unrelated host variables.
   - `flat_to_nested()` accepts `prefix: str | None` (`None` skips convention scanning; `""` remains valid for app-owned `DotenvSource` and `SecretDirSource`). Keys claimed by `aliases` are skipped during the convention scan so they rebind cleanly without emitting duplicate extra keys.
   - `EnvSource` accepts no `environ=` parameter; pure translation tests live in `tests/unit_tests/test_env_mapping.py` and thin `os.environ` boundary tests live in `tests/unit_tests/test_env_source.py`.
2. **`SecretDirSource` (`src/confiq/source/_secret_dir.py`, exported from `confiq` and `confiq.source`):**
   - Signature: `SecretDirSource(path="/run/secrets", *, prefix="", delimiter="__", aliases=None, required=False, strip_newlines=True, encoding="utf-8", profile=None)`.
   - `name` is `f"secret-dir:{path}"`; implements `SyncSource` and `AliasedSource`.
   - Absent directory returns `{}` when `required=False` and raises `SourceNotFoundError` when `required=True`. A non-directory path raises `SourceError`.
   - Follows symlinks to regular files (supporting Kubernetes Secret mounts), skips dot-prefixed entries (`..data`, `..2026_*`, `.DS_Store`) unless explicitly named in `aliases`, skips subdirectories, and fails loudly with `SourceError` on broken symlinks for matching entries.
   - Filters entries by `prefix` and `aliases` before opening files so unrelated binary files in shared directories are not read.
   - Reads raw bytes and decodes explicitly with `encoding` (avoiding universal-newline `\r\n` mangling), stripping trailing `\r` and `\n` when `strip_newlines=True` while preserving spaces and internal newlines. Decode errors raise `SourceError` naming only the filename, encoding, and reason with `from None` so raw secret bytes never attach via `__cause__`.
   - Rejects path separators (`/`, `\`) and `.` / `..` in alias filenames upfront with `ValueError`, and validates `encoding` via `codecs.lookup()` at construction.
3. **`SyncCapableSource` (`src/confiq/source/_source.py`, `confiq`, `confiq.source`):**
   - Renamed internal `SyncCapable` to `SyncCapableSource` (`SyncSource | BindingSource`) and exported it from both `confiq` and `confiq.source`.
4. **`Explanation` keyed lookup (`src/confiq/_explain.py`):**
   - Added `__getitem__(path)`, `get(path, default=None)`, and `__contains__(path)` backed by a private `compare=False` index built in `__post_init__` (rejecting duplicate entry paths with `ValueError`). Exact `FieldOrigin.path` indexing preserves literal dotted mapping keys and dataclass equality/hashability.
5. **`UnboundConfigError` (`src/confiq/exceptions.py`, `confiq`, `src/confiq/_lazy.py`):**
   - Promoted `_UnboundConfigError` to `UnboundConfigError(AttributeError, ConfiqError)`. Dual inheritance keeps all runtime errors under `ConfiqError` while preserving safe `hasattr()` / `getattr(..., default)` probing on unbound module-level proxies (and placing `AttributeError` first satisfies Python's `AttributeError.__init__` MRO cleanly).

## Consequences

**Positive:**
- Ambient host `os.environ` ingestion via `EnvSource("")` is eliminated, and unprefixed 12-factor apps work cleanly with `extra="forbid"` via `EnvSource(aliases=...)`.
- Aliased keys in `DotenvSource`, `EnvSource`, and `SecretDirSource` no longer emit duplicate unaliased keys that break `extra="forbid"` or expose aliased secrets under unmasked names.
- Docker and Kubernetes `/run/secrets/` mounts work out of the box with zero extra dependencies.
- Strict-typed callers can annotate mixed sync + CLI source collections with `SyncCapableSource`, look up `Explanation` entries directly via `report["path"]`, and catch `UnboundConfigError` or `ConfiqError` on unbound `LazyConfig` reads.

**Negative:**
- Breaking pre-1.0 change for any caller passing `EnvSource("")` or expecting `DotenvSource(aliases=...)` to emit both the original unaliased key and the aliased path. Acceptable pre-1.0 with no external users.
- Tests exercising real `os.environ` via `EnvSource` mutate process-global state (use `monkeypatch.setenv` and process-isolated parallelism such as `pytest-xdist` rather than in-process threads).
