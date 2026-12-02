"""Task 1: Extractor.

Six public functions:
    1. load_and_validate_documents
    2. build_zero_shot_prompt
    3. build_few_shot_prompt
    4. build_cot_prompt
    5. extract_kdes
    6. dump_llm_outputs

Pipeline inside extract_kdes:
    PDF text -> numbered recommendations ("1.1.4 Ensure ...") found by regex
             -> ONE recommendation per call, each through all three prompts
             -> Gemma-3-1B names the key data element (KDE) the requirement is about
             -> requirements are grouped by KDE name -> YAML.

The model never has to copy requirement IDs: the code owns them. A 1B model
drifts when it has to copy long runs of numbers, and that corrupted the earlier,
batched version of this pipeline.
"""
import os
import re
import sys
from collections import Counter
from typing import Callable, Dict, List, Optional, Tuple

import yaml
from pypdf import PdfReader

LLM_NAME = "google/gemma-3-1b-it"
MAX_NEW_TOKENS = 160  # a KDE name is short; chain-of-thought needs a little room
UNASSIGNED = "unassigned requirements"
# When the three prompts name a requirement differently and there is no majority,
# the first prompt type in this list that produced a usable name wins.
PRIORITY = ("few-shot", "zero-shot", "chain-of-thought")

_generator = None  # lazy-loaded so importing this module (and running tests) is cheap

# A line that starts a numbered item such as "1.1.1 Ensure ..." or "2.1 Run ...".
_REC_HEADER = re.compile(r"^(\d+(?:\.\d+)+)\s+(\S.*)$")
# Every real CIS recommendation title ends with (Manual) or (Automated). The
# lines of the CIS Controls tables ("9.2 Ensure Only Approved Ports ...") do not.
_STATUS_END = re.compile(r"\((?:Manual|Automated)\)\s*$")
_SUMMARY_APPENDIX = re.compile(r"^Appendix: Summary Table\s*$", re.MULTILINE)
_KDE_LINE = re.compile(r"KDE\s*:\s*(.+)", re.IGNORECASE)
# KDE names that appear in the few-shot examples; a model that echoes them is copying.
_EXAMPLE_NAMES = {
    "guest wi-fi network",
    "router administrator password",
    "router firmware",
    "wireless encryption",
}


# --------------------------------------------------------------------------- #
# 1. Input handling
# --------------------------------------------------------------------------- #
def load_and_validate_documents(path1: str, path2: str) -> Tuple[str, str]:
    """Validate two PDF paths and return their extracted text.

    Identical paths are allowed (Input-4 / Input-5 compare a file to itself).
    Raises FileNotFoundError, ValueError on bad input.
    """
    texts = []
    for path in (path1, path2):
        if not isinstance(path, (str, os.PathLike)):
            raise ValueError(f"Path must be a string, got {type(path).__name__}")
        path = os.fspath(path)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"Input file not found: {path}")
        if not path.lower().endswith(".pdf"):
            raise ValueError(f"Input must be a .pdf file: {path}")
        try:
            reader = PdfReader(path)
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception as exc:  # corrupt / encrypted PDFs
            raise ValueError(f"Could not read PDF {path}: {exc}") from exc
        if not text.strip():
            raise ValueError(f"No extractable text in {path} (scanned PDF?)")
        texts.append(text)
    return texts[0], texts[1]


# --------------------------------------------------------------------------- #
# 2-4. Prompt builders (v3). Each takes ONE requirement line, "ID title".
# --------------------------------------------------------------------------- #
_TASK = (
    "A key data element (KDE) is the specific object that a security requirement "
    "applies to: a file, directory, setting, component, process or other artifact.\n"
)

_ANSWER_RULES = (
    "Name the KDE in at most five words. Use a short noun phrase, not a sentence. "
    "Do not repeat the whole requirement and do not include the requirement "
    "number.\n"
    "Reply with exactly one line in this form:\n"
    "KDE: <name>\n"
)


def build_zero_shot_prompt(document_text: str) -> str:
    return (
        "You are a security analyst. Identify the key data element (KDE) of the "
        "security requirement below.\n\n"
        f"{_TASK}\n"
        f"{_ANSWER_RULES}\n"
        f"REQUIREMENT:\n{document_text}\n"
    )


def build_few_shot_prompt(document_text: str) -> str:
    # Deliberately NOT about Docker, so a small model cannot copy it unnoticed.
    example = (
        "EXAMPLE REQUIREMENT: 90.1 Ensure the guest Wi-Fi network is isolated from "
        "the corporate network\n"
        "KDE: guest Wi-Fi network\n\n"
        "EXAMPLE REQUIREMENT: 90.2 Ensure default administrator passwords on "
        "routers are changed\n"
        "KDE: router administrator password\n\n"
        "EXAMPLE REQUIREMENT: 90.3 Ensure router firmware is updated at least "
        "quarterly\n"
        "KDE: router firmware\n\n"
        "EXAMPLE REQUIREMENT: 90.4 Ensure wireless traffic uses WPA3 or "
        "WPA2-Enterprise encryption\n"
        "KDE: wireless encryption\n\n"
        "The examples above only show the format. Do not reuse their answers.\n\n"
    )
    return (
        "You are a security analyst. Identify the key data element (KDE) of the "
        "security requirement below. Follow the examples.\n\n"
        f"{_TASK}\n"
        f"{example}"
        f"{_ANSWER_RULES}\n"
        f"REQUIREMENT:\n{document_text}\n"
    )


def build_cot_prompt(document_text: str) -> str:
    return (
        "You are a security analyst. Work through the security requirement below "
        "step by step:\n"
        "Step 1: Say in one sentence what the requirement asks for.\n"
        "Step 2: Find the specific object it applies to (a file, directory, "
        "setting, component, process or artifact).\n"
        "Step 3: Name that object in at most five words.\n"
        "Finish with a last line in exactly this form:\n"
        "KDE: <name>\n\n"
        f"{_TASK}\n"
        f"REQUIREMENT:\n{document_text}\n"
    )


# --------------------------------------------------------------------------- #
# Internal helpers (not counted among the six)
# --------------------------------------------------------------------------- #
def _get_generator():
    global _generator
    if _generator is None:
        import torch
        from transformers import pipeline

        _generator = pipeline(
            "text-generation",
            model=LLM_NAME,
            device_map="auto",
            dtype=torch.bfloat16,
        )
    return _generator


def _gemma_generate(prompt: str) -> str:
    gen = _get_generator()
    messages = [{"role": "user", "content": prompt}]
    out = gen(messages, max_new_tokens=MAX_NEW_TOKENS, do_sample=False)
    return out[0]["generated_text"][-1]["content"]


def _find_recommendations(text: str) -> List[Tuple[str, str]]:
    """Return [(id, title)] for every numbered recommendation, in document order.

    A recommendation is a numbered line whose title (which may wrap onto up to
    three following lines) ends with "(Manual)" or "(Automated)". That marker
    keeps out the table of contents, the CIS Controls tables and other numbered
    text. The marker is dropped from the title. Everything from the summary
    appendix onward is ignored; duplicate IDs keep the first.
    """
    match = _SUMMARY_APPENDIX.search(text)
    if match:
        text = text[: match.start()]
    lines = [ln.strip() for ln in text.splitlines()]
    recs: List[Tuple[str, str]] = []
    seen = set()
    i = 0
    while i < len(lines):
        header = _REC_HEADER.match(lines[i])
        if header and "...." not in lines[i]:
            rec_id, candidate = header.group(1), header.group(2).strip()
            end = i
            while not _STATUS_END.search(candidate) and end - i < 3 and end + 1 < len(lines):
                nxt = lines[end + 1]
                if not nxt or nxt.startswith("Profile Applicability") or _REC_HEADER.match(nxt):
                    break
                end += 1
                candidate += " " + nxt
            if _STATUS_END.search(candidate):
                title = _STATUS_END.sub("", candidate).strip()
                if rec_id not in seen:
                    seen.add(rec_id)
                    recs.append((rec_id, title))
                i = end
        i += 1
    return recs


def _clean_kde_name(raw: str, rec_id: str, title: str) -> Optional[str]:
    """Pull a usable KDE name out of the model's reply, or return None.

    The reply must contain a "KDE: <name>" line (the last one counts). Rejects
    empty or very long names, bare numbers, the few-shot example names,
    placeholders, and answers that just repeat the requirement.
    """
    matches = _KDE_LINE.findall(raw)
    if not matches:
        return None  # the prompts demand a "KDE: <name>" line; anything else is a non-answer
    junk = "`*\"'•- "
    text = re.sub(r"\s+", " ", matches[-1]).strip().strip(junk).rstrip(".").strip(junk).strip()
    if not text or len(text) > 60 or len(text.split()) > 8 or "<" in text:
        return None
    if re.fullmatch(r"[\d.\s]+", text) or text.startswith(rec_id):
        return None
    low = text.lower()
    if low in _EXAMPLE_NAMES or low == title.lower() or low.startswith("ensure"):
        return None
    return text


def _name_key(name: str) -> str:
    """Case- and punctuation-insensitive key used to group KDE names."""
    return " ".join(re.sub(r"[^a-z0-9./_-]+", " ", name.lower()).split())


def _choose_kde_name(candidates: Dict[str, Optional[str]]) -> Optional[str]:
    """Pick one name for a requirement from the three prompt types.

    The name given by most prompts wins; ties go to the earliest prompt type in
    PRIORITY. Returns None when no prompt produced a usable name.
    """
    named = [(pt, candidates[pt]) for pt in PRIORITY if candidates.get(pt)]
    if not named:
        return None
    counts = Counter(_name_key(name) for _, name in named)
    best = max(counts.values())
    for _, name in named:
        if counts[_name_key(name)] == best:
            return name
    return None


# --------------------------------------------------------------------------- #
# 5. Extraction with all three prompts
# --------------------------------------------------------------------------- #
def extract_kdes(
    document_text: str,
    document_name: str,
    output_dir: Optional[str] = None,
    generate_fn: Optional[Callable[[str], str]] = None,
    max_requirements: Optional[int] = None,
) -> Tuple[Dict[str, Dict], List[Dict]]:
    """Run zero-shot, few-shot and CoT prompts over every requirement with Gemma-3-1B.

    Each numbered recommendation goes through all three prompts, one call each,
    and the model names the KDE it is about. One name per requirement is chosen
    (majority, then few-shot > zero-shot > chain-of-thought) and requirements
    that share a KDE are grouped together. Requirements for which no prompt
    produced a usable name are listed under "unassigned requirements".

    Returns (kdes, records):
        kdes    -> {"element1": {"name": ..., "requirements": ["ID title", ...]}, ...}
        records -> one dict per LLM call, for dump_llm_outputs
    If output_dir is given, also writes <document-stem>-kdes.yaml there.
    generate_fn lets tests inject a fake LLM; max_requirements limits the run
    while you iterate on prompts (None means the whole document).
    Raises ValueError if the text contains no numbered recommendations.
    """
    generate = generate_fn or _gemma_generate
    builders = {
        "zero-shot": build_zero_shot_prompt,
        "few-shot": build_few_shot_prompt,
        "chain-of-thought": build_cot_prompt,
    }
    recs = _find_recommendations(document_text)
    if not recs:
        raise ValueError(f"No numbered recommendations found in {document_name}")
    print(f"[extract_kdes] {document_name}: found {len(recs)} recommendations",
          file=sys.stderr, flush=True)
    if max_requirements:
        recs = recs[:max_requirements]

    records: List[Dict] = []
    groups: Dict[str, Dict] = {}
    for n, (rec_id, title) in enumerate(recs, start=1):
        line = f"{rec_id} {title}"
        print(f"[extract_kdes] requirement {n}/{len(recs)} ({rec_id})",
              file=sys.stderr, flush=True)
        candidates: Dict[str, Optional[str]] = {}
        for prompt_type, builder in builders.items():
            prompt = builder(line)
            output = generate(prompt)
            records.append(
                {
                    "llm_name": LLM_NAME,
                    "prompt_used": prompt,
                    "prompt_type": prompt_type,
                    "llm_output": output,
                    "document": document_name,
                }
            )
            candidates[prompt_type] = _clean_kde_name(output, rec_id, title)
        name = _choose_kde_name(candidates) or UNASSIGNED
        entry = groups.setdefault(_name_key(name), {"name": name, "requirements": []})
        entry["requirements"].append(line)

    kdes = {f"element{i}": v for i, v in enumerate(groups.values(), start=1)}
    unassigned = sum(len(v["requirements"]) for v in kdes.values() if v["name"] == UNASSIGNED)
    print(f"[extract_kdes] {document_name}: {len(recs)} requirements -> {len(kdes)} KDEs "
          f"({unassigned} unassigned)", file=sys.stderr, flush=True)

    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(document_name))[0]
        out_path = os.path.join(output_dir, f"{stem}-kdes.yaml")
        # spec shows a YAML list: - element1: {name, requirements}
        as_list = [{k: v} for k, v in kdes.items()]
        with open(out_path, "w", encoding="utf-8") as fh:
            yaml.safe_dump(as_list, fh, sort_keys=False, allow_unicode=True, width=1000)
    return kdes, records


# --------------------------------------------------------------------------- #
# 6. Dump all LLM outputs to a TEXT file
# --------------------------------------------------------------------------- #
def dump_llm_outputs(records: List[Dict], output_path: str) -> str:
    """Write records in the *LLM Name* / *Prompt Used* / *Prompt Type* / *LLM Output* format."""
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write("*LLM Name*\n" + rec["llm_name"] + "\n")
            fh.write("*Prompt Used*\n" + rec["prompt_used"] + "\n")
            fh.write("*Prompt Type*\n" + rec["prompt_type"] + "\n")
            fh.write("*LLM Output*\n" + rec["llm_output"] + "\n\n")
    return output_path
