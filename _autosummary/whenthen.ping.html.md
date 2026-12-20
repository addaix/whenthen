# whenthen.ping

A dead-man ping: the one thing that can report a clock that stopped.

Everything else whenthen says about a failure is said by the tick, so a tick that no
longer runs says nothing. The ping inverts that: after each tick, whenthen requests a
URL, and an outside monitor (any service that alerts when a request does not arrive in
time) notices the silence. Nothing about the jobs is sent: it is a plain `GET` with
no query and no body.

The URL is a secret of its own (a monitor’s URL is usually its only credential), so it
is kept in the installation’s settings file and shown only as `scheme://host/…`.
The request has a short timeout and never breaks a tick; its outcome is remembered in
`ping.json` in the data root and read by `whenthen status`.

```pycon
>>> masked('https://hc-ping.com/0a1b2c3d-secret')
'https://hc-ping.com/…'
```

### Module Attributes

| [`TIMEOUT_S`](#whenthen.ping.TIMEOUT_S)   | Seconds the request may take; a monitor that is slow must not slow the tick.   |
|--------------------------------------------------------------|--------------------------------------------------------------------------------|
| [`Opener`](#whenthen.ping.Opener)      | `(url, timeout_s) -> None`, raising on failure.                                |

### Functions

| [`check_url`](#whenthen.ping.check_url)(url)                  | The URL when it is an http(s) address with a host; an error that says so otherwise.        |
|----------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------|
| [`last`](#whenthen.ping.last)([root])                    | The outcome of the latest ping: `{"at", "ok", "error"}` (empty when none was sent).        |
| [`last_path`](#whenthen.ping.last_path)([root])               | Where the latest ping's outcome is kept: `ping.json` in the data directory of `root`.      |
| [`masked`](#whenthen.ping.masked)(url)                     | `scheme://host/…`: where the ping goes, without the part that is the credential.           |
| [`request`](#whenthen.ping.request)(url, \*[, now, opener]) | Request `url` once; `{"at", "ok", "error"}`, never raising (the error text hides the URL). |
| [`send`](#whenthen.ping.send)(\*[, root, now, opener])   | Request the ping URL if one is set; remember and return the outcome (`None`: none is set). |
| [`setting`](#whenthen.ping.setting)([root])                 | The ping URL, or `None` when there is none.                                                |

### whenthen.ping.Opener

`(url, timeout_s) -> None`, raising on failure.

* **Type:**
  How the request is made (a seam for tests)

alias of [`Callable`](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`float`](https://docs.python.org/3/builtins/functions.html#float)], [`None`](https://docs.python.org/3/builtins/constants.html#None)]

### whenthen.ping.TIMEOUT_S *= 5.0*

Seconds the request may take; a monitor that is slow must not slow the tick.

### whenthen.ping.check_url(url)

The URL when it is an http(s) address with a host; an error that says so otherwise.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.ping.last(root=None)

The outcome of the latest ping: `{"at", "ok", "error"}` (empty when none was sent).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.ping.last_path(root=None)

Where the latest ping’s outcome is kept: `ping.json` in the data directory of `root`.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### whenthen.ping.masked(url)

`scheme://host/…`: where the ping goes, without the part that is the credential.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### whenthen.ping.request(url, `*`, now=None, opener=None)

Request `url` once; `{"at", "ok", "error"}`, never raising (the error text hides the URL).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.ping.send(`*`, root=None, now=None, opener=None)

Request the ping URL if one is set; remember and return the outcome (`None`: none is set).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### whenthen.ping.setting(root=None)

The ping URL, or `None` when there is none.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str) | [`None`](https://docs.python.org/3/builtins/constants.html#None)
