# Prompts

Prompts used by `extract_kdes` (Task 1) with **google/gemma-3-1b-it**.

The extractor finds every numbered recommendation in the PDF with a regular expression and sends **one requirement per call** through all three prompts. `<ID> <requirement title>` below is replaced by a real line such as `3.17 Ensure that the daemon.json file ownership is set to root:root`. The model only names the key data element (KDE); the code keeps the requirement IDs and groups requirements that share a KDE name. Decoding is greedy (`do_sample=False`), so runs are repeatable.

## zero-shot

No examples: the model gets only the definition of a KDE and the answer format.

```text
You are a security analyst. Identify the key data element (KDE) of the security requirement below.

A key data element (KDE) is the specific object that a security requirement applies to: a file, directory, setting, component, process or other artifact.

Name the KDE in at most five words. Use a short noun phrase, not a sentence. Do not repeat the whole requirement and do not include the requirement number.
Reply with exactly one line in this form:
KDE: <name>

REQUIREMENT:
<ID> <requirement title>

```

## few-shot

Four worked examples (on an unrelated Wi-Fi/router topic, so that the model learns the format without copying a Docker answer).

```text
You are a security analyst. Identify the key data element (KDE) of the security requirement below. Follow the examples.

A key data element (KDE) is the specific object that a security requirement applies to: a file, directory, setting, component, process or other artifact.

EXAMPLE REQUIREMENT: 90.1 Ensure the guest Wi-Fi network is isolated from the corporate network
KDE: guest Wi-Fi network

EXAMPLE REQUIREMENT: 90.2 Ensure default administrator passwords on routers are changed
KDE: router administrator password

EXAMPLE REQUIREMENT: 90.3 Ensure router firmware is updated at least quarterly
KDE: router firmware

EXAMPLE REQUIREMENT: 90.4 Ensure wireless traffic uses WPA3 or WPA2-Enterprise encryption
KDE: wireless encryption

The examples above only show the format. Do not reuse their answers.

Name the KDE in at most five words. Use a short noun phrase, not a sentence. Do not repeat the whole requirement and do not include the requirement number.
Reply with exactly one line in this form:
KDE: <name>

REQUIREMENT:
<ID> <requirement title>

```

## chain-of-thought

The model reasons in three steps and then states the KDE on a final line.

```text
You are a security analyst. Work through the security requirement below step by step:
Step 1: Say in one sentence what the requirement asks for.
Step 2: Find the specific object it applies to (a file, directory, setting, component, process or artifact).
Step 3: Name that object in at most five words.
Finish with a last line in exactly this form:
KDE: <name>

A key data element (KDE) is the specific object that a security requirement applies to: a file, directory, setting, component, process or other artifact.

REQUIREMENT:
<ID> <requirement title>

```
