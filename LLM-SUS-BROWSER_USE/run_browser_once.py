import os
import argparse
from agent.browser_agent import BrowserAgent

def next_run_dir(base="runs"):
    os.makedirs(base, exist_ok=True)
    i = 1
    while True:
        d = os.path.join(base, f"run_{i:03d}")
        if not os.path.exists(d):
            return d
        i += 1

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Single browser run to generate rich evidence pack.")
    ap.add_argument("--query", type=str, default="dell inspiron 15 3520 laptop charger", help="Amazon search query")
    ap.add_argument("--captcha_wait", type=int, default=240, help="Seconds to wait for manual CAPTCHA solve")
    ap.add_argument("--max_tries", type=int, default=10, help="How many search results to try until a purchasable product is found")
    ap.add_argument("--headless", action="store_true", help="Run headless (NOT recommended for Amazon)")
    args = ap.parse_args()

    run_dir = next_run_dir("runs")
    evidence_dir = os.path.join(run_dir, "evidence")
    os.makedirs(evidence_dir, exist_ok=True)

    agent = BrowserAgent(headless=args.headless)

    log, summary = agent.run_task_with_evidence(
        url="https://www.amazon.com",
        evidence_dir=evidence_dir,
        search_query=args.query,
        captcha_wait_seconds=args.captcha_wait,
        max_result_tries=args.max_tries,
    )

    agent.close()

    print("✅ Browser run finished")
    print("Run dir:", run_dir)
    print("Evidence dir:", evidence_dir)
    print("Final outcome:", summary.get("final_outcome"))
    print("Final URL:", summary.get("final_url"))
