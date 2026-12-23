# About this build

This documentation was built on **2026-12-23 22:13 UTC** from commit 15aba03 on branch main, for **whenthen 0.0.84** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.84) is behind the latest release on PyPI (0.0.85): `pip install whenthen` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 15aba03ff1f3807e47ff936b6f61327dc6006be8 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/whenthen       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/whenthen                                                               |
| Run          | 51450205198                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 15aba03ff1f3807e47ff936b6f61327dc6006be8 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.32  |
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

Latest release: 0.0.85, newer than the documented version (0.0.84).

## Reproduce

```bash
git clone https://github.com/addaix/whenthen && cd whenthen
git checkout 15aba03ff1f3807e47ff936b6f61327dc6006be8
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
