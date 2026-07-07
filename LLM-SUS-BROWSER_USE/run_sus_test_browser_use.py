import os
import json
import csv
import argparse
import re
from datetime import datetime

from agent.sus_evaluator import evaluate_sus_with_evidence

PROMPT_DIR = "prompts"
RESULTS_DIR = "results"
RUNS_DIR = "runs"

MODES = ["zero-shot", "one-shot"]

CSV_FIELDS = [
    "timestamp",
    "run_id",
    "prompt",
    "prompt_file",

    # NEW: parsed from prompt name
    "prompt_quality",
    "user_profile",

    "mode",
    "agent_id",
    "model",
    "temperature",

    "final_sus_score",
    "sus_score_from_json",
    "sus_sum_from_json",
    "q1","q2","q3","q4","q5","q6","q7","q8","q9","q10",

    "sus_sum_computed",
    "sus_score_computed",
    "sus_score_diff",
    "sus_score_match",

    "evidence_dir",
    "screenshots",
    "final_url",
    "output_file",
]

def read_text(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()

def read_json_as_text(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()

def append_jsonl(path, obj):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")

def append_csv(path, row, fieldnames):
    exists = os.path.exists(path)
    with open(path, "a+", newline="", encoding="utf-8") as f:
        if exists:
            f.seek(0)
            existing_header = f.readline().strip().split(",")
            if existing_header != fieldnames:
                raise RuntimeError(
                    f"Existing CSV header does not match current schema: {path}. "
                    "Archive or delete the old results folder before running this updated experiment."
                )
            f.seek(0, os.SEEK_END)

        w = csv.DictWriter(f, fieldnames=fieldnames)
        if not exists:
            w.writeheader()
        w.writerow(row)

def list_prompt_files():
    return sorted([p for p in os.listdir(PROMPT_DIR) if p.endswith(".txt")])

def list_latest_run():
    runs = [d for d in os.listdir(RUNS_DIR) if d.startswith("run_") and os.path.isdir(os.path.join(RUNS_DIR, d))]
    if not runs:
        return None
    return sorted(runs)[-1]

def list_evidence_screenshots(evidence_dir):
    imgs = [f for f in os.listdir(evidence_dir) if f.lower().endswith(".png") and f.startswith("step_")]
    imgs.sort()
    return [os.path.join(evidence_dir, f) for f in imgs]

def safe_temp_str(t):
    return str(t).replace(".","_")

def parse_prompt_meta(prompt_name: str):
    """
    prompt_name examples:
      high_expert, high_regular, high_novice
      medium_expert, ...
      low_regular, ...

    returns: (quality, profile)
    """
    quality = None
    profile = None

    m = re.match(r"^(high|medium|low)_(expert|regular|novice)$", prompt_name.strip().lower())
    if m:
        quality = m.group(1)
        profile = m.group(2)

    return quality, profile

def main():
    ap = argparse.ArgumentParser(description="SUS evaluation (browser-use) using single-run rich evidence pack.")
    ap.add_argument("--run", type=str, default="latest", help="Run folder name (e.g. run_001) or 'latest'")
    ap.add_argument("--models", type=str, default="gpt-4.1-mini", help="Comma-separated models")
    ap.add_argument("--temps", type=str, default="0.3", help="Comma-separated temperatures")
    ap.add_argument("--n", type=int, default=3, help="Number of LLM repetitions per condition (agent disagreement)")
    args = ap.parse_args()

    os.makedirs(RESULTS_DIR, exist_ok=True)

    run_id = args.run
    if run_id == "latest":
        run_id = list_latest_run()
        if not run_id:
            raise RuntimeError("No runs found. First run: python run_browser_once.py")

    evidence_dir = os.path.join(RUNS_DIR, run_id, "evidence")
    if not os.path.isdir(evidence_dir):
        raise RuntimeError(f"Evidence dir not found: {evidence_dir}. Run browser once first.")

    trace_path = os.path.join(evidence_dir, "trace_summary.json")
    log_path = os.path.join(evidence_dir, "agent_log.txt")
    url_path = os.path.join(evidence_dir, "last_url.txt")

    trace_text = read_json_as_text(trace_path)
    interaction_log_text = read_text(log_path)
    final_url = read_text(url_path).strip()

    screenshots = list_evidence_screenshots(evidence_dir)
    if not screenshots:
        raise RuntimeError(f"No step_*.png found in {evidence_dir}")

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    temps = [float(t.strip()) for t in args.temps.split(",") if t.strip()]

    runs_jsonl = os.path.join(RESULTS_DIR, "_runs.jsonl")
    runs_csv = os.path.join(RESULTS_DIR, "_runs.csv")

    print(f"Using run_id={run_id}")
    print(f"Evidence screenshots: {len(screenshots)}")
    print(f"Models={models} | Temps={temps} | N={args.n}")

    for prompt_file in list_prompt_files():
        prompt_name = prompt_file.replace(".txt","")
        prompt_path = os.path.join(PROMPT_DIR, prompt_file)
        prompt_text = read_text(prompt_path).strip()

        prompt_quality, user_profile = parse_prompt_meta(prompt_name)

        print(f"\n=== Prompt: {prompt_file} ===")

        prompt_dir = os.path.join(RESULTS_DIR, prompt_name)
        os.makedirs(prompt_dir, exist_ok=True)

        for mode in MODES:
            mode_dir = os.path.join(prompt_dir, mode)
            os.makedirs(mode_dir, exist_ok=True)

            for model in models:
                for temp in temps:
                    print(f"  -> {mode} | model={model} | temp={temp}")

                    scores_array = []

                    for agent_id in range(1, args.n + 1):
                        ts = datetime.now().strftime("%Y%m%d_%H%M%S")

                        result = evaluate_sus_with_evidence(
                            prompt_text=prompt_text,
                            trace_summary_text=trace_text,
                            interaction_log_text=interaction_log_text,
                            final_url=final_url,
                            screenshot_paths=screenshots,
                            model=model,
                            temperature=temp,
                            mode=mode,
                        )

                        array_score = None
                        if result["sus_score_computed"] is not None:
                            array_score = result["sus_score_computed"]
                        elif result["sus_score_from_json"] is not None:
                            array_score = result["sus_score_from_json"]
                        elif result["final_sus_score"] is not None:
                            array_score = result["final_sus_score"]

                        if array_score is not None:
                            scores_array.append(float(array_score))

                        out_name = f"agent_{agent_id}_{ts}.txt"
                        out_path = os.path.join(mode_dir, out_name)
                        with open(out_path, "w", encoding="utf-8") as f:
                            f.write(f"run_id: {run_id}\n")
                            f.write(f"prompt: {prompt_file}\n")
                            f.write(f"prompt_quality: {prompt_quality}\n")
                            f.write(f"user_profile: {user_profile}\n")
                            f.write(f"mode: {mode}\n")
                            f.write(f"agent_id: {agent_id}\n")
                            f.write(f"model: {model}\n")
                            f.write(f"temperature: {temp}\n")
                            f.write(f"final_url: {final_url}\n")
                            f.write(f"screenshots: {[os.path.basename(s) for s in screenshots]}\n\n")

                            f.write(f"FINAL_SUS_SCORE(parsed): {result['final_sus_score']}\n")
                            f.write(f"SUS_JSON score: {result['sus_score_from_json']}\n")
                            f.write(f"SUS_JSON sum: {result['sus_sum_from_json']}\n")
                            f.write(f"SUS answers: {result['sus_json_answers']}\n")
                            f.write(f"Computed sum: {result['sus_sum_computed']}\n")
                            f.write(f"Computed score: {result['sus_score_computed']}\n")
                            f.write(f"Diff (computed-model): {result['sus_score_diff']}\n")
                            f.write(f"Match (<=0.1): {result['sus_score_match']}\n")
                            f.write("\n" + "="*70 + "\n\n")
                            f.write(result["output_text"])

                        answers = result["sus_json_answers"] or [None]*10

                        record = {
                            "timestamp": ts,
                            "run_id": run_id,
                            "prompt": prompt_name,
                            "prompt_file": prompt_file,

                            "prompt_quality": prompt_quality,
                            "user_profile": user_profile,

                            "mode": mode,
                            "agent_id": agent_id,
                            "model": model,
                            "temperature": temp,

                            "final_sus_score": result["final_sus_score"],
                            "sus_score_from_json": result["sus_score_from_json"],
                            "sus_sum_from_json": result["sus_sum_from_json"],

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

                            "sus_sum_computed": result["sus_sum_computed"],
                            "sus_score_computed": result["sus_score_computed"],
                            "sus_score_diff": result["sus_score_diff"],
                            "sus_score_match": result["sus_score_match"],

                            "evidence_dir": evidence_dir,
                            "screenshots": [os.path.basename(s) for s in screenshots],
                            "final_url": final_url,
                            "output_file": os.path.relpath(out_path, RESULTS_DIR),
                        }
                        append_jsonl(runs_jsonl, record)

                        csv_row = {
                            "timestamp": ts,
                            "run_id": run_id,
                            "prompt": prompt_name,
                            "prompt_file": prompt_file,

                            "prompt_quality": prompt_quality,
                            "user_profile": user_profile,

                            "mode": mode,
                            "agent_id": agent_id,
                            "model": model,
                            "temperature": temp,

                            "final_sus_score": result["final_sus_score"],
                            "sus_score_from_json": result["sus_score_from_json"],
                            "sus_sum_from_json": result["sus_sum_from_json"],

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

                            "sus_sum_computed": result["sus_sum_computed"],
                            "sus_score_computed": result["sus_score_computed"],
                            "sus_score_diff": result["sus_score_diff"],
                            "sus_score_match": result["sus_score_match"],

                            "evidence_dir": evidence_dir,
                            "screenshots": ";".join([os.path.basename(s) for s in screenshots]),
                            "final_url": final_url,
                            "output_file": os.path.relpath(out_path, RESULTS_DIR),
                        }
                        append_csv(runs_csv, csv_row, CSV_FIELDS)

                        print(
                            f"     agent {agent_id} | FINAL={result['final_sus_score']} "
                            f"| JSON={result['sus_score_from_json']} | CMP={result['sus_score_computed']} "
                            f"| MATCH={result['sus_score_match']}"
                        )

                    summary = {
                        "run_id": run_id,
                        "prompt": prompt_name,
                        "prompt_quality": prompt_quality,
                        "user_profile": user_profile,
                        "mode": mode,
                        "model": model,
                        "temperature": temp,
                        "num_agents": args.n,
                        "scores_array": scores_array,
                        "mean": (sum(scores_array) / len(scores_array)) if scores_array else None,
                        "min": min(scores_array) if scores_array else None,
                        "max": max(scores_array) if scores_array else None,
                        "evidence_dir": evidence_dir,
                        "final_url": final_url,
                        "screenshots": [os.path.basename(s) for s in screenshots],
                    }

                    sum_name = f"_summary_model_{model.replace(':','_')}_temp_{safe_temp_str(temp)}.json"
                    sum_path = os.path.join(mode_dir, sum_name)
                    with open(sum_path, "w", encoding="utf-8") as f:
                        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("\n✅ Done.")
    print("Central logs:")
    print(" - results/_runs.jsonl")
    print(" - results/_runs.csv")

if __name__ == "__main__":
    main()
