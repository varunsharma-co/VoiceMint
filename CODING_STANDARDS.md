# Coding Standards

Apply every rule below to all created and modified source files.

## Layout & Boundaries

- **Root contents:** Keep project root limited to the application entry point and `config.py`. Place all other code inside domain or layer packages.
- **Shared logic:** Inspect the codebase before creating a helper, class, or file, and reuse existing code first. Keep single-domain helpers inside that domain's package; promote cross-layer helpers into one dedicated shared-utilities package.
- **Downward dependencies:** Dependencies flow strictly downward: `entry point / interface → domain packages → shared utilities / config`.
- **Dependency injection:** Pass dependencies explicitly and keep module-level state immutable.
- **Isolated integrations:** Put external integrations and swappable implementations behind a `Protocol` or `ABC` inside their domain package.

## Package Facades & Imports

- **Pure facades:** Each package's `__init__.py` contains only re-exports and an explicit `__all__`.
- **Import paths:** Cross-package imports use absolute paths to the package root (`from pkg import Symbol`). Relative imports are intra-package only.

## Configuration & Secrets

- **Single `config.py`:** Store all non-secret settings, defaults, constants, and active provider selections in the single root `config.py`.
- **Single `.env` load:** Store secrets exclusively in `.env`, load them once in `config.py` via `python-dotenv`, and keep `.env.example` synced with placeholder keys. All other modules read settings and secrets from `config.py`.

## Types & Code Conventions

- **Typed boundaries:** Annotate every function parameter and return type. Represent cross-module data with `dataclass` or `TypedDict`, and use Pydantic (or the project's existing validation library) at external or runtime-validated boundaries.
- **File headers:** Start every source file with a 1–2 line module docstring (or comment header for non-Python files) stating its purpose.