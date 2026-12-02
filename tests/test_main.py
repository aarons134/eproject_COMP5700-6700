import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import main  # noqa: E402


def _pdf(path, lines):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
    body = "BT /F1 12 Tf 14 TL 50 700 Td " + " ".join(f"({ln}) Tj T*" for ln in lines) + " ET"
    stream = DecodedStreamObject()
    stream.set_data(body.encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    with open(path, "wb") as fh:
        writer.write(fh)
    return str(path)


def _fake_llm(prompt):
    return "KDE: COPY" if "COPY" in prompt.split("REQUIREMENT:")[-1] else "KDE: base image"


def _fake_hadolint(args):
    return json.dumps([{"code": "DL3020", "level": "error", "file": args[-1]}])


def test_pipeline_end_to_end_with_fake_llm_and_hadolint(tmp_path):
    a = _pdf(tmp_path / "a.pdf", ["4.2 Ensure containers use trusted base images (Automated)"])
    b = _pdf(tmp_path / "b.pdf", ["4.2 Ensure containers use trusted base images (Automated)",
                                  "4.9 Ensure that COPY is used instead of ADD in Dockerfiles (Automated)"])
    docs = tmp_path / "dockerfiles"
    docs.mkdir()
    (docs / "1.Dockerfile").write_text("FROM ubuntu\nADD a /a\n")
    out = tmp_path / "out"

    same = main.run_pipeline(a, a, str(out), str(docs), generate_fn=_fake_llm, runner=_fake_hadolint)
    assert open(same["rules"]).read().strip() == "NO DIFFERENCES FOUND"

    diff = main.run_pipeline(a, b, str(out), str(docs), generate_fn=_fake_llm, runner=_fake_hadolint)
    assert open(diff["rules"]).read().split() == ["DL3020"]
    assert open(diff["csv"]).read().splitlines() == [
        "FilePath,DefaultSeverity,RULEID,COUNT", "1.Dockerfile,error,DL3020,1"]


def test_worker_generate_fn_round_trip():
    worker = os.path.join(os.path.dirname(__file__), "..", "llm_worker.py")
    gen = main.make_worker_generate_fn(sys.executable, worker, {"COMP5700_FAKE_LLM": "1"})
    assert gen("any prompt\nwith two lines") == "KDE: fake element"
    assert gen("second prompt") == "KDE: fake element"


def test_worker_is_not_started_until_needed():
    gen = main.make_worker_generate_fn("/definitely/not/python", "nope.py")
    assert callable(gen)  # creating it must not start anything or raise


def test_worker_ignores_modules_next_to_the_original_script(tmp_path):
    import shutil
    folder = tmp_path / "bundle"
    folder.mkdir()
    shutil.copyfile(os.path.join(os.path.dirname(__file__), "..", "llm_worker.py"),
                    folder / "llm_worker.py")
    (folder / "json.py").write_text("raise ImportError('wrong json: bundle folder leaked')\n")
    gen = main.make_worker_generate_fn(sys.executable, str(folder / "llm_worker.py"),
                                       {"COMP5700_FAKE_LLM": "1"})
    assert gen("prompt") == "KDE: fake element"
