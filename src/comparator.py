"""Task 2: Comparator.

Three public functions:
    1. load_kde_yaml_files            - load and validate the two KDE YAML files
    2. compare_element_names          - which KDE names exist in only one file
    3. compare_element_requirements   - which requirements differ (NAME,REQU tuples)

Output TEXT files, one entry per line:
    names:         the element names that exist in only one of the two files
    requirements:  NAME,REQU tuples - every requirement of an element that exists
                   in only one file, plus the requirements that differ for
                   elements both files share
Names are compared case-insensitively. Requirements are compared on their text
without the leading number (a requirement that is only renumbered is not a
difference); the output keeps the full original text.
"""
import os
import re
from typing import Dict, List, Tuple

import yaml

NO_NAME_DIFF = "NO DIFFERENCES IN REGARDS TO ELEMENT NAMES"
NO_REQ_DIFF = "NO DIFFERENCES IN REGARDS TO ELEMENT REQUIREMENTS"

# {name_key: (display_name, [requirements])}
Kdes = Dict[str, Tuple[str, List[str]]]


_LEADING_ID = re.compile(r"^\d+(?:\.\d+)*\s+")


def _req_key(requirement: str) -> str:
    """Requirement text without its leading number, so renumbering is not a change."""
    return _LEADING_ID.sub("", requirement).strip().lower()


def _norm(text: str) -> str:
    return " ".join(str(text).split())


def _parse(data, path: str) -> Kdes:
    if not isinstance(data, list) or not data:
        raise ValueError(f"{path}: expected a non-empty YAML list of elements")
    kdes: Kdes = {}
    for item in data:
        if not isinstance(item, dict) or len(item) != 1:
            raise ValueError(f"{path}: each list item must be a single 'elementN' mapping")
        body = next(iter(item.values()))
        if not isinstance(body, dict) or "name" not in body or "requirements" not in body:
            raise ValueError(f"{path}: each element needs 'name' and 'requirements'")
        reqs = body["requirements"]
        if not isinstance(reqs, list):
            raise ValueError(f"{path}: 'requirements' must be a list")
        name = _norm(body["name"])
        key = name.lower()
        shown, existing = kdes.setdefault(key, (name, []))
        existing.extend(_norm(r) for r in reqs)
    return kdes


def load_kde_yaml_files(path1: str, path2: str) -> Tuple[Kdes, Kdes]:
    """Load both KDE YAML files; raise FileNotFoundError / ValueError if unusable."""
    loaded = []
    for path in (path1, path2):
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        if not path.lower().endswith((".yaml", ".yml")):
            raise ValueError(f"{path}: not a YAML file")
        with open(path, encoding="utf-8") as fh:
            try:
                data = yaml.safe_load(fh)
            except yaml.YAMLError as exc:
                raise ValueError(f"{path}: invalid YAML ({exc})") from exc
        loaded.append(_parse(data, path))
    return loaded[0], loaded[1]


def _write(lines: List[str], empty_message: str, output_path: str) -> List[str]:
    lines = lines or [empty_message]
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return lines


def compare_element_names(kdes1: Kdes, kdes2: Kdes, output_path: str) -> List[str]:
    """Write the KDE names found in only one of the two files (one per line)."""
    lines = [kdes1[k][0] for k in kdes1 if k not in kdes2]
    lines += [kdes2[k][0] for k in kdes2 if k not in kdes1]
    return _write(lines, NO_NAME_DIFF, output_path)


def compare_element_requirements(kdes1: Kdes, kdes2: Kdes, output_path: str) -> List[str]:
    """Write NAME,REQU tuples for every requirement that differs between the files."""
    lines: List[str] = []
    for first, second in ((kdes1, kdes2), (kdes2, kdes1)):
        for key, (shown, reqs) in first.items():
            other = {_req_key(r) for r in second[key][1]} if key in second else set()
            lines += [f"{shown},{r}" for r in reqs if _req_key(r) not in other]
    return _write(lines, NO_REQ_DIFF, output_path)
