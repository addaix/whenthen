# whenthen.vocabulary

The vocabulary: names for tasks that come back, each one a command template.

“Update correspondences” should not be re-derived into a command every time someone
says it. An intent records the mapping once: a key, the phrases people use for it,
and an argv template. The model matches what was said to a key; this module turns
the key and its parameters into the exact command.

An intent is a JSON document in the `intents` store:

```default
{"key": "update-correspondences",
 "phrases": ["update correspondences", "sync my channels"],
 "argv": ["{python}", "-m", "correspond", "sync", "{source?}"],
 "description": "Update the local copies of the subscribed sources.",
 "contributed_by": "correspond"}
```

Template rules, deliberately few: an argv element may contain `{name}`, filled
from the parameters given; an element that is exactly `{name?}` is dropped when
that parameter is absent; `{python}` is the interpreter running whenthen. A missing
required parameter is an error that names it.

Parameters are strings unless the intent declares them: `"params": {"days":
{"type": "int", "default": 7}}` (types `str`, `int`, `float`, `bool`) makes a
wrong value an error when the job is added, not at 3 a.m., and a default makes a
required parameter optional.

Any package can contribute an intent without whenthen importing it: it hands a
JSON document to `whenthen intent-add --from <file>`. Nothing is discovered by
import, so a tool in another language, or in another environment, can contribute.
A package can also *offer* its entries: it names a JSON file (a document, or a list of
them) in the entry-point group `whenthen.intents`, as a path inside its
distribution, written as the entry-point syntax `package.folder:file.json`:

```default
[project.entry-points."whenthen.intents"]
correspond = "correspond.data:intents.json"
```

`whenthen intents --discover` lists what the installed packages offer and whether
each entry is new, the same as the stored one, or differs; the file is read, never the
package imported. An entry joins the vocabulary only when a person adds it
(`whenthen intent-add --discovered KEY`).

### Module Attributes

| [`ENTRY_POINT_GROUP`](#whenthen.vocabulary.ENTRY_POINT_GROUP)   | The entry-point group in which a package offers a JSON file of intents.   |
|----------------------------------------------------------------------|---------------------------------------------------------------------------|
| [`PARAM_TYPES`](#whenthen.vocabulary.PARAM_TYPES)         | The types a parameter may declare, each the function that reads its text. |

### Functions

| [`discover`](#whenthen.vocabulary.discover)(\*[, root, group])                | What installed packages offer: each entry, with whether it is new, the same, or differs.   |
|---------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------|
| [`expand`](#whenthen.vocabulary.expand)(intent[, params])                   | The exact argv for `intent` with `params` filled in.                                       |
| [`get_intent`](#whenthen.vocabulary.get_intent)(key, \*[, root])                | The intent stored under `key`; an error naming the keys that exist otherwise.              |
| [`intents_store`](#whenthen.vocabulary.intents_store)([root])                      | Intents by key.                                                                            |
| [`make_intent`](#whenthen.vocabulary.make_intent)(key, \*, argv[, phrases, ...]) | A checked intent record.                                                                   |
| [`parameters`](#whenthen.vocabulary.parameters)(argv[, declared])               | The parameters an argv template takes, each with whether it is required.                   |

### Exceptions

| [`IntentError`](#whenthen.vocabulary.IntentError)   | An intent could not be read, stored or expanded.   |
|----------------------------------------------------------------|----------------------------------------------------|

### whenthen.vocabulary.ENTRY_POINT_GROUP *= 'whenthen.intents'*

The entry-point group in which a package offers a JSON file of intents.

### *exception* whenthen.vocabulary.IntentError

Bases: [`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

An intent could not be read, stored or expanded.

### whenthen.vocabulary.PARAM_TYPES *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Callable](https://docs.python.org/3/library/collections.abc.html#collections.abc.Callable)[[[str](https://docs.python.org/3/builtins/stdtypes.html#str)], [Any](https://docs.python.org/3/library/typing.html#typing.Any)]]* *= {'bool': <function \_bool>, 'float': <function \_float>, 'int': <class 'int'>, 'str': <class 'str'>}*

The types a parameter may declare, each the function that reads its text.

### whenthen.vocabulary.discover(`*`, root=None, group='whenthen.intents')

What installed packages offer: each entry, with whether it is new, the same, or differs.

Reads the JSON file each entry point names (`package.folder:file.json`, inside the distribution) and
imports nothing. A file that cannot be read is reported as an `error` row, not
raised, so one broken package does not hide the others. Nothing is stored.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]]

### whenthen.vocabulary.expand(intent, params=None)

The exact argv for `intent` with `params` filled in.

```pycon
>>> it = make_intent('sync', argv=['{python}', '-m', 'correspond', 'sync', '{source?}'])
>>> expand(it, {'source': 'github:o/r'})[1:]
['-m', 'correspond', 'sync', 'github:o/r']
>>> expand(it)[1:]
['-m', 'correspond', 'sync']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### whenthen.vocabulary.get_intent(key, `*`, root=None)

The intent stored under `key`; an error naming the keys that exist otherwise.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.vocabulary.intents_store(root=None)

Intents by key.

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.vocabulary.make_intent(key, `*`, argv, phrases=None, description='', cwd=None, contributed_by=None, params=None)

A checked intent record. `params` declares types and defaults (see the module’s docstring).

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Any`](https://docs.python.org/3/library/typing.html#typing.Any)]

### whenthen.vocabulary.parameters(argv, declared=None)

The parameters an argv template takes, each with whether it is required.

```pycon
>>> parameters(['{python}', '-m', 'correspond', 'sync', '{source?}'])
{'source': False}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`bool`](https://docs.python.org/3/builtins/functions.html#bool)]
