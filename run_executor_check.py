"""Smoke-test the executor on the real dockerfiles.zip.

    python run_executor_check.py "D:\\Downloads\\dockerfiles.zip" 50      (first 50 files)
    python run_executor_check.py "D:\\Downloads\\dockerfiles.zip"         (whole zip)
Writes outputs\\executor_check_rules.txt and outputs\\executor_check.csv
"""
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, "src"))
import executor  # noqa: E402

zip_path = sys.argv[1]
limit = int(sys.argv[2]) if len(sys.argv) > 2 else None
out = os.path.join(BASE, "outputs")

# 1) mapping: a made-up difference about COPY vs ADD should give DL3020
names = os.path.join(out, "executor_check_names.txt")
reqs = os.path.join(out, "executor_check_reqs.txt")
os.makedirs(out, exist_ok=True)
open(names, "w", encoding="utf-8").write("COPY\n")
open(reqs, "w", encoding="utf-8").write("COPY,4.9 Ensure that COPY is used instead of ADD in Dockerfiles\n")
n, r = executor.load_comparison_files(names, reqs)
rules_file = os.path.join(out, "executor_check_rules.txt")
print("mapping ->", executor.map_differences_to_rules(n, r, rules_file))

# 2) Hadolint run + CSV
df = executor.run_hadolint(rules_file, zip_path, max_files=limit)
print(df.head(10).to_string())
print("rows:", len(df))
print("csv ->", executor.write_results_csv(df, os.path.join(out, "executor_check.csv")))
