"""Local frontend for watching the offline Playwright scraper demo.

Run: python scraper/offline_demo_app.py
Open: http://127.0.0.1:8765
"""

import math
import re
import subprocess
import sys
import threading
from pathlib import Path

from flask import Flask, jsonify, render_template_string, request, send_file


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_ROOT = (ROOT / "output").resolve()
app = Flask(__name__)
lock = threading.Lock()
run = {"status": "idle", "logs": [], "completed": 0, "discovered": 0, "csv": None}

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Offline scraper demo</title>
<style>
body{font:16px system-ui,sans-serif;background:#f5f7fb;color:#182232;margin:0;padding:32px}
main{max-width:850px;margin:auto}h1{margin-bottom:6px}.note{color:#526072}
form,.panel{background:white;border:1px solid #dce3ed;border-radius:12px;padding:22px;margin:20px 0}
.fields{display:grid;grid-template-columns:2fr 1fr 1fr;gap:14px}label{display:block;font-weight:600}
input,select{box-sizing:border-box;display:block;width:100%;margin-top:7px;padding:10px;border:1px solid #b9c5d4;border-radius:7px;font:inherit}
.options{margin:18px 0}.options input{display:inline;width:auto;margin:0 8px 0 0}
button,.download{display:inline-block;background:#0a66c2;color:white;border:0;border-radius:7px;padding:11px 18px;font:inherit;text-decoration:none;cursor:pointer}
button:disabled{opacity:.55;cursor:default}progress{width:100%;height:22px}
pre{height:250px;overflow:auto;background:#101827;color:#d7e5f6;padding:16px;border-radius:8px;white-space:pre-wrap}
@media(max-width:650px){.fields{grid-template-columns:1fr}body{padding:16px}}
</style></head><body><main>
<h1>Offline LinkedIn scraper demo</h1>
<p class="note">150 synthetic search results. Playwright opens a visible browser and visits up to 50 mock profiles. All external requests are blocked.</p>
<form id="start-form"><div class="fields">
<label>Technical role<input name="role" value="Data Analyst" required maxlength="100"></label>
<label>Location<select name="location"><option>Mangaluru</option><option>Udupi</option><option>Both</option></select></label>
<label>Minimum years<input name="experience" type="number" min="0" max="50" step="0.5" value="2" required></label>
</div><div class="options"><label><input name="full_pace" type="checkbox">Use full waits (roughly 15+ minutes)</label>
<p class="note">Unchecked: the same scraper flow with shortened waits, so you can watch it finish sooner.</p></div>
<button id="start" type="submit">Start visible offline run</button></form>
<section class="panel"><h2>Live progress</h2><p id="status">Ready</p>
<progress id="bar" max="50" value="0"></progress><p id="counts">0 of 50 profiles visited</p>
<pre id="log">Waiting to start…</pre><p><a id="download" class="download" href="/download" hidden>Download all candidates CSV</a></p></section>
</main><script>
const form=document.getElementById('start-form'),start=document.getElementById('start');
const status=document.getElementById('status'),bar=document.getElementById('bar');
const counts=document.getElementById('counts'),log=document.getElementById('log');
const download=document.getElementById('download');
form.addEventListener('submit',async e=>{
  e.preventDefault(); start.disabled=true; download.hidden=true;
  const data=new FormData(form);
  const response=await fetch('/start',{method:'POST',body:JSON.stringify({
    role:data.get('role'),location:data.get('location'),
    experience:Number(data.get('experience')),full_pace:data.has('full_pace')
  }),headers:{'Content-Type':'application/json'}});
  const result=await response.json();
  if(!response.ok){status.textContent=result.error||'Could not start';start.disabled=false;}
});
async function refresh(){
  try{
    const r=await fetch('/status');const s=await r.json();
    status.textContent=s.status==='running'?'Scraping mock profiles…':
      s.status==='done'?'Finished — CSV is ready':
      s.status==='failed'?'Run failed; see log':'Ready';
    bar.value=s.completed;counts.textContent=`${s.completed} of 50 profiles visited; ${s.discovered} search results found`;
    log.textContent=s.logs.join('\\n')||'Waiting to start…';
    log.scrollTop=log.scrollHeight;
    download.hidden=!(s.status==='done'&&s.csv);
    start.disabled=s.status==='running';
  }catch(error){status.textContent='Could not read local demo status';}
}
setInterval(refresh,700);refresh();
</script></body></html>"""


def read_run(process):
    for line in process.stdout:
        line = line.rstrip()
        if not line:
            continue
        with lock:
            run["logs"].append(line)
            match = re.search(r"Page \d+: \d+ results \((\d+) unique total\)", line)
            if match:
                run["discovered"] = max(run["discovered"], int(match.group(1)))
            match = re.match(r"\[(\d+)/\d+\]", line)
            if match:
                run["completed"] = int(match.group(1))
            if line.startswith("CSV: "):
                path = Path(line[5:]).resolve()
                if path.is_relative_to(OUTPUT_ROOT) and path.is_file():
                    run["csv"] = str(path)
    code = process.wait()
    with lock:
        run["status"] = "done" if code == 0 and run["csv"] else "failed"
        if code != 0:
            run["logs"].append(f"Demo exited with code {code}.")


@app.get("/")
def index():
    return render_template_string(PAGE)


@app.post("/start")
def start_run():
    data = request.get_json(silent=True) or {}
    role = data.get("role")
    location = data.get("location")
    experience = data.get("experience")
    if not isinstance(role, str) or not role.strip() or len(role) > 100:
        return jsonify(error="Enter a role of 1–100 characters."), 400
    if location not in {"Mangaluru", "Udupi", "Both"}:
        return jsonify(error="Choose a valid location."), 400
    if isinstance(experience, bool) or not isinstance(experience, (int, float)) or not math.isfinite(experience) or not 0 <= experience <= 50:
        return jsonify(error="Enter experience between 0 and 50 years."), 400
    command = [
        sys.executable, "-u", str(ROOT / "scraper" / "offline_scraper_demo.py"),
        "--role", role.strip(), "--location", location,
        "--experience", str(experience), "--visible",
    ]
    if data.get("full_pace") is True:
        command.append("--full-pace")
    with lock:
        if run["status"] == "running":
            return jsonify(error="A demo run is already active."), 409
        try:
            process = subprocess.Popen(
                command, cwd=ROOT, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                errors="replace", bufsize=1,
            )
        except OSError as error:
            return jsonify(error=f"Could not launch demo: {error}"), 500
        run.update(status="running", logs=[], completed=0, discovered=0, csv=None)
    threading.Thread(target=read_run, args=(process,), daemon=True).start()
    return jsonify(started=True)


@app.get("/status")
def status():
    with lock:
        return jsonify(dict(run))


@app.get("/download")
def download():
    with lock:
        path = run["csv"] if run["status"] == "done" else None
    if not path:
        return jsonify(error="No finished CSV is available yet."), 404
    return send_file(path, as_attachment=True, download_name=Path(path).name)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8765, debug=False, use_reloader=False)
