"""Absolute-import entry point used by PyInstaller on Windows."""
from plugscribe.windows_backend import main

if __name__ == "__main__":
    raise SystemExit(main())
