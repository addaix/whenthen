# whenthen.errors

The one base class of every error whenthen raises on purpose.

A surface (the command line, a server) catches [`WhenthenError`](#whenthen.errors.WhenthenError) to tell “what
was asked cannot be done” (one line for the caller) from a bug (a traceback).

### Exceptions

| [`WhenthenError`](#whenthen.errors.WhenthenError)   | What was asked cannot be done; the message says why and what to do.   |
|------------------------------------------------------------------|-----------------------------------------------------------------------|

### *exception* whenthen.errors.WhenthenError

Bases: [`Exception`](https://docs.python.org/3/builtins/exceptions.html#Exception)

What was asked cannot be done; the message says why and what to do.
