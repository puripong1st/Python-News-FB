"""
web/app.py — FastAPI + HTMX dashboard
"""
import json
import time
from pathlib import Path
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

from config.settings import load_config, save_config
from data.store import init_db, get_stats, get_recent_posts, get_last_health
from scraper.scheduler import start_scheduler, stop_scheduler, run_now, get_status

app = FastAPI(title="FB News Scraper", docs_url="/api/docs")

# ── Startup / Shutdown ────────────────────────────────────────────────────────
@app.on_event("startup")
async def startup():
    init_db()
    start_scheduler()
    logger.info("App started")

@app.on_event("shutdown")
async def shutdown():
    stop_scheduler()


# ── HTML helpers ──────────────────────────────────────────────────────────────
def _ts(ts: float) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M")


def _base_page(body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="th">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>FB News Scraper</title>
<script src="https://unpkg.com/htmx.org@1.9.12"></script>
<script src="https://cdn.plot.ly/plotly-2.32.0.min.js"></script>
<style>
  :root{{
    --bg:#0a0e1a;--card:#111827;--border:#1f2d45;--accent:#1877F2;
    --accent2:#00c9a7;--text:#e8edf5;--muted:#6b7a99;--danger:#ef4444;--ok:#22c55e;
  }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:var(--bg);color:var(--text);font-family:'Sarabun',sans-serif;font-size:15px;}}
  a{{color:var(--accent);text-decoration:none;}}
  .nav{{background:var(--card);border-bottom:1px solid var(--border);padding:14px 28px;
        display:flex;align-items:center;gap:24px;}}
  .nav .logo{{font-size:18px;font-weight:700;color:var(--accent);letter-spacing:.5px;}}
  .nav a{{color:var(--muted);font-size:13px;transition:.2s;}}
  .nav a:hover{{color:var(--text);}}
  .wrap{{max-width:1280px;margin:0 auto;padding:28px 20px;}}
  .grid{{display:grid;gap:16px;}}
  .grid-4{{grid-template-columns:repeat(4,1fr);}}
  .grid-2{{grid-template-columns:repeat(2,1fr);}}
  @media(max-width:900px){{.grid-4{{grid-template-columns:repeat(2,1fr);}} .grid-2{{grid-template-columns:1fr;}}}}
  .card{{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:20px;}}
  .card h3{{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.8px;margin-bottom:10px;}}
  .card .big{{font-size:36px;font-weight:700;}}
  .card .sub{{font-size:12px;color:var(--muted);margin-top:4px;}}
  .section-title{{font-size:16px;font-weight:600;margin:28px 0 14px;border-left:3px solid var(--accent);
                  padding-left:12px;}}
  .badge{{display:inline-block;padding:2px 8px;border-radius:20px;font-size:11px;font-weight:600;
          background:#1877F220;color:var(--accent);margin:2px;}}
  .badge.ok{{background:#22c55e20;color:var(--ok);}}
  .badge.err{{background:#ef444420;color:var(--danger);}}
  table{{width:100%;border-collapse:collapse;font-size:13px;}}
  th{{text-align:left;padding:10px 12px;background:#0d1526;color:var(--muted);
      font-size:11px;text-transform:uppercase;letter-spacing:.6px;border-bottom:1px solid var(--border);}}
  td{{padding:10px 12px;border-bottom:1px solid var(--border);vertical-align:top;}}
  tr:hover td{{background:#ffffff06;}}
  .post-text{{max-width:480px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--muted);font-size:12px;}}
  .btn{{display:inline-block;padding:9px 18px;border-radius:8px;border:none;cursor:pointer;
        font-size:13px;font-weight:600;transition:.2s;}}
  .btn-primary{{background:var(--accent);color:#fff;}}
  .btn-primary:hover{{background:#1565c0;}}
  .btn-success{{background:var(--accent2);color:#000;}}
  .btn-danger{{background:var(--danger);color:#fff;}}
  .btn-sm{{padding:5px 12px;font-size:12px;}}
  input,textarea,select{{background:#0d1526;border:1px solid var(--border);color:var(--text);
    padding:9px 12px;border-radius:8px;width:100%;font-size:13px;outline:none;}}
  input:focus,textarea:focus{{border-color:var(--accent);}}
  label{{font-size:12px;color:var(--muted);display:block;margin-bottom:5px;}}
  .form-row{{margin-bottom:16px;}}
  .tag-list{{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px;}}
  .htmx-indicator{{display:none;}}
  .htmx-request .htmx-indicator{{display:inline;}}
  .pulse{{animation:pulse 1.5s infinite;}}
  @keyframes pulse{{0%,100%{{opacity:1}}50%{{opacity:.4}}}}
  #toast{{position:fixed;bottom:24px;right:24px;background:var(--ok);color:#000;
          padding:12px 20px;border-radius:10px;font-weight:600;font-size:13px;
          display:none;z-index:9999;}}
</style>
<link rel="preconnect" href="https://fonts.googleapis.com"/>
<link href="https://fonts.googleapis.com/css2?family=Sarabun:wght@300;400;600;700&display=swap" rel="stylesheet"/>
</head>
<body>
<nav class="nav">
  <span class="logo">📰 FB News Scraper</span>
  <a href="/">📊 Dashboard</a>
  <a href="/posts">📋 โพสทั้งหมด</a>
  <a href="/config-ui">⚙️ ตั้งค่า</a>
  <a href="/api/docs">🔌 API</a>
</nav>
<div class="wrap">{body}</div>
<div id="toast"></div>
<script>
function showToast(msg, ok=true){{
  const t=document.getElementById('toast');
  t.textContent=msg; t.style.background=ok?'#22c55e':'#ef4444';
  t.style.display='block'; setTimeout(()=>t.style.display='none',3000);
}}
document.body.addEventListener('htmx:afterRequest', e=>{{
  // ป้องกันไม่ให้ Toast แจ้งเตือนเวลาโหลด Log ตลอดเวลา
  if(e.detail.elt.getAttribute('hx-get') === '/partials/logs') return; 
  if(e.detail.successful) showToast('✓ บันทึกสำเร็จ');
  else showToast('✗ เกิดข้อผิดพลาด', false);
}});
// เลื่อนหน้าจอ Log ลงบรรทัดล่างสุดอัตโนมัติ
document.body.addEventListener('htmx:afterSettle', e => {{
  if(e.detail.target.id === 'log-view') {{
    const view = document.getElementById('log-view');
    view.scrollTop = view.scrollHeight;
  }}
}});
</script>
</body></html>"""


# ── Dashboard ─────────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def dashboard():
    stats  = get_stats()
    health = get_last_health()
    cfg    = load_config()
    h_cls  = "ok" if health.get("status") == "ok" else "err"
    h_lbl  = "🟢 ปกติ" if health.get("status") == "ok" else "🔴 มีปัญหา"

    kw_data = stats["keywords"]
    kw_labels = [k["keyword"] for k in kw_data[:15]]
    kw_counts = [k["count"] for k in kw_data[:15]]

    chart_js = f"""
    <div id="kw-chart" style="height:300px"></div>
    <script>
    Plotly.newPlot('kw-chart',[{{
      type:'bar', orientation:'h',
      x:{kw_counts[::-1]}, y:{kw_labels[::-1]},
      marker:{{color:'#1877F2',opacity:0.85}},
      text:{kw_counts[::-1]}, textposition:'outside'
    }}],{{
      paper_bgcolor:'transparent', plot_bgcolor:'transparent',
      margin:{{l:150,r:40,t:10,b:30}},
      xaxis:{{color:'#6b7a99',gridcolor:'#1f2d45'}},
      yaxis:{{color:'#e8edf5'}},
      font:{{color:'#e8edf5',family:'Sarabun'}}
    }},{{responsive:true,displayModeBar:false}});
    </script>"""

    pages_html = "".join(f'<span class="badge">{p.split("/")[-1]}</span>' for p in cfg["pages"])
    kw_html    = "".join(f'<span class="badge">{k}</span>' for k in cfg["keywords"])

    body = f"""
    <div class="grid grid-4" style="margin-bottom:20px">
      <div class="card"><h3>โพสทั้งหมด</h3><div class="big">{stats['total']}</div><div class="sub">ที่พบตรงกับ keyword</div></div>
      <div class="card"><h3>ส่งแล้ว</h3><div class="big" style="color:var(--ok)">{stats['sent']}</div><div class="sub">ผ่าน Telegram / Discord</div></div>
      <div class="card"><h3>รอส่ง</h3><div class="big" style="color:#f59e0b">{stats['total']-stats['sent']}</div><div class="sub">ยังไม่ได้ส่ง webhook</div></div>
      <div class="card"><h3>สถานะระบบ</h3>
        <div class="big"><span class="badge {h_cls}">{h_lbl}</span></div>
        <div class="sub">{_ts(health.get('ts',0))}</div>
      </div>
    </div>

    <div id="status-card" class="card" style="margin-bottom:20px; border:1px solid var(--accent); background:linear-gradient(135deg, #111827 0%, #0d1526 100%);"
         hx-get="/partials/scraper-status" hx-trigger="load, every 2s" hx-swap="innerHTML">
      <p style="color:var(--muted); padding:20px; text-align:center;">กำลังโหลดสถานะ...</p>
    </div>

    <div class="grid grid-2">
      <div class="card">
        <h3>ความถี่ Keyword</h3>
        {chart_js if kw_data else '<p style="color:var(--muted);padding:40px 0;text-align:center">ยังไม่มีข้อมูล</p>'}
      </div>
      <div class="card">
        <h3>เพจที่ติดตาม</h3>
        <div class="tag-list">{pages_html}</div>
        <h3 style="margin-top:18px">Keywords ที่ใช้</h3>
        <div class="tag-list">{kw_html}</div>
        <div style="margin-top:20px;display:flex;gap:10px">
          <button class="btn btn-primary"
            hx-post="/api/run-now" hx-swap="none"
            onclick="document.getElementById('cmd-box').style.display='block'; this.textContent='กำลังรัน...';this.disabled=true;setTimeout(()=>{{this.textContent='▶ รันทันที';this.disabled=false}},8000)">
            ▶ รันทันที
          </button>
          <a href="/config-ui" class="btn btn-success">⚙️ แก้ไข Config</a>
        </div>
      </div>
    </div>

    <div id="cmd-box" class="card" style="display:none; margin-top:20px; background:#050505; border:1px solid #333;">
      <div style="display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid #333; padding-bottom:10px; margin-bottom:10px;">
        <h3 style="margin:0; color:#00c9a7; font-family:monospace; letter-spacing:1px;">>_ Terminal</h3>
        <button onclick="document.getElementById('cmd-box').style.display='none'" style="background:transparent; border:none; color:var(--danger); cursor:pointer; font-weight:bold; font-size:12px;">✖ ปิด</button>
      </div>
      <div id="log-view" style="height:350px; overflow-y:auto; font-family:monospace; font-size:12px; color:#e8edf5; line-height:1.5;"
           hx-get="/partials/logs" hx-trigger="every 1.5s" hx-swap="innerHTML">
        กำลังโหลด Log...
      </div>
    </div>

    <div class="section-title">โพสล่าสุด</div>
    <div class="card" style="overflow-x:auto">
      <div hx-get="/partials/posts-table" hx-trigger="load" hx-swap="innerHTML">
        <p style="color:var(--muted);padding:20px">กำลังโหลด...</p>
      </div>
    </div>"""

    return _base_page(body)


# ── Posts page ────────────────────────────────────────────────────────────────
@app.get("/posts", response_class=HTMLResponse)
async def posts_page():
    body = """
    <div class="section-title">โพสทั้งหมดที่พบ</div>
    <div class="card" style="overflow-x:auto">
      <div hx-get="/partials/posts-table?limit=200" hx-trigger="load" hx-swap="innerHTML">
        <p style="color:var(--muted);padding:20px">กำลังโหลด...</p>
      </div>
    </div>"""
    return _base_page(body)


@app.get("/partials/posts-table", response_class=HTMLResponse)
async def posts_table(limit: int = 50):
    posts = get_recent_posts(limit)
    if not posts:
        return "<p style='color:var(--muted);padding:20px;text-align:center'>ยังไม่มีโพส</p>"

    rows = ""
    for p in posts:
        kws = " ".join(f'<span class="badge">{k}</span>' for k in json.loads(p.get("matched_keywords","[]")))
        sent_badge = '<span class="badge ok">✓ ส่งแล้ว</span>' if p.get("sent") else '<span class="badge err">รอ</span>'
        link = p.get("post_url","")
        rows += f"""<tr>
          <td style="font-size:11px;color:var(--muted)">{_ts(p.get('found_at',0))}</td>
          <td style="font-size:12px">{p['page_url'].split('/')[-1]}</td>
          <td>{kws}</td>
          <td class="post-text">{p.get('text','')[:120]}</td>
          <td>{sent_badge}</td>
          <td><a href="{link}" target="_blank" style="font-size:11px">🔗 เปิด</a></td>
        </tr>"""

    return f"""<table>
      <thead><tr>
        <th>เวลา</th><th>เพจ</th><th>Keywords</th><th>ข้อความ</th><th>สถานะ</th><th>ลิ้งก์</th>
      </tr></thead>
      <tbody>{rows}</tbody>
    </table>"""


# ── Config UI ─────────────────────────────────────────────────────────────────
@app.get("/config-ui", response_class=HTMLResponse)
async def config_ui():
    cfg = load_config()
    pages_val  = "\n".join(cfg["pages"])
    kw_val     = "\n".join(cfg["keywords"])
    tg_token   = cfg["webhook"]["telegram_bot_token"]
    tg_chat    = cfg["webhook"]["telegram_chat_id"]
    dc_url     = cfg["webhook"]["discord_webhook_url"]
    fb_email   = cfg["facebook"]["email"]

    body = f"""
    <div class="section-title">⚙️ ตั้งค่าระบบ</div>
    <form hx-post="/api/config" hx-swap="none">
    <div class="grid grid-2">

      <div class="card">
        <h3>🌐 เพจ Facebook</h3>
        <div class="form-row" style="margin-top:12px">
          <label>URL เพจ (1 บรรทัด / 1 เพจ)</label>
          <textarea name="pages" rows="6" style="font-size:12px">{pages_val}</textarea>
        </div>
        <div class="form-row">
          <label>จำนวนหน้าที่ scroll</label>
          <input type="number" name="scroll_pages" value="{cfg['scroll_pages']}" min="1" max="30"/>
        </div>
        <div class="form-row">
          <label>Delay ต่ำสุด (วินาที)</label>
          <input type="number" name="delay_min" value="{cfg['scroll_delay_min']}" step="0.5"/>
        </div>
        <div class="form-row">
          <label>Delay สูงสุด (วินาที)</label>
          <input type="number" name="delay_max" value="{cfg['scroll_delay_max']}" step="0.5"/>
        </div>
        <div class="form-row">
          <label>อายุโพสสูงสุด (ชั่วโมง)</label>
          <input type="number" name="age_limit_hours" value="{cfg['post_age_limit_hours']}" min="1"/>
        </div>
        <div class="form-row">
          <label>เช็คทุกกี่นาที</label>
          <input type="number" name="check_interval" value="{cfg['check_interval_minutes']}" min="5"/>
        </div>
        <div class="form-row">
          <label>เพจพร้อมกัน (concurrent)</label>
          <input type="number" name="concurrent_pages" value="{cfg['concurrent_pages']}" min="1" max="10"/>
        </div>
      </div>

      <div>
        <div class="card" style="margin-bottom:16px">
          <h3>🔑 Keywords</h3>
          <div class="form-row" style="margin-top:12px">
            <label>คำค้นหา (1 บรรทัด / 1 คำ รองรับ #แฮชแท็ก)</label>
            <textarea name="keywords" rows="10" style="font-size:13px">{kw_val}</textarea>
          </div>
        </div>

        <div class="card" style="margin-bottom:16px">
          <h3>📱 Webhook</h3>
          <div class="form-row" style="margin-top:12px">
            <label>Telegram Bot Token</label>
            <input type="password" name="tg_token" value="{tg_token}" placeholder="1234567890:AAxxxxxx"/>
          </div>
          <div class="form-row">
            <label>Telegram Chat ID</label>
            <input name="tg_chat" value="{tg_chat}" placeholder="-100xxxxxxxxx"/>
          </div>
          <div class="form-row">
            <label>Discord Webhook URL</label>
            <input name="dc_url" value="{dc_url}" placeholder="https://discord.com/api/webhooks/..."/>
          </div>
        </div>

        <div class="card">
          <h3>🔐 Facebook Account</h3>
          <div class="form-row" style="margin-top:12px">
            <label>Email / เบอร์โทร</label>
            <input name="fb_email" value="{fb_email}" placeholder="your@email.com"/>
          </div>
          <div class="form-row">
            <label>Password</label>
            <input type="password" name="fb_password" placeholder="เว้นว่างไว้ถ้าไม่ต้องการเปลี่ยน"/>
          </div>
        </div>
      </div>

    </div>
    <div style="margin-top:20px;display:flex;gap:12px">
      <button type="submit" class="btn btn-primary">💾 บันทึก Config</button>
      <button type="button" class="btn btn-success"
        hx-post="/api/run-now" hx-swap="none">▶ ทดสอบรันทันที</button>
    </div>
    </form>"""

    return _base_page(body)


# ── API endpoints ─────────────────────────────────────────────────────────────
@app.post("/api/config")
async def update_config(
    pages: str             = Form(...),
    keywords: str          = Form(...),
    scroll_pages: int      = Form(10),
    delay_min: float       = Form(2.5),
    delay_max: float       = Form(6.0),
    age_limit_hours: int   = Form(24),
    check_interval: int    = Form(30),
    concurrent_pages: int  = Form(3),
    tg_token: str          = Form(""),
    tg_chat: str           = Form(""),
    dc_url: str            = Form(""),
    fb_email: str          = Form(""),
    fb_password: str       = Form(""),
):
    cfg = load_config()
    cfg["pages"]                   = [p.strip() for p in pages.splitlines() if p.strip()]
    cfg["keywords"]                = [k.strip() for k in keywords.splitlines() if k.strip()]
    cfg["scroll_pages"]            = scroll_pages
    cfg["scroll_delay_min"]        = delay_min
    cfg["scroll_delay_max"]        = delay_max
    cfg["post_age_limit_hours"]    = age_limit_hours
    cfg["check_interval_minutes"]  = check_interval
    cfg["concurrent_pages"]        = concurrent_pages
    cfg["webhook"]["telegram_bot_token"] = tg_token
    cfg["webhook"]["telegram_chat_id"]   = tg_chat
    cfg["webhook"]["discord_webhook_url"]= dc_url
    cfg["facebook"]["email"]       = fb_email
    if fb_password:
        cfg["facebook"]["password"] = fb_password
    save_config(cfg)

    # Restart scheduler with new interval
    stop_scheduler()
    start_scheduler()
    return JSONResponse({"status": "ok"})


@app.post("/api/run-now")
async def api_run_now():
    result = await run_now()
    return JSONResponse(result)


@app.get("/api/stats")
async def api_stats():
    return JSONResponse(get_stats())


@app.get("/api/health")
async def api_health():
    h = get_last_health()
    return JSONResponse({**h, "ts_human": _ts(h.get("ts", 0))})

@app.get("/partials/logs", response_class=HTMLResponse)
async def get_logs():
    log_path = Path("logs/app.log")
    if not log_path.exists():
        return "<div style='color:var(--muted);'>กำลังรอการสร้างไฟล์ Log...</div>"
    try:
        with open(log_path, "r", encoding="utf-8") as f:
            lines = f.readlines()[-50:]

        html_lines = []
        for line in lines:
            line_html = line.strip()
            if "SUCCESS" in line:
                line_html = f"<span style='color:var(--ok)'>{line_html}</span>"
            elif "ERROR" in line:
                line_html = f"<span style='color:var(--danger)'>{line_html}</span>"
            elif "WARNING" in line:
                line_html = f"<span style='color:#f59e0b'>{line_html}</span>"
            elif "DEBUG" in line:
                line_html = f"<span style='color:var(--muted)'>{line_html}</span>"

            html_lines.append(f"<div>{line_html}</div>")

        return "".join(html_lines)
    except Exception as e:
        return f"<div style='color:var(--danger);'>ไม่สามารถอ่าน Log ได้: {e}</div>"


@app.get("/partials/scraper-status", response_class=HTMLResponse)
async def scraper_status():
    """แสดงสถานะการรันและนับเวลาถอยหลัง"""
    status = get_status()
    cfg = load_config()
    interval_min = cfg.get("check_interval_minutes", 30)

    now = time.time()
    next_run_at = status.get("next_run_at", 0)
    countdown_sec = max(0, int(next_run_at - now)) if next_run_at else 0
    countdown_min = countdown_sec // 60
    countdown_sec_remain = countdown_sec % 60

    running = status.get("running", False)
    pages_scraped = status.get("pages_scraped", 0)
    total_pages = status.get("total_pages", 0)

    if running:
        status_html = f"""
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <div>
            <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;">
              <span class="pulse" style="display:inline-block;width:10px;height:10px;border-radius:50%;background:var(--ok);"></span>
              <span style="color:var(--ok);font-weight:700;">🔄 กำลังรัน...</span>
            </div>
            <div style="color:var(--text);font-size:14px;">
              รันแล้ว {pages_scraped}/{total_pages} เพจ
            </div>
          </div>
          <div style="text-align:right;">
            <div style="font-size:11px;color:var(--muted);">เริ่มต้นเมื่อ</div>
            <div style="font-size:12px;color:var(--text);">{_ts(status.get('last_run_started', 0))}</div>
          </div>
        </div>
        """
    else:
        last_finished = status.get("last_run_finished")
        last_posts = status.get("last_run_new_posts", 0)

        if last_finished:
            status_html = f"""
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <div>
                <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;">
                  <span style="display:inline-block;width:10px;height:10px;border-radius:50%;background:var(--ok);"></span>
                  <span style="color:var(--ok);font-weight:700;">✓ พร้อมทำงาน</span>
                </div>
                <div style="color:var(--muted);font-size:12px;">
                  ครั้งล่าสุด: เจอ {last_posts} โพสใหม่ ({_ts(last_finished)})
                </div>
              </div>
              <div style="text-align:right;">
                <div style="font-size:11px;color:var(--muted);">⏰ รันครั้งต่อไปใน</div>
                <div style="font-size:18px;font-weight:700;color:var(--accent2);" id="countdown">
                  {countdown_min:02d}:{countdown_sec_remain:02d}
                </div>
              </div>
            </div>
            """
        else:
            status_html = f"""
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <div>
                <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;">
                  <span style="display:inline-block;width:10px;height:10px;border-radius:50%;background:var(--accent);"></span>
                  <span style="color:var(--accent);font-weight:700;">⏳ รอเริ่มทำงาน</span>
                </div>
                <div style="color:var(--muted);font-size:12px;">
                  ยังไม่มีการรัน
                </div>
              </div>
              <div style="text-align:right;">
                <div style="font-size:11px;color:var(--muted);">⏰ รันครั้งต่อไปใน</div>
                <div style="font-size:18px;font-weight:700;color:var(--accent2);" id="countdown">
                  {countdown_min:02d}:{countdown_sec_remain:02d}
                </div>
              </div>
            </div>
            """

    # Progress bar ถ้ากำลังรัน
    progress_html = ""
    if running and total_pages > 0:
        pct = (pages_scraped / total_pages) * 100 if total_pages > 0 else 0
        progress_html = f"""
        <div style="margin-top:12px;">
          <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--muted);margin-bottom:4px;">
            <span>ความคืบหน้า</span>
            <span>{pct:.0f}%</span>
          </div>
          <div style="height:6px;background:#1f2d45;border-radius:3px;overflow:hidden;">
            <div style="width:{pct}%;height:100%;background:linear-gradient(90deg, var(--accent), var(--accent2));border-radius:3px;"></div>
          </div>
        </div>
        """

    return f"""<div style="padding:8px;">{status_html}{progress_html}</div>"""


@app.get("/api/status")
async def api_status():
    """API endpoint สำหรับสถานะ"""
    return JSONResponse(get_status())
