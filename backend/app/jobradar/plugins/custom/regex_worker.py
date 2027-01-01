"""Runs one user-written pattern over some texts in a child process, so a pathological pattern can be killed.

stdin: {"pattern": str, "texts": [str]}   stdout: [bool]
"""
import json
import re
import sys

if __name__ == "__main__":
    job = json.load(sys.stdin)
    pattern = re.compile(job["pattern"], re.I)
    json.dump([pattern.search(t) is not None for t in job["texts"]], sys.stdout)
