"""Helper process for the PyInstaller binary.

The binary does not bundle torch/transformers. It starts this script with the
Python of the activated virtual environment (which has them installed) and talks
to it with one JSON object per line:  {"prompt": "..."}  ->  {"output": "..."}.
Standalone on purpose: it does not import the project code.
"""
import json
import os
import sys

LLM_NAME = "google/gemma-3-1b-it"
MAX_NEW_TOKENS = 160


def main():
    protocol_out = sys.stdout
    sys.stdout = sys.stderr  # library chatter must not corrupt the protocol
    fake = os.environ.get("COMP5700_FAKE_LLM") == "1"
    generator = None
    if not fake:
        import torch
        from transformers import pipeline

        generator = pipeline("text-generation", model=LLM_NAME, device_map="auto",
                             dtype=torch.bfloat16)
    for line in sys.stdin:
        if not line.strip():
            continue
        prompt = json.loads(line)["prompt"]
        if fake:
            output = "KDE: fake element"
        else:
            out = generator([{"role": "user", "content": prompt}],
                            max_new_tokens=MAX_NEW_TOKENS, do_sample=False)
            output = out[0]["generated_text"][-1]["content"]
        protocol_out.write(json.dumps({"output": output}) + "\n")
        protocol_out.flush()


if __name__ == "__main__":
    main()
