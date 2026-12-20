# About this build

This documentation was built on **2026-12-20 15:20 UTC** from commit f9a1f95 on branch main, for **whenthen 0.0.71** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.71) is ahead of the latest release on PyPI (0.0.70): these docs describe unreleased code.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | f9a1f95bbe83d0f1e3e733099260f879cf0826b6 |
| Branch              | main                                     |
| Tags at this commit | 0.0.71                                   |
| Working tree        | clean                                    |
| Remote              | https://github.com/addaix/whenthen       |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | addaix/whenthen                                                               |
| Run          | 50642809307                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 797352bf920a6d38167e9f593a57d625a6e54dc4 (in the history of the built commit) |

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

Latest release: 0.0.70, older than the documented version (0.0.71).

## Reproduce

```bash
git clone https://github.com/addaix/whenthen && cd whenthen
git checkout f9a1f95bbe83d0f1e3e733099260f879cf0826b6
pip install "epythet==0.2.26"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
