"""`python -m hello_pc <action> [key=value ...]` — command-line entry for hello-pc.

Same dispatcher as the library: `hello_pc.hands.call(action, **kw)`.
Use `python -m hello_pc actions` to list actions and their signatures.
"""
from .hands import main

if __name__ == "__main__":
    main()
