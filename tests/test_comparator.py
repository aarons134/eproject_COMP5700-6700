import os
import sys

import pytest
import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import comparator  # noqa: E402


def _write_yaml(path, elements):
    data = [{f"element{i}": {"name": n, "requirements": r}} for i, (n, r) in enumerate(elements, 1)]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return str(path)


@pytest.fixture
def pair(tmp_path):
    a = _write_yaml(tmp_path / "a.yaml", [
        ("daemon.json", ["3.17 owner root", "3.18 perms 644"]),
        ("sshd", ["5.7 no sshd"]),
    ])
    b = _write_yaml(tmp_path / "b.yaml", [
        ("Daemon.json", ["3.17 owner root", "3.18 perms 600"]),
        ("swarm mode", ["5.1 no swarm"]),
    ])
    return a, b


def test_load_kde_yaml_files(pair, tmp_path):
    k1, k2 = comparator.load_kde_yaml_files(*pair)
    assert set(k1) == {"daemon.json", "sshd"} and set(k2) == {"daemon.json", "swarm mode"}
    with pytest.raises(FileNotFoundError):
        comparator.load_kde_yaml_files(pair[0], str(tmp_path / "missing.yaml"))
    bad = tmp_path / "bad.yaml"
    bad.write_text("just: a mapping", encoding="utf-8")
    with pytest.raises(ValueError):
        comparator.load_kde_yaml_files(pair[0], str(bad))


def test_compare_element_names(pair, tmp_path):
    k1, k2 = comparator.load_kde_yaml_files(*pair)
    out = tmp_path / "names.txt"
    lines = comparator.compare_element_names(k1, k2, str(out))
    assert lines == ["sshd", "swarm mode"]
    assert out.read_text(encoding="utf-8").splitlines() == lines
    same = comparator.compare_element_names(k1, k1, str(out))
    assert same == [comparator.NO_NAME_DIFF]
    assert out.read_text(encoding="utf-8").strip() == comparator.NO_NAME_DIFF


def test_compare_element_requirements(pair, tmp_path):
    k1, k2 = comparator.load_kde_yaml_files(*pair)
    out = tmp_path / "reqs.txt"
    lines = comparator.compare_element_requirements(k1, k2, str(out))
    assert lines == ["daemon.json,3.18 perms 644", "sshd,5.7 no sshd",
                     "Daemon.json,3.18 perms 600", "swarm mode,5.1 no swarm"]
    same = comparator.compare_element_requirements(k1, k1, str(out))
    assert same == [comparator.NO_REQ_DIFF]


def test_requirement_renumbering_is_not_a_difference(tmp_path):
    a = _write_yaml(tmp_path / "a.yaml", [("ulimit", ["2.8 Ensure ulimit is set"])])
    b = _write_yaml(tmp_path / "b.yaml", [("ulimit", ["2.9 Ensure ulimit is set"])])
    k1, k2 = comparator.load_kde_yaml_files(a, b)
    out = str(tmp_path / "r.txt")
    assert comparator.compare_element_requirements(k1, k2, out) == [comparator.NO_REQ_DIFF]
