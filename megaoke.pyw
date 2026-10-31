"""MegaOke launcher.

Keeps double-click / pythonw behaviour: the real application lives in
megaoke.app.  Use ``python -m megaoke`` or this file - same thing.
"""
from megaoke.app import main

if __name__ == "__main__":
    main()
