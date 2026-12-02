import os
import sys

import pytest
import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import extractor  # noqa: E402

DOC = """Cover page
Table of Contents
4.1 Ensure that a user for the container has been created ........ 120
Page 120
4.1 Ensure that a user for the container has been created
(Automated)
Profile Applicability:
Description:
Run containers as a non-root user.
CIS Controls:
v7
9.2 Ensure Only Approved Ports, Protocols and Services Are
Running
Ensure that only network ports, protocols, and services are running.
4.2 Ensure that containers use only trusted base images
(Manual)
4.3 Ensure that unnecessary packages are not installed in
the container (Manual)
2.1 Run the Docker daemon as a non-root user, if possible
(Manual)
Appendix: Summary Table
9.9 Ensure only in the appendix (Manual)
"""


def fake_llm(prompt: str) -> str:
    """Stands in for Gemma: answers by looking at the requirement in the prompt."""
    body = prompt.split("REQUIREMENT:\n")[-1]
    if "4.1 " in body:
        return "KDE: container user"
    if "2.1 " in body:
        return "KDE: Docker daemon user"
    if "4.2 " in body:
        return "```\nKDE: base image\n```"
    return "Step 1: it is about packages.\nKDE: base image"


@pytest.fixture
def sample_pdf(tmp_path):
    """Build a tiny real PDF so load_and_validate_documents is tested end to end."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 50 700 Td (4.1 Ensure a user for the container has been created) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    path = tmp_path / "docker-cis-v0.pdf"
    with open(path, "wb") as fh:
        writer.write(fh)
    return str(path)


# Test 1 of 6
def test_load_and_validate_documents(sample_pdf):
    t1, t2 = extractor.load_and_validate_documents(sample_pdf, sample_pdf)
    assert "Ensure a user" in t1 and t1 == t2
    with pytest.raises(FileNotFoundError):
        extractor.load_and_validate_documents("missing.pdf", sample_pdf)
    with pytest.raises(ValueError):
        extractor.load_and_validate_documents(__file__, sample_pdf)


# Test 2 of 6
def test_build_zero_shot_prompt():
    p = extractor.build_zero_shot_prompt("4.1 Ensure X")
    assert isinstance(p, str) and "4.1 Ensure X" in p and "EXAMPLE" not in p


# Test 3 of 6
def test_build_few_shot_prompt():
    p = extractor.build_few_shot_prompt("4.1 Ensure X")
    assert isinstance(p, str) and "4.1 Ensure X" in p and "EXAMPLE" in p


# Test 4 of 6
def test_build_cot_prompt():
    p = extractor.build_cot_prompt("4.1 Ensure X")
    assert isinstance(p, str) and "4.1 Ensure X" in p and "step" in p.lower()


# Test 5 of 6
def test_extract_kdes(tmp_path):
    kdes, records = extractor.extract_kdes(
        DOC, "docker-cis-v0.pdf", str(tmp_path), generate_fn=fake_llm
    )
    by_name = {v["name"]: v["requirements"] for v in kdes.values()}
    assert by_name["container user"] == ["4.1 Ensure that a user for the container has been created"]
    assert by_name["base image"] == [
        "4.2 Ensure that containers use only trusted base images",
        "4.3 Ensure that unnecessary packages are not installed in the container",
    ]
    assert by_name["Docker daemon user"] == ["2.1 Run the Docker daemon as a non-root user, if possible"]
    assert len(records) == 4 * 3  # four requirements x three prompt types
    assert {r["prompt_type"] for r in records} == {"zero-shot", "few-shot", "chain-of-thought"}
    yaml_path = tmp_path / "docker-cis-v0-kdes.yaml"
    loaded = yaml.safe_load(yaml_path.read_text())
    assert loaded[0]["element1"]["name"] == "container user"


# Test 6 of 6
def test_dump_llm_outputs(tmp_path):
    _, records = extractor.extract_kdes(DOC, "doc.pdf", generate_fn=fake_llm)
    out = extractor.dump_llm_outputs(records, str(tmp_path / "llm_outputs.txt"))
    content = open(out, encoding="utf-8").read()
    for marker in ("*LLM Name*", "*Prompt Used*", "*Prompt Type*", "*LLM Output*"):
        assert marker in content


# ----- tests for the helpers (not part of the six required) ----- #
def test_find_recommendations_uses_status_marker():
    recs = dict(extractor._find_recommendations(DOC))
    assert recs["4.1"] == "Ensure that a user for the container has been created"
    assert recs["4.3"] == "Ensure that unnecessary packages are not installed in the container"
    assert recs["2.1"] == "Run the Docker daemon as a non-root user, if possible"  # not "Ensure"
    assert "9.2" not in recs  # CIS Controls table line, no (Manual)/(Automated)
    assert "9.9" not in recs  # after the summary appendix
    assert list(recs).count("4.1") == 1  # table-of-contents duplicate ignored


def test_find_recommendations_keeps_wrapped_suffix_titles():
    text = (
        "1.1.4 Ensure auditing is configured for Docker files and directories\n"
        "- /run/containerd (Automated)\n"
        "Profile Applicability:\n"
    )
    assert extractor._find_recommendations(text) == [
        ("1.1.4", "Ensure auditing is configured for Docker files and directories - /run/containerd")
    ]


def test_clean_kde_name_accepts_good_and_rejects_bad_answers():
    clean = extractor._clean_kde_name
    title = "Ensure that docker.service file ownership is set to root:root"
    assert clean("KDE: docker.service file", "3.1", title) == "docker.service file"
    assert clean("```\nKDE: \"Docker daemon\".\n```", "3.1", title) == "Docker daemon"
    assert clean("Reasoning...\nKDE: first\nKDE: second", "3.1", title) == "second"
    assert clean("docker.socket file", "3.3", title) is None  # no "KDE:" line
    assert clean("I do not know", "3.3", title) is None
    assert clean("3.1", "3.1", title) is None  # bare ID
    assert clean("KDE: router firmware", "3.1", title) is None  # few-shot example answer
    assert clean("KDE: <name>", "3.1", title) is None  # placeholder
    assert clean("KDE: " + title, "3.1", title) is None  # repeats the requirement
    assert clean("KDE: Ensure the file is owned by root", "3.1", title) is None
    assert clean("", "3.1", title) is None


def test_choose_kde_name_majority_then_priority():
    choose = extractor._choose_kde_name
    assert choose({"zero-shot": "Docker daemon", "few-shot": "docker daemon",
                   "chain-of-thought": "Audit rules"}) == "docker daemon"
    assert choose({"zero-shot": "A", "few-shot": "B", "chain-of-thought": "C"}) == "B"
    assert choose({"zero-shot": None, "few-shot": None, "chain-of-thought": "C"}) == "C"
    assert choose({"zero-shot": None, "few-shot": None, "chain-of-thought": None}) is None


def test_extract_kdes_raises_without_recommendations():
    with pytest.raises(ValueError):
        extractor.extract_kdes("just some prose", "x.pdf", generate_fn=fake_llm)


def test_extract_kdes_limit_and_unassigned():
    kdes, records = extractor.extract_kdes(
        DOC, "d.pdf", generate_fn=lambda p: "I do not know", max_requirements=2
    )
    assert len(records) == 6
    assert [v["name"] for v in kdes.values()] == [extractor.UNASSIGNED]
    assert len(kdes["element1"]["requirements"]) == 2


def test_find_recommendations_ignores_section_header_before_recommendation():
    text = (
        "1.2 General Configuration\n"
        "This section contains general host recommendations for systems running Docker\n"
        "Page 49\n"
        "1.2.1 Ensure the container host has been Hardened (Manual)\n"
        "Profile Applicability:\n"
    )
    assert extractor._find_recommendations(text) == [
        ("1.2.1", "Ensure the container host has been Hardened")
    ]
