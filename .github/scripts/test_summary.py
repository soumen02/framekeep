"""Render pytest's JUnit report into the public GitHub Actions job summary."""

import os
from pathlib import Path
import sys
import xml.etree.ElementTree as ET


def summary(path):
    if not path.exists():
        return "# Test results\n\nNo JUnit report was produced. Check the test step log.\n"
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    totals = {key: sum(int(s.get(key, 0)) for s in suites)
              for key in ("tests", "failures", "errors", "skipped")}
    passed = totals["tests"] - totals["failures"] - totals["errors"] - totals["skipped"]
    result = ("# Test results\n\n| Passed | Failed | Errors | Skipped | Total |\n"
              "| --- | --- | --- | --- | --- |\n"
              f"| {passed} | {totals['failures']} | {totals['errors']} | {totals['skipped']} | {totals['tests']} |\n")
    skips = []
    for case in root.iter("testcase"):
        skipped = case.find("skipped")
        if skipped is not None:
            name = case.get("name", "").replace("\n", " ").replace("\x60", "'")
            reason = skipped.get("message", "").replace("\n", " ").replace("\x60", "'")
            skips.append(f"- **{name}**: {reason}")
    if skips:
        result += "\n## Skipped cases\n\n" + "\n".join(skips) + "\n"
    return result + "\nThese are synthetic/automated checks, not physical-device acceptance results.\n"


if __name__ == "__main__":
    report = summary(Path(sys.argv[1]))
    destination = os.environ.get("GITHUB_STEP_SUMMARY")
    if destination:
        with Path(destination).open("a") as stream:
            stream.write(report)
    else:
        print(report)
