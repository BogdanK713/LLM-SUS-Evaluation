import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESULTS_DIR = os.path.join(BASE_DIR, "results")
OUTPUT_FILE = os.path.join(BASE_DIR, "ALL_RESULTS_MERGED_BU.txt")

with open(OUTPUT_FILE, "w", encoding="utf-8") as out:
    out.write("MERGED SUS RESULTS\n")
    out.write("=" * 80 + "\n\n")

    for root, dirs, files in os.walk(RESULTS_DIR):
        dirs.sort()
        files.sort()

        for file in files:
            if not file.endswith(".txt"):
                continue

            file_path = os.path.join(root, file)
            relative_path = os.path.relpath(file_path, RESULTS_DIR)

            out.write("\n" + "#" * 80 + "\n")
            out.write(f"FILE: {relative_path}\n")
            out.write("#" * 80 + "\n\n")

            with open(file_path, "r", encoding="utf-8") as f:
                out.write(f.read())

            out.write("\n\n")

print(f"All result files merged into: {OUTPUT_FILE}")
