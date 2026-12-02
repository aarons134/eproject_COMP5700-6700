import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)  # extractor.py sits in the same folder

from extractor import load_and_validate_documents, extract_kdes, dump_llm_outputs

pdf = os.path.join(BASE, "docker-cis-v0.pdf")
out_dir = os.path.join(BASE, "outputs")

text, _ = load_and_validate_documents(pdf, pdf)
kdes, records = extract_kdes(text, "docker-cis-v0.pdf", out_dir)
dump_llm_outputs(records, os.path.join(out_dir, "llm_outputs.txt"))