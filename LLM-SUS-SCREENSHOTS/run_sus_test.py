import base64
import os
import re
import json
import csv
import argparse
import subprocess
import sys
from openai import OpenAI
from datetime import datetime
from dotenv import load_dotenv

# -----------------------
# LOAD ENV VARIABLES
# -----------------------
load_dotenv()

# -----------------------
# CONFIG (defaults; can be overridden by CLI args)
# -----------------------
IMAGE_DIR = "images"
PROMPT_DIR = "prompts"
RESULTS_DIR = "results"

MODEL_NAME = "gpt-4.1-mini"
TEMPERATURE = 0.3
NUM_AGENTS = 3

# Run both modes for comparison
MODES = ["zero-shot", "one-shot"]

# One-shot calibration example (format demo only)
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

# Strongly recommended: force an explicit final score line for reliable parsing
FINAL_SCORE_INSTRUCTION = """\
IMPORTANT:
Near the end of your answer, output ONE single line exactly in this format:
FINAL_SUS_SCORE: <number>

Example:
FINAL_SUS_SCORE: 82.5

This line must appear immediately before the SUS_JSON line.
"""

# NEW: Force structured per-question ratings (Q1..Q10) + sum + score for reliable parsing/export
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

# -----------------------
# CLI ARGS (defaults match existing behavior)
# -----------------------
parser = argparse.ArgumentParser(
    description="Run LLM-based SUS evaluation with zero-shot vs one-shot, multi-run logging, per-question answers, and computed SUS verification."
)
parser.add_argument("--model", type=str, default=MODEL_NAME, help="Model name (default: gpt-4.1-mini)")
parser.add_argument("--models", type=str, default=None, help="Comma-separated models, e.g. gpt-4.1-mini,gpt-4.1")
parser.add_argument("--temps", type=str, default=str(TEMPERATURE), help="Comma-separated temperatures, e.g. 0.0,0.3,0.7 (default: 0.3)")
parser.add_argument("--n", type=int, default=NUM_AGENTS, help="Number of runs/agents per condition (default: 3)")
args = parser.parse_args()

if args.models:
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    if not models:
        raise RuntimeError(f"Invalid --models value: {args.models}. Use comma-separated model names.")

    if len(models) > 1:
        print(f"Running screenshot SUS for multiple models: {models}")
        for model in models:
            cmd = [
                sys.executable,
                os.path.abspath(__file__),
                "--model",
                model,
                "--temps",
                args.temps,
                "--n",
                str(args.n),
            ]
            print(f"\n=== Model run: {model} ===")
            subprocess.run(cmd, check=True)
        sys.exit(0)

    MODEL_NAME = models[0]
else:
    MODEL_NAME = args.model

NUM_AGENTS = args.n

try:
    TEMPERATURES = [float(t.strip()) for t in args.temps.split(",") if t.strip() != ""]
except ValueError:
    raise RuntimeError(f"Invalid --temps value: {args.temps}. Use comma-separated numbers like 0.0,0.3,0.7")

if not TEMPERATURES:
    TEMPERATURES = [TEMPERATURE]

# -----------------------
# INIT CLIENT
# -----------------------
api_key = os.getenv("OPENAI_API_KEY")
if not api_key:
    raise RuntimeError("Missing OPENAI_API_KEY in environment (.env).")

client = OpenAI(api_key=api_key)

# -----------------------
# PREPARE OUTPUT DIR
# -----------------------
os.makedirs(RESULTS_DIR, exist_ok=True)

# Central log files
RUNS_LOG_PATH = os.path.join(RESULTS_DIR, "_runs.jsonl")   # keep
RUNS_CSV_PATH = os.path.join(RESULTS_DIR, "_runs.csv")     # add

# -----------------------
# LOAD IMAGES (BASE64)
# -----------------------
image_payload = []
for img_name in sorted(os.listdir(IMAGE_DIR)):
    if img_name.lower().endswith((".png", ".jpg", ".jpeg")):
        img_path = os.path.join(IMAGE_DIR, img_name)
        with open(img_path, "rb") as img_file:
            encoded = base64.b64encode(img_file.read()).decode("utf-8")
        image_payload.append({"name": img_name, "base64": encoded})

print(f"Loaded {len(image_payload)} images.")
print(f"Using model={MODEL_NAME} | temps={TEMPERATURES} | n={NUM_AGENTS}")

# -----------------------
# HELPERS
# -----------------------
def extract_final_sus_score(text: str):
    """
    Extract final SUS score from model output.
    Handles:
      - FINAL_SUS_SCORE: 82.5
      - SUS score = 33 * 2.5 = 82.5
      - Final SUS score: 82.5
    Returns float or None.
    """
    m = re.search(r"FINAL_SUS_SCORE:\s*([0-9]+(?:\.[0-9]+)?)", text, re.IGNORECASE)
    if m:
        return float(m.group(1))

    m = re.search(
        r"SUS\s*score\s*=\s*.*?=\s*([0-9]+(?:\.[0-9]+)?)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if m:
        return float(m.group(1))

    m = re.search(r"Final\s*SUS\s*score\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)", text, re.IGNORECASE)
    if m:
        return float(m.group(1))

    sus_lines = [ln.strip() for ln in text.splitlines() if "sus" in ln.lower()]
    for ln in reversed(sus_lines):
        nums = re.findall(r"([0-9]+(?:\.[0-9]+)?)", ln)
        if nums:
            try:
                return float(nums[-1])
            except:
                pass
    return None


def extract_sus_json(text: str):
    """
    Extract structured per-question SUS ratings from model output.
    Expected at end:
      SUS_JSON: {"answers":[1..5 x10],"sum":int,"score":float}
    Returns dict or None.
    """
    m = re.search(r"SUS_JSON:\s*(\{.*\})\s*$", text.strip(), re.IGNORECASE | re.DOTALL)
    if not m:
        return None
    raw = m.group(1).strip()

    try:
        data = json.loads(raw)
    except Exception:
        return None

    if not isinstance(data, dict):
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
    """
    Compute SUS score from Q1..Q10 answers (integers 1..5)
    SUS formula:
      - Odd items (1,3,5,7,9): contribution = answer - 1
      - Even items (2,4,6,8,10): contribution = 5 - answer
      - total = sum(contributions)
      - SUS score = total * 2.5
    Returns (sus_sum_int, sus_score_float)
    """
    if not (isinstance(answers, list) and len(answers) == 10):
        return (None, None)
    if not all(isinstance(x, int) and 1 <= x <= 5 for x in answers):
        return (None, None)

    total = 0
    for i, a in enumerate(answers, start=1):
        if i % 2 == 1:   # odd
            total += (a - 1)
        else:            # even
            total += (5 - a)

    score = total * 2.5
    return (int(total), float(score))


def append_jsonl(path: str, obj: dict):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def append_csv_row(path: str, row: dict, fieldnames: list):
    file_exists = os.path.exists(path)
    with open(path, "a+", newline="", encoding="utf-8") as f:
        if file_exists:
            f.seek(0)
            existing_header = f.readline().strip().split(",")
            if existing_header != fieldnames:
                raise RuntimeError(
                    f"Existing CSV header does not match current schema: {path}. "
                    "Archive or delete the old results folder before running this updated experiment."
                )
            f.seek(0, os.SEEK_END)

        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def safe_name(value: str):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)


def parse_prompt_meta(prompt_name: str):
    m = re.match(r"^(high|medium|low)_(expert|regular|novice)$", prompt_name.strip().lower())
    if not m:
        return None, None
    return m.group(1), m.group(2)


CSV_FIELDS = [
    "timestamp",
    "prompt",
    "prompt_file",
    "prompt_quality",
    "user_profile",
    "mode",
    "agent_id",
    "model",
    "temperature",

    "final_sus_score",           # model-reported (from FINAL_SUS_SCORE or heuristics)
    "sus_score_from_json",       # model-reported score inside SUS_JSON
    "sus_sum_from_json",         # model-reported sum inside SUS_JSON

    "q1", "q2", "q3", "q4", "q5", "q6", "q7", "q8", "q9", "q10",

    "sus_sum_computed",          # computed from answers
    "sus_score_computed",        # computed from answers
    "sus_score_diff",            # computed - model score (prefers SUS_JSON score, fallback FINAL)
    "sus_score_match",           # True/False within tolerance

    "images",
    "output_file",
]

# -----------------------
# ITERATE THROUGH PROMPTS
# -----------------------
for prompt_file in sorted(os.listdir(PROMPT_DIR)):
    if not prompt_file.endswith(".txt"):
        continue

    prompt_path = os.path.join(PROMPT_DIR, prompt_file)
    base_name = prompt_file.replace(".txt", "")
    prompt_quality, user_profile = parse_prompt_meta(base_name)

    with open(prompt_path, "r", encoding="utf-8") as f:
        prompt_text_original = f.read().strip()

    print(f"\n=== Prompt: {prompt_file} ===")

    prompt_result_dir = os.path.join(RESULTS_DIR, base_name)
    os.makedirs(prompt_result_dir, exist_ok=True)

    for mode in MODES:
        print(f"  -> Mode: {mode}")

        mode_dir = os.path.join(prompt_result_dir, mode)
        os.makedirs(mode_dir, exist_ok=True)

        for temp in TEMPERATURES:
            print(f"     -> Temperature: {temp}")

            sus_scores_array = []

            if mode == "one-shot":
                final_prompt_text = (
                    ONE_SHOT_EXAMPLE
                    + "\n\n"
                    + prompt_text_original
                    + "\n\n"
                    + FINAL_SCORE_INSTRUCTION
                    + "\n\n"
                    + SUS_JSON_INSTRUCTION
                )
            else:
                final_prompt_text = (
                    prompt_text_original
                    + "\n\n"
                    + FINAL_SCORE_INSTRUCTION
                    + "\n\n"
                    + SUS_JSON_INSTRUCTION
                )

            for agent_id in range(1, NUM_AGENTS + 1):
                user_content = [{"type": "input_text", "text": final_prompt_text}]
                for img in image_payload:
                    user_content.append({
                        "type": "input_image",
                        "image_url": f"data:image/png;base64,{img['base64']}"
                    })

                response = client.responses.create(
                    model=MODEL_NAME,
                    input=[
                        {
                            "role": "system",
                            "content": (
                                "You must strictly follow the instructions provided in the user prompt. "
                                "Do not infer, add, or assume any additional requirements. "
                                "Treat this evaluation as fully independent."
                            )
                        },
                        {"role": "user", "content": user_content}
                    ],
                    temperature=temp
                )

                answer_text = response.output_text

                # Parse model-reported scores
                final_sus = extract_final_sus_score(answer_text)
                sus_json = extract_sus_json(answer_text)

                answers = sus_json["answers"] if sus_json else [None] * 10
                sus_sum_from_json = sus_json["sum"] if sus_json else None
                sus_score_from_json = sus_json["score"] if sus_json else None

                # Compute SUS from answers (programmatic verification)
                sus_sum_computed, sus_score_computed = compute_sus_from_answers(answers if sus_json else None)

                # Choose model score to compare against: prefer SUS_JSON score; fallback FINAL_SUS_SCORE
                model_score_for_compare = sus_score_from_json if sus_score_from_json is not None else final_sus

                # Diff + match
                sus_score_diff = None
                sus_score_match = None
                if sus_score_computed is not None and model_score_for_compare is not None:
                    sus_score_diff = float(sus_score_computed - float(model_score_for_compare))
                    sus_score_match = abs(sus_score_diff) <= 0.1  # tolerance

                # For analysis summaries, prefer the programmatically verified SUS score.
                array_score = None
                if sus_score_computed is not None:
                    array_score = sus_score_computed
                elif sus_score_from_json is not None:
                    array_score = sus_score_from_json
                elif final_sus is not None:
                    array_score = final_sus

                if array_score is not None:
                    sus_scores_array.append(float(array_score))

                # Save output file
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                output_filename = f"agent_{agent_id}_{timestamp}.txt"
                output_path = os.path.join(mode_dir, output_filename)

                with open(output_path, "w", encoding="utf-8") as out:
                    out.write(f"Prompt: {prompt_file}\n")
                    out.write(f"Prompt quality: {prompt_quality}\n")
                    out.write(f"User profile: {user_profile}\n")
                    out.write(f"Mode: {mode}\n")
                    out.write(f"Agent ID: {agent_id}\n")
                    out.write(f"Model: {MODEL_NAME}\n")
                    out.write(f"Temperature: {temp}\n")
                    out.write(f"Parsed FINAL_SUS_SCORE: {final_sus}\n")
                    out.write(f"Parsed SUS_JSON score: {sus_score_from_json}\n")
                    out.write(f"Parsed SUS_JSON sum: {sus_sum_from_json}\n")
                    out.write(f"Parsed SUS_JSON answers: {answers}\n")
                    out.write(f"Computed SUS sum: {sus_sum_computed}\n")
                    out.write(f"Computed SUS score: {sus_score_computed}\n")
                    out.write(f"Score diff (computed - model): {sus_score_diff}\n")
                    out.write(f"Score match (<=0.1): {sus_score_match}\n")
                    out.write(f"Images used ({len(image_payload)}):\n")
                    for img in image_payload:
                        out.write(f"- {img['name']}\n")

                    out.write("\n" + "=" * 60 + "\n\n")
                    out.write(answer_text)

                # JSONL record (keep everything you had + add new)
                run_record = {
                    "timestamp": timestamp,
                    "prompt": base_name,
                    "prompt_file": prompt_file,
                    "prompt_quality": prompt_quality,
                    "user_profile": user_profile,
                    "mode": mode,
                    "agent_id": agent_id,
                    "model": MODEL_NAME,
                    "temperature": temp,
                    "final_sus_score": final_sus,

                    # per-question (new)
                    "sus_q1": answers[0],
                    "sus_q2": answers[1],
                    "sus_q3": answers[2],
                    "sus_q4": answers[3],
                    "sus_q5": answers[4],
                    "sus_q6": answers[5],
                    "sus_q7": answers[6],
                    "sus_q8": answers[7],
                    "sus_q9": answers[8],
                    "sus_q10": answers[9],

                    # model reported inside SUS_JSON (new)
                    "sus_sum_from_json": sus_sum_from_json,
                    "sus_score_from_json": sus_score_from_json,

                    # computed verification (new)
                    "sus_sum_computed": sus_sum_computed,
                    "sus_score_computed": sus_score_computed,
                    "sus_score_diff": sus_score_diff,
                    "sus_score_match": sus_score_match,

                    "images": [img["name"] for img in image_payload],
                    "output_file": os.path.relpath(output_path, RESULTS_DIR),
                }
                append_jsonl(RUNS_LOG_PATH, run_record)

                # CSV row (same info)
                csv_row = {
                    "timestamp": timestamp,
                    "prompt": base_name,
                    "prompt_file": prompt_file,
                    "prompt_quality": prompt_quality,
                    "user_profile": user_profile,
                    "mode": mode,
                    "agent_id": agent_id,
                    "model": MODEL_NAME,
                    "temperature": temp,

                    "final_sus_score": final_sus,
                    "sus_score_from_json": sus_score_from_json,
                    "sus_sum_from_json": sus_sum_from_json,

                    "q1": answers[0],
                    "q2": answers[1],
                    "q3": answers[2],
                    "q4": answers[3],
                    "q5": answers[4],
                    "q6": answers[5],
                    "q7": answers[6],
                    "q8": answers[7],
                    "q9": answers[8],
                    "q10": answers[9],

                    "sus_sum_computed": sus_sum_computed,
                    "sus_score_computed": sus_score_computed,
                    "sus_score_diff": sus_score_diff,
                    "sus_score_match": sus_score_match,

                    "images": ";".join([img["name"] for img in image_payload]),
                    "output_file": os.path.relpath(output_path, RESULTS_DIR),
                }
                append_csv_row(RUNS_CSV_PATH, csv_row, CSV_FIELDS)

                print(
                    f"         Saved agent {agent_id} | FINAL={final_sus} | JSON_SCORE={sus_score_from_json} | "
                    f"COMPUTED={sus_score_computed} | MATCH={sus_score_match}"
                )

            # Summary per temp (avoid overwrite)
            summary = {
                "prompt": base_name,
                "prompt_quality": prompt_quality,
                "user_profile": user_profile,
                "mode": mode,
                "model": MODEL_NAME,
                "temperature": temp,
                "num_agents": NUM_AGENTS,
                "scores_array": sus_scores_array,
                "mean": (sum(sus_scores_array) / len(sus_scores_array)) if sus_scores_array else None,
                "min": min(sus_scores_array) if sus_scores_array else None,
                "max": max(sus_scores_array) if sus_scores_array else None,
            }

            safe_temp = str(temp).replace(".", "_")
            safe_model = safe_name(MODEL_NAME)
            summary_path = os.path.join(mode_dir, f"_summary_model_{safe_model}_temp_{safe_temp}.json")
            with open(summary_path, "w", encoding="utf-8") as f:
                json.dump(summary, f, ensure_ascii=False, indent=2)

            print(f"     Wrote summary: {os.path.relpath(summary_path, RESULTS_DIR)}")
            print(f"     SUS_SCORES_ARRAY = {sus_scores_array}")

print("\nAll prompts processed with multi-agent disagreement + zero-shot vs one-shot.")
print(f"Central runs log: {os.path.relpath(RUNS_LOG_PATH, RESULTS_DIR)}")
print(f"Central runs CSV: {os.path.relpath(RUNS_CSV_PATH, RESULTS_DIR)}")

