# About this build

This documentation was built on **2026-12-22 11:38 UTC** from commit 8eaf203 on branch main, for **whenthen 0.0.82** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.82) is behind the latest release on PyPI (0.0.83): `pip install whenthen` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 8eaf203aaf019546373e07d6e0c91fd047f00cc5 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/whenthen       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/whenthen                                                               |
| Run          | 51047462778                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 8eaf203aaf019546373e07d6e0c91fd047f00cc5 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.26  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                                         |
|---------------|-----------------------------------------|
| theme         | auto (Sphinx theme sphinxawesome_theme) |
| accent        | #006c35                                 |
| api_generator | autosummary                             |
| ignore        | tests/, scrap/, examples/               |
| agent_outputs | true                                    |
| aggregates    | md                                      |
| ai_artifacts  | true                                    |

## Package on PyPI

Latest release: 0.0.83, newer than the documented version (0.0.82).

## Reproduce

```bash
git clone https://github.com/addaix/whenthen && cd whenthen
git checkout 8eaf203aaf019546373e07d6e0c91fd047f00cc5
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
