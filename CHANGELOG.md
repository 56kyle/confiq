## v0.5.0 (2026-12-29)

### Feat

- export SyncCapableSource, SecretDirSource, and UnboundConfigError
- **explain**: add keyed path lookup to Explanation
- **source**: add SecretDirSource for file-mounted container secrets
- **source**: forbid empty EnvSource prefix and add aliases-only mode

### Fix

- **source**: deduplicate not-found paths and guard prefix types
- **cli**: capture parent contexts and unwrap callback type hints
- **resolve**: preserve safe error messages and factory inference
- **explain**: track exact key segments for dotted mapping keys

## v0.4.0 (2026-12-28)

### Feat

- **overrides**: move overrides to LazyConfig.override and focus namespaces
- **handle**: hold strong reload subscriber references by default
- **source**: add dotenv prefix parity, env warnings, and error hints
- **schema**: use SchemalessConfig as schema type and retire None
- **load**: require a schema type in ResolutionSpec.__init__
- **load**: move spec execution to ResolutionSpec methods
- **load**: allow keyword spec argument across entry points

### Fix

- **load**: validate ResolutionSpec profile and polish boundary errors
- **resolve**: validate source sequences before reading attributes

### Refactor

- **resolve**: narrow sync sources at public boundaries

## v0.3.0 (2026-12-19)

### BREAKING CHANGE

- Removes top-level confiq.spec_with(); use spec.with_overrides(overrides) instead (source name changed to 'overrides').
- FieldAnnotations now maps paths to immutable tuple[object, ...] instead of list[Any].

### Feat

- **load**: replace spec_with with ResolutionSpec.with_overrides

### Fix

- **explain**: guard unset dataclass fields in _read_segment
- **core**: validate adapter plugins, fetched payloads, and guards
- **cli**: validate CommandContext and reject duplicate ConfigBind
- **sources**: validate source inputs, boundaries, and env segments
- **paths**: validate str-keyed mappings and add TypeGuard helpers
- **explain**: fix secret-dict provenance and unify ResolutionOutcome
- **sources**: wrap dotenv decode errors and reject empty delimiter
- **adapter**: reject dataclass instances in is_stdlib_dataclass
- **lazy**: prevent override cache leak with weak OverrideFrame
- **schemaless**: defensively deep-copy input mappings on construction

### Refactor

- **cli**: flatten argparse and command-context binding helpers
- **adapter**: add ancestor_paths and flatten type unwrapping
- **core**: freeze FieldAnnotations and split pipeline
- **sources**: harden loader and source boundaries and typing
- **paths**: extract shared dotted-path mapping helpers

## v0.2.0 (2026-12-18)

### Feat

- **core**: simplify LazyConfig and add MutableMemorySource
- **reload**: add ConfigHandle.create_async and recursive frozen check
- **core**: adopt native pydantic secrets and add explain()
- **source**: add AWS Secrets Manager source
- **source**: read remote files via fsspec
- add ConfigHandle reload and the LazyConfig proxy
- bind CLI params and env aliases to config paths
- add async load over the shared resolver
- implement public sync load API
- implement sync resolver pipeline
- implement sync sources and loader dispatch
- add schema adapter layer with path table and resolution
- implement merge and error-aggregation core
- aggregate multiple error contexts in config exceptions
- add new types in preparation for future maturin usage
- add basic stubs for design_d
- revert __main__ back to initial state prior to design_c
- add initial signatures for loading alongside a data structure for config fields
- add initial design_d base structures
- remove all traces of designs prior to d except for adr's for the time being
- change click source to just take the app as input
- add files that were forgotten
- move the cloud subpackage to the sources one
- add cloud subpackage that was forgotten prior
- run general audit changes
- add changes from files and cli sources rework that were missed
- rework how sources interact with files and cli
- run through a small audit prior to larger ask of refactor away loaders
- refactor loaders to not be inlined with plugins
- fix issues listed in audit.md
- remove confiq_transform_value hoo
- add design_c first run implementation
- remove old tests
- remove old tests
- remove non design_c code to start from a fresh slate
- remove etcd support due to package being out of date
- harden various functions
- add many more general improvements
- implements several sources that were planned along with the watch functionality also
- add some edge case considerations to argparse parsing
- add a few different small improvements
- add generated code just to act as a testing bed for some concepts

### Fix

- **reload**: use inspect.iscoroutinefunction for Python 3.14
- **adapter**: unify schema walker with cycle protection
- **source**: close the shape-3 TyperSource provenance mislabel
- acquire the Typer context from typer's vendored click
- **lazy**: harden proxy against hostile copy, writes, and probes

### Refactor

- **typing**: resolve all basedpyright warnings on Python 3.10
- clean up public API names and remove BaseSource
- **core**: tighten merge, resolve, and lazy internals
- **cli**: decouple Click/Typer sources and retire options_from
- remove MergeMode.FILL and the source mode concept
- remove dead typer CLI entry point and rewrite usage doc
- remove dead ConfigHandle import gating
- align core skeleton signatures with ADRs 0026-0032
- declare Source protocol members as read-only properties
- move cli sources in with other sources, then move out bind and options generation to a new module
- rename errors.py to exceptions.py
- refactor Source to SyncSource and create new parent protocol Source for both sync and async
- make resolve and sub functions use ResolvedSnapshot data structure where relevant
- rename errors.py to exceptions.py
- rework env parsing
- optimize imports and in general lint things
- replace excess nesting with ExitStack in test

## v0.1.0 (2026-05-25)

### Feat

- initial commit
