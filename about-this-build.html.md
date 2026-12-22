# About this build

This documentation was built on **2026-12-22 01:03 UTC** from commit 48e7874 on branch main, for **whenthen 0.0.78** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.78) is behind the latest release on PyPI (0.0.79): `pip install whenthen` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 48e7874449dd1f8d096a92a140860827386b779f |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/whenthen       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/whenthen                                                               |
| Run          | 50940621712                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 48e7874449dd1f8d096a92a140860827386b779f (in the history of the built commit) |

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

Latest release: 0.0.79, newer than the documented version (0.0.78).

## Reproduce

```bash
git clone https://github.com/addaix/whenthen && cd whenthen
git checkout 48e7874449dd1f8d096a92a140860827386b779f
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
