# About this build

This documentation was built on **2026-12-20 15:08 UTC** from commit 4826eca on branch main, for **whenthen 0.0.70** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 4826eca279613013fd9f41fcfc134e4437e49526 |
| Branch              | main                                     |
| Tags at this commit | 0.0.70                                   |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/whenthen       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/whenthen                                                               |
| Run          | 50641459571                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | dbdbad5cc8d5617852386090a6b28b40769a9e6b (in the history of the built commit) |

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

Latest release: 0.0.70, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/addaix/whenthen && cd whenthen
git checkout 4826eca279613013fd9f41fcfc134e4437e49526
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
