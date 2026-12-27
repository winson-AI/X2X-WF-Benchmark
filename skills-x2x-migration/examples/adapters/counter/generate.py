"""示例中内联交互到自定义元素的转换器。"""
import json
from pathlib import Path
import re
import shutil
import sys

req = json.load(sys.stdin)
src, dest = Path(req["source"]), Path(req["target"])
html = (src/"index.html").read_text()
style = re.search(r"<style>.*?</style>", html, re.S)[0]
button = re.search(r"<button .*?</button>", html, re.S)[0]
action = re.search(r' onclick="([^"]+)"',button)
if action[1] != "this.querySelector('output').value++":
    raise ValueError("unexpected source action")
markup = button.replace(action[0],"")
shell = (dest/"index.html").read_text().split("<body>")[0]
component = """<body>
<quantity-control>""" + markup + """</quantity-control>
<script>
customElements.define('quantity-control', class extends HTMLElement {
  connectedCallback() {
    this.querySelector('button').onclick = () => {
      const value = this.querySelector('output');
      value.value = String(Number(value.value) + 1);
    };
  }
});
</script>
</body></html>"""
(dest/"index.html").write_text(shell+style+component)
shutil.copy2(src/"plus.svg",dest/"plus.svg")
print(json.dumps(dict(ok=True,mapping={"count":["index.html","plus.svg"]})))
