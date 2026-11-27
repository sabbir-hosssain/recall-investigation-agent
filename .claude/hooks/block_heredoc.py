#!/usr/bin/env python3
"""PreToolUse hook on Bash: block heredocs (CLAUDE.md: plain single commands). Exit 2 = block, stderr goes to the agent.
Here-strings (<<<) and shift operators (1<<2) are not heredocs and pass."""
import json
import re
import sys

HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*['\"]?[A-Za-z_]")

command = json.load(sys.stdin).get("tool_input", {}).get("command") or ""
if HEREDOC.search(command):
    print("BLOCKED: heredocs aren't allowed (CLAUDE.md: plain single commands). Write the text to a file with the "
          "Write tool, then pass the file (for example `gh pr create --body-file <file>`).", file=sys.stderr)
    sys.exit(2)
sys.exit(0)
