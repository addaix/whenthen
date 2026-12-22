# About this build

This documentation was built on **2026-12-22 00:53 UTC** from commit 86d2ac6 on branch main, for **whenthen 0.0.77** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 86d2ac636766a3e440c42490cd965ef6beb8d003 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/whenthen       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/whenthen                                                               |
| Run          | 50938994364                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 86d2ac636766a3e440c42490cd965ef6beb8d003 (in the history of the built commit) |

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

Latest release: 0.0.77, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/whenthen && cd whenthen
git checkout 86d2ac636766a3e440c42490cd965ef6beb8d003
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
