# Security requirements change detector

Detects changes between two versions of the CIS Docker Benchmark and runs
[Hadolint](https://github.com/hadolint/hadolint) on a Dockerfile dataset
according to what changed.

## Team

Aaron Sears | 904155234 | ajs0199@auburn.edu

## LLM used in Task 1

**google/gemma-3-1b-it** (Gemma-3-1B), run locally with Hugging Face `transformers`. The model is gated: accept the license on its Hugging Face page and run `hf auth login` once.

## Pipeline

| 1 Extractor | `src/extractor.py` | PDF -> one KDE per requirement with zero-shot, few-shot and chain-of-thought prompts -> `<pdf>-kdes.yaml`, plus `<pdf>-llm-outputs.txt` with every prompt/output |
| 2 Comparator | `src/comparator.py` | two YAMLs -> TEXT file of differing element names and a TEXT file of `NAME,REQU` tuples |
| 3 Executor | `src/executor.py` | differences -> Hadolint rules (or `NO DIFFERENCES FOUND` / `NO MAPPING FOUND`) -> Hadolint scan -> CSV (`FilePath, DefaultSeverity, RULEID, COUNT`) |

All prompts are in PROMPT.md.

## Setup

```
python3 -m venv comp5700-venv
source comp5700-venv/bin/activate          # Windows: comp5700-venv\Scripts\activate
pip install -r requirements.txt
hf auth login                              # Gemma 3 needs an accepted license + token
```

Install Hadolint (https://github.com/hadolint/hadolint/releases) and make sure `hadolint --version` works

## Run

```
python main.py docker-cis-v0.pdf docker-cis-v1.pdf --dockerfiles dockerfiles.zip
```

Everything is written to `outputs/`:

* `<pdf>-kdes.yaml` and `<pdf>-llm-outputs.txt` for each input PDF
* `<v1>-vs-<v2>-element-names.txt` and `...-element-requirements.txt`
* `...-hadolint-rules.txt` and `...-hadolint-results.csv`

Notes:

* **Dockerfile cap.** The dataset has about 400,000 Dockerfiles; a full Hadolint scan takes roughly 14 hours. By default only the first **2000** Dockerfiles (sorted by path) are scanned, about 4 minutes. Use `--max-files 0` to scan everything.
* **Caching.** A PDF that was already processed is reused from `outputs/`, so a PDF used in several inputs is extracted once. Use `--no-cache` to force a re-run. Extraction of one PDF takes about 30 minutes on a laptop GPU.
* **Identical inputs** (Input-4/5) produce `NO DIFFERENCES...` files, `NO DIFFERENCES FOUND`, and a scan with all Hadolint rules.
* Requirement numbers are ignored when comparing, so a requirement that was only renumbered is not reported as a change.

## Tests

```
python -m pytest -v
```

The tests use a fake LLM and a fake Hadolint runner, so they need neither the model nor Hadolint. A GitHub Action (`.github/workflows/tests.yml`) runs them on every push and pull request.

## Mapping to Hadolint rules

`RULE_MAP` in `src/executor.py` maps CIS Docker section 4 recommendations to the Hadolint rules that can check them, for example `COPY` instead of `ADD` -> DL3020, trusted base images -> DL3006/DL3007/DL3026, `HEALTHCHECK` -> DL3057. Differences about runtime or host settings (daemon, file permissions, swarm) have no Dockerfile rule and map to `NO MAPPING FOUND`.
