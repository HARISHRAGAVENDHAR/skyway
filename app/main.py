import re
from pathlib import Path

main_path = Path("app/main.py")
src = main_path.read_text(encoding="utf-8")

# Backup first
Path("app/main.py.bak").write_text(src, encoding="utf-8")

# Extract the Autopilot + Overpass block if it was pasted near the top
block_pattern = re.compile(
    r"(AUTOPILOT_STATE_FILE\s*=.*?@app\.post\(\"/api/leads/scrape\"\)\s*def scrape_leads\(.*?\n(?=\n|\S))",
    re.DOTALL,
)
match = block_pattern.search(src)

if not match:
    # Fallback: cut from AUTOPILOT_STATE_FILE to end of scrape_leads return block
    start = src.find("AUTOPILOT_STATE_FILE")
    end_marker = "return {\"success\": False, \"error\": str(exc), \"leads\": []}"
    end = src.find(end_marker, start)
    if start == -1 or end == -1:
        raise SystemExit("Could not locate AUTOPILOT_STATE_FILE / scrape_leads block in app/main.py")
    end += len(end_marker)
    block = src[start:end]
    src = src[:start] + src[end:]
else:
    block = match.group(1)
    src = src[: match.start(1)] + src[match.end(1) :]

# Ensure required imports exist at top (without duplicating)
needed_imports = [
    "import asyncio",
    "import json",
    "import urllib.parse",
    "import urllib.request",
    "from pathlib import Path",
    "from typing import Any, Dict, List, Optional",
    "from fastapi import Body",
    "from pydantic import BaseModel",
]
for imp in needed_imports:
    if imp not in src:
        src = imp + "\n" + src

# Insert block right above @app.get("/health")
health_marker = '@app.get("/health")'
idx = src.find(health_marker)
if idx == -1:
    raise SystemExit('Could not find @app.get("/health") in app/main.py')

src = src[:idx] + block.strip() + "\n\n\n" + src[idx:]
main_path.write_text(src, encoding="utf-8")
print("Moved Autopilot + scrape block below FastAPI app initialization.")
