# About this build

This documentation was built on **2026-12-21 15:11 UTC** from commit 6c572de on branch main, for **whenthen 0.0.73** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.73) is ahead of the latest release on PyPI (0.0.72): these docs describe unreleased code.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 6c572dee7a52edc73a2e73f6c338b3dc06a63261 |
| Branch              | main                                     |
| Tags at this commit | 0.0.73                                   |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/whenthen       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/whenthen                                                               |
| Run          | 50830296393                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 5f9df01c519aa454880b1417bb81ea78d6a6e4c2 (in the history of the built commit) |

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

Latest release: 0.0.72, older than the documented version (0.0.73).

## Reproduce

```bash
git clone https://github.com/addaix/whenthen && cd whenthen
git checkout 6c572dee7a52edc73a2e73f6c338b3dc06a63261
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
