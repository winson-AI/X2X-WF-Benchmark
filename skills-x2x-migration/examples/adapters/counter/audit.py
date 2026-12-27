import json
from pathlib import Path
import sys

req = json.load(sys.stdin)
s,t = Path(req["source"]),Path(req["target"])
html = (t/"index.html").read_text()
issues = []
if (s/"plus.svg").read_bytes() != (t/"plus.svg").read_bytes():
    issues.append({"id":"count","reason":"asset modified"})
if "customElements.define" not in html or ' onclick="' in html:
    issues.append({"id":"count","reason":"missing component migration"})
print(json.dumps(dict(ok=True,reviewed=["count"],findings=issues,evidence="resource bytes and event binding reviewed")))
