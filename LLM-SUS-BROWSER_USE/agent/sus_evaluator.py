import base64
import json
import os
import re
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

api_key = os.getenv("OPENAI_API_KEY")
if not api_key:
    raise RuntimeError("Missing OPENAI_API_KEY in environment (.env).")

client = OpenAI(api_key=api_key)

ONE_SHOT_EXAMPLE = """\
Example (format demonstration only — do NOT reuse these scores):

SUS Q1: 4
SUS Q2: 2
SUS Q3: 5
SUS Q4: 1
SUS Q5: 4
SUS Q6: 2
SUS Q7: 4
SUS Q8: 2
SUS Q9: 4
SUS Q10: 1

SUS contribution sum = 33
SUS score = 33 * 2.5 = 82.5

End of example.
"""

FINAL_SCORE_INSTRUCTION = """\
IMPORTANT:
Near the end of your answer, output ONE single line exactly in this format:
FINAL_SUS_SCORE: <number>

Example:
FINAL_SUS_SCORE: 82.5

This line must appear immediately before the SUS_JSON line.
"""

SUS_JSON_INSTRUCTION = """\
Use this official SUS item order:
Q1. I think that I would like to use this system frequently.
Q2. I found the system unnecessarily complex.
Q3. I thought the system was easy to use.
Q4. I think that I would need the support of a technical person to be able to use this system.
Q5. I found the various functions in this system were well integrated.
Q6. I thought there was too much inconsistency in this system.
Q7. I would imagine that most people would learn to use this system very quickly.
Q8. I found the system very cumbersome to use.
Q9. I felt very confident using the system.
Q10. I needed to learn a lot of things before I could get going with this system.

ADDITIONAL OUTPUT REQUIREMENT (for logging):
At the very end of your answer, output ONE single line exactly in this format:
SUS_JSON: {"answers":[Q1,Q2,Q3,Q4,Q5,Q6,Q7,Q8,Q9,Q10],"sum":SUM,"score":FINAL_SCORE}

Rules:
- Q1..Q10 must be integers 1-5
- SUM must be the SUS contribution sum, not the raw sum of answers
- For odd items (Q1,Q3,Q5,Q7,Q9): contribution = answer - 1
- For even items (Q2,Q4,Q6,Q8,Q10): contribution = 5 - answer
- FINAL_SCORE must be SUM * 2.5
- Do not output anything after the SUS_JSON line.
"""

def extract_final_sus_score(text: str):
    m = re.search(r"FINAL_SUS_SCORE\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)", text, re.IGNORECASE)
    if m:
        return float(m.group(1))
    return None

def extract_sus_json(text: str):
    m = re.search(r"SUS_JSON:\s*(\{.*\})\s*$", text.strip(), re.IGNORECASE | re.DOTALL)
    if not m:
        return None
    raw = m.group(1).strip()
    try:
        data = json.loads(raw)
    except Exception:
        return None

    answers = data.get("answers")
    s = data.get("sum")
    score = data.get("score")

    if not (isinstance(answers, list) and len(answers) == 10 and all(isinstance(x, int) for x in answers)):
        return None
    if not all(1 <= x <= 5 for x in answers):
        return None
    if not isinstance(s, int):
        return None
    if not (isinstance(score, int) or isinstance(score, float)):
        return None

    return {"answers": answers, "sum": s, "score": float(score)}

def compute_sus_from_answers(answers):
    if not (isinstance(answers, list) and len(answers) == 10):
        return (None, None)
    if not all(isinstance(x, int) and 1 <= x <= 5 for x in answers):
        return (None, None)

    total = 0
    for i, a in enumerate(answers, start=1):
        if i % 2 == 1:
            total += (a - 1)
        else:
            total += (5 - a)

    return (int(total), float(total * 2.5))

def encode_image_b64(path):
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")

def evaluate_sus_with_evidence(
    prompt_text: str,
    trace_summary_text: str,
    interaction_log_text: str,
    final_url: str,
    screenshot_paths: list,
    model: str,
    temperature: float,
    mode: str = "zero-shot",
):
    """
    Returns: dict with output_text + parsed scores/answers
    """
    if mode not in ("zero-shot", "one-shot"):
        raise ValueError("mode must be 'zero-shot' or 'one-shot'")

    preface = ""
    if mode == "one-shot":
        preface = ONE_SHOT_EXAMPLE + "\n\n"

    combined_prompt = (
        preface
        + prompt_text.strip()
        + "\n\n"
        + "=== EVIDENCE PACK ===\n"
        + "Trace summary (JSON as text):\n"
        + trace_summary_text.strip()
        + "\n\nInteraction log:\n"
        + interaction_log_text.strip()
        + "\n\nFinal URL:\n"
        + (final_url.strip() if final_url else "")
        + "\n\n"
        + FINAL_SCORE_INSTRUCTION
        + "\n\n"
        + SUS_JSON_INSTRUCTION
    )

    user_content = [{"type": "input_text", "text": combined_prompt}]

    for p in screenshot_paths:
        b64 = encode_image_b64(p)
        user_content.append({
            "type": "input_image",
            "image_url": f"data:image/png;base64,{b64}"
        })

    resp = client.responses.create(
        model=model,
        input=[
            {
                "role": "system",
                "content": (
                    "You must strictly follow the instructions provided in the user prompt. "
                    "Treat this evaluation as fully independent. "
                    "Use ONLY the provided evidence pack (trace summary, interaction log, screenshots, final URL)."
                )
            },
            {"role": "user", "content": user_content}
        ],
        temperature=temperature
    )

    out_text = resp.output_text

    final_line_score = extract_final_sus_score(out_text)
    sus_json = extract_sus_json(out_text)

    answers = sus_json["answers"] if sus_json else None
    sus_sum_from_json = sus_json["sum"] if sus_json else None
    sus_score_from_json = sus_json["score"] if sus_json else None

    sus_sum_computed, sus_score_computed = compute_sus_from_answers(answers) if answers else (None, None)

    model_score_for_compare = sus_score_from_json if sus_score_from_json is not None else final_line_score
    diff = None
    match = None
    if sus_score_computed is not None and model_score_for_compare is not None:
        diff = float(sus_score_computed - float(model_score_for_compare))
        match = abs(diff) <= 0.1

    return {
        "output_text": out_text,
        "final_sus_score": final_line_score,
        "sus_json_answers": answers,
        "sus_sum_from_json": sus_sum_from_json,
        "sus_score_from_json": sus_score_from_json,
        "sus_sum_computed": sus_sum_computed,
        "sus_score_computed": sus_score_computed,
        "sus_score_diff": diff,
        "sus_score_match": match,
    }
