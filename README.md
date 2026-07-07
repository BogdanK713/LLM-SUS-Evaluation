# LLM-Based SUS Evaluation

This repository contains two related experiments for evaluating usability with the
System Usability Scale (SUS) using LLM-generated ratings.

- `LLM-SUS-SCREENSHOTS`: evaluates SUS from a fixed set of static screenshots.
- `LLM-SUS-BROWSER_USE`: first records a browser interaction evidence pack, then
  evaluates SUS from that evidence.

Both projects run zero-shot and one-shot variants, support multiple models and
temperatures, repeat each condition with multiple agent runs, and export results
to CSV/JSONL for statistical analysis.

## SUS Scoring

SUS uses 10 Likert items scored from 1 to 5.

- Odd items, Q1/Q3/Q5/Q7/Q9: `answer - 1`
- Even items, Q2/Q4/Q6/Q8/Q10: `5 - answer`
- Final score: `sum(contributions) * 2.5`

The scripts ask the model to output Q1-Q10 and a final SUS score, then compute
the SUS score again programmatically from the answers. For analysis, prefer
`sus_score_computed` because it is deterministic and catches model arithmetic
errors.

## Repository Structure

```text
.
+-- LLM-SUS-SCREENSHOTS/
|   +-- images/                 # fixed screenshot evidence
|   +-- prompts/                # quality x user-profile prompts
|   +-- run_sus_test.py         # screenshot-based SUS runner
|   +-- merge_results.py        # optional text merge helper
|   +-- .env.example
+-- LLM-SUS-BROWSER_USE/
|   +-- agent/
|   |   +-- browser_agent.py    # Playwright automation/evidence capture
|   |   +-- sus_evaluator.py    # SUS evaluation from browser evidence
|   +-- prompts/                # quality x user-profile prompts
|   +-- run_browser_once.py     # creates one evidence pack
|   +-- run_sus_test_browser_use.py
|   +-- merge_results.py        # optional text merge helper
|   +-- .env.example
+-- requirements.txt
+-- README.md
```

Generated folders such as `results/`, `runs/`, `pw_profile/`, and Python cache
folders are ignored by git.

## Setup

Create and activate a virtual environment from the repository root:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install
```

Create a local `.env` file in each project folder that you run:

```env
OPENAI_API_KEY=your_openai_api_key_here
```

Do not commit real `.env` files or API keys.

## Screenshot Experiment

Run from the screenshot project folder:

```bash
cd LLM-SUS-SCREENSHOTS
python run_sus_test.py --models gpt-5.4-mini --temps 0.3 --n 8
```

Useful options:

```bash
python run_sus_test.py --models gpt-4.1-mini,gpt-4.1 --temps 0.0,0.3,0.7 --n 5
python merge_results.py
```

Main outputs:

- `results/_runs.csv`
- `results/_runs.jsonl`
- `results/<prompt>/<mode>/agent_*.txt`
- `results/<prompt>/<mode>/_summary_*.json`

## Browser Evidence Experiment

First create one browser evidence pack:

```bash
cd LLM-SUS-BROWSER_USE
python run_browser_once.py --query "dell inspiron 15 3520 laptop charger" --max_tries 12 --captcha_wait 240
```

Then evaluate SUS repeatedly from that same evidence:

```bash
python run_sus_test_browser_use.py --run run_001 --models gpt-5.4-mini --temps 0.3 --n 8
```

Use a concrete run id such as `run_001` for final experiments. `--run latest` is
convenient during development, but a fixed run id is more reproducible.

Main evidence files:

- `runs/run_XXX/evidence/trace_summary.json`
- `runs/run_XXX/evidence/agent_log.txt`
- `runs/run_XXX/evidence/last_url.txt`
- `runs/run_XXX/evidence/step_*.png`

Main result files are the same pattern as the screenshot experiment:

- `results/_runs.csv`
- `results/_runs.jsonl`
- per-prompt agent outputs and summaries

## Prompt Conditions

Both projects use the same 3 x 3 prompt design:

- Prompt quality: `high`, `medium`, `low`
- User profile: `expert`, `regular`, `novice`

Each prompt is evaluated in:

- `zero-shot`
- `one-shot`

The one-shot example is included only to demonstrate output format. It is not
intended as a score template.

## Notes for Analysis

For SPSS or similar tools, use `results/_runs.csv`. Recommended analysis fields:

- `prompt_quality`
- `user_profile`
- `mode`
- `model`
- `temperature`
- `agent_id`
- `q1` to `q10`
- `sus_sum_computed`
- `sus_score_computed`
- `sus_score_match`

The model-reported fields are retained for auditing:

- `final_sus_score`
- `sus_score_from_json`
- `sus_sum_from_json`
- `sus_score_diff`

## Git Hygiene

Before publishing, check:

```bash
git status --short
```

Do not commit:

- `.env` files
- API keys or local notes containing keys
- `__pycache__/` or `.pyc`
- `pw_profile/`
- generated `results/` or `runs/` folders unless you intentionally want to
  publish a frozen dataset

If generated outputs are already tracked from an older commit, `.gitignore` will
not remove them automatically. Remove them from git tracking only if you are sure
they should not be published.
