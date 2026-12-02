"""Run Task-1 extraction on the CIS Docker PDFs, one after another.

Usage (from anywhere):  python run_extract.py            -> v1, v2, then v0
                        python run_extract.py v1         -> only v1
Put this file, extractor.py and the PDFs in the same folder.
Outputs go to <this folder>\\outputs\\ :
    docker-cis-vN-kdes.yaml        (the KDE YAML)
    llm_outputs_docker-cis-vN.txt  (every prompt/output, in the required format)
"""
import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, "src"))

from extractor import dump_llm_outputs, extract_kdes, load_and_validate_documents  # noqa: E402

OUT = os.path.join(BASE, "outputs")


def main(versions):
    for v in versions:
        pdf = os.path.join(BASE, f"docker-cis-{v}.pdf")
        if not os.path.isfile(pdf):
            print(f"SKIPPING {v}: {pdf} not found", flush=True)
            continue
        start = time.time()
        print(f"=== {v} ===", flush=True)
        text, _ = load_and_validate_documents(pdf, pdf)
        _, records = extract_kdes(text, os.path.basename(pdf), OUT)
        dump_llm_outputs(records, os.path.join(OUT, f"llm_outputs_docker-cis-{v}.txt"))
        print(f"=== {v} done in {(time.time() - start) / 60:.1f} min ===", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:] or ["v1", "v2", "v0"])
