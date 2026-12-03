"""Local review app. Nothing writes to the CRM until a reviewer clicks Approve."""
from __future__ import annotations

import json
from datetime import date

from flask import Flask, flash, redirect, render_template_string, request, url_for

from .applier import apply
from .store import Store

KIND_HELP = {
    "CHOW": "Change of ownership with open AR: create new account under Bellhaven, link old via chow_current_account",
    "CHOW_LINK": "Facility sold to another operator; old billing account linked to the new owner's account",
    "REPARENT": "Move account under the Bellhaven parent (SOP checked: direct re-parent allowed)",
    "TRANSFER": "Facility sold to another operator; re-parent and retire the newer duplicate",
    "DUPLICATE": "Same facility recorded twice: retire the losing copy",
    "CREATE": "Location on website with no CRM account",
    "STALE": "Under Bellhaven in CRM but not on the website",
    "RENAME": "Name differs from website", "ADDRESS": "Address differs from website",
    "CARE_TYPE": "Care type differs from website offerings", "REACTIVATE": "Inactive account still listed on website",
}

PAGE = """
<!doctype html><html><head><meta charset="utf-8"><title>Bellhaven CRM sync · review</title>
<style>
 body{font:14px/1.45 -apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f5f5f2;color:#222}
 header{background:#2E5D50;color:#fff;padding:14px 24px;display:flex;gap:24px;align-items:center;flex-wrap:wrap}
 header a{color:#fff;text-decoration:none;opacity:.85} header a.on{opacity:1;font-weight:600;border-bottom:2px solid #C9A227}
 main{max-width:1100px;margin:0 auto;padding:20px}
 .card{background:#fff;border:1px solid #ddd;border-radius:6px;padding:14px 18px;margin:12px 0}
 .kind{display:inline-block;font-size:11px;font-weight:700;padding:2px 8px;border-radius:3px;background:#e8e3d3;color:#5b4a12;margin-right:6px}
 .kind.CHOW,.kind.CHOW_LINK{background:#fde2e1;color:#8a1c17} .kind.CREATE{background:#dff3e4;color:#1d5e2f}
 .kind.DUPLICATE,.kind.STALE{background:#eee;color:#444} .kind.REPARENT,.kind.TRANSFER{background:#dde9f7;color:#1d4677}
 .conf{font-size:11px;color:#777} .conf.low,.conf.medium{color:#a15c00}
 h3{margin:6px 0 8px;font-size:16px} table{border-collapse:collapse;width:100%;margin:8px 0}
 td,th{border-bottom:1px solid #eee;padding:4px 8px;text-align:left;vertical-align:top;font-size:13px}
 th{color:#666;font-weight:600} .old{color:#a33;text-decoration:line-through} .new{color:#176a2e;font-weight:600}
 .sop{background:#fff7e0;border-left:4px solid #C9A227;padding:8px 12px;margin:8px 0;font-size:13px}
 .ev li{margin:2px 0;font-size:12.5px;color:#444} details summary{cursor:pointer;color:#2E5D50}
 .actions{display:flex;gap:8px;align-items:center;margin-top:10px;flex-wrap:wrap}
 button{border:0;border-radius:4px;padding:7px 14px;cursor:pointer;font-weight:600}
 .ok{background:#2E5D50;color:#fff} .no{background:#e6e1d6} input[type=text]{padding:6px;border:1px solid #ccc;border-radius:4px;width:260px}
 .flash{padding:10px 14px;border-radius:5px;margin:10px 0;background:#e7f4ea} .flash.err{background:#fde2e1}
 .muted{color:#777;font-size:12px} .pill{font-size:12px;background:#eee;border-radius:10px;padding:2px 8px;margin-right:6px}
 pre{white-space:pre-wrap;font-size:12px;background:#f7f7f7;padding:8px;border-radius:4px}
</style></head><body>
<header><b>Bellhaven CRM sync</b>
 <a href="{{url_for('queue')}}" class="{{'on' if tab=='queue'}}">Review queue ({{counts.get('pending',0)}})</a>
 <a href="{{url_for('history')}}" class="{{'on' if tab=='history'}}">Decisions</a>
 <a href="{{url_for('matches')}}" class="{{'on' if tab=='matches'}}">Match report</a>
 <span style="margin-left:auto" class="muted" >{% if run %}last run #{{run['id']}} {{run['finished_at']}}{% endif %}</span>
 <form method="post" action="{{url_for('run_now')}}" style="margin:0"><button class="no">Run pipeline now</button></form>
</header><main>
{% with msgs = get_flashed_messages(with_categories=true) %}{% for c,m in msgs %}<div class="flash {{c}}">{{m}}</div>{% endfor %}{% endwith %}
{{ body|safe }}
</main></body></html>
"""

CARD = """
{% for p, row in items %}
<div class="card" id="{{row['key']}}">
 <span class="kind {{p.kind}}">{{p.kind}}</span><span class="conf {{p.confidence}}">confidence: {{p.confidence}}</span>
 {% if row['status']!='pending' %}<span class="pill">{{row['status']}}</span>{% endif %}
 <h3>{{p.title}}</h3>
 <div class="muted">{{help.get(p.kind,'')}} · key {{row['key']}}</div>
 {% if p.sop %}<div class="sop"><b>CHOW SOP check</b> · lifetime_revenue ${{'{:,.0f}'.format(p.sop.lifetime_revenue)}} · outstanding_ar ${{'{:,.0f}'.format(p.sop.outstanding_ar)}} → <b>{{p.sop.outcome}}</b><br>{{p.sop.rule}}</div>{% endif %}
 <table><tr><th>Step</th><th>Account</th><th>Field</th><th>Current</th><th>Proposed</th></tr>
 {% for a in p.actions %}
   {% set fields = a.fields %}
   {% for f, v in fields.items() %}
   <tr><td>{{ 'CREATE' if a.op=='create' else 'UPDATE' }}</td>
       <td>{% if a.op=='create' %}<i>new account</i>{% else %}<a href="{{crm}}/{{a.account_id}}" target="_blank">{{a.account_id}}</a>{% endif %}</td>
       <td>{{f}}</td>
       <td class="old">{{ (p.before.get(a.account_id, {}) or {}).get(f, '') if a.op!='create' else '' }}</td>
       <td class="new">{{ '← id of new account' if v=='$new' else v }}</td></tr>
   {% endfor %}
   {% if a.note_append %}<tr><td></td><td>{{a.account_id}}</td><td>note (append)</td><td></td><td class="muted">{{a.note_append}}</td></tr>{% endif %}
 {% endfor %}</table>
 <details {{'open' if open_ev}}><summary>Evidence ({{p.evidence|length}})</summary><ul class="ev">{% for e in p.evidence %}<li>{{e}}</li>{% endfor %}</ul></details>
 {% if row['status']=='pending' %}
 <form method="post" action="{{url_for('decide', key=row['key'])}}" class="actions">
   <input type="text" name="comment" placeholder="comment (optional, required to reject)">
   <button class="ok" name="decision" value="approve">Approve &amp; write to CRM</button>
   <button class="no" name="decision" value="reject">Reject</button>
 </form>
 {% else %}
 <div class="muted">decided by {{row['decided_by']}} at {{row['decided_at']}} {% if row['comment'] %}· “{{row['comment']}}”{% endif %}</div>
 {% if row['result'] %}<pre>{{row['result']}}</pre>{% endif %}
 {% if row['status'] in ('failed',) %}<form method="post" action="{{url_for('decide', key=row['key'])}}"><button class="ok" name="decision" value="approve">Retry</button></form>{% endif %}
 {% endif %}
</div>
{% else %}<p class="muted">Nothing here.</p>{% endfor %}
"""

MATCHES = """
{% if not run %}<p>No successful run yet.</p>{% else %}
<p>Run #{{run['id']}} · {% for k,v in stats.items() if k not in ('scrape','queue','parent_id') %}<span class="pill">{{k}}: {{v}}</span>{% endfor %}</p>
<p class="muted">Scrape: {{stats.scrape}} · Queue: {{stats.queue}}</p>
<table><tr><th>Classification</th><th>Location / account</th><th>CRM account</th><th>Fixes</th></tr>
{% for m in matches %}<tr><td><span class="kind">{{m.classification}}</span></td><td>{{m.name}}<div class="muted">{{m.city}}, {{m.state}}</div></td>
<td>{% if m.account_id %}<a href="{{crm}}/{{m.account_id}}" target="_blank">{{m.account_id}}</a>{% endif %}</td>
<td>{{ (m.fixes or [])|join(', ') }}<details><summary class="muted">evidence</summary><ul class="ev">{% for e in m.evidence %}<li>{{e}}</li>{% endfor %}</ul></details></td></tr>{% endfor %}
</table>{% endif %}
"""


class Obj(dict):
    def __getattr__(self, k):
        if k.startswith("__"):
            raise AttributeError(k)
        return self.get(k)


def _obj(x):
    if isinstance(x, dict):
        return Obj({k: _obj(v) for k, v in x.items()})
    if isinstance(x, list):
        return [_obj(v) for v in x]
    return x


def create_app(store: Store, crm, cfg, fetch=None) -> Flask:
    app = Flask(__name__)
    app.secret_key = "local-review-only"
    crm_browser = f"{cfg.site_url.rstrip('/')}/crm/{cfg.token}/accounts"

    def page(tab, body):
        return render_template_string(PAGE, tab=tab, body=body, counts=store.counts(), run=store.last_run())

    def cards(rows, open_ev=False):
        items = [(_obj(json.loads(r["payload"])), r) for r in rows]
        return render_template_string(CARD, items=items, help=KIND_HELP, crm=crm_browser, open_ev=open_ev)

    @app.get("/")
    def queue():
        return page("queue", cards(store.list(("pending",))))

    @app.get("/history")
    def history():
        return page("history", cards(store.list(("applied", "rejected", "failed", "stale", "approved", "superseded"))))

    @app.get("/matches")
    def matches():
        run = store.last_run()
        stats = _obj(json.loads(run["stats"])) if run else {}
        ms = _obj(json.loads(run["matches"])) if run else []
        return page("matches", render_template_string(MATCHES, run=run, stats=stats, matches=ms, crm=crm_browser))

    @app.post("/p/<key>")
    def decide(key):
        row = store.get(key)
        if row is None:
            flash("Unknown proposal", "err")
            return redirect(url_for("queue"))
        decision = request.form.get("decision")
        comment = request.form.get("comment", "").strip()
        reviewer = request.form.get("reviewer") or "reviewer"
        if decision == "reject":
            if not comment:
                flash("Please give a reason when rejecting.", "err")
                return redirect(url_for("queue") + f"#{key}")
            store.decide(key, "rejected", reviewer, comment)
            flash(f"Rejected: {row['title']}")
            return redirect(url_for("queue"))
        if row["status"] not in ("pending", "failed"):
            flash("Already decided.", "err")
            return redirect(url_for("history"))
        store.decide(key, "approved", reviewer, comment)
        res = apply(store, crm, key, date.today().isoformat())
        if res["ok"]:
            flash(f"Applied to CRM: {row['title']} · " + " | ".join(res.get("log", [])[-3:]))
        else:
            flash(f"NOT applied ({store.get(key)['status']}): {res.get('error')}", "err")
        return redirect(url_for("queue"))

    @app.post("/run")
    def run_now():
        from .pipeline import run
        from .scraper import http_fetcher
        try:
            stats = run(store, crm, fetch or http_fetcher(), cfg.site_url, cfg.parent_name, cfg.parent_id,
                        cfg.min_locations)
            flash(f"Run complete. Queue: {stats['queue']}")
        except Exception as e:
            flash(f"Run failed: {e}", "err")
        return redirect(url_for("queue"))

    return app
