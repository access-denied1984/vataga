"""An adapter program that runs the prompt of the spec as a shell script, for the tests of the supervision of a run.

The script has the adapter's environment plus the values of the stdin payload; its stdout goes to `out.jsonl`. It may write the
outcome to `$AGENT_DIR/outcome.json`. The adapter process becomes `sh`, which writes `exit` when the script has ended.
Standard library only, so that a copy of this file runs inside the boundary too."""
import json
import os
import sys
from pathlib import Path

RUN = ('rc=0; sh -c "$1" >> "$AGENT_DIR/out.jsonl" || rc=$?; printf %s "$rc" > "$AGENT_DIR/exit.tmp" && '
       'mv "$AGENT_DIR/exit.tmp" "$AGENT_DIR/exit"')

if __name__ == "__main__":
    home = Path(sys.argv[2])
    prompt = json.loads((home / "run.json").read_text())["prompt"]
    values = json.load(sys.stdin)["secret_env"]
    os.execvpe("sh", ["sh", "-c", RUN, "sh", prompt], {**os.environ, **values})
