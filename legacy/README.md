# Legacy root copies (moved out of the project root)

These files were duplicate copies of modules that now live under `app/`, `frontend/` and `data/`.
They are kept here for reference only. They are not imported by the application or the tests.

Keeping them in the project root broke `pytest`: the root `platform.py` shadowed Python's
standard `platform` module, which `uuid` imports.
