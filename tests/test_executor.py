import json
import os
import sys
import zipfile

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import executor  # noqa: E402


def _txt(path, text):
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_load_comparison_files(tmp_path):
    n = _txt(tmp_path / "names.txt", "sshd\n\nswarm mode\n")
    r = _txt(tmp_path / "reqs.txt", "sshd,5.7 Ensure sshd is not run within containers\n")
    names, reqs = executor.load_comparison_files(n, r)
    assert names == ["sshd", "swarm mode"] and len(reqs) == 1
    with pytest.raises(FileNotFoundError):
        executor.load_comparison_files(n, str(tmp_path / "nope.txt"))
    wrong = _txt(tmp_path / "x.yaml", "a")
    with pytest.raises(ValueError):
        executor.load_comparison_files(n, wrong)


def test_map_differences_to_rules(tmp_path):
    out = str(tmp_path / "rules.txt")
    same = executor.map_differences_to_rules([executor.NO_NAME_DIFF], [executor.NO_REQ_DIFF], out)
    assert same == [executor.NO_DIFFERENCES]
    none = executor.map_differences_to_rules(["swarm mode"], ["swarm mode,7.5 Ensure swarm manager is run in auto-lock mode"], out)
    assert none == [executor.NO_MAPPING]
    hit = executor.map_differences_to_rules(
        ["COPY"], ["COPY,4.9 Ensure that COPY is used instead of ADD in Dockerfiles"], out)
    assert hit == ["DL3020"]
    assert open(out, encoding="utf-8").read().split() == ["DL3020"]


SEEN = []


def _fake_hadolint(args):
    paths = [a for a in args if not a.startswith("--") and a != "json"]
    SEEN.extend(paths)
    out = []
    for path in paths:
        out += [{"code": "DL3020", "level": "error", "file": path},
                {"code": "DL3020", "level": "error", "file": path},
                {"code": "DL3006", "level": "warning", "file": path}]
    return json.dumps(out)


def _zip_of_dockerfiles(tmp_path):
    z = tmp_path / "dockerfiles.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("a/Dockerfile", "FROM ubuntu\nADD x /x\n")
        zf.writestr("b/Dockerfile", "FROM ubuntu\n")
        zf.writestr("b/notes.txt", "ignore me")
        zf.writestr("__MACOSX/a/._Dockerfile", "mac junk")
        zf.writestr("a/._123.Dockerfile", "mac junk")
        zf.writestr("c/123.Dockerfile", "FROM ubuntu\n")
    return str(z)


def test_run_hadolint(tmp_path):
    z = _zip_of_dockerfiles(tmp_path)
    all_rules = _txt(tmp_path / "all.txt", executor.NO_DIFFERENCES + "\n")
    df = executor.run_hadolint(all_rules, z, runner=_fake_hadolint)
    assert list(df.columns) == executor.COLUMNS and len(df) == 6  # 3 real files x 2 rules
    assert df[df.RULEID == "DL3020"].COUNT.tolist() == [2, 2, 2]
    assert len(SEEN) == 3 and not any("MACOSX" in p or "._" in p for p in SEEN)
    only = _txt(tmp_path / "one.txt", "DL3006\n")
    df2 = executor.run_hadolint(only, z, runner=_fake_hadolint)
    assert set(df2.RULEID) == {"DL3006"} and len(df2) == 3
    bad = tmp_path / "x.txt"
    bad.write_text("hi")
    with pytest.raises(ValueError):
        executor.run_hadolint(all_rules, str(bad), runner=_fake_hadolint)


def test_write_results_csv(tmp_path):
    df = pd.DataFrame([{"FilePath": "a/Dockerfile", "DefaultSeverity": "error",
                        "RULEID": "DL3020", "COUNT": 2}])
    out = executor.write_results_csv(df, str(tmp_path / "out" / "results.csv"))
    assert open(out, encoding="utf-8").read().splitlines() == [
        "FilePath,DefaultSeverity,RULEID,COUNT", "a/Dockerfile,error,DL3020,2"]
    with pytest.raises(ValueError):
        executor.write_results_csv(pd.DataFrame({"x": [1]}), out)
