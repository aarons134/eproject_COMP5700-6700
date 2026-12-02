"""Task 3: Executor.

Four public functions:
    1. load_comparison_files     - load the two Task-2 TEXT files
    2. map_differences_to_rules  - differences -> Hadolint rules (or a status message)
    3. run_hadolint              - run Hadolint on a Dockerfile dataset -> DataFrame
    4. write_results_csv         - DataFrame -> CSV (FilePath, DefaultSeverity, RULEID, COUNT)

Only CIS Docker recommendations that can be checked in a Dockerfile are mapped
(section 4 "Container Images and Build File Configuration" plus a few runtime
items that show up as Dockerfile instructions). Rule IDs come from the Hadolint
rule list: https://github.com/hadolint/hadolint#rules
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from typing import Callable, Dict, List, Optional, Tuple

import pandas as pd

NO_DIFFERENCES = "NO DIFFERENCES FOUND"
NO_MAPPING = "NO MAPPING FOUND"
NO_NAME_DIFF = "NO DIFFERENCES IN REGARDS TO ELEMENT NAMES"
NO_REQ_DIFF = "NO DIFFERENCES IN REGARDS TO ELEMENT REQUIREMENTS"
COLUMNS = ["FilePath", "DefaultSeverity", "RULEID", "COUNT"]

# keyword regex (matched against the difference line, case-insensitive) -> Hadolint rules
RULE_MAP: List[Tuple[str, List[str]]] = [
    (r"\bcreate[d]? .*\buser\b|\buser (for|creation)\b|non-root|root user", ["DL3002"]),   # 4.1
    (r"trusted base image|base image|container base", ["DL3006", "DL3007", "DL3026"]),     # 4.2
    (r"unnecessary packages", ["DL3015"]),                                                 # 4.3
    (r"scanned and rebuilt|security patches|update instructions|\bupdate\b.*dockerfile",
     ["DL3009"]),                                                                          # 4.4 / 4.7
    (r"healthcheck", ["DL3057"]),                                                          # 4.6
    (r"copy is used instead of add|\bCOPY\b|\bADD\b", ["DL3020"]),                         # 4.9
    (r"verified packages|packages are installed", ["DL3008", "DL3013", "DL3016", "DL3018"]),  # 4.11
    (r"latest version of their image|\blatest\b", ["DL3007"]),                             # 5.28
    (r"privileged ports|needed ports|open on the container|\bports?\b", ["DL3011"]),       # 5.8 / 5.9
    (r"\bsudo\b", ["DL3004"]),
]


def load_comparison_files(names_path: str, requirements_path: str) -> Tuple[List[str], List[str]]:
    """Read the two Task-2 TEXT files and return their non-empty lines."""
    out = []
    for path in (names_path, requirements_path):
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        if not path.lower().endswith(".txt"):
            raise ValueError(f"{path}: not a TEXT file")
        with open(path, encoding="utf-8") as fh:
            out.append([ln.strip() for ln in fh if ln.strip()])
    return out[0], out[1]


def map_differences_to_rules(names_lines: List[str], requirement_lines: List[str],
                             output_path: str) -> List[str]:
    """Decide what the differences mean for Hadolint and write the TEXT file.

    The file holds exactly one of: NO DIFFERENCES FOUND, NO MAPPING FOUND, or
    the Hadolint rule IDs (one per line) that map to the differences.
    """
    diffs = [ln for ln in names_lines if ln not in (NO_NAME_DIFF,)]
    diffs += [ln for ln in requirement_lines if ln not in (NO_REQ_DIFF,)]
    if not diffs:
        result = [NO_DIFFERENCES]
    else:
        rules: List[str] = []
        for line in diffs:
            for pattern, rule_ids in RULE_MAP:
                if re.search(pattern, line, re.IGNORECASE):
                    rules += [r for r in rule_ids if r not in rules]
        result = sorted(rules) or [NO_MAPPING]
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(result) + "\n")
    return result


BATCH_SIZE = 100


def _is_dockerfile(path: str) -> bool:
    """True for real Dockerfiles; False for macOS resource forks (._x, __MACOSX/)."""
    parts = path.replace("\\", "/").split("/")
    name = parts[-1].lower()
    if "__macosx" in (p.lower() for p in parts) or name.startswith("._"):
        return False
    return name == "dockerfile" or name.startswith("dockerfile") or name.endswith(".dockerfile")


def _find_dockerfiles(root: str) -> List[str]:
    found = []
    for folder, _dirs, names in os.walk(root):
        found += [os.path.join(folder, n) for n in names
                  if _is_dockerfile(os.path.join(folder, n))]
    return sorted(found)


def _hadolint(args: List[str]) -> str:
    exe = shutil.which("hadolint")
    if not exe:
        raise RuntimeError("hadolint was not found on PATH; install it from "
                           "https://github.com/hadolint/hadolint/releases")
    proc = subprocess.run([exe] + args, capture_output=True, text=True)
    return proc.stdout  # non-zero exit just means findings were reported


def run_hadolint(rules_path: str, dockerfiles: str,
                 runner: Optional[Callable[[List[str]], str]] = None,
                 max_files: Optional[int] = None) -> pd.DataFrame:
    """Run Hadolint on every Dockerfile in a zip file or directory.

    If the rules file holds NO DIFFERENCES FOUND / NO MAPPING FOUND, all rules run.
    Otherwise only the listed rules count: Hadolint has no "only these rules"
    switch, so its JSON findings are filtered to the listed rule IDs. Returns a DataFrame with the
    columns FilePath, DefaultSeverity, RULEID, COUNT.
    """
    run = runner or _hadolint
    with open(rules_path, encoding="utf-8") as fh:
        content = [ln.strip() for ln in fh if ln.strip()]
    selected = [c for c in content if re.fullmatch(r"DL\d{4}|SC\d{4}", c)]

    rows: Dict[Tuple[str, str, str], int] = {}

    def scan(batch: List[str], root: str) -> None:
        raw = run(["--format", "json", "--no-fail"] + batch)
        try:
            findings = json.loads(raw) if raw.strip() else []
        except json.JSONDecodeError:
            findings = []
        for f in findings:
            rule = f.get("code", "")
            if selected and rule not in selected:
                continue
            rel = os.path.relpath(f.get("file", ""), root)
            key = (rel, f.get("level", ""), rule)
            rows[key] = rows.get(key, 0) + 1

    started = time.time()

    def progress(done: int, total: int) -> None:
        elapsed = time.time() - started
        eta = elapsed / done * (total - done) if done else 0
        print(f"[run_hadolint] {done}/{total} files, {elapsed / 60:.1f} min elapsed, "
              f"~{eta / 60:.1f} min left", file=sys.stderr, flush=True)

    if os.path.isdir(dockerfiles):
        files = _find_dockerfiles(dockerfiles)
        if max_files:
            files = files[:max_files]
        print(f"[run_hadolint] scanning {len(files)} Dockerfiles", file=sys.stderr, flush=True)
        for start in range(0, len(files), BATCH_SIZE):
            scan(files[start:start + BATCH_SIZE], dockerfiles)
            if (start // BATCH_SIZE) % 20 == 0:
                progress(min(start + BATCH_SIZE, len(files)), len(files))
    elif zipfile.is_zipfile(dockerfiles):
        # Extract -> scan -> delete one small batch at a time: the dataset has
        # hundreds of thousands of files, far too many to unpack at once.
        with zipfile.ZipFile(dockerfiles) as zf:
            members = sorted(m for m in zf.namelist()
                             if not m.endswith("/") and _is_dockerfile(m))
            total = len(members)
            if max_files:
                members = members[:max_files]
            print(f"[run_hadolint] scanning {len(members)} of {total} Dockerfiles",
                  file=sys.stderr, flush=True)
            for start in range(0, len(members), BATCH_SIZE):
                workdir = tempfile.mkdtemp(prefix="dockerfiles-")
                try:
                    real = os.path.realpath(workdir)
                    paths = []
                    for member in members[start:start + BATCH_SIZE]:
                        target = os.path.realpath(os.path.join(workdir, member))
                        if not target.startswith(real + os.sep):
                            raise ValueError(f"unsafe path in zip: {member}")
                        zf.extract(member, workdir)
                        paths.append(target)
                    scan(paths, real)
                finally:
                    shutil.rmtree(workdir, ignore_errors=True)
                if (start // BATCH_SIZE) % 20 == 0:
                    progress(min(start + BATCH_SIZE, len(members)), len(members))
    else:
        raise ValueError(f"{dockerfiles}: expected a .zip file or a directory")

    data = [{"FilePath": k[0], "DefaultSeverity": k[1], "RULEID": k[2], "COUNT": v}
            for k, v in rows.items()]
    return pd.DataFrame(data, columns=COLUMNS)


def write_results_csv(df: pd.DataFrame, output_path: str) -> str:
    """Write the scan results to CSV with the headers FilePath, DefaultSeverity, RULEID, COUNT."""
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"DataFrame is missing columns: {missing}")
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    df[COLUMNS].to_csv(output_path, index=False)
    return output_path
