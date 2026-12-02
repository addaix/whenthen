"""The one base class of every error whenthen raises on purpose.

A surface (the command line, a server) catches :class:`WhenthenError` to tell "what
was asked cannot be done" (one line for the caller) from a bug (a traceback).
"""


class WhenthenError(Exception):
    """What was asked cannot be done; the message says why and what to do."""
