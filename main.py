"""Run the whole pipeline: two CIS Docker Benchmark PDFs -> KDE YAMLs -> differences
-> Hadolint rules -> Hadolint scan -> CSV.

    python main.py docker-cis-v0.pdf docker-cis-v1.pdf
    python main.py v1.pdf v2.pdf --dockerfiles dockerfiles.zip --max-files 2000 --output-dir outputs

Everything is written to --output-dir (default: outputs next to this file or the
binary). A PDF that was already processed (same content) is reused from the
output folder, so the five test inputs only extract each PDF once.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
sys.path.insert(0, os.path.join(HERE, "src"))
sys.path.insert(0, HERE)

import comparator  # noqa: E402
import executor  # noqa: E402
import extractor  # noqa: E402

DEFAULT_MAX_FILES = 2000  # the full dataset has ~400k Dockerfiles (~14 h); 0 = scan all


def _venv_python():
    """Python of the active virtual environment.

    Order: $VIRTUAL_ENV, then `python`, then `python3` on PATH. The Windows Store
    stub (a WindowsApps path) is skipped: it is not a real interpreter.
    """
    venv = os.environ.get("VIRTUAL_ENV")
    if venv:
        for rel in (("Scripts", "python.exe"), ("bin", "python"), ("bin", "python3")):
            cand = os.path.join(venv, *rel)
            if os.path.isfile(cand):
                return cand
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found and "windowsapps" not in found.lower():
            return found
    return None


def make_worker_generate_fn(python=None, worker=None, env=None):
    """generate_fn that asks llm_worker.py (run by the venv's Python) for each answer.

    Used by the PyInstaller binary, which does not bundle torch/transformers.
    The helper process starts on the first call, so runs that need no LLM call
    (everything cached) never load the model.
    """
    state = {"proc": None}

    def start():
        exe = python or _venv_python()
        if not exe:
            raise RuntimeError("no Python found: activate the virtual environment that has "
                               "transformers and torch installed, then run again")
        source = worker or os.path.join(getattr(sys, "_MEIPASS", HERE), "llm_worker.py")
        # Run a copy from a clean folder, in isolated mode (-I). Otherwise Python puts
        # the script's folder first on its import path, and inside the binary that folder
        # holds the binary's own (differently versioned) Python modules, which break
        # torch in the venv.
        clean_dir = tempfile.mkdtemp(prefix="comp5700-worker-")
        script = os.path.join(clean_dir, "llm_worker.py")
        shutil.copyfile(source, script)
        print(f"[main] starting LLM helper with {exe}", flush=True)
        state["proc"] = subprocess.Popen([exe, "-I", script], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, text=True, bufsize=1,
                                         env={**os.environ, **(env or {})})

    def generate(prompt: str) -> str:
        if state["proc"] is None:
            start()
        proc = state["proc"]
        proc.stdin.write(json.dumps({"prompt": prompt}) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("the LLM helper process stopped; is transformers/torch "
                               "installed in the active environment?")
        return json.loads(line)["output"]

    return generate


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def extract_document(pdf_path, text, out_dir, generate_fn=None, use_cache=True):
    """Task 1 for one PDF. Returns the path of its KDE YAML."""
    stem = os.path.splitext(os.path.basename(pdf_path))[0]
    yaml_path = os.path.join(out_dir, f"{stem}-kdes.yaml")
    llm_path = os.path.join(out_dir, f"{stem}-llm-outputs.txt")
    stamp = os.path.join(out_dir, f"{stem}.sha256")
    digest = _sha256(pdf_path)
    if (use_cache and os.path.isfile(yaml_path) and os.path.isfile(llm_path)
            and os.path.isfile(stamp) and open(stamp).read().strip() == digest):
        print(f"[main] reusing earlier extraction for {stem}", flush=True)
        return yaml_path
    os.makedirs(out_dir, exist_ok=True)
    _, records = extractor.extract_kdes(text, os.path.basename(pdf_path), out_dir,
                                        generate_fn=generate_fn)
    extractor.dump_llm_outputs(records, llm_path)
    with open(stamp, "w") as fh:
        fh.write(digest)
    return yaml_path


def run_pipeline(pdf1, pdf2, out_dir, dockerfiles=None, max_files=DEFAULT_MAX_FILES,
                 generate_fn=None, runner=None, use_cache=True):
    """Tasks 1-3 end to end. Returns a dict of the files that were written."""
    text1, text2 = extractor.load_and_validate_documents(pdf1, pdf2)
    yaml1 = extract_document(pdf1, text1, out_dir, generate_fn, use_cache)
    if os.path.abspath(pdf1) == os.path.abspath(pdf2):
        yaml2 = yaml1  # identical inputs: one extraction is enough
    else:
        yaml2 = extract_document(pdf2, text2, out_dir, generate_fn, use_cache)

    s1 = os.path.splitext(os.path.basename(pdf1))[0]
    s2 = os.path.splitext(os.path.basename(pdf2))[0]
    tag = f"{s1}-vs-{s2}"
    names_txt = os.path.join(out_dir, f"{tag}-element-names.txt")
    reqs_txt = os.path.join(out_dir, f"{tag}-element-requirements.txt")
    rules_txt = os.path.join(out_dir, f"{tag}-hadolint-rules.txt")
    csv_path = os.path.join(out_dir, f"{tag}-hadolint-results.csv")

    k1, k2 = comparator.load_kde_yaml_files(yaml1, yaml2)
    comparator.compare_element_names(k1, k2, names_txt)
    comparator.compare_element_requirements(k1, k2, reqs_txt)

    names_lines, req_lines = executor.load_comparison_files(names_txt, reqs_txt)
    rules = executor.map_differences_to_rules(names_lines, req_lines, rules_txt)
    print(f"[main] Hadolint rules: {', '.join(rules)}", flush=True)

    result = {"yaml1": yaml1, "yaml2": yaml2, "names": names_txt,
              "requirements": reqs_txt, "rules": rules_txt}
    if not dockerfiles:
        print("[main] no dockerfiles.zip given: skipping the Hadolint scan "
              "(use --dockerfiles PATH)", flush=True)
        return result
    df = executor.run_hadolint(rules_txt, dockerfiles, runner=runner, max_files=max_files or None)
    result["csv"] = executor.write_results_csv(df, csv_path)
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("pdf1")
    ap.add_argument("pdf2")
    ap.add_argument("--dockerfiles", help="dockerfiles.zip or a folder (default: ./dockerfiles.zip if present)")
    ap.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES,
                    help=f"scan at most this many Dockerfiles (default {DEFAULT_MAX_FILES}, 0 = all)")
    ap.add_argument("--output-dir", default=os.path.join(os.getcwd(), "outputs"))
    ap.add_argument("--no-cache", action="store_true", help="always re-run the extraction")
    args = ap.parse_args(argv)

    dockerfiles = args.dockerfiles
    if not dockerfiles and os.path.isfile("dockerfiles.zip"):
        dockerfiles = "dockerfiles.zip"
    use_worker = getattr(sys, "frozen", False) or os.environ.get("COMP5700_USE_WORKER") == "1"
    try:
        result = run_pipeline(args.pdf1, args.pdf2, args.output_dir, dockerfiles,
                              args.max_files, use_cache=not args.no_cache,
                              generate_fn=make_worker_generate_fn() if use_worker else None)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print("\nWritten files:")
    for key, path in result.items():
        print(f"  {key:13s} {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
