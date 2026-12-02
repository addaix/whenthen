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

Any package can contribute an intent without whenthen importing it: it hands a
JSON document to `whenthen intent-add --from <file>`. Nothing is discovered by
import, so a tool in another language, or in another environment, can contribute.

### Functions

| [`expand`](#whenthen.vocabulary.expand)(intent[, params])                   | The exact argv for `intent` with `params` filled in.                          |
|---------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------|
| [`get_intent`](#whenthen.vocabulary.get_intent)(key, \*[, root])                | The intent stored under `key`; an error naming the keys that exist otherwise. |
| [`intents_store`](#whenthen.vocabulary.intents_store)([root])                      | Intents by key.                                                               |
| [`make_intent`](#whenthen.vocabulary.make_intent)(key, \*, argv[, phrases, ...]) | A checked intent record.                                                      |
| [`parameters`](#whenthen.vocabulary.parameters)(argv)                           | The parameters an argv template takes, each with whether it is required.      |

### Exceptions

| [`IntentError`](#whenthen.vocabulary.IntentError)   | An intent could not be read, stored or expanded.   |
|----------------------------------------------------------------|----------------------------------------------------|

### *exception* whenthen.vocabulary.IntentError

Bases: [`WhenthenError`](whenthen.errors.html.md#whenthen.errors.WhenthenError), [`ValueError`](https://docs.python.org/3/builtins/exceptions.html#ValueError)

An intent could not be read, stored or expanded.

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

### whenthen.vocabulary.get_intent(key, , root=None)

The intent stored under `key`; an error naming the keys that exist otherwise.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### whenthen.vocabulary.intents_store(root=None)

Intents by key.

* **Return type:**
  [`MutableMapping`](https://docs.python.org/3/library/collections.abc.html#collections.abc.MutableMapping)

### whenthen.vocabulary.make_intent(key, , argv, phrases=None, description='', cwd=None, contributed_by=None)

A checked intent record.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### whenthen.vocabulary.parameters(argv)

The parameters an argv template takes, each with whether it is required.

```pycon
>>> parameters(['{python}', '-m', 'correspond', 'sync', '{source?}'])
{'source': False}
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`bool`](https://docs.python.org/3/builtins/functions.html#bool)]
