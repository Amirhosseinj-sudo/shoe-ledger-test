"""وب‌اپلیکیشن جامع حسابرسی فروشگاه کیف و کفش."""
import base64
import hmac
import html
import io
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import sys
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

import extract


def _ext_for(media_type):
    return {"image/png": ".png", "image/webp": ".webp", "image/tiff": ".tif"}.get(media_type or "", ".jpg")
import jalali
import ledger

PORT = int(os.environ.get("PORT", "8000"))
PASSWORD = None
SESSION = secrets.token_urlsafe(32)

BASE = Path(__file__).parent
STATIC = BASE / "static"
BACKUPS_DIR = ledger.DATA_DIR / "backups"


def auto_backup_db():
    if not ledger.DB_PATH.exists():
        return
    BACKUPS_DIR.mkdir(exist_ok=True)
    today_tag = jalali.today_jdate().replace("/", "-")
    dst = BACKUPS_DIR / f"ledger_{today_tag}.db"
    if not dst.exists():
        shutil.copy2(ledger.DB_PATH, dst)


def load_password():
    env = os.environ.get("SHOE_LEDGER_PASSWORD", "").strip()
    if env:
        return env
    cfg = BASE / "config.txt"
    if cfg.exists() and cfg.read_text(encoding="utf-8").strip():
        return cfg.read_text(encoding="utf-8").strip()
    pw = str(secrets.randbelow(900000) + 100000)
    cfg.write_text(pw, encoding="utf-8")
    print(f"رمز ورود ساخته شد و در فایل config.txt ذخیره شد: {pw}")
    return pw


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def norm(s):
    return jalali.norm_digits(s)


def fmt(n):
    return f"{int(n or 0):,}"


def esc(s):
    return html.escape(str(s if s is not None else ""))


def _resolve_period(query_params, default_kind="all"):
    kind = query_params.get("kind", [default_kind])[0]
    if kind not in ("all", "day", "week", "month", "year"):
        kind = default_kind
    ref = query_params.get("date", [jalali.today_jdate()])[0]
    try:
        ref = jalali.parse_jdate(ref, allow_future=True)
    except ValueError:
        ref = jalali.today_jdate()
    if kind == "all":
        return "all", ref, None, None, "کل دوره (همه تاریخ‌ها)", ref, ref
    s_d, e_d, title = jalali.period_range(kind, ref)
    p_d, n_d = jalali.neighbors(kind, ref)
    return kind, ref, s_d, e_d, title, p_d, n_d


def _period_bar_html(base_url, kind, ref, title, prev_d, next_d, extra_hidden=None):
    tabs = []
    for k_val, k_lbl in [("all", "کل دوره"), ("day", "روزانه"), ("week", "هفتگی"), ("month", "ماهانه"), ("year", "سالانه")]:
        act = "active" if kind == k_val else ""
        tabs.append(f"<a class='tab {act}' style='text-decoration:none' href='{base_url}?kind={k_val}&date={esc(ref)}'>{k_lbl}</a>")
    if kind != "all":
        nav_controls = (
            f"<a class='btn outline small noprint' href='{base_url}?kind={kind}&date={prev_d}'>◀ قبل</a>"
            f"<strong style='font-size:15px'>{esc(title)}</strong>"
            f"<a class='btn outline small noprint' href='{base_url}?kind={kind}&date={next_d}'>بعد ▶</a>"
        )
    else:
        nav_controls = f"<strong style='font-size:15px'>{esc(title)}</strong>"

    hidden_inputs = f"<input type='hidden' name='kind' value='{kind}'>"
    for hk, hv in (extra_hidden or {}).items():
        hidden_inputs += f"<input type='hidden' name='{esc(hk)}' value='{esc(hv)}'>"

    return f"""
<div class="card" style="padding:14px 18px">
  <div class="tabs noprint" style="margin-bottom:12px">{''.join(tabs)}</div>
  <div class="toolbar" style="margin-bottom:0">
    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">{nav_controls}</div>
    <form method="get" action="{base_url}" class="noprint" style="display:flex;gap:8px;align-items:center">
      {hidden_inputs}
      <input name="date" value="{esc(ref)}" placeholder="1405/08/20" style="width:135px;padding:6px 10px">
      <button class="btn small">اعمال تاریخ</button>
    </form>
  </div>
</div>"""


PWA_HEAD = """<link rel="manifest" href="/manifest.json">
<meta name="theme-color" content="#0f766e">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="حسابرسی فروشگاه">"""


def login_page(error=""):
    err = f'<div class="alert error" style="display:block">{esc(error)}</div>' if error else ""
    return f"""<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">{PWA_HEAD}
<title>ورود | حسابرسی کیف و کفش</title>
<style>{CSS}</style></head>
<body style="justify-content:center;align-items:center;background:linear-gradient(135deg,#0f766e,#134e4a);min-height:100vh">
<div class="card" style="width:360px;max-width:92vw;margin:auto">
  <div class="brand" style="color:#0f766e;text-align:center;font-size:22px">👜👟 حسابرسی کیف و کفش</div>
  <h2 style="text-align:center">ورود به سامانه</h2>
  <form method="post" action="/login">
    <label>رمز ورود</label>
    <input type="password" name="password" autofocus>
    <div class="actions" style="justify-content:stretch"><button class="btn" style="width:100%">ورود</button></div>
  </form>
  {err}
</div></body></html>"""


CSS = """

:root{--primary:#0f766e;--primary-hover:#115e59;--primary-soft:#f0fdfa;--primary-line:#99f6e4;--ring:rgba(15,118,110,.15);--on-primary:#fff;--bg:#f1f5f9;--card:#fff;--ink:#0f172a;--ink2:#475569;--muted:#64748b;--line:#e2e8f0;--line2:#cbd5e1;--soft:#f8fafc;--shadow:rgba(15,23,42,.08);--side1:#0f766e;--side2:#134e4a;--side-head:#ecfdf5;--side-accent:#5eead4;--side-link:#ccfbf1}
[data-theme=blue]{--primary:#1d4ed8;--primary-hover:#1e40af;--primary-soft:#eff6ff;--primary-line:#bfdbfe;--ring:rgba(29,78,216,.15);--bg:#f0f5ff;--side1:#1e3a8a;--side2:#172554;--side-head:#eff6ff;--side-accent:#93c5fd;--side-link:#dbeafe}
[data-theme=violet]{--primary:#6d28d9;--primary-hover:#5b21b6;--primary-soft:#f5f3ff;--primary-line:#ddd6fe;--ring:rgba(109,40,217,.15);--bg:#f7f5ff;--side1:#5b21b6;--side2:#3b0764;--side-head:#f5f3ff;--side-accent:#c4b5fd;--side-link:#ede9fe}
[data-theme=amber]{--primary:#b45309;--primary-hover:#92400e;--primary-soft:#fffbeb;--primary-line:#fde68a;--ring:rgba(180,83,9,.15);--bg:#faf7f2;--side1:#b45309;--side2:#78350f;--side-head:#fffbeb;--side-accent:#fcd34d;--side-link:#fef3c7}
[data-theme=rose]{--primary:#be123c;--primary-hover:#9f1239;--primary-soft:#fff1f2;--primary-line:#fecdd3;--ring:rgba(190,18,60,.15);--bg:#fdf6f7;--side1:#be123c;--side2:#881337;--side-head:#fff1f2;--side-accent:#fda4af;--side-link:#ffe4e6}
[data-theme=dark]{color-scheme:dark;--primary:#2dd4bf;--primary-hover:#14b8a6;--primary-soft:#0f2e2b;--primary-line:#115e59;--ring:rgba(45,212,191,.2);--on-primary:#042f2e;--bg:#0b1220;--card:#131c2e;--ink:#e2e8f0;--ink2:#cbd5e1;--muted:#94a3b8;--line:#243047;--line2:#334155;--soft:#18233a;--shadow:rgba(0,0,0,.4);--side1:#0b1220;--side2:#070d18;--side-head:#e2e8f0;--side-accent:#2dd4bf;--side-link:#cbd5e1}
@font-face{font-family:Vazir;src:url('/static/fonts/Vazir.ttf');font-weight:400;font-display:swap}
@font-face{font-family:Vazir;src:url('/static/fonts/Vazir-Bold.ttf');font-weight:700;font-display:swap}
*{box-sizing:border-box}
.back-bar{margin:0 0 10px}
body{margin:0;font-family:Vazir,Tahoma,sans-serif;background:var(--bg);color:var(--ink);display:flex;min-height:100vh;font-size:15px}
aside{width:255px;background:linear-gradient(180deg,var(--side1),var(--side2));color:#fff;padding:20px 12px;position:sticky;top:0;height:100vh;flex-shrink:0;overflow-y:auto}
.brand{font-weight:700;font-size:18px;margin-bottom:18px;padding:0 10px}
.nav-group{margin-bottom:6px;border-radius:12px;background:rgba(255,255,255,.04)}
.nav-group summary{list-style:none;cursor:pointer;padding:10px 12px;font-size:13.5px;font-weight:700;color:var(--side-head);display:flex;align-items:center;justify-content:space-between;border-radius:10px;user-select:none}
.nav-group summary::-webkit-details-marker{display:none}
.nav-group summary:hover{background:rgba(255,255,255,.1)}
.nav-group summary .chev{font-size:11px;transition:transform .2s;color:var(--side-accent)}
.nav-group[open] summary .chev{transform:rotate(180deg)}
.nav-sub{padding:2px 6px 6px}
aside nav a{display:flex;align-items:center;justify-content:space-between;color:var(--side-link);text-decoration:none;padding:8px 11px;border-radius:9px;margin-bottom:3px;font-size:13px}
aside nav a:hover{background:rgba(255,255,255,.12)}
aside nav a.active{background:var(--card);color:var(--primary);font-weight:700}
.nav-lbl{display:flex;align-items:center;gap:8px}
.pill-err{background:#ef4444;color:#fff;font-size:11px;font-weight:700;padding:1px 7px;border-radius:999px}
main{flex:1;padding:24px 28px;max-width:1320px;min-width:0}
h1{font-size:22px;margin:0 0 18px}
h2{font-size:16.5px;margin:0 0 14px}
.card{background:var(--card);border-radius:16px;box-shadow:0 1px 3px var(--shadow);padding:20px;margin-bottom:20px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(195px,1fr));gap:14px;margin-bottom:20px}
.stat{background:var(--card);border-radius:16px;padding:16px;border-right:5px solid var(--primary);box-shadow:0 1px 3px var(--shadow)}
.stat.orange{border-color:#ea580c}.stat.blue{border-color:#2563eb}.stat.purple{border-color:#7c3aed}.stat.red{border-color:#dc2626}.stat.green{border-color:#16a34a}
.stat .label{color:var(--muted);font-size:12.5px}
.stat .value{font-size:20px;font-weight:700;margin-top:6px}
.two{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,1fr);gap:20px}
.two-eq{display:grid;grid-template-columns:1fr 1fr;gap:20px}
.three-eq{display:grid;grid-template-columns:repeat(3,1fr);gap:18px}
@media (max-width:980px){.two,.two-eq,.three-eq{grid-template-columns:1fr}body{flex-direction:column}aside{width:100%;height:auto;position:static}}
table{width:100%;border-collapse:collapse}
th{background:var(--soft);color:var(--ink2);font-weight:700;font-size:12.5px;text-align:right;padding:9px 10px;white-space:nowrap}
td{padding:9px 10px;border-top:1px solid var(--line);text-align:right;font-size:13.5px}
tbody tr:hover td{background:var(--soft)}
.num{font-variant-numeric:tabular-nums;white-space:nowrap}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:13px}
label{display:block;font-size:12.5px;color:var(--ink2);margin-bottom:5px}
input,select,textarea{width:100%;padding:9px 12px;border:1px solid var(--line2);border-radius:10px;font:inherit;background:var(--card);color:var(--ink);font-size:14px}
input:focus,select:focus,textarea:focus{outline:none;border-color:var(--primary);box-shadow:0 0 0 3px var(--ring)}
.items input{padding:7px 8px;font-size:13px}
.btn{background:var(--primary);color:var(--on-primary);border:0;border-radius:10px;padding:9px 16px;font:inherit;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;gap:6px;font-size:13.5px}
.btn:hover{background:var(--primary-hover)}
.btn.outline{background:var(--card);color:var(--primary);border:1px solid var(--primary)}
.btn.outline:hover{background:var(--primary-soft)}
.btn.danger{background:#fee2e2;color:#991b1b;border:1px solid #fecaca}
.btn.danger:hover{background:#fecaca}
.btn.small{padding:5px 10px;font-size:12px;border-radius:8px}
.btn-ghost{background:none;border:0;color:#dc2626;cursor:pointer;font-size:17px;padding:4px 8px}
.tabs{display:flex;gap:6px;margin-bottom:16px;border-bottom:1px solid var(--line);flex-wrap:wrap}
.tab{background:none;border:0;padding:8px 14px;font:inherit;cursor:pointer;color:var(--muted);border-bottom:3px solid transparent;margin-bottom:-1px;font-size:13.5px}
.tab.active{color:var(--primary);border-color:var(--primary);font-weight:700}
.panel[hidden]{display:none}
.dropzone{border:2px dashed var(--primary-line);background:var(--primary-soft);border-radius:14px;padding:15px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.dropzone input[type=file]{width:auto;flex:1;min-width:210px;background:var(--card)}
.alert{padding:12px 16px;border-radius:10px;margin:14px 0;display:none;white-space:pre-line;font-size:13.5px}
.alert.success{background:#dcfce7;color:#166534}.alert.error{background:#fee2e2;color:#991b1b}
.alert.warn{background:#fef3c7;color:#92400e}.alert.info{background:#e0f2fe;color:#075985}
.muted{color:var(--muted);font-size:13px;margin:0 0 10px}
.totals{display:flex;gap:12px;justify-content:flex-end;flex-wrap:wrap;margin-top:16px}
.totals div{background:var(--soft);border-radius:10px;padding:10px 16px;font-size:13px;color:var(--ink2)}
.totals b{display:block;font-size:17px;color:var(--ink);margin-top:2px}
.badge{display:inline-block;padding:3px 9px;border-radius:999px;font-size:11.5px;font-weight:700;white-space:nowrap}
.badge.ok{background:#dcfce7;color:#166534}.badge.due{background:#fee2e2;color:#991b1b}.badge.part{background:#fef3c7;color:#92400e}
.toolbar{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-bottom:14px;flex-wrap:wrap}
.toolbar input{max-width:280px}
.actions{display:flex;gap:8px;justify-content:flex-start;margin-top:16px;flex-wrap:wrap;align-items:center}
.bar-row{margin-bottom:12px}
.bar-head{display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px}
.bar-track{background:var(--line);height:12px;border-radius:999px;overflow:hidden}
.bar-fill{background:var(--primary);height:100%;border-radius:999px;transition:width .3s}
.bar-fill.orange{background:#ea580c}.bar-fill.blue{background:#2563eb}.bar-fill.green{background:#16a34a}
.pie-wrap{display:flex;align-items:center;gap:20px;flex-wrap:wrap}
.pie{width:145px;height:145px;border-radius:50%;flex-shrink:0;box-shadow:inset 0 0 0 1px rgba(0,0,0,.05)}
.legend{list-style:none;padding:0;margin:0;font-size:13px}
.legend li{display:flex;align-items:center;gap:8px;margin-bottom:6px}
.legend i{width:12px;height:12px;border-radius:3px;display:inline-block}
.issue-card{border-right:5px solid #dc2626;background:var(--card);border-radius:12px;padding:14px 18px;margin-bottom:12px;box-shadow:0 1px 3px var(--shadow);display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.issue-card.warn{border-color:#d97706}
.stat{transition:transform .15s ease,box-shadow .15s ease}
a:hover .stat{transform:translateY(-2px);box-shadow:0 6px 16px var(--shadow)}
@media (max-width:820px){
html,body{max-width:100%;overflow-x:hidden}
body{display:block;min-height:0;background:var(--bg)}
aside{width:100%;height:auto;position:sticky;top:0;z-index:50;padding:10px 12px 8px;border-radius:0 0 18px 18px;box-shadow:0 6px 18px rgba(0,0,0,.18)}
aside .brand{font-size:16px;margin:0 0 8px;text-align:center}
aside nav{display:flex!important;flex-direction:row!important;flex-wrap:nowrap!important;overflow-x:auto;gap:8px;padding:2px 0 6px;-webkit-overflow-scrolling:touch;scrollbar-width:none}
aside nav::-webkit-scrollbar{display:none}
.nav-group{display:contents}
.nav-group>summary{display:none}
aside nav a{flex:0 0 auto;white-space:nowrap;margin:0;padding:9px 13px;border-radius:999px;background:rgba(255,255,255,.14);font-size:13px;min-height:40px;box-sizing:border-box}
aside nav a.active{background:#fff;color:var(--primary)}
.theme-box{display:none}
main{width:100%;max-width:100%;padding:14px 12px 96px;box-sizing:border-box}
main h1{font-size:20px;margin:4px 0 10px}
.card{padding:14px;border-radius:18px;overflow-x:auto;-webkit-overflow-scrolling:touch}
.stats{grid-template-columns:1fr 1fr!important;gap:10px}
.stat{padding:12px 12px 10px;border-radius:16px}
.stat .value{font-size:19px}
.stat .label{font-size:12px}
.two,.two-eq,.three-eq{grid-template-columns:1fr!important;gap:12px}
.two-eq>*,.two>*{min-width:0}
.toolbar,.actions{flex-wrap:wrap;gap:8px}
.actions .btn,.toolbar .btn{flex:1 1 auto;text-align:center}
input,select,textarea{font-size:16px!important;max-width:100%;min-height:44px;box-sizing:border-box}
.btn{min-height:44px;padding:10px 14px;font-size:15px;border-radius:14px}
.btn.small{min-height:38px;padding:8px 12px;font-size:13px}
table{font-size:13px}
th,td{padding:8px 6px}
.muted{font-size:12px;line-height:1.7}
.tabs{overflow-x:auto;flex-wrap:nowrap;-webkit-overflow-scrolling:touch}
.tabs .tab{flex:0 0 auto;white-space:nowrap}
}
@media (max-width:420px){
.stats{grid-template-columns:1fr 1fr!important}
main h1{font-size:18px}
.stat .value{font-size:17px}
}
@media print{aside,.noprint{display:none!important}body{display:block}main{padding:0}.card,.stat{box-shadow:none;border:1px solid var(--line)}}

.btn{transition:background .15s,transform .08s}.btn:active{transform:scale(.98)}
input::placeholder,textarea::placeholder{color:var(--muted);opacity:.8}
.card{border:1px solid var(--line)}
.brand{letter-spacing:.2px}
.theme-box{margin:14px 6px 4px;padding-top:12px;border-top:1px solid rgba(255,255,255,.15)}
.theme-box label{color:var(--side-head);font-size:12px;margin-bottom:6px}
.theme-box select{padding:7px 10px}
"""

SCRIPT_COMMON = r"""

function queueLeft(){
  try{ const p=new URLSearchParams(location.search); return (p.get('queue')||'').split(',').filter(Boolean).length; }catch(e){ return 0; }
}
function nextInQueue(path){
  const p=new URLSearchParams(location.search);
  const q=(p.get('queue')||'').split(',').filter(Boolean);
  if(!q.length) return false;
  const nx=q.shift();
  location.href = path + '?review=' + encodeURIComponent(nx) + (q.length ? '&queue=' + q.join(',') : '');
  return true;
}
const QUEUE_PATHS = {invoice:'/invoice/new', payment:'/payment/new', expense:'/expenses', sale:'/sales'};

async function queueFiles(files, docType){
  const list = Array.from(files);
  const ids = [];
  let dup = 0, bad = 0;
  msg('info', 'در حال خواندن ' + list.length + ' سند...');
  for (const f of list){
    const p = await prepImageForOcr(f);
    const r = await api('/api/batch-item', {image: p.b64, media_type: p.media_type, doc_type: docType});
    const txt = (r.errors || []).join(' ');
    if (r.ok && r.doc_id) ids.push(r.doc_id);
    else if (txt.indexOf('تکراری') >= 0 || txt.indexOf('قبلاً') >= 0) dup++;
    else bad++;
  }
  if (!ids.length){
    msg('error', 'هیچ سندی وارد نشد. تکراری: ' + dup + '، خطا: ' + bad + '.');
    return;
  }
  msg('success', ids.length + ' سند آماده‌ی بررسی است. تکراری رد شد: ' + dup + '، خطا: ' + bad + '. اولین سند باز می‌شود.');
  const path = QUEUE_PATHS[docType];
  setTimeout(function(){
    location.href = path + '?review=' + ids[0] + (ids.length > 1 ? '&queue=' + ids.slice(1).join(',') : '');
  }, 900);
}
function num(v){
  const map={'۰':0,'۱':1,'۲':2,'۳':3,'۴':4,'۵':5,'۶':6,'۷':7,'۸':8,'۹':9,'٠':0,'١':1,'٢':2,'٣':3,'٤':4,'٥':5,'٦':6,'٧':7,'٨':8,'٩':9};
  const s=String(v==null?'':v).replace(/[۰-۹٠-٩]/g,c=>map[c]).replace(/[^0-9.\-]/g,'');
  return Number(s)||0;
}
function v(id){const el=document.getElementById(id); return el?el.value.trim():'';}
document.addEventListener('keydown', function(e){
  if(e.key !== 'Escape' || e.defaultPrevented) return;
  if(location.pathname === '/'){
    if(confirm('می‌خواهید از برنامه خارج شوید؟')) location.href = '/logout';
  } else {
    location.href = '/';
  }
});
try{ if(window.innerWidth<=820){ document.querySelectorAll('details.nav-group').forEach(function(d){ d.open=true; }); } }catch(e){}
function setv(id,val){const el=document.getElementById(id); if(el) el.value=(val==null?'':val);}
function msg(type,text,targetId){
  const el=document.getElementById(targetId||'alert');
  if(!el) return;
  el.className='alert '+type;
  el.textContent=text;
  el.style.display='block';
}
function readB64(f){return new Promise(res=>{const fr=new FileReader(); fr.onload=()=>res(fr.result.split(',')[1]); fr.readAsDataURL(f);});}
function prepImageForOcr(f){
  return new Promise(async (resolve)=>{
    try{
      const dataUrl = await new Promise((res,rej)=>{const fr=new FileReader(); fr.onload=()=>res(fr.result); fr.onerror=rej; fr.readAsDataURL(f);});
      const img = new Image();
      img.onload = ()=>{
        const maxSide = 1600;
        let w = img.width, h = img.height;
        if(w > maxSide || h > maxSide){
          if(w >= h){ h = Math.round(h * maxSide / w); w = maxSide; }
          else { w = Math.round(w * maxSide / h); h = maxSide; }
        }
        const canvas = document.createElement('canvas');
        canvas.width = w; canvas.height = h;
        const ctx = canvas.getContext('2d');
        ctx.drawImage(img, 0, 0, w, h);
        const outUrl = canvas.toDataURL('image/jpeg', 0.85);
        resolve({b64: outUrl.split(',')[1], media_type: 'image/jpeg'});
      };
      img.onerror = async ()=>resolve({b64: await readB64(f), media_type: f.type||'image/jpeg'});
      img.src = dataUrl;
    }catch(e){
      resolve({b64: await readB64(f), media_type: f.type||'image/jpeg'});
    }
  });
}

async function api(url,obj){
  const isSave=/^\/api\/save-(invoice|payment|expense|sale)$/.test(url);
  if(isSave && obj && typeof obj==='object' && obj.doc_id===undefined) obj.doc_id=window.DOC_ID||null;
  const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(obj)});
  let d;
  try{d=await r.json();}catch(e){return {ok:false,errors:['پاسخ نامعتبر از سرور']};}
  if(isSave && d && d.ok) window.DOC_ID=null;
  return d;
}
function tab(group,name){
  document.querySelectorAll('[data-group="'+group+'"][data-tab]').forEach(b=>b.classList.toggle('active',b.dataset.tab===name));
  document.querySelectorAll('[data-group="'+group+'"][data-panel]').forEach(p=>p.hidden=(p.dataset.panel!==name));
}
function filterRows(input,tableId){
  const q=input.value.trim();
  document.querySelectorAll('#'+tableId+' tbody tr').forEach(tr=>{tr.style.display=tr.textContent.includes(q)?'':'none';});
}
async function copyText(text, alertId, targetTextareaId){
  try{
    if(navigator.clipboard && navigator.clipboard.writeText){
      await navigator.clipboard.writeText(text);
      msg('success','پرامپت هوشمند کپی شد. عکس و پرامپت را به چت‌بات بدهید و خروجی JSON را در کادر زیر پیست کنید.', alertId);
      return;
    }
  }catch(e){}
  const ta = targetTextareaId ? document.getElementById(targetTextareaId) : null;
  if(ta){ ta.focus(); ta.select(); }
  msg('info','پرامپت در کادر زیر قرار گرفت و انتخاب شد؛ با Ctrl+C یا Copy آن را کپی کنید.', alertId);
}
if('serviceWorker' in navigator){navigator.serviceWorker.register('/sw.js').catch(()=>{});}
"""

NAV_SECTIONS = [
    ("نمای کلی و حسابرسی", "🧭", [
        ("/dashboard", "داشبورد جامع", "📊"),
        ("/discrepancies", "گزارش مغایرت‌ها", "⚠️"),
        ("/reports", "آمار دوره‌ای و نمودار", "📊"),
    ]),
    ("خرید و تولیدی‌ها", "🏭", [
        ("/invoice/new", "ثبت فاکتور خرید", "🧾"),
        ("/invoices", "فاکتورهای خرید", "📋"),
        ("/payment/new", "پرداخت و مانده تولیدی‌ها", "💳"),
    ]),
    ("هزینه‌های مغازه", "💸", [
        ("/expenses", "ثبت و مدیریت هزینه‌ها", "🧾"),
    ]),
    ("انبار و فروش", "📦", [
        ("/sales", "ثبت و گزارش فروش", "🛍️"),
        ("/inventory", "کاردکس انبار و ورود/خروج", "📊"),
    ]),
    ("خروجی و تنظیمات", "⚙️", [
        ("/documents", "بایگانی اسناد", "🗂️"),
        ("/excel", "اکسل و PDF", "📥"),
        ("/logs", "لاگ و تنظیمات", "🛠️"),
    ]),
]


THEME_HEAD = """<script>
function setTheme(t){document.documentElement.setAttribute('data-theme',t);try{localStorage.setItem('ledgerTheme',t);}catch(e){}}
try{var __t=localStorage.getItem('ledgerTheme');if(__t)document.documentElement.setAttribute('data-theme',__t);}catch(e){}
</script>"""
THEME_BOX = """<div class="theme-box"><label for="themePick">🎨 رنگ برنامه</label><select id="themePick" onchange="setTheme(this.value)"><option value="teal">سبز (پیش‌فرض)</option><option value="blue">آبی</option><option value="violet">بنفش</option><option value="amber">کهربایی</option><option value="rose">گلی</option><option value="dark">تیره</option></select></div><script>(function(){try{document.getElementById('themePick').value=document.documentElement.getAttribute('data-theme')||'teal';}catch(e){}})();</script>"""


DOC_TYPE_OPTIONS = [("", "همه‌ی اسناد"), ("invoice", "فاکتور خرید"), ("payment", "رسید پرداخت"),
                    ("expense", "هزینه"), ("sale", "برگه فروش")]


def document_fields(doc_type, data):
    if doc_type == "invoice":
        return norm(data.get("supplier")), norm(data.get("invoice_no")), norm(data.get("jdate"))
    if doc_type == "payment":
        return norm(data.get("supplier")), norm(data.get("tracking")), norm(data.get("jdate"))
    if doc_type == "expense":
        return norm(data.get("category")), norm(data.get("tracking") or data.get("vendor")), norm(data.get("jdate"))
    return norm(data.get("staff_name")), "", norm(data.get("jdate"))


def save_with_archive(con, doc_type, saver, data):
    dup = ledger.find_ref_duplicate(con, doc_type, data)
    if dup:
        return {"ok": False, "errors": [dup]}
    result = saver(con, data)
    if result.get("ok") and data.get("doc_id"):
        entity, ref, jdate = document_fields(doc_type, data)
        ledger.finalize_document(con, int(data["doc_id"]), doc_type, entity, ref, jdate)
        con.commit()
    return result


def page_documents(con, qs):
    dtype = (qs.get("type", [""])[0] or "").strip()
    q = norm(qs.get("q", [""])[0]).strip()
    rows = con.execute("SELECT * FROM documents ORDER BY id DESC LIMIT 1000").fetchall()
    shown = []
    for r in rows:
        if dtype and r["doc_type"] != dtype:
            continue
        hay = " ".join(str(r[k] or "") for k in ("entity", "ref_no", "jdate", "orig_name"))
        if q and q not in hay:
            continue
        shown.append(r)
    opts = "".join(
        f"<option value='{v}' {'selected' if v == dtype else ''}>{esc(t)}</option>" for v, t in DOC_TYPE_OPTIONS
    )
    trs = []
    for r in shown:
        status = "<span class='badge ok'>ثبت شده</span>" if r["saved"] else "<span class='badge part'>ثبت‌نشده</span>"
        trs.append(
            f"<tr><td>{esc(ledger.DOC_TYPE_FA.get(r['doc_type'], r['doc_type']))}</td>"
            f"<td>{esc(r['entity'] or '-')}</td><td class='num'>{esc(r['ref_no'] or '-')}</td>"
            f"<td class='num'>{esc(r['jdate'] or '-')}</td><td>{status}</td>"
            f"<td class='num'>{esc(r['created_at'])}</td>"
            f"<td><a class='btn outline small' href='/documents/file?id={r['id']}' target='_blank'>مشاهده</a> "
            f"<a class='btn outline small' href='/documents/edit?id={r['id']}'>ویرایش</a></td></tr>"
        )
    table = "".join(trs) or "<tr><td colspan='7' class='muted'>سندی پیدا نشد.</td></tr>"
    body = f"""
<div class="card">
  <form method="get" action="/documents" class="toolbar">
    <select name="type" style="max-width:220px">{opts}</select>
    <input name="q" value="{esc(q)}" placeholder="جستجو: تولیدی، شماره یا تاریخ" style="max-width:320px">
    <button class="btn small" type="submit">نمایش</button>
  </form>
  <p class="muted">تعداد: {len(shown)} سند. فایل‌ها در پوشه‌ی <b>archive</b> کنار برنامه، زیر نام نوع سند و تولیدی یا دسته ذخیره شده‌اند.</p>
  <div style="overflow-x:auto"><table>
    <thead><tr><th>نوع</th><th>تولیدی / مبنا</th><th>شماره</th><th>تاریخ</th><th>وضعیت</th><th>زمان بایگانی</th><th>فایل</th></tr></thead>
    <tbody>{table}</tbody>
  </table></div>
</div>"""
    return layout("بایگانی اسناد", "/documents", body)


def page_document_edit(con, qs, issues):
    try:
        doc_id = int(qs.get("id", ["0"])[0])
    except ValueError:
        doc_id = 0
    row = con.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if not row:
        return layout("ویرایش سند", "/documents", "<div class='card'><p>سند پیدا نشد.</p></div>", "", issue_count=len(issues))
    body = f"""
<div class="card" style="max-width:760px">
  <h2>ویرایش سند: {esc(ledger.DOC_TYPE_FA.get(row['doc_type'], row['doc_type']))}</h2>
  <p class="muted">فایل: <a href='/documents/file?id={row['id']}' target='_blank'>مشاهده‌ی عکس</a> —
     وضعیت: {'ثبت شده' if row['saved'] else 'ثبت‌نشده'}</p>
  <div class="grid">
    <div><label>تولیدی / مبنا</label><input id="entity" value="{esc(row['entity'] or '')}"></div>
    <div><label>شماره سند</label><input id="ref" value="{esc(row['ref_no'] or '')}"></div>
    <div><label>تاریخ شمسی (مثلاً 1405/09/11)</label><input id="jdate" value="{esc(row['jdate'] or '')}"></div>
  </div>
  <div class="actions">
    <button type="button" class="btn outline" onclick="saveDoc(false)">ذخیره‌ی فیلدها</button>
    <button type="button" class="btn" onclick="saveDoc(true)">ذخیره و بایگانی (ثبت)</button>
    <a class="btn outline" href="/documents">بازگشت</a>
  </div>
  <div id="alert" class="alert"></div>
</div>"""
    script = f"""
async function saveDoc(finalize){{
  const r = await api('/api/document-meta', {{id: {row['id']}, entity: v('entity'), ref: v('ref'), jdate: v('jdate'), finalize: finalize}});
  if(r.ok) location.href = '/documents';
  else msg('error', r.errors.join('\\n'));
}}
"""
    return layout("ویرایش سند", "/documents", body, script, issue_count=len(issues))


REVIEW_PAGES = {"/invoice/new": "invoice", "/payment/new": "payment", "/expenses": "expense", "/sales": "sale"}
REVIEW_TARGET = {"invoice": "/invoice/new", "payment": "/payment/new", "expense": "/expenses", "sale": "/sales"}
BATCH_TYPES = [("invoice", "فاکتور خرید"), ("payment", "رسید پرداخت"), ("expense", "هزینه"), ("sale", "برگه فروش")]


def batch_summary(doc_type, data):
    data = data or {}
    if doc_type == "invoice":
        return f"{data.get('supplier') or '؟'} | فاکتور {data.get('invoice_no') or '؟'} | {int(data.get('total') or 0):,} تومان"
    if doc_type == "payment":
        return f"{data.get('supplier') or '؟'} | پرداخت {int(data.get('amount') or 0):,} تومان | {data.get('jdate') or '؟'}"
    if doc_type == "expense":
        return f"{data.get('category') or '؟'} | {int(data.get('amount') or 0):,} تومان | {data.get('jdate') or '؟'}"
    return f"{data.get('staff_name') or '؟'} | {len(data.get('items') or [])} ردیف | {data.get('jdate') or '؟'}"


def review_script(con, path, qs):
    """اگر ?review=ID باشد، فرم را با داده‌ی خوانده‌شده پر می‌کند و شناسه‌ی سند را برای بایگانی تنظیم می‌کند."""
    if path not in REVIEW_PAGES or not qs.get("review"):
        return ""
    rid = qs["review"][0]
    if not rid.isdigit():
        return ""
    doc = ledger.get_document(con, int(rid))
    if not doc or not doc["extracted_json"] or doc["saved"]:
        return ""
    payload = doc["extracted_json"].replace("</", "<\\/")
    fill = {
        "invoice": "fillInvoice(RV);",
        "payment": "setv('supplier',RV.supplier);setv('amount',RV.amount);setv('jdate',RV.jdate);setv('tracking',RV.tracking);setv('note',RV.note||'');",
        "expense": "setv('category',RV.category);setv('amount',RV.amount);setv('jdate',RV.jdate);setv('vendor',RV.vendor);setv('tracking',RV.tracking);setv('note',RV.note||'');",
        "sale": "fillSale(RV);",
    }[REVIEW_PAGES[path]]
    left = len([x for x in qs.get("queue", [""])[0].split(",") if x])
    note = ("setTimeout(function(){msg('info','این سند از صف بررسی است. بعد از ثبت، سند بعدی باز می‌شود ("
            + str(left) + " سند دیگر مانده).');},80);") if left else ""
    return ("<script>window.DOC_ID=" + str(doc["id"]) + ";var RV=" + payload +
            ";try{" + fill + "}catch(e){console.error(e);}" + note + "</script>")


def page_batch():
    opts = "".join(f"<option value='{v}'>{esc(t)}</option>" for v, t in BATCH_TYPES)
    body = f"""
<div class="card">
  <p class="muted">چند عکس را همزمان انتخاب کنید. برنامه هر عکس را جداگانه می‌خواند، تکراری‌ها را رد می‌کند و نتیجه را در «صف بازبینی» می‌گذارد. هیچ‌چیز بدون تأیید شما ثبت نمی‌شود.</p>
  <div class="grid">
    <div><label>نوع سند</label><select id="batchType">{opts}</select></div>
    <div><label>عکس‌ها (چند انتخاب)</label><input type="file" id="batchFiles" accept="image/*" multiple></div>
  </div>
  <div class="actions"><button type="button" class="btn" onclick="runBatch()">شروع خواندن</button>
    <a class="btn outline" href="/review">رفتن به صف بازبینی</a></div>
  <div id="batchLog" style="margin-top:14px;font-size:13.5px;line-height:1.9"></div>
</div>"""
    script = """
async function runBatch(){
  const files=[...document.getElementById('batchFiles').files];
  const type=document.getElementById('batchType').value;
  if(!files.length){msg('error','حداقل یک عکس انتخاب کنید.');return;}
  const box=document.getElementById('batchLog'); box.innerHTML='';
  for(let i=0;i<files.length;i++){
    const f=files[i];
    const row=document.createElement('div');
    row.textContent=(i+1)+' از '+files.length+': '+f.name+' ... در حال خواندن';
    box.appendChild(row);
    const p=await prepImageForOcr(f);
    const r=await api('/api/batch-item',{image:p.b64,media_type:p.media_type,doc_type:type});
    const parts=[];
    if(r.summary) parts.push(r.summary);
    if(r.errors && r.errors.length) parts.push(r.errors.join(' / '));
    row.textContent=(i+1)+' از '+files.length+': '+f.name+' — '+(parts.join(' | ')||(r.ok?'انجام شد':'ناموفق'));
    row.style.color=(r.ok && r.summary)?'#166534':'#b91c1c';
  }
  msg('success','پایان خواندن. نتیجه‌ها را در صف بازبینی تأیید کنید.');
}
"""
    return layout("آپلود دسته‌ای اسناد", "/batch", body, script)


def page_review(con):
    rows = []
    for r in ledger.review_items(con):
        label = ledger.DOC_TYPE_FA.get(r["doc_type"], r["doc_type"])
        if r["extracted_json"]:
            try:
                data = json.loads(r["extracted_json"])
            except ValueError:
                data = {}
            summary = batch_summary(r["doc_type"], data)
            action = f"<a class='btn small' href='{REVIEW_TARGET[r['doc_type']]}?review={r['id']}'>بازبینی و ثبت</a>"
            status = "<span class='badge part'>منتظر بازبینی</span>"
        else:
            summary = "خوانده نشد: " + esc(r["read_error"] or "")
            action = ""
            status = "<span class='badge due'>خطا در خواندن</span>"
        rows.append(
            f"<tr><td>{esc(label)}</td><td>{status}</td><td>{esc(summary)}</td>"
            f"<td class='num'>{esc(r['jdate'] or '-')}</td>"
            f"<td><a class='btn outline small' href='/documents/file?id={r['id']}' target='_blank'>عکس</a> {action}</td></tr>"
        )
    table = "".join(rows) or "<tr><td colspan='5' class='muted'>صف بازبینی خالی است.</td></tr>"
    body = f"""
<div class="card">
  <p class="muted">این سندها خوانده شده‌اند ولی هنوز ثبت نشده‌اند. با «بازبینی و ثبت» فرم با اطلاعات خوانده‌شده پر می‌شود؛ بعد از اصلاح و ذخیره، از صف خارج می‌شود.</p>
  <div style="overflow-x:auto"><table>
    <thead><tr><th>نوع</th><th>وضعیت</th><th>خلاصه</th><th>تاریخ</th><th>عملیات</th></tr></thead>
    <tbody>{table}</tbody>
  </table></div>
</div>"""
    return layout("صف بازبینی اسناد", "/review", body)


def layout(title, active, body, script="", issue_count=0):
    nav_html = []
    for sec_title, sec_icon, items in NAV_SECTIONS:
        is_open = any(href == active for href, _, _ in items)
        has_err = any(href == "/discrepancies" for href, _, _ in items) and issue_count > 0
        open_attr = " open" if is_open else ""
        sec_badge = f'<span class="pill-err">{issue_count}</span>' if has_err else ""
        sub_links = []
        for href, label, icon in items:
            cls = "active" if href == active else ""
            badge = f'<span class="pill-err">{issue_count}</span>' if (href == "/discrepancies" and issue_count > 0) else ""
            sub_links.append(
                f'<a href="{href}" class="{cls}"><span class="nav-lbl"><span>{icon}</span>{esc(label)}</span>{badge}</a>'
            )
        nav_html.append(
            f'<details class="nav-group"{open_attr}>'
            f'<summary><span class="nav-lbl"><span>{sec_icon}</span>{esc(sec_title)}</span>'
            f'<span style="display:flex;align-items:center;gap:6px">{sec_badge}<span class="chev">▼</span></span></summary>'
            f'<div class="nav-sub">{"".join(sub_links)}</div>'
            f'</details>'
        )
    return f"""<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">{PWA_HEAD}{THEME_HEAD}
<title>{esc(title)} | حسابرسی کیف و کفش</title><style>{CSS}</style></head><body>
<aside class="noprint"><div class="brand">👜👟 حسابرسی کیف و کفش</div><nav><a href='/' class="{'active' if active == '/' else ''} home-link"><span class="nav-lbl"><span>🏠</span>خانه</span></a>{''.join(nav_html)}<a href='/logout' style="margin-top:10px"><span class="nav-lbl"><span>🚪</span>خروج</span></a></nav></aside>
<main>{'' if active == '/' else "<div class='back-bar noprint'><a class='btn outline small' href='/'>⬅ بازگشت به خانه</a></div>"}<h1>{esc(title)}</h1>{body}</main>
<script>{SCRIPT_COMMON}{script}</script></body></html>"""


def supplier_options(con):
    return "".join(f"<option value='{esc(r['name'])}'>" for r in con.execute("SELECT name FROM suppliers ORDER BY name"))


def expense_category_options(con):
    return "".join(f"<option value='{esc(r['name'])}'>" for r in con.execute("SELECT name FROM expense_categories ORDER BY id"))


def model_options(con):
    rows = con.execute("""
        SELECT DISTINCT model FROM invoice_items
        UNION SELECT DISTINCT model FROM sale_items
        UNION SELECT DISTINCT model FROM stock_adjustments
        ORDER BY model
    """).fetchall()
    return "".join(f"<option value='{esc(r['model'])}'>" for r in rows)


FA_MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
             "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]


def period_label(jdate):
    try:
        y, m = jdate.split("/")[0], int(jdate.split("/")[1])
        return f"{FA_MONTHS[m - 1]} {y}"
    except Exception:
        return jdate


def page_home(con, issues):
    kpi = ledger.dashboard_kpis(con, low_stock_threshold=3)
    _t = jalali.today_jdate().split("/")
    today_fa = f"{int(_t[2])} {FA_MONTHS[int(_t[1]) - 1]} {_t[0]}"
    logs = con.execute("SELECT created_at, summary FROM audit_logs ORDER BY id DESC LIMIT 5").fetchall()
    log_html = "".join(
        f"<li><span class='muted'>{esc(l['created_at'])}</span> — {esc(l['summary'])}</li>" for l in logs
    ) or "<li class='muted'>هنوز تغییری ثبت نشده است.</li>"
    tiles = [
        ("/invoices", "📋", "فاکتورهای خرید"), ("/payment/new", "💳", "پرداخت و مانده"),
        ("/sales", "🛍️", "ثبت و گزارش فروش"), ("/inventory", "📦", "کاردکس انبار"),
        ("/reports", "📊", "آمار دوره‌ای"), ("/documents", "🗂️", "بایگانی اسناد"),
        ("/expenses", "💸", "هزینه‌ها"), ("/logs", "🛠️", "تنظیمات"),
    ]
    tiles_html = "".join(
        f"<a class='tile' href='{href}'><span class='tile-ic'>{ic}</span><span>{esc(lbl)}</span></a>"
        for href, ic, lbl in tiles)
    body = f"""
<style>
.home-hero{{background:linear-gradient(135deg,var(--side1),var(--primary));color:#fff;border-radius:22px;padding:22px 24px;margin-bottom:18px;box-shadow:0 10px 26px rgba(15,118,110,.25)}}
.home-hero h1{{margin:0 0 4px;font-size:24px;color:#fff}}
.home-hero .sub{{opacity:.9;font-size:14px}}
.quick{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:14px 0 20px}}
.quick a{{display:flex;align-items:center;justify-content:center;gap:8px;padding:14px;border-radius:16px;text-decoration:none;font-weight:700;background:var(--card);color:var(--primary);border:1px solid var(--line);box-shadow:0 2px 8px var(--shadow)}}
.quick a.main{{background:var(--primary);color:var(--on-primary);border-color:transparent}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px;margin-bottom:20px}}
.tile{{display:flex;flex-direction:column;align-items:center;gap:8px;padding:18px 10px;border-radius:18px;background:var(--card);border:1px solid var(--line);text-decoration:none;color:var(--ink);font-weight:700;box-shadow:0 2px 8px var(--shadow);transition:transform .15s ease}}
.tile:hover{{transform:translateY(-3px);border-color:var(--primary)}}
.tile-ic{{font-size:28px}}
.log-list{{list-style:none;padding:0;margin:0}}
.log-list li{{padding:9px 0;border-bottom:1px dashed var(--line);font-size:13px}}
.logout-btn{{display:inline-block;margin-top:12px;padding:8px 14px;border-radius:12px;background:rgba(255,255,255,.18);color:#fff;text-decoration:none;font-weight:700;font-size:13px}}
</style>
<div class="home-hero">
  <h1>سلام 👋</h1>
  <div class="sub">امروز {today_fa} — بدهی کل تا امروز: <b>{fmt(kpi['total_due'])}</b> تومان</div>
</div>
<div class="quick">
  <a class="main" href="/invoice/new">🧾 ثبت فاکتور خرید</a>
  <a href="/payment/new">💳 ثبت پرداخت</a>
  <a href="/expenses">💸 ثبت هزینه</a>
  <a href="/sales">🛍️ ثبت فروش</a>
</div>
<div class="stats">
  <a href="/payment/new" style="text-decoration:none;color:inherit"><div class="stat red"><div class="label">بدهی کل (تا امروز)</div>
    <div class="value">{fmt(kpi['total_due'])} <small>تومان</small></div></div></a>
  <a href="/sales" style="text-decoration:none;color:inherit"><div class="stat green"><div class="label">فروش امروز ({today_fa})</div>
    <div class="value">{fmt(kpi['sales_today'])} <small>تومان</small></div></div></a>
  <a href="/payment/new" style="text-decoration:none;color:inherit"><div class="stat blue"><div class="label">پرداخت امروز ({today_fa})</div>
    <div class="value">{fmt(kpi['paid_today'])} <small>تومان</small></div></div></a>
  <a href="/inventory" style="text-decoration:none;color:inherit"><div class="stat orange"><div class="label">کالاهای با موجودی کم (≤ ۳)</div>
    <div class="value">{fmt(kpi['low_stock_count'])} <small>قلم</small></div></div></a>
</div>
<div class="tiles">{tiles_html}</div>
<div class="card"><h2>آخرین فعالیت‌ها</h2><ul class="log-list">{log_html}</ul>
  <p style="margin-top:10px"><a class="btn outline small" href="/logs">همه‌ی تغییرات</a></p></div>
"""
    return layout("خانه", "/", body, issue_count=len(issues))


def page_dashboard(con, issues):
    kpi = ledger.dashboard_kpis(con, low_stock_threshold=3)
    low_items = [x for x in ledger.inventory_summary(con) if int(x['stock_qty']) < 3]
    low_trs = ''.join(
        f"<tr><td>{esc(x['model'])}</td><td class='num'>{fmt(x['stock_qty'])}</td></tr>"
        for x in sorted(low_items, key=lambda x: int(x['stock_qty']))
    ) or "<tr><td colspan='2' class='muted'>هیچ کالایی با موجودی کمتر از ۳ نیست.</td></tr>"
    low_card = (
        "<div class='card' style='border-right:4px solid #ea580c'>"
        "<h2>کالاهای با موجودی کمتر از ۳ (تا امروز)</h2>"
        "<div style='overflow-x:auto'><table><thead><tr><th>مدل کالا</th><th>موجودی</th></tr></thead>"
        f"<tbody>{low_trs}</tbody></table></div></div>"
    )
    _t = jalali.today_jdate().split("/")
    _today_fa = f"{int(_t[2])} {FA_MONTHS[int(_t[1]) - 1]} {_t[0]}"
    period_html = f"<p class='muted'>وضعیت امروز: <b>{_today_fa}</b></p>"
    kpi_cards_html = f"""
<div class="stats">
  <a href="/payment/new" style="text-decoration:none;color:inherit">
    <div class="stat red"><div class="label">بدهی کل (تا امروز)</div>
      <div class="value">{fmt(kpi['total_due'])} <small>تومان</small></div>
      <div class="label">مشاهده حساب‌ها و پرداخت</div></div>
  </a>
  <a href="/sales" style="text-decoration:none;color:inherit">
    <div class="stat green"><div class="label">فروش امروز ({_today_fa})</div>
      <div class="value">{fmt(kpi['sales_today'])} <small>تومان</small></div>
      <div class="label">مشاهده فروش‌های امروز</div></div>
  </a>
  <a href="/payment/new" style="text-decoration:none;color:inherit">
    <div class="stat blue"><div class="label">پرداخت امروز ({_today_fa})</div>
      <div class="value">{fmt(kpi['paid_today'])} <small>تومان</small></div>
      <div class="label">مشاهده پرداخت‌های امروز</div></div>
  </a>
  <a href="/inventory" style="text-decoration:none;color:inherit">
    <div class="stat orange"><div class="label">کالاهای با موجودی کم (≤ ۳، تا امروز)</div>
      <div class="value">{fmt(kpi['low_stock_count'])} <small>قلم</small></div>
      <div class="label">مشاهده موجودی انبار</div></div>
  </a>
</div>
"""
    sup_rows = ledger.supplier_stats(con)
    total_due = sum(r["balance"] for r in sup_rows)
    total_paid = sum(r["paid"] for r in sup_rows)

    buy_stats = con.execute("SELECT COALESCE(SUM(qty),0) AS q, COALESCE(SUM(line_total),0) AS t FROM invoice_items").fetchone()
    sale_stats = con.execute("SELECT COALESCE(SUM(total_qty),0) AS q, COALESCE(SUM(total_amount),0) AS t FROM daily_sales").fetchone()
    adj_row = con.execute("""
        SELECT COALESCE(SUM(qty_delta),0) AS q,
               COALESCE(SUM(CASE WHEN qty_delta > 0 THEN qty_delta ELSE 0 END),0) AS pos_q,
               COALESCE(SUM(CASE WHEN qty_delta < 0 THEN -qty_delta ELSE 0 END),0) AS neg_q
        FROM stock_adjustments
    """).fetchone()
    exp_total = con.execute("SELECT COALESCE(SUM(amount),0) AS e FROM expenses").fetchone()["e"]

    total_in_qty = buy_stats["q"] + adj_row["pos_q"]
    total_out_qty = sale_stats["q"] + adj_row["neg_q"]
    stock_qty = total_in_qty - total_out_qty

    avg_buy = buy_stats["t"] // buy_stats["q"] if buy_stats["q"] else 0
    avg_sell = sale_stats["t"] // sale_stats["q"] if sale_stats["q"] else 0

    inv_list = ledger.inventory_summary(con)
    est_gross_profit = sum(x["gross_profit"] for x in inv_list)
    net_profit = est_gross_profit - exp_total

    alert_banner = ""
    if issues:
        alert_banner = (
            f"<div class='issue-card'><div><strong>⚠️ {len(issues)} مورد مغایرت یا هشدار حسابرسی شناسایی شد!</strong>"
            f"<div class='muted' style='margin:4px 0 0'>{esc(issues[0]['title'])}: {esc(issues[0]['detail'])}</div></div>"
            f"<a class='btn small' href='/discrepancies'>مشاهده همه مغایرت‌ها</a></div>"
        )

    sup_trs = ""
    for r in sup_rows:
        if r["balance"] > 0:
            badge = "<span class='badge due'>بدهکار</span>"
        elif r["balance"] < 0:
            badge = f"<span class='badge ok'>بستانکار ({fmt(-r['balance'])})</span>"
        else:
            badge = "<span class='badge ok'>تسویه</span>"
        sup_trs += (
            f"<tr><td><b>{esc(r['name'])}</b></td>"
            f"<td class='num'>{fmt(r['bought_qty'])} <small>({fmt(r['invoiced'])})</small></td>"
            f"<td class='num'>{fmt(r['sold_qty'])} <small>({fmt(r['sold_amount'])})</small></td>"
            f"<td class='num'>{fmt(r['paid'])}</td>"
            f"<td class='num'><b>{fmt(r['balance'])}</b></td>"
            f"<td>{badge}</td></tr>"
        )
    if not sup_trs:
        sup_trs = "<tr><td colspan='6' class='muted'>هنوز تولیدی ثبت نشده است.</td></tr>"

    stock_trs = ""
    for it in inv_list[:10]:
        st_cls = "due" if it["stock_qty"] < 0 else ("part" if it["stock_qty"] <= 3 else "ok")
        stock_trs += (
            f"<tr><td><b>{esc(it['model'])}</b></td>"
            f"<td class='num'>{fmt(it['bought_qty'])} <small>({fmt(it['bought_amount'])})</small></td>"
            f"<td class='num'>{fmt(it['sold_qty'])} <small>({fmt(it['sold_amount'])})</small></td>"
            f"<td><span class='badge {st_cls}'>{fmt(it['stock_qty'])}</span></td></tr>"
        )
    if not stock_trs:
        stock_trs = "<tr><td colspan='4' class='muted'>کالایی در انبار ثبت نشده است.</td></tr>"

    body = f"""
{alert_banner}
<div class="three-eq" style="margin-bottom:18px">
  <div class="card" style="margin-bottom:0;border-top:4px solid #ea580c">
    <h2>خرید و تولیدی‌ها</h2>
    <div class="muted">مانده بدهی به تولیدی‌ها: <b style="color:#ea580c;font-size:16px">{fmt(total_due)} تومان</b></div>
    <div class="muted">خرید: {fmt(buy_stats['q'])} عدد ({fmt(buy_stats['t'])} تومان) | پرداختی: {fmt(total_paid)} تومان</div>
    <div class="actions" style="margin-top:10px">
      <a class="btn small" href="/invoice/new">+ فاکتور خرید</a>
      <a class="btn small outline" href="/payment/new">ثبت پرداخت</a>
    </div>
  </div>
  <div class="card" style="margin-bottom:0;border-top:4px solid #dc2626">
    <h2>هزینه‌های مغازه</h2>
    <div class="muted">مجموع هزینه‌های ثبت‌شده: <b style="color:#dc2626;font-size:16px">{fmt(exp_total)} تومان</b></div>
    <div class="muted">پیک، باربری، اجاره، حقوق، برق، شارژ و...</div>
    <div class="actions" style="margin-top:10px">
      <a class="btn small" href="/expenses">+ ثبت هزینه</a>
    </div>
  </div>
  <div class="card" style="margin-bottom:0;border-top:4px solid #16a34a">
    <h2>انبار و فروش</h2>
    <div class="muted">ورودی کل: <b>{fmt(total_in_qty)}</b> ({fmt(buy_stats['t'])} تومان) | خروجی (فروش): <b>{fmt(total_out_qty)}</b> ({fmt(sale_stats['t'])} تومان)</div>
    <div class="muted">موجودی فعلی انبار: <b style="color:#0f766e;font-size:15px">{fmt(stock_qty)} جفت / عدد</b></div>
    <div class="actions" style="margin-top:10px">
      <a class="btn small" href="/sales">+ ثبت فروش</a>
      <a class="btn small outline" href="/inventory">کاردکس انبار</a>
    </div>
  </div>
</div>

{period_html}
{kpi_cards_html}
<div class="two">{low_card}</div>

<div class="two">
  <div class="card">
    <h2>عملکرد خرید، فروش و مانده حساب تولیدی‌ها</h2>
    <div style="overflow-x:auto">
    <table><thead><tr><th>تولیدی</th><th>خرید (تعداد / مبلغ)</th><th>فروش محصولاتش (تعداد / مبلغ)</th><th>پرداختی</th><th>مانده بدهی</th><th>وضعیت</th></tr></thead>
    <tbody>{sup_trs}</tbody></table></div>
  </div>
  <div class="card">
    <div class="toolbar">
      <h2 style="margin:0">خلاصه ورود و خروج انبار</h2>
      <a class="btn small outline" href="/inventory">کاردکس کامل</a>
    </div>
    <table><thead><tr><th>مدل</th><th>ورودی</th><th>خروجی</th><th>موجودی</th></tr></thead><tbody>{stock_trs}</tbody></table>
  </div>
</div>"""
    return layout("داشبورد جامع", "/", body, issue_count=len(issues))


def page_discrepancies(issues):
    if not issues:
        content = """
<div class="card" style="text-align:center;padding:36px">
  <div style="font-size:38px">✅</div>
  <h2>هیچ مغایرتی در سیستم وجود ندارد</h2>
  <p class="muted">تمام فاکتورهای خرید، تخصیص پرداخت‌ها، برگه‌های فروش و موجودی انبار کاملاً هم‌خوانی دارند.</p>
</div>"""
    else:
        cards = []
        for idx, it in enumerate(issues, 1):
            cls = "warn" if it["severity"] == "warn" else ""
            badge = "<span class='badge part'>هشدار حسابرسی</span>" if it["severity"] == "warn" else "<span class='badge due'>مغایرت قطعی</span>"
            cards.append(
                f"<div class='issue-card {cls}'>"
                f"<div><div style='margin-bottom:5px'><span class='badge ok'>{esc(it['section'])}</span> {badge} "
                f"<strong>{idx}. {esc(it['title'])}</strong></div>"
                f"<div class='muted' style='margin:0'>{esc(it['detail'])}</div></div>"
                f"<a class='btn small outline' href='{esc(it['link'])}'>بررسی و اصلاح</a>"
                f"</div>"
            )
        content = "".join(cards)

    body = f"""
<div class="card">
  <p class="muted" style="margin:0">سیستم به‌صورت خودکار مغایرت‌های ریاضی فاکتورهای خرید، اختلاف جمع کاغذی فروشنده در پایان شب، موجودی منفی انبار، فروش زیر قیمت خرید و پرداخت‌های مازاد یا تکراری را کنترل می‌کند.</p>
</div>
{content}"""
    return layout("گزارش مغایرت‌ها", "/discrepancies", body, issue_count=len(issues))


def first_jdate(con):
    row = con.execute(
        """SELECT MIN(j) AS m FROM (
             SELECT MIN(jdate) AS j FROM invoices
             UNION ALL SELECT MIN(jdate) FROM payments
             UNION ALL SELECT MIN(jdate) FROM daily_sales
             UNION ALL SELECT MIN(jdate) FROM expenses)"""
    ).fetchone()
    return row["m"]


def resolve_period(con, qs):
    """همان منطق صفحه‌ی آمار دوره‌ای: (kind, ref, start, end, title)."""
    kind = qs.get("kind", ["all"])[0]
    if kind not in ("all", "day", "week", "month", "year"):
        kind = "all"
    ref = qs.get("date", [jalali.today_jdate()])[0]
    if "m" in qs and "y" in qs:
        try:
            ref = f"{int(qs['y'][0]):04d}/{int(qs['m'][0]):02d}/01"
            kind = "month"
        except ValueError:
            pass
    try:
        ref = jalali.parse_jdate(ref, allow_future=True)
    except ValueError:
        ref = jalali.today_jdate()
    if kind == "all":
        first = first_jdate(con) or jalali.today_jdate()
        return kind, ref, first, jalali.today_jdate(), f"کل دوره (از {first} تا امروز)"
    start_d, end_d, title = jalali.period_range(kind, ref)
    return kind, ref, start_d, end_d, title


def export_period_xlsx(con, qs):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    kind, ref, start_d, end_d, title = resolve_period(con, qs)
    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="0F766E")
    head_font = Font(bold=True, color="FFFFFF")

    def sheet(ws, headers, rows):
        ws.append(headers)
        for c in ws[1]:
            c.fill, c.font = head_fill, head_font
        for r in rows:
            ws.append(list(r))
        ws.freeze_panes = "A2"
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 20
        ws.sheet_view.rightToLeft = True

    inv = con.execute("""SELECT COUNT(*) AS c, COALESCE(SUM(total),0) AS t FROM invoices
                         WHERE jdate >= ? AND jdate <= ?""", (start_d, end_d)).fetchone()
    qty = con.execute("""SELECT COALESCE(SUM(it.qty),0) AS q FROM invoice_items it
                         JOIN invoices i ON i.id = it.invoice_id
                         WHERE i.jdate >= ? AND i.jdate <= ?""", (start_d, end_d)).fetchone()["q"]
    sal = con.execute("""SELECT COALESCE(SUM(total_qty),0) AS q, COALESCE(SUM(total_amount),0) AS t
                         FROM daily_sales WHERE jdate >= ? AND jdate <= ?""", (start_d, end_d)).fetchone()
    pay = con.execute("""SELECT COALESCE(SUM(amount),0) AS t FROM payments
                         WHERE jdate >= ? AND jdate <= ?""", (start_d, end_d)).fetchone()["t"]
    exp = con.execute("""SELECT COALESCE(SUM(amount),0) AS t FROM expenses
                         WHERE jdate >= ? AND jdate <= ?""", (start_d, end_d)).fetchone()["t"]

    ws = wb.active
    ws.title = "خلاصه"
    sheet(ws, ["شرح", "مقدار"], [
        ("دوره", title),
        ("تعداد فاکتورهای خرید", inv["c"]),
        ("تعداد کالای خریداری‌شده (جفت/عدد)", qty),
        ("مبلغ کل فاکتورهای خرید (تومان)", inv["t"]),
        ("تعداد کالای فروخته‌شده (جفت/عدد)", sal["q"]),
        ("مبلغ فروش (تومان)", sal["t"]),
        ("پرداخت به تولیدی‌ها (تومان)", pay),
        ("هزینه‌های مغازه (تومان)", exp),
    ])
    sheet(wb.create_sheet("فاکتورهای خرید"),
          ["تولیدی", "شماره فاکتور", "تاریخ", "جمع (تومان)"],
          con.execute("""SELECT s.name, i.invoice_no, i.jdate, i.total FROM invoices i
                         JOIN suppliers s ON s.id = i.supplier_id
                         WHERE i.jdate >= ? AND i.jdate <= ? ORDER BY i.jdate, s.name""",
                      (start_d, end_d)).fetchall())
    sheet(wb.create_sheet("فروش"),
          ["تاریخ", "فروشنده", "تعداد", "مبلغ (تومان)"],
          con.execute("""SELECT jdate, staff_name, total_qty, total_amount FROM daily_sales
                         WHERE jdate >= ? AND jdate <= ? ORDER BY jdate""", (start_d, end_d)).fetchall())
    sheet(wb.create_sheet("پرداخت‌ها"),
          ["تاریخ", "تولیدی", "مبلغ (تومان)", "کد پیگیری"],
          con.execute("""SELECT p.jdate, s.name, p.amount, p.tracking FROM payments p
                         JOIN suppliers s ON s.id = p.supplier_id
                         WHERE p.jdate >= ? AND p.jdate <= ? ORDER BY p.jdate""", (start_d, end_d)).fetchall())
    sheet(wb.create_sheet("هزینه‌ها"),
          ["تاریخ", "دسته", "مبلغ (تومان)", "فروشنده", "کد پیگیری"],
          con.execute("""SELECT e.jdate, c.name, e.amount, e.vendor, e.tracking FROM expenses e
                         JOIN expense_categories c ON c.id = e.category_id
                         WHERE e.jdate >= ? AND e.jdate <= ? ORDER BY e.jdate""", (start_d, end_d)).fetchall())
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def page_reports(con, query_params, issues):
    kind = query_params.get("kind", ["all"])[0]
    if kind not in ("all", "day", "week", "month", "year"):
        kind = "all"
    ref = query_params.get("date", [jalali.today_jdate()])[0]
    if "m" in query_params and "y" in query_params:
        try:
            ref = f"{int(query_params['y'][0]):04d}/{int(query_params['m'][0]):02d}/01"
            kind = "month"
        except ValueError:
            pass
    try:
        ref = jalali.parse_jdate(ref, allow_future=True)
    except ValueError:
        ref = jalali.today_jdate()

    if kind == "all":
        first = first_jdate(con) or jalali.today_jdate()
        start_d, end_d = first, jalali.today_jdate()
        period_title = f"کل دوره (از {first} تا امروز)"
        prev_d, next_d = ref, ref
    else:
        start_d, end_d, period_title = jalali.period_range(kind, ref)
        prev_d, next_d = jalali.neighbors(kind, ref)

    # انتخابگر ماه و سال
    first_j = first_jdate(con) or jalali.today_jdate()
    cur_y = int(jalali.today_jdate().split("/")[0])
    first_y = min(int(first_j.split("/")[0]), cur_y)
    sel_m = int(ref.split("/")[1]) if kind == "month" else 0
    sel_y = int(ref.split("/")[0])
    month_opts = "".join(
        f"<option value='{i}' {'selected' if i == sel_m else ''}>{FA_MONTHS[i-1]}</option>" for i in range(1, 13))
    year_opts = "".join(
        f"<option value='{y}' {'selected' if y == sel_y else ''}>{y}</option>" for y in range(first_y, cur_y + 1))
    picker_html = (
        "<form method='get' action='/reports' class='noprint' style='display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:8px 0'>"
        "<label>ماه</label><select name='m'>" + month_opts + "</select>"
        "<label>سال</label><select name='y'>" + year_opts + "</select>"
        "<button class='btn small'>نمایش این ماه</button>"
        "<a class='btn small outline' style='text-decoration:none' href='/reports?kind=all'>کل دوره</a></form>")
    nav_html = (
        f"<a class='btn outline small noprint' href='/reports?kind={kind}&date={prev_d}'>◀ دوره قبل</a>"
        f"<strong style='font-size:16px'>{esc(period_title)}</strong>"
        f"<a class='btn outline small noprint' href='/reports?kind={kind}&date={next_d}'>دوره بعد ▶</a>"
    ) if kind != "all" else f"<strong style='font-size:16px'>{esc(period_title)}</strong>"
    pdf_btn = (f"<a class='btn small outline' href='/report.pdf?kind={kind}&date={esc(ref)}'>📄 دانلود PDF</a>"
               if kind != "all" else "")
    xlsx_btn = f"<a class='btn small outline' href='/report.xlsx?kind={kind}&date={esc(ref)}'>📊 دانلود اکسل</a>"

    inv_stats = con.execute(
        """SELECT COUNT(*) AS cnt, COALESCE(SUM(total),0) AS tot
           FROM invoices WHERE jdate >= ? AND jdate <= ?""",
        (start_d, end_d),
    ).fetchone()
    buy_pair_stats = con.execute(
        """SELECT COALESCE(SUM(it.qty),0) AS qty, COALESCE(SUM(it.line_total),0) AS tot
           FROM invoice_items it JOIN invoices i ON i.id = it.invoice_id
           WHERE i.jdate >= ? AND i.jdate <= ?""",
        (start_d, end_d),
    ).fetchone()
    sale_stats = con.execute(
        """SELECT COUNT(*) AS cnt, COALESCE(SUM(total_qty),0) AS qty, COALESCE(SUM(total_amount),0) AS tot
           FROM daily_sales WHERE jdate >= ? AND jdate <= ?""",
        (start_d, end_d),
    ).fetchone()
    pay_total = con.execute(
        """SELECT COALESCE(SUM(amount),0) AS tot
           FROM payments WHERE jdate >= ? AND jdate <= ?""",
        (start_d, end_d),
    ).fetchone()["tot"]
    exp_total = con.execute(
        """SELECT COALESCE(SUM(amount),0) AS tot
           FROM expenses WHERE jdate >= ? AND jdate <= ?""",
        (start_d, end_d),
    ).fetchone()["tot"]

    q_bought = buy_pair_stats["qty"]
    q_sold = sale_stats["qty"]
    avg_buy_net = (buy_pair_stats["tot"] // q_bought) if q_bought else 0
    avg_buy_all = ((buy_pair_stats["tot"] + exp_total) // q_bought) if q_bought else 0
    avg_sell = (sale_stats["tot"] // q_sold) if q_sold else 0

    sup_rows = con.execute(
        """SELECT s.name,
                  COALESCE((SELECT SUM(i.total) FROM invoices i WHERE i.supplier_id=s.id AND i.jdate>=? AND i.jdate<=?),0) AS buy,
                  COALESCE((SELECT SUM(p.amount) FROM payments p WHERE p.supplier_id=s.id AND p.jdate>=? AND p.jdate<=?),0) AS paid,
                  COALESCE((SELECT SUM(it.qty) FROM invoice_items it JOIN invoices i ON i.id=it.invoice_id
                            WHERE i.supplier_id=s.id AND i.jdate>=? AND i.jdate<=?),0) AS pairs
           FROM suppliers s
           ORDER BY buy DESC, s.name ASC""",
        (start_d, end_d, start_d, end_d, start_d, end_d),
    ).fetchall()
    sup_active = [dict(r) for r in sup_rows if r["buy"] > 0 or r["paid"] > 0]

    max_buy = max([r["buy"] for r in sup_active] + [1])
    chart_buy = ""
    for r in sup_active:
        w_buy = round(r["buy"] * 100 / max_buy)
        chart_buy += (
            f"<div class='bar-row'><div class='bar-head'><span>{esc(r['name'])}</span>"
            f"<b class='num'>{fmt(r['buy'])} تومان ({fmt(r['pairs'])} عدد)</b></div>"
            f"<div class='bar-track'><div class='bar-fill' style='width:{w_buy}%'></div></div></div>"
        )
    if not chart_buy:
        chart_buy = "<p class='muted'>در این بازه خریدی ثبت نشده است.</p>"

    top_sold = con.execute(
        """SELECT si.model, COALESCE(SUM(si.qty),0) AS q, COALESCE(SUM(si.line_total),0) AS tot
           FROM sale_items si JOIN daily_sales ds ON ds.id = si.sale_id
           WHERE ds.jdate >= ? AND ds.jdate <= ?
           GROUP BY si.model ORDER BY q DESC LIMIT 8""",
        (start_d, end_d),
    ).fetchall()
    max_sold_q = max([r["q"] for r in top_sold] + [1])
    chart_sold = ""
    for r in top_sold:
        w_s = round(r["q"] * 100 / max_sold_q)
        chart_sold += (
            f"<div class='bar-row'><div class='bar-head'><span>{esc(r['model'])} ({fmt(r['q'])} عدد)</span>"
            f"<b class='num'>{fmt(r['tot'])} تومان</b></div>"
            f"<div class='bar-track'><div class='bar-fill green' style='width:{w_s}%'></div></div></div>"
        )
    if not chart_sold:
        chart_sold = "<p class='muted'>در این بازه فروشی ثبت نشده است.</p>"

    colors = ["#0f766e", "#ea580c", "#2563eb", "#7c3aed", "#db2777", "#ca8a04", "#059669"]
    total_pairs_chart = sum(r["pairs"] for r in sup_active)
    if total_pairs_chart > 0:
        acc = 0.0
        stops = []
        legend_html = ""
        for idx, r in enumerate(sup_active):
            if r["pairs"] <= 0:
                continue
            col = colors[idx % len(colors)]
            share = r["pairs"] * 100.0 / total_pairs_chart
            stops.append(f"{col} {acc:.1f}% {acc + share:.1f}%")
            acc += share
            legend_html += f"<li><i style='background:{col}'></i>{esc(r['name'])}: <b>{fmt(r['pairs'])}</b> عدد ({share:.0f}%)</li>"
        pie_html = f"<div class='pie-wrap'><div class='pie' style='background:conic-gradient({','.join(stops)})'></div><ul class='legend'>{legend_html}</ul></div>"
    else:
        pie_html = "<p class='muted'>در این بازه کیف یا کفشی خریداری نشده است.</p>"

    exp_cats = con.execute(
        """SELECT c.name, COALESCE(SUM(e.amount),0) AS tot, COUNT(*) AS cnt
           FROM expenses e JOIN expense_categories c ON c.id = e.category_id
           WHERE e.jdate >= ? AND e.jdate <= ?
           GROUP BY c.id ORDER BY tot DESC""",
        (start_d, end_d),
    ).fetchall()
    exp_trs = "".join(
        f"<tr><td>{esc(r['name'])}</td><td class='num'>{r['cnt']}</td><td class='num'><b>{fmt(r['tot'])}</b></td></tr>"
        for r in exp_cats
    ) or "<tr><td colspan='3' class='muted'>هزینه‌ای در این دوره ثبت نشده است.</td></tr>"

    kind_tabs = ""
    for k_val, k_lbl in [("all", "کل دوره"), ("day", "روزانه"), ("week", "هفتگی (شنبه تا جمعه)"), ("month", "ماهانه"), ("year", "سالانه")]:
        act = "active" if kind == k_val else ""
        kind_tabs += f"<a class='tab {act}' style='text-decoration:none' href='/reports?kind={k_val}&date={esc(ref)}'>{k_lbl}</a>"

    body = f"""
<div class="card">
  <div class="tabs noprint">{kind_tabs}</div>
  {picker_html}
  <div class="toolbar">
    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
      {nav_html}
    </div>
    <form method="get" action="/reports" class="noprint" style="display:flex;gap:8px;align-items:center">
      <input type="hidden" name="kind" value="{kind}">
      <input name="date" value="{esc(ref)}" placeholder="1405/08/20" style="width:140px">
      <button class="btn small">نمایش</button>
      {pdf_btn}
      {xlsx_btn}
      <button type="button" class="btn small outline" onclick="window.print()">🖨️ چاپ</button>
    </form>
  </div>
</div>

<div class="stats">
  <div class="stat orange"><div class="label">خرید دوره ({fmt(q_bought)} عدد)</div><div class="value">{fmt(inv_stats['tot'])} <small>تومان</small></div>
    <div class="label">میانگین خرید: {fmt(avg_buy_net)} | با هزینه: {fmt(avg_buy_all)}</div></div>
  <div class="stat green"><div class="label">فروش دوره ({fmt(q_sold)} عدد)</div><div class="value">{fmt(sale_stats['tot'])} <small>تومان</small></div>
    <div class="label">میانگین فروش هر واحد: {fmt(avg_sell)} تومان</div></div>
  <div class="stat"><div class="label">پرداختی به تولیدی‌ها</div><div class="value">{fmt(pay_total)} <small>تومان</small></div></div>
  <div class="stat red"><div class="label">هزینه‌های دوره</div><div class="value">{fmt(exp_total)} <small>تومان</small></div></div>
</div>

<div class="two-eq">
  <div class="card"><h2>خرید از هر تولیدی در دوره</h2>{chart_buy}</div>
  <div class="card"><h2>فروش مدل‌های کیف و کفش در دوره</h2>{chart_sold}</div>
</div>

<div class="two-eq">
  <div class="card"><h2>سهم تعداد خرید از تولیدی‌ها</h2>{pie_html}</div>
  <div class="card"><h2>هزینه‌های دوره به تفکیک دسته</h2>
    <table><thead><tr><th>دسته هزینه</th><th>تعداد</th><th>جمع (تومان)</th></tr></thead><tbody>{exp_trs}</tbody></table>
  </div>
</div>"""
    return layout("آمار دوره‌ای و نمودار", "/reports", body, issue_count=len(issues))


def page_invoice_form(con, issues, inv_id=None):
    existing = ledger.get_invoice_full(con, inv_id) if inv_id else None
    is_edit = existing is not None
    page_title = f"ویرایش فاکتور خرید #{existing['invoice_no']}" if is_edit else "ثبت فاکتور خرید"
    active_nav = "/invoices" if is_edit else "/invoice/new"

    init_json = json.dumps(existing if is_edit else {
        "supplier": "",
        "owner": "",
        "invoice_no": "",
        "jdate": jalali.today_jdate(),
        "buyer": ledger.DEFAULT_BUYER,
        "seller_rep": "",
        "reported_total": None,
        "items": []
    }, ensure_ascii=False).replace('</', '<\\/')

    upload_card = ""
    if not is_edit:
        upload_card = """
<div class="card noprint">
  <div class="tabs">
    <button type="button" class="tab active" data-group="inv" data-tab="upload" onclick="tab('inv','upload')">📷 خواندن از عکس فاکتور</button>
    <button type="button" class="tab" data-group="inv" data-tab="manual" onclick="tab('inv','manual')">✍️ ورود دستی</button>
  </div>
  <div data-group="inv" data-panel="upload" class="panel">
    <div class="dropzone">
      <input type="file" id="invImg" accept="image/*" multiple>
      <button type="button" class="btn" onclick="extractInvoice()">خواندن فاکتور</button>
    </div>
    <p class="muted" style="margin-top:8px">تمام فیلدها پس از خواندن قابل ویرایش هستند و اصلاح‌های شما برای دست‌خط همان تولیدی یاد گرفته می‌شود.</p>
  </div>
  <div data-group="inv" data-panel="manual" class="panel" hidden>
    <p class="muted">اطلاعات فاکتور خرید کیف یا کفش را مستقیم در فرم زیر وارد کنید.</p>
  </div>
</div>"""

    body = f"""
{upload_card}
<div class="card">
  <h2>اطلاعات فاکتور خرید (ورود کالا به انبار)</h2>
  <div class="grid">
    <div><label>نام تولیدی</label><input id="supplier" list="supList" placeholder="مثلاً تولیدی نگار"></div>
    <div><label>صاحب / مسئول تولیدی</label><input id="owner"></div>
    <div><label>شماره فاکتور</label><input id="invoice_no" placeholder="مثلاً 0312"></div>
    <div><label>تاریخ (شمسی)</label><input id="jdate" placeholder="1405/08/20"></div>
    <div><label>خریدار</label><input id="buyer" value="پیمان پاکیزه‌کار"></div>
    <div><label>مسئول فروش</label><input id="seller_rep"></div>
    <div><label>جمع نوشته‌شده روی کاغذ (برای کنترل مغایرت - اختیاری)</label><input id="reported_total" inputmode="numeric" placeholder="در صورت وجود عدد پایین فاکتور"></div>
  </div>
  <datalist id="supList">{supplier_options(con)}</datalist>
  <datalist id="modList">{model_options(con)}</datalist>

  <h2 style="margin-top:20px">ردیف‌های کالا (کیف و کفش)</h2>
  <div style="overflow-x:auto">
  <table class="items" id="items">
    <thead><tr><th>مدل کیف / کفش</th><th>رنگ</th><th>سایز</th><th>تعداد</th><th>قیمت واحد</th><th>تخفیف %</th><th>مبلغ ردیف</th><th></th></tr></thead>
    <tbody></tbody>
  </table></div>
  <div class="actions"><button type="button" class="btn outline small" onclick="addRow()">+ افزودن ردیف</button></div>

  <div class="totals">
    <div>جمع قبل از تخفیف<b id="sumGross">0</b></div>
    <div>تخفیف<b id="sumDisc">0</b></div>
    <div>مبلغ نهایی<b id="sumNet">0</b></div>
  </div>
  <div class="actions">
    <button type="button" class="btn" onclick="saveInvoice()">{'ذخیره تغییرات فاکتور' if is_edit else 'ذخیره فاکتور'}</button>
    {'<a class="btn outline" href="/invoices">بازگشت به لیست</a>' if is_edit else ''}
  </div>
  <div id="alert" class="alert"></div>
</div>"""

    script = f"""
const INIT_INV = {init_json};
const INV_ID = {inv_id if is_edit else 'null'};
let LAST_RAW_OCR = null;
const COLS=[['model','مدل کیف/کفش','text'],['color','رنگ','text'],['size_range','سایز','text'],['qty','تعداد','number'],['unit_price','قیمت واحد','number'],['discount_pct','تخفیف %','number']];

function addRow(d){{
  d=d||{{}};
  const tr=document.createElement('tr');
  COLS.forEach(([k,label,type])=>{{
    const td=document.createElement('td'); const inp=document.createElement('input');
    inp.type=type; inp.dataset.k=k; inp.placeholder=label;
    if(k==='model') inp.setAttribute('list','modList');
    if(type==='number') inp.inputMode='numeric';
    inp.value=(d[k]!=null)?d[k]:(k==='discount_pct'?'0':'');
    inp.addEventListener('input',recalc);
    td.appendChild(inp); tr.appendChild(td);
  }});
  const amt=document.createElement('td'); amt.className='num amt'; amt.textContent='0'; tr.appendChild(amt);
  const del=document.createElement('td'); const b=document.createElement('button');
  b.type='button'; b.className='btn-ghost'; b.textContent='✕';
  b.onclick=()=>{{tr.remove(); recalc();}};
  del.appendChild(b); tr.appendChild(del);
  document.querySelector('#items tbody').appendChild(tr);
  recalc();
}}
function readItems(){{
  return [...document.querySelectorAll('#items tbody tr')].map(tr=>{{
    const o={{}}; tr.querySelectorAll('input').forEach(i=>o[i.dataset.k]=i.value);
    return {{model:o.model||'', color:o.color||null, size_range:o.size_range||null,
            qty:num(o.qty), unit_price:num(o.unit_price), discount_pct:num(o.discount_pct)}};
  }});
}}
function recalc(){{
  let gross=0,disc=0,net=0;
  document.querySelectorAll('#items tbody tr').forEach(tr=>{{
    const q=num(tr.querySelector('[data-k=qty]').value), u=num(tr.querySelector('[data-k=unit_price]').value), p=num(tr.querySelector('[data-k=discount_pct]').value);
    const g=q*u, d=Math.round(g*p/100), n=g-d;
    gross+=g; disc+=d; net+=n;
    tr.querySelector('.amt').textContent=n.toLocaleString('en-US');
  }});
  document.getElementById('sumGross').textContent=gross.toLocaleString('en-US');
  document.getElementById('sumDisc').textContent=disc.toLocaleString('en-US');
  document.getElementById('sumNet').textContent=net.toLocaleString('en-US');
}}
function fillInvoice(d){{
  setv('supplier',d.supplier || d.supplier_name);
  setv('owner',d.owner || d.supplier_owner);
  setv('invoice_no',d.invoice_no);
  setv('jdate',d.jdate);
  setv('buyer',d.buyer||'پیمان پاکیزه‌کار');
  setv('seller_rep',d.seller_rep);
  setv('reported_total', d.reported_total != null ? d.reported_total : d.total);
  document.querySelector('#items tbody').innerHTML='';
  const items=d.items||[];
  if(items.length) items.forEach(addRow); else addRow();
}}
async function extractInvoice(){{
  const all=document.getElementById('invImg').files;
  if(all.length>1){{ await queueFiles(all,'invoice'); return; }}
  const f=all[0];
  if(!f){{msg('error','ابتدا عکس فاکتور را انتخاب کنید.');return;}}
  msg('info','در حال خواندن فاکتور...');
  const p=await prepImageForOcr(f);
  const r=await api('/api/extract-invoice',{{image:p.b64,media_type:p.media_type, supplier: v('supplier')}});
  window.DOC_ID=r.doc_id||null;
  if(!r.ok && !r.invoice){{msg('error',r.errors.join('\\n'));return;}}
  LAST_RAW_OCR = JSON.parse(JSON.stringify(r.invoice));
  fillInvoice(r.invoice);
  if(r.errors.length) msg('warn','فرم پر شد، ولی این موارد را بررسی کنید:\\n- '+r.errors.join('\\n- '));
  else msg('success','اطلاعات خوانده شد. در صورت نیاز اصلاح کنید و ذخیره را بزنید.');
}}
async function saveInvoice(){{
  const repRaw = v('reported_total');
  const body={{
    id: INV_ID,
    supplier:v('supplier'),
    owner:v('owner')||null,
    invoice_no:v('invoice_no'),
    jdate:v('jdate'),
    buyer:v('buyer')||null,
    seller_rep:v('seller_rep')||null,
    reported_total: repRaw ? num(repRaw) : null,
    items:readItems(),
    unreadable:[],
    raw_ocr: LAST_RAW_OCR
  }};
  const r=await api('/api/save-invoice',body);
  if(r.ok && !INV_ID && queueLeft()){{
    msg('success','فاکتور ذخیره شد. سند بعدی در حال باز شدن است...');
    setTimeout(function(){{ nextInQueue('/invoice/new'); }}, 700);
    return;
  }}
  if(r.ok){{
    if(INV_ID){{
      msg('success','تغییرات فاکتور ذخیره شد.');
      setTimeout(()=>location.href='/invoices', 850);
    }} else {{
      const warnTxt = (r.warnings && r.warnings.length) ? ('\\n⚠️ هشدار مغایرت ثبت شد: ' + r.warnings.join(' | ')) : '';
      msg(warnTxt ? 'warn' : 'success', 'فاکتور ذخیره شد و به موجودی انبار اضافه گردید.' + warnTxt);
      LAST_RAW_OCR = null;
      setv('invoice_no',''); setv('owner',''); setv('seller_rep',''); setv('reported_total','');
      document.querySelector('#items tbody').innerHTML=''; addRow(); recalc();
    }}
  }} else msg('error', r.errors.join('\\n- ').replace(/^/,'- '));
}}
fillInvoice(INIT_INV);
"""
    return layout(page_title, active_nav, body, script, issue_count=len(issues))


def page_invoices(con, issues):
    rows = con.execute("""
        SELECT i.id, s.name, i.invoice_no, i.jdate, i.seller_rep,
               i.subtotal, i.discount, i.total, i.reported_total,
               COALESCE((SELECT SUM(qty) FROM invoice_items it WHERE it.invoice_id = i.id), 0) AS item_qty,
               COALESCE((SELECT SUM(pa.amount) FROM payment_allocations pa WHERE pa.invoice_id = i.id), 0) AS paid_amount
        FROM invoices i
        JOIN suppliers s ON s.id = i.supplier_id
        ORDER BY i.jdate DESC, s.name ASC, i.invoice_no DESC
    """).fetchall()

    trs = ""
    for r in rows:
        rem = r["total"] - r["paid_amount"]
        if rem <= 0:
            st = "<span class='badge ok'>تسویه‌شده</span>"
        elif r["paid_amount"] > 0:
            st = f"<span class='badge part'>پرداخت جزئی (مانده: {fmt(rem)})</span>"
        else:
            st = "<span class='badge due'>پرداخت‌نشده</span>"
        diff_badge = ""
        if r["reported_total"] is not None and r["reported_total"] != r["total"]:
            diff_badge = f"<br><span class='badge due'>مغایرت کاغذ: {fmt(r['reported_total'])}</span>"
        trs += (
            f"<tr><td>{esc(r['name'])}</td><td class='num'>{esc(r['invoice_no'])}</td>"
            f"<td class='num'>{esc(r['jdate'])}</td><td>{esc(r['seller_rep'])}</td>"
            f"<td class='num'>{fmt(r['item_qty'])}</td>"
            f"<td class='num'>{fmt(r['discount'])}</td>"
            f"<td class='num'><b>{fmt(r['total'])}</b>{diff_badge}</td><td>{st}</td>"
            f"<td class='noprint' style='white-space:nowrap'>"
            f"<a class='btn small outline' href='/invoice/edit?id={r['id']}'>ویرایش</a> "
            f"<button type='button' class='btn small danger' data-id='{r['id']}' data-no='{esc(r['invoice_no'])}' onclick='delInvoice(this.dataset.id, this.dataset.no)'>حذف</button>"
            f"</td></tr>"
        )
    if not trs:
        trs = "<tr><td colspan='9' class='muted'>فاکتوری ثبت نشده است.</td></tr>"

    body = f"""
<div class="card">
  <div class="toolbar">
    <input placeholder="جستجو در فاکتورها..." oninput="filterRows(this,'invTable')">
    <div style="display:flex;gap:8px">
      <a class="btn small noprint" href="/invoice/new">+ فاکتور خرید جدید</a>
      <a class="btn outline small noprint" href="/export.xlsx">📥 خروجی اکسل</a>
    </div>
  </div>
  <div id="alert" class="alert"></div>
  <div style="overflow-x:auto">
  <table id="invTable">
    <thead><tr><th>تولیدی</th><th>شماره</th><th>تاریخ</th><th>مسئول فروش</th><th>تعداد</th><th>تخفیف</th><th>مبلغ نهایی</th><th>وضعیت تسویه (FIFO)</th><th class="noprint">عملیات</th></tr></thead>
    <tbody>{trs}</tbody>
  </table></div>
</div>"""
    script = r"""
async function delInvoice(id, no){
  if(!confirm('آیا از حذف فاکتور شماره ' + no + ' مطمئن هستید؟')) return;
  const r = await api('/api/delete-invoice', {id: id});
  if(r.ok) location.reload();
  else msg('error', r.errors.join('\n'));
}
"""
    return layout("فاکتورهای خرید", "/invoices", body, script, issue_count=len(issues))


def page_payment_form(con, issues, pay_id=None):
    existing = ledger.get_payment_full(con, pay_id) if pay_id else None
    is_edit = existing is not None
    page_title = f"ویرایش پرداخت #{pay_id}" if is_edit else "پرداخت و مانده تولیدی‌ها"

    sup_rows = ledger.supplier_stats(con)
    bal_trs = "".join(
        f"<tr><td><b>{esc(r['name'])}</b></td>"
        f"<td class='num'>{fmt(r['bought_qty'])} <small>({fmt(r['invoiced'])})</small></td>"
        f"<td class='num'>{fmt(r['sold_qty'])} <small>({fmt(r['sold_amount'])})</small></td>"
        f"<td class='num'>{fmt(r['paid'])}</td>"
        f"<td class='num'><b>{fmt(r['balance'])}</b></td></tr>"
        for r in sup_rows
    ) or "<tr><td colspan='5' class='muted'>تولیدی‌ای ثبت نشده است.</td></tr>"

    pays = con.execute("""
        SELECT p.id, s.name, p.jdate, p.amount, p.tracking, p.note
        FROM payments p JOIN suppliers s ON s.id = p.supplier_id
        ORDER BY p.jdate DESC, p.id DESC
    """).fetchall()
    pay_trs = ""
    for p in pays:
        allocs = con.execute(
            """SELECT i.invoice_no, pa.amount FROM payment_allocations pa
               JOIN invoices i ON i.id = pa.invoice_id WHERE pa.payment_id = ?""",
            (p["id"],),
        ).fetchall()
        alloc_txt = "، ".join(f"فاکتور {a['invoice_no']} ({fmt(a['amount'])})" for a in allocs) or "پیش‌پرداخت / مازاد"
        pay_trs += (
            f"<tr><td>{esc(p['name'])}</td><td class='num'>{esc(p['jdate'])}</td>"
            f"<td class='num'><b>{fmt(p['amount'])}</b></td><td class='num'>{esc(p['tracking'])}</td>"
            f"<td style='font-size:12px;color:#475569'>{esc(alloc_txt)}</td>"
            f"<td class='noprint' style='white-space:nowrap'>"
            f"<a class='btn small outline' href='/payment/edit?id={p['id']}'>ویرایش</a> "
            f"<button type='button' class='btn small danger' onclick='delPayment({p['id']})'>حذف</button>"
            f"</td></tr>"
        )
    if not pay_trs:
        pay_trs = "<tr><td colspan='6' class='muted'>پرداختی ثبت نشده است.</td></tr>"

    init_pay = json.dumps(existing if is_edit else {
        "supplier_name": "",
        "amount": "",
        "jdate": jalali.today_jdate(),
        "tracking": "",
        "note": ""
    }, ensure_ascii=False).replace('</', '<\\/')

    upload_section = ""
    if not is_edit:
        upload_section = """
    <div class="tabs noprint">
      <button type="button" class="tab active" data-group="pay" data-tab="upload" onclick="tab('pay','upload')">📷 از رسید واریز</button>
      <button type="button" class="tab" data-group="pay" data-tab="manual" onclick="tab('pay','manual')">✍️ ورود دستی</button>
    </div>
    <div data-group="pay" data-panel="upload" class="panel noprint">
      <div class="dropzone">
        <input type="file" id="payImg" accept="image/*" multiple>
        <button type="button" class="btn" onclick="extractPayment()">خواندن رسید</button>
      </div>
      <p class="muted" style="margin-top:8px">مبلغ به‌صورت خودکار به قدیمی‌ترین فاکتور باز (FIFO) تخصیص می‌یابد.</p>
    </div>
    <div data-group="pay" data-panel="manual" class="panel noprint" hidden>
      <p class="muted">مشخصات پرداخت را در فرم زیر وارد کنید.</p>
    </div>"""

    body = f"""
<div class="card">
  <h2>خلاصه حساب، خرید، فروش و بدهی هر تولیدی</h2>
  <div style="overflow-x:auto">
  <table>
    <thead><tr><th>نام تولیدی</th><th>کل خرید (تعداد / مبلغ)</th><th>کل فروش محصولاتش (تعداد / مبلغ)</th><th>پرداختی ما (تومان)</th><th>مانده بدهی ما (تومان)</th></tr></thead>
    <tbody>{bal_trs}</tbody>
  </table></div>
</div>

<div class="card">
  <h2>{'ویرایش پرداخت #' + str(pay_id) if is_edit else 'ثبت پرداخت جدید به تولیدی'}</h2>
  {upload_section}
  <div class="grid" style="margin-top:12px">
    <div><label>تولیدی</label><input id="supplier" list="supList" placeholder="نام تولیدی"></div>
    <div><label>مبلغ (تومان)</label><input id="amount" inputmode="numeric" placeholder="مثلاً 10000000"></div>
    <div><label>تاریخ (شمسی)</label><input id="jdate" placeholder="1405/08/25"></div>
    <div><label>شماره پیگیری</label><input id="tracking"></div>
    <div style="grid-column:1/-1"><label>توضیحات</label><input id="note" placeholder="مثلاً تسویه پنجشنبه"></div>
  </div>
  <datalist id="supList">{supplier_options(con)}</datalist>
  <div class="actions">
    <button type="button" class="btn" onclick="savePayment()">{'ذخیره تغییرات پرداخت' if is_edit else 'ثبت پرداخت'}</button>
    {'<a class="btn outline" href="/payment/new">انصراف</a>' if is_edit else ''}
  </div>
  <div id="alert" class="alert"></div>
</div>

<div class="card">
  <h2>تاریخچه پرداخت‌ها و تخصیص خودکار به فاکتورها (FIFO)</h2>
  <div style="overflow-x:auto">
  <table>
    <thead><tr><th>تولیدی</th><th>تاریخ</th><th>مبلغ (تومان)</th><th>شماره پیگیری</th><th>تخصیص به فاکتورها</th><th class="noprint">عملیات</th></tr></thead>
    <tbody>{pay_trs}</tbody>
  </table></div>
</div>"""

    script = f"""
const INIT_PAY = {init_pay};
const PAY_ID = {pay_id if is_edit else 'null'};
setv('supplier', INIT_PAY.supplier_name || INIT_PAY.supplier);
setv('amount', INIT_PAY.amount);
setv('jdate', INIT_PAY.jdate);
setv('tracking', INIT_PAY.tracking);
setv('note', INIT_PAY.note);

async function extractPayment(){{
  const all=document.getElementById('payImg').files;
  if(all.length>1){{ await queueFiles(all,'payment'); return; }}
  const f=all[0];
  if(!f){{msg('error','ابتدا عکس رسید را انتخاب کنید.');return;}}
  msg('info','در حال خواندن رسید...');
  const p=await prepImageForOcr(f);
  const r=await api('/api/extract-payment',{{image:p.b64,media_type:p.media_type}});
  window.DOC_ID=r.doc_id||null;
  if(!r.ok && !r.payment){{msg('error',r.errors.join('\\n'));return;}}
  const p=r.payment;
  setv('supplier',p.supplier); setv('amount',p.amount); setv('jdate',p.jdate); setv('tracking',p.tracking);
  if(r.errors.length) msg('warn','فرم پر شد، ولی این موارد را بررسی کنید:\\n- '+r.errors.join('\\n- '));
  else msg('success','رسید خوانده شد. بررسی کنید و ثبت کنید.');
}}
async function savePayment(){{
  const r=await api('/api/save-payment',{{
    id: PAY_ID,
    supplier:v('supplier'),
    amount:v('amount'),
    jdate:v('jdate'),
    tracking:v('tracking'),
    note:v('note')
  }});
  if(r.ok && !PAY_ID && queueLeft()){{
    msg('success','پرداخت ذخیره شد. سند بعدی در حال باز شدن است...');
    setTimeout(function(){{ nextInQueue('/payment/new'); }}, 700);
    return;
  }}
  if(r.ok){{
    msg('success','پرداخت ذخیره شد.');
    setTimeout(()=>location.href='/payment/new', 750);
  }} else msg('error', r.errors.join('\\n- ').replace(/^/,'- '));
}}
async function delPayment(id){{
  if(!confirm('آیا از حذف این پرداخت مطمئن هستید؟')) return;
  const r = await api('/api/delete-payment', {{id: id}});
  if(r.ok) location.reload();
  else msg('error', r.errors.join('\\n'));
}}
"""
    return layout(page_title, "/payment/new", body, script, issue_count=len(issues))


def page_expenses(con, issues, edit_id=None):
    existing = ledger.get_expense_full(con, edit_id) if edit_id else None
    is_edit = existing is not None

    cat_summary = con.execute("""
        SELECT c.name, COALESCE(SUM(e.amount),0) AS tot, COUNT(e.id) AS cnt
        FROM expense_categories c
        LEFT JOIN expenses e ON e.category_id = c.id
        GROUP BY c.id ORDER BY tot DESC, c.id ASC
    """).fetchall()
    cat_trs = "".join(
        f"<tr><td>{esc(c['name'])}</td><td class='num'>{c['cnt']}</td><td class='num'><b>{fmt(c['tot'])}</b></td></tr>"
        for c in cat_summary
    )

    exps = con.execute("""
        SELECT e.id, c.name AS category_name, e.jdate, e.amount, e.vendor, e.tracking, e.note
        FROM expenses e JOIN expense_categories c ON c.id = e.category_id
        ORDER BY e.jdate DESC, e.id DESC
    """).fetchall()
    exp_trs = "".join(
        f"<tr><td><span class='badge part'>{esc(e['category_name'])}</span></td><td class='num'>{esc(e['jdate'])}</td>"
        f"<td class='num'><b>{fmt(e['amount'])}</b></td><td>{esc(e['vendor'])}</td>"
        f"<td class='num'>{esc(e['tracking'])}</td><td>{esc(e['note'])}</td>"
        f"<td class='noprint' style='white-space:nowrap'>"
        f"<a class='btn small outline' href='/expenses?edit={e['id']}'>ویرایش</a> "
        f"<button type='button' class='btn small danger' onclick='delExpense({e['id']})'>حذف</button>"
        f"</td></tr>"
        for e in exps
    ) or "<tr><td colspan='7' class='muted'>هنوز هزینه‌ای ثبت نشده است.</td></tr>"

    init_exp = json.dumps(existing if is_edit else {
        "category_name": "پیک",
        "jdate": jalali.today_jdate(),
        "amount": "",
        "vendor": "",
        "tracking": "",
        "note": ""
    }, ensure_ascii=False).replace('</', '<\\/')

    upload_tabs = ""
    if not is_edit:
        upload_tabs = """
    <div class="tabs noprint">
      <button type="button" class="tab active" data-group="exp" data-tab="upload" onclick="tab('exp','upload')">📷 از عکس فاکتور / رسید هزینه</button>
      <button type="button" class="tab" data-group="exp" data-tab="manual" onclick="tab('exp','manual')">✍️ ورود دستی</button>
    </div>
    <div data-group="exp" data-panel="upload" class="panel noprint">
      <div class="dropzone">
        <input type="file" id="expImg" accept="image/*" multiple>
        <button type="button" class="btn" onclick="extractExpense()">خواندن رسید هزینه</button>
      </div>
    </div>
    <div data-group="exp" data-panel="manual" class="panel noprint" hidden>
      <p class="muted">دسته‌بندی هزینه را انتخاب کنید یا نام دسته جدید را بنویسید.</p>
    </div>"""

    body = f"""
<div class="two">
  <div class="card">
    <h2>{'ویرایش هزینه #' + str(edit_id) if is_edit else 'ثبت هزینه جدید مغازه'}</h2>
    {upload_tabs}
    <div class="grid" style="margin-top:12px">
      <div><label>دسته‌بندی هزینه (یا تایپ دسته جدید)</label><input id="category" list="catList" placeholder="پیک، باربری، اجاره..."></div>
      <div><label>مبلغ (تومان)</label><input id="amount" inputmode="numeric" placeholder="مثلاً 450000"></div>
      <div><label>تاریخ (شمسی)</label><input id="jdate" placeholder="1405/08/25"></div>
      <div><label>طرف حساب / عنوان</label><input id="vendor" placeholder="مثلاً باربری وطن / اداره برق"></div>
      <div><label>شماره پیگیری / قبض</label><input id="tracking"></div>
      <div><label>توضیحات</label><input id="note"></div>
    </div>
    <datalist id="catList">{expense_category_options(con)}</datalist>
    <div class="actions">
      <button type="button" class="btn" onclick="saveExpense()">{'ذخیره تغییرات هزینه' if is_edit else 'ثبت هزینه'}</button>
      {'<a class="btn outline" href="/expenses">انصراف</a>' if is_edit else ''}
    </div>
    <div id="alert" class="alert"></div>
  </div>

  <div class="card">
    <h2>جمع هزینه‌ها به تفکیک دسته‌بندی</h2>
    <table><thead><tr><th>دسته‌بندی</th><th>تعداد</th><th>جمع (تومان)</th></tr></thead><tbody>{cat_trs}</tbody></table>
  </div>
</div>

<div class="card">
  <div class="toolbar">
    <h2 style="margin:0">لیست هزینه‌های ثبت‌شده</h2>
    <input placeholder="جستجو در هزینه‌ها..." oninput="filterRows(this,'expTable')">
  </div>
  <div style="overflow-x:auto">
  <table id="expTable">
    <thead><tr><th>دسته‌بندی</th><th>تاریخ</th><th>مبلغ (تومان)</th><th>طرف حساب</th><th>شماره پیگیری</th><th>توضیحات</th><th class="noprint">عملیات</th></tr></thead>
    <tbody>{exp_trs}</tbody>
  </table></div>
</div>"""

    script = f"""
const INIT_EXP = {init_exp};
const EXP_ID = {edit_id if is_edit else 'null'};
let LAST_EXP_OCR = null;
setv('category', INIT_EXP.category_name || INIT_EXP.category);
setv('amount', INIT_EXP.amount);
setv('jdate', INIT_EXP.jdate);
setv('vendor', INIT_EXP.vendor);
setv('tracking', INIT_EXP.tracking);
setv('note', INIT_EXP.note);

async function extractExpense(){{
  const all=document.getElementById('expImg').files;
  if(all.length>1){{ await queueFiles(all,'expense'); return; }}
  const f=all[0];
  if(!f){{msg('error','ابتدا عکس فاکتور یا رسید هزینه را انتخاب کنید.');return;}}
  msg('info','در حال خواندن رسید هزینه...');
  const p=await prepImageForOcr(f);
  const r=await api('/api/extract-expense',{{image:p.b64,media_type:p.media_type, category: v('category')}});
  window.DOC_ID=r.doc_id||null;
  if(!r.ok && !r.expense){{msg('error',r.errors.join('\\n'));return;}}
  LAST_EXP_OCR = JSON.parse(JSON.stringify(r.expense));
  const e = r.expense;
  setv('category',e.category); setv('amount',e.amount); setv('jdate',e.jdate);
  setv('vendor',e.vendor); setv('tracking',e.tracking); setv('note',e.note);
  if(r.errors.length) msg('warn','فرم پر شد، ولی این موارد را بررسی کنید:\\n- '+r.errors.join('\\n- '));
  else msg('success','اطلاعات هزینه خوانده شد.');
}}
async function saveExpense(){{
  const r = await api('/api/save-expense', {{
    id: EXP_ID,
    category: v('category'),
    amount: v('amount'),
    jdate: v('jdate'),
    vendor: v('vendor'),
    tracking: v('tracking'),
    note: v('note'),
    raw_ocr: LAST_EXP_OCR
  }});
  if(r.ok && !EXP_ID && queueLeft()){{
    msg('success','هزینه ذخیره شد. سند بعدی در حال باز شدن است...');
    setTimeout(function(){{ nextInQueue('/expenses'); }}, 700);
    return;
  }}
  if(r.ok){{
    msg('success','هزینه ذخیره شد.');
    setTimeout(()=>location.href='/expenses', 750);
  }} else msg('error', r.errors.join('\\n- ').replace(/^/,'- '));
}}
async function delExpense(id){{
  if(!confirm('آیا از حذف این هزینه مطمئن هستید؟')) return;
  const r = await api('/api/delete-expense', {{id: id}});
  if(r.ok) location.reload();
  else msg('error', r.errors.join('\\n'));
}}
"""
    return layout("ثبت و مدیریت هزینه‌های مغازه", "/expenses", body, script, issue_count=len(issues))


def page_sales(con, query_params, issues):
    edit_id = int(query_params.get("edit", [0])[0] or 0) or None
    existing = ledger.get_sale_full(con, edit_id) if edit_id else None
    is_edit = existing is not None

    kind, ref, s_d, e_d, period_title, prev_d, next_d = _resolve_period(query_params, default_kind="all")
    period_bar = _period_bar_html("/sales", kind, ref, period_title, prev_d, next_d)

    if s_d and e_d:
        buy_tot = con.execute(
            """SELECT COALESCE(SUM(it.qty),0) AS q, COALESCE(SUM(it.line_total),0) AS t
               FROM invoice_items it JOIN invoices i ON i.id = it.invoice_id
               WHERE i.jdate >= ? AND i.jdate <= ?""",
            (s_d, e_d),
        ).fetchone()
        sale_tot = con.execute(
            """SELECT COALESCE(SUM(total_qty),0) AS q, COALESCE(SUM(total_amount),0) AS t
               FROM daily_sales WHERE jdate >= ? AND jdate <= ?""",
            (s_d, e_d),
        ).fetchone()
        sales_list = con.execute(
            "SELECT * FROM daily_sales WHERE jdate >= ? AND jdate <= ? ORDER BY jdate DESC, id DESC",
            (s_d, e_d),
        ).fetchall()
    else:
        buy_tot = con.execute("SELECT COALESCE(SUM(qty),0) AS q, COALESCE(SUM(line_total),0) AS t FROM invoice_items").fetchone()
        sale_tot = con.execute("SELECT COALESCE(SUM(total_qty),0) AS q, COALESCE(SUM(total_amount),0) AS t FROM daily_sales").fetchone()
        sales_list = con.execute("SELECT * FROM daily_sales ORDER BY jdate DESC, id DESC LIMIT 60").fetchall()

    sale_trs = ""
    for s in sales_list:
        diff_badge = ""
        if s["reported_total"] is not None and s["reported_total"] != s["total_amount"]:
            diff = s["reported_total"] - s["total_amount"]
            diff_badge = f"<br><span class='badge due'>مغایرت با برگه ({fmt(s['reported_total'])} | اختلاف {fmt(abs(diff))})</span>"
        elif s["reported_total"] is not None:
            diff_badge = "<br><span class='badge ok'>تطابق کامل با برگه</span>"
        sale_trs += (
            f"<tr><td class='num'>{esc(s['jdate'])}</td><td>{esc(s['staff_name'])}</td>"
            f"<td class='num'>{fmt(s['total_qty'])} عدد</td>"
            f"<td class='num'><b>{fmt(s['total_amount'])}</b>{diff_badge}</td>"
            f"<td>{esc(s['note'])}</td>"
            f"<td class='noprint' style='white-space:nowrap'>"
            f"<a class='btn small outline' href='/sales?edit={s['id']}'>ویرایش</a> "
            f"<button type='button' class='btn small danger' onclick='delSale({s['id']})'>حذف</button>"
            f"</td></tr>"
        )
    if not sale_trs:
        sale_trs = "<tr><td colspan='6' class='muted'>در این بازه زمانی فروشی ثبت نشده است.</td></tr>"

    init_sale = json.dumps(existing if is_edit else {
        "jdate": jalali.today_jdate(),
        "staff_name": "",
        "reported_total": None,
        "note": "",
        "items": []
    }, ensure_ascii=False).replace('</', '<\\/')

    upload_card = ""
    if not is_edit:
        upload_card = """
<div class="card noprint">
  <div class="tabs">
    <button type="button" class="tab active" data-group="sal" data-tab="upload" onclick="tab('sal','upload')">📷 آپلود عکس برگه فروش</button>
    <button type="button" class="tab" data-group="sal" data-tab="manual" onclick="tab('sal','manual')">✍️ ورود دستی</button>
  </div>
  <div data-group="sal" data-panel="upload" class="panel">
    <div class="dropzone">
      <input type="file" id="saleImg" accept="image/*" multiple>
      <button type="button" class="btn" onclick="extractSale()">خواندن برگه فروش</button>
    </div>
    <p class="muted" style="margin-top:8px">عکس یادداشت دست‌نویس فروشنده را آپلود کنید؛ سیستم مدل‌های کیف و کفش و قیمت‌ها را می‌خواند، جمع را محاسبه می‌کند، از انبار کم می‌کند و اگر جمع دست‌نویس فروشنده اختلاف داشته باشد مغایرت را گزارش می‌دهد.</p>
  </div>
  <div data-group="sal" data-panel="manual" class="panel" hidden>
    <p class="muted">ردیف‌های فروش (کیف و کفش) را در جدول زیر وارد کنید.</p>
  </div>
</div>"""

    body = f"""
{period_bar}
<div class="stats">
  <div class="stat blue"><div class="label">ورودی کیف و کفش در این بازه ({esc(period_title)})</div><div class="value">{fmt(buy_tot['q'])} <small>عدد / جفت</small></div>
    <div class="label">مبلغ کل خرید: <b>{fmt(buy_tot['t'])} تومان</b></div></div>
  <div class="stat green"><div class="label">فروش کیف و کفش در این بازه ({esc(period_title)})</div><div class="value">{fmt(sale_tot['q'])} <small>عدد / جفت</small></div>
    <div class="label">مبلغ کل فروش: <b>{fmt(sale_tot['t'])} تومان</b></div></div>
</div>

{upload_card}
<div class="card">
  <h2>{'ویرایش سند فروش #' + str(edit_id) if is_edit else 'ثبت فروش (خروج کالا از انبار)'}</h2>
  <div class="grid">
    <div><label>تاریخ فروش (شمسی)</label><input id="jdate" placeholder="1405/08/25"></div>
    <div><label>نام فروشنده / کارگر</label><input id="staff_name" placeholder="مثلاً علی"></div>
    <div><label>جمع نوشته‌شده روی کاغذ فروشنده (برای کنترل مغایرت)</label><input id="reported_total" inputmode="numeric" placeholder="اختیاری"></div>
    <div><label>توضیحات</label><input id="note"></div>
  </div>
  <datalist id="modList">{model_options(con)}</datalist>

  <h2 style="margin-top:20px">کیف و کفش‌های فروخته‌شده</h2>
  <div style="overflow-x:auto">
  <table class="items" id="saleItems">
    <thead><tr><th>مدل کیف / کفش</th><th>رنگ</th><th>سایز</th><th>تعداد</th><th>قیمت فروش واحد</th><th>تخفیف (تومان)</th><th>جمع ردیف</th><th></th></tr></thead>
    <tbody></tbody>
  </table></div>
  <div class="actions"><button type="button" class="btn outline small" onclick="addSaleRow()">+ افزودن ردیف فروش</button></div>

  <div class="totals">
    <div>تعداد کل فروخته‌شده<b id="sumSaleQty">0</b></div>
    <div>جمع فروش واقعی (تومان)<b id="sumSaleNet">0</b></div>
  </div>
  <div class="actions">
    <button type="button" class="btn" onclick="saveSale()">{'ذخیره تغییرات فروش' if is_edit else 'ثبت فروش و کسر از انبار'}</button>
    {'<a class="btn outline" href="/sales">انصراف</a>' if is_edit else ''}
  </div>
  <div id="alert" class="alert"></div>
</div>

<div class="card">
  <h2>لیست فروش‌های ثبت‌شده ({esc(period_title)})</h2>
  <div style="overflow-x:auto">
  <table>
    <thead><tr><th>تاریخ</th><th>فروشنده</th><th>تعداد</th><th>جمع فروش (تومان)</th><th>توضیحات</th><th class="noprint">عملیات</th></tr></thead>
    <tbody>{sale_trs}</tbody>
  </table></div>
</div>"""

    script = f"""
const INIT_SALE = {init_sale};
const SALE_ID = {edit_id if is_edit else 'null'};
let LAST_SALE_OCR = null;
const SCOLS=[['model','مدل کیف/کفش','text'],['color','رنگ','text'],['size_range','سایز','text'],['qty','تعداد','number'],['sale_price','قیمت فروش','number'],['discount','تخفیف','number']];

function addSaleRow(d){{
  d=d||{{}};
  const tr=document.createElement('tr');
  SCOLS.forEach(([k,label,type])=>{{
    const td=document.createElement('td'); const inp=document.createElement('input');
    inp.type=type; inp.dataset.k=k; inp.placeholder=label;
    if(k==='model') inp.setAttribute('list','modList');
    if(type==='number') inp.inputMode='numeric';
    inp.value=(d[k]!=null)?d[k]:(k==='qty'?'1':(k==='discount'?'0':''));
    inp.addEventListener('input',recalcSale);
    td.appendChild(inp); tr.appendChild(td);
  }});
  const amt=document.createElement('td'); amt.className='num amt'; amt.textContent='0'; tr.appendChild(amt);
  const del=document.createElement('td'); const b=document.createElement('button');
  b.type='button'; b.className='btn-ghost'; b.textContent='✕';
  b.onclick=()=>{{tr.remove(); recalcSale();}};
  del.appendChild(b); tr.appendChild(del);
  document.querySelector('#saleItems tbody').appendChild(tr);
  recalcSale();
}}
function readSaleItems(){{
  return [...document.querySelectorAll('#saleItems tbody tr')].map(tr=>{{
    const o={{}}; tr.querySelectorAll('input').forEach(i=>o[i.dataset.k]=i.value);
    return {{model:o.model||'', color:o.color||null, size_range:o.size_range||null,
            qty:num(o.qty), sale_price:num(o.sale_price), discount:num(o.discount)}};
  }});
}}
function recalcSale(){{
  let tq=0, tn=0;
  document.querySelectorAll('#saleItems tbody tr').forEach(tr=>{{
    const q=num(tr.querySelector('[data-k=qty]').value), p=num(tr.querySelector('[data-k=sale_price]').value), d=num(tr.querySelector('[data-k=discount]').value);
    const n=(q*p)-d;
    tq+=q; tn+=n;
    tr.querySelector('.amt').textContent=n.toLocaleString('en-US');
  }});
  document.getElementById('sumSaleQty').textContent=tq.toLocaleString('en-US');
  document.getElementById('sumSaleNet').textContent=tn.toLocaleString('en-US');
}}
function fillSale(d){{
  setv('jdate', d.jdate);
  setv('staff_name', d.staff_name);
  setv('reported_total', d.reported_total);
  setv('note', d.note);
  document.querySelector('#saleItems tbody').innerHTML='';
  const items = d.items || [];
  if(items.length) items.forEach(addSaleRow); else addSaleRow();
}}
async function extractSale(){{
  const all=document.getElementById('saleImg').files;
  if(all.length>1){{ await queueFiles(all,'sale'); return; }}
  const f=all[0];
  if(!f){{msg('error','ابتدا عکس برگه فروش را انتخاب کنید.');return;}}
  msg('info','در حال خواندن برگه فروش...');
  const p=await prepImageForOcr(f);
  const r=await api('/api/extract-sale',{{image:p.b64,media_type:p.media_type, staff_name: v('staff_name')}});
  window.DOC_ID=r.doc_id||null;
  if(!r.ok && !r.sale){{msg('error',r.errors.join('\\n'));return;}}
  LAST_SALE_OCR = JSON.parse(JSON.stringify(r.sale));
  fillSale(r.sale);
  if(r.errors.length) msg('warn','برگه خوانده شد، اما این موارد را بررسی کنید:\\n- '+r.errors.join('\\n- '));
  else msg('success','اطلاعات برگه فروش خوانده شد. در صورت نیاز اصلاح کنید و ذخیره را بزنید.');
}}
async function saveSale(){{
  const repRaw = v('reported_total');
  const r = await api('/api/save-sale', {{
    id: SALE_ID,
    jdate: v('jdate'),
    staff_name: v('staff_name') || null,
    reported_total: repRaw ? num(repRaw) : null,
    note: v('note') || null,
    items: readSaleItems(),
    raw_ocr: LAST_SALE_OCR
  }});
  if(r.ok && !SALE_ID && queueLeft()){{
    msg('success','فروش ثبت شد. سند بعدی در حال باز شدن است...');
    setTimeout(function(){{ nextInQueue('/sales'); }}, 700);
    return;
  }}
  if(r.ok){{
    const warnTxt = (r.warnings && r.warnings.length) ? ('\\n⚠️ هشدار مغایرت ثبت شد: ' + r.warnings.join(' | ')) : '';
    msg(warnTxt ? 'warn' : 'success', 'فروش ثبت شد و از موجودی انبار کسر گردید.' + warnTxt);
    setTimeout(()=>location.href='/sales', warnTxt ? 1800 : 800);
  }} else msg('error', r.errors.join('\\n- ').replace(/^/,'- '));
}}
async function delSale(id){{
  if(!confirm('آیا از حذف این سند فروش مطمئن هستید؟ موجودی انبار اصلاح خواهد شد.')) return;
  const r = await api('/api/delete-sale', {{id: id}});
  if(r.ok) location.reload();
  else msg('error', r.errors.join('\\n'));
}}
fillSale(INIT_SALE);
"""
    return layout("ثبت و گزارش فروش", "/sales", body, script, issue_count=len(issues))


def page_inventory(con, query_params, issues):
    kind, ref, s_d, e_d, period_title, prev_d, next_d = _resolve_period(query_params, default_kind="all")
    period_bar = _period_bar_html("/inventory", kind, ref, period_title, prev_d, next_d)

    inv_list = ledger.inventory_summary(con, start_date=s_d, end_date=e_d)
    tot_in_qty = sum(x["bought_qty"] for x in inv_list)
    tot_in_amt = sum(x["bought_amount"] for x in inv_list)
    tot_adj_qty = sum(x["adj_qty"] for x in inv_list)
    tot_out_qty = sum(x["sold_qty"] for x in inv_list)
    tot_out_amt = sum(x["sold_amount"] for x in inv_list)
    tot_stock_qty = sum(x["stock_qty"] for x in inv_list)
    tot_stock_val = sum(max(0, x["stock_qty"]) * x["avg_buy"] for x in inv_list)

    stock_col_title = "موجودی فعلی" if kind == "all" else "خالص تغییر دوره"

    trs = ""
    for it in inv_list:
        if kind == "all":
            if it["stock_qty"] < 0:
                badge = f"<span class='badge due'>کسری / مغایرت ({fmt(it['stock_qty'])})</span>"
            elif it["stock_qty"] == 0:
                badge = "<span class='badge part'>اتمام موجودی (0)</span>"
            else:
                badge = f"<span class='badge ok'>{fmt(it['stock_qty'])} عدد/جفت</span>"
        else:
            badge = f"<span class='badge {'ok' if it['stock_qty'] >= 0 else 'part'}'>{it['stock_qty']:+d}</span>"

        trs += (
            f"<tr><td><b>{esc(it['model'])}</b></td>"
            f"<td class='num'>{fmt(it['bought_qty'])}</td>"
            f"<td class='num'>{fmt(it['bought_amount'])}</td>"
            f"<td class='num'>{it['adj_qty']:+d}</td>"
            f"<td class='num'>{fmt(it['sold_qty'])}</td>"
            f"<td class='num'>{fmt(it['sold_amount'])}</td>"
            f"<td>{badge}</td>"
            f"<td class='num'>{fmt(it['avg_buy'])}</td>"
            f"<td class='num'>{fmt(it['avg_sell'])}</td>"
            f"<td class='num'><b>{fmt(it['gross_profit'])}</b></td></tr>"
        )
    if not trs:
        trs = "<tr><td colspan='10' class='muted'>در این بازه زمانی گردش انباری ثبت نشده است.</td></tr>"

    if s_d and e_d:
        adjs = con.execute(
            "SELECT * FROM stock_adjustments WHERE jdate >= ? AND jdate <= ? ORDER BY jdate DESC, id DESC",
            (s_d, e_d),
        ).fetchall()
    else:
        adjs = con.execute("SELECT * FROM stock_adjustments ORDER BY jdate DESC, id DESC LIMIT 30").fetchall()

    adj_trs = "".join(
        f"<tr><td class='num'>{esc(a['jdate'])}</td><td>{esc(a['model'])}</td>"
        f"<td class='num'><b>{a['qty_delta']:+d}</b></td><td>{esc(a['reason'])}</td>"
        f"<td class='noprint'><button type='button' class='btn small danger' onclick='delAdj({a['id']})'>حذف</button></td></tr>"
        for a in adjs
    ) or "<tr><td colspan='5' class='muted'>تعدیل انباری در این بازه ثبت نشده است.</td></tr>"

    body = f"""
{period_bar}
<div class="stats">
  <div class="stat blue"><div class="label">کل ورودی انبار ({esc(period_title)})</div><div class="value">{fmt(tot_in_qty)} <small>عدد / جفت</small></div>
    <div class="label">مبلغ کل خرید: <b>{fmt(tot_in_amt)} تومان</b></div></div>
  <div class="stat green"><div class="label">کل خروجی انبار ({esc(period_title)})</div><div class="value">{fmt(tot_out_qty)} <small>عدد / جفت</small></div>
    <div class="label">مبلغ کل فروش: <b>{fmt(tot_out_amt)} تومان</b></div></div>
  <div class="stat orange"><div class="label">تعدیل / انبارگردانی</div><div class="value">{tot_adj_qty:+d} <small>عدد / جفت</small></div></div>
  <div class="stat purple"><div class="label">{stock_col_title}</div><div class="value">{fmt(tot_stock_qty)} <small>عدد / جفت</small></div>
    <div class="label">ارزش تقریبی: {fmt(tot_stock_val)} تومان</div></div>
</div>

<div class="card">
  <div class="toolbar">
    <h2 style="margin:0">کاردکس تعدادی و ریالی کیف و کفش ({esc(period_title)})</h2>
    <input placeholder="جستجوی مدل کیف یا کفش..." oninput="filterRows(this,'stockTable')">
  </div>
  <div style="overflow-x:auto">
  <table id="stockTable">
    <thead><tr><th>مدل کیف / کفش</th><th>تعداد ورود</th><th>مبلغ کل خرید</th><th>تعدیل</th><th>تعداد فروش</th><th>مبلغ کل فروش</th><th>{stock_col_title}</th><th>میانگین خرید</th><th>میانگین فروش</th><th>سود ناخالص</th></tr></thead>
    <tbody>{trs}</tbody>
  </table></div>
</div>

<div class="two">
  <div class="card">
    <h2>ثبت موجودی اولیه یا تعدیل انبارگردانی</h2>
    <p class="muted">اگر تعدادی کیف یا کفش از قبل در مغازه داشته‌اید (موجودی اول دوره) یا در انبارگردانی کسری/اضافه پیدا شد، با عدد مثبت (+) یا منفی (-) ثبت کنید:</p>
    <div class="grid">
      <div><label>مدل کیف / کفش</label><input id="adjModel" list="modList" placeholder="مثلاً کفش b یا کیف دوشی"></div>
      <div><label>تعداد تغییر (+ ورود / - خروج)</label><input id="adjDelta" inputmode="numeric" placeholder="مثلاً 10 یا -2"></div>
      <div><label>تاریخ (شمسی)</label><input id="adjDate" value="{esc(jalali.today_jdate())}"></div>
      <div><label>علت (موجودی اول دوره، مرجوعی، انبارگردانی...)</label><input id="adjReason" placeholder="موجودی اولیه مغازه"></div>
    </div>
    <datalist id="modList">{model_options(con)}</datalist>
    <div class="actions"><button type="button" class="btn" onclick="saveAdj()">ثبت در انبار</button></div>
    <div id="alert" class="alert"></div>
  </div>
  <div class="card">
    <h2>تاریخچه تعدیل‌های انبار</h2>
    <table><thead><tr><th>تاریخ</th><th>مدل</th><th>تعداد</th><th>علت</th><th></th></tr></thead><tbody>{adj_trs}</tbody></table>
  </div>
</div>"""
    script = r"""
async function saveAdj(){
  const r = await api('/api/save-adjustment', {
    model: v('adjModel'),
    qty_delta: v('adjDelta'),
    jdate: v('adjDate'),
    reason: v('adjReason')
  });
  if(r.ok) location.reload();
  else msg('error', r.errors.join('\n'));
}
async function delAdj(id){
  if(!confirm('این تعدیل انبار حذف شود؟')) return;
  const r = await api('/api/delete-adjustment', {id: id});
  if(r.ok) location.reload();
}
"""
    return layout("کاردکس انبار و ورود/خروج کیف و کفش", "/inventory", body, script, issue_count=len(issues))


def page_excel_pdf(issues):
    today = jalali.today_jdate()
    body = f"""
<div class="two-eq">
  <div class="card">
    <h2>📥 خروجی و به‌روزرسانی دوطرفه با اکسل (.xlsx)</h2>
    <p class="muted">فایل اکسل کامل شامل ۷ شیت (تولیدی‌ها، فاکتورها، ردیف‌های خرید، پرداخت‌ها، هزینه‌ها، موجودی انبار و فروش‌ها) را دانلود کنید، تغییرات را انجام دهید و دوباره آپلود کنید.</p>
    <div class="actions" style="margin-bottom:18px">
      <a class="btn" href="/export.xlsx">📥 دانلود فایل اکسل کامل (hesab.xlsx)</a>
    </div>
    <div class="dropzone">
      <input type="file" id="xlsxFile" accept=".xlsx">
      <button type="button" class="btn" onclick="uploadXlsx()">⬆️ آپلود اکسل و به‌روزرسانی برنامه</button>
    </div>
    <div id="alert" class="alert"></div>
  </div>

  <div class="card">
    <h2>📄 خروجی PDF فارسی برای چاپ و بایگانی</h2>
    <form method="get" action="/report.pdf" style="margin-top:14px">
      <div class="grid">
        <div>
          <label>نوع گزارش</label>
          <select name="kind">
            <option value="all">گزارش جامع کل حساب‌ها، انبار و مانده‌ها</option>
            <option value="day">گزارش روزانه</option>
            <option value="week" selected>گزارش هفتگی</option>
            <option value="month">گزارش ماهانه</option>
            <option value="year">گزارش سالانه</option>
          </select>
        </div>
        <div>
          <label>تاریخ مرجع (شمسی)</label>
          <input name="date" value="{esc(today)}">
        </div>
      </div>
      <div class="actions">
        <button class="btn" type="submit">📄 دانلود فایل PDF</button>
      </div>
    </form>
  </div>
</div>"""
    script = r"""
async function uploadXlsx(){
  const f = document.getElementById('xlsxFile').files[0];
  if(!f){msg('error','ابتدا فایل اکسل (.xlsx) را انتخاب کنید.');return;}
  msg('info','در حال همگام‌سازی فایل اکسل...');
  const b64 = await readB64(f);
  const r = await api('/api/import-xlsx', {file_b64: b64});
  if(r.ok){
    const c = r.counts;
    msg('success', `همگام‌سازی اکسل انجام شد:\n- فاکتورها: ${c.invoices_updated}\n- ردیف‌های خرید: ${c.items_updated}\n- پرداخت‌ها: ${c.payments_updated}\n- هزینه‌ها: ${c.expenses_updated}\n- ردیف‌های فروش: ${c.sales_updated}`);
  } else {
    msg('warn', 'برخی ردیف‌ها خطا داشتند:\n- ' + r.errors.join('\n- '));
  }
}
"""
    return layout("اکسل و PDF", "/excel", body, script, issue_count=len(issues))


def page_logs_settings(con, issues):
    st = extract.ocr_status()
    ai_line = ("<span class='badge ok'>فعال</span> خواندن با هوش مصنوعی روشن است."
               if extract.ai_enabled() else
               "<span class='badge part'>غیرفعال</span> کلید هوش مصنوعی تنظیم نشده؛ فقط OCR محلی.")
    if not st["found"]:
        ocr_line = "<span class='badge due'>Tesseract پیدا نشد</span> فرم‌ها به‌صورت دستی پر می‌شوند."
    elif not st["fas"]:
        ocr_line = "<span class='badge part'>Tesseract هست ولی داده‌ی فارسی (fas) نصب نیست</span>"
    else:
        ocr_line = "<span class='badge ok'>آماده</span> OCR محلی با زبان فارسی فعال است."

    logs = con.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 60").fetchall()
    log_trs = "".join(
        f"<tr><td class='num'>{esc(l['created_at'])}</td><td>{esc(l['entity_type'])}</td>"
        f"<td><span class='badge {'ok' if l['action']=='create' else ('part' if l['action']=='update' else 'due')}'>{esc(l['action'])}</span></td>"
        f"<td>{esc(l['summary'])}</td></tr>"
        for l in logs
    ) or "<tr><td colspan='4' class='muted'>هنوز تغییری ثبت نشده است.</td></tr>"

    hints = con.execute("SELECT * FROM ocr_corrections ORDER BY hit_count DESC, id DESC LIMIT 40").fetchall()
    hint_trs = "".join(
        f"<tr><td>{esc(h['doc_type'])}</td><td>{esc(h['entity_key'])}</td><td>{esc(h['field_name'])}</td>"
        f"<td>{esc(h['raw_value'])}</td><td><b>{esc(h['fixed_value'])}</b></td><td class='num'>{h['hit_count']}</td></tr>"
        for h in hints
    ) or "<tr><td colspan='6' class='muted'>هنوز اصلاح دست‌خطی یاد گرفته نشده است.</td></tr>"

    body = f"""
<div class="two-eq">
  <div class="card">
    <h2>🎨 رنگ برنامه</h2>
    <p class="muted">رنگ و تم ظاهری برنامه را اینجا انتخاب کنید.</p>
    {THEME_BOX}
  </div>
  <div class="card">
    <h2>🔍 وضعیت OCR محلی</h2>
    <p class="muted">{ocr_line}</p>
    <p class="muted">{ai_line}</p>
    <p class="muted">اگر هوش مصنوعی و OCR هر دو در دسترس نباشند، همه‌ی فرم‌ها را دستی پر کنید.</p>
  </div>

  <div class="card">
    <h2>💾 پشتیبان‌گیری (Backup) دیتابیس</h2>
    <p class="muted">برنامه هر روز هنگام اجرا یک نسخه پشتیبان خودکار در پوشه <code>backups/</code> ذخیره می‌کند.</p>
    <div class="actions"><a class="btn" href="/backup.db">⬇️ دانلود فایل پشتیبان دیتابیس (ledger.db)</a></div>
  </div>
</div>

<div class="card">
  <h2>🧠 حافظه یادگیری دست‌خط (فاکتور خرید، هزینه و برگه فروش)</h2>
  <div style="overflow-x:auto">
  <table>
    <thead><tr><th>نوع سند</th><th>تولیدی / فروشنده</th><th>فیلد</th><th>خوانده‌شده اولیه</th><th>اصلاح‌شده</th><th>تکرار</th></tr></thead>
    <tbody>{hint_trs}</tbody>
  </table></div>
</div>

<div class="card">
  <h2>📜 لاگ تغییرات سیستم</h2>
  <div style="overflow-x:auto">
  <table>
    <thead><tr><th>زمان</th><th>بخش</th><th>عملیات</th><th>شرح تغییر</th></tr></thead>
    <tbody>{log_trs}</tbody>
  </table></div>
</div>"""

    script = ""
    return layout("لاگ و تنظیمات", "/logs", body, script, issue_count=len(issues))


def save_invoice_api(con, data):
    inv_id = data.get("id")
    supplier = norm(data.get("supplier"))
    invoice_no = norm(data.get("invoice_no"))
    jdate_raw = norm(data.get("jdate"))
    errs = []
    if not supplier:
        errs.append("نام تولیدی خالی است.")
    if not invoice_no:
        errs.append("شماره فاکتور خالی است.")
    try:
        jdate = jalali.parse_jdate(jdate_raw)
    except ValueError as e:
        jdate = jdate_raw
        errs.append(str(e))

    items = data.get("items") or []
    if not items:
        errs.append("حداقل یک ردیف کالا لازم است.")
    clean_items = []
    for i, it in enumerate(items, 1):
        model = norm(it.get("model"))
        qty = int(it.get("qty") or 0)
        unit = int(it.get("unit_price") or 0)
        pct = float(it.get("discount_pct") or 0)
        if not model:
            errs.append(f"ردیف {i}: مدل کالا خالی است.")
        if qty <= 0 or unit <= 0:
            errs.append(f"ردیف {i}: تعداد و قیمت باید بیشتر از صفر باشند.")
        if pct < 0 or pct > 100:
            errs.append(f"ردیف {i}: درصد تخفیف باید بین ۰ تا ۱۰۰ باشد.")
        clean_items.append({
            "model": model,
            "color": norm(it.get("color")) or None,
            "size_range": norm(it.get("size_range")) or None,
            "qty": qty,
            "unit_price": unit,
            "discount_pct": pct,
        })

    if errs:
        return {"ok": False, "errors": errs}

    dup_query = """SELECT i.id FROM invoices i JOIN suppliers s ON s.id=i.supplier_id
                   WHERE s.name=? AND i.invoice_no=?"""
    dup_params = [supplier, invoice_no]
    if inv_id:
        dup_query += " AND i.id != ?"
        dup_params.append(int(inv_id))
    if con.execute(dup_query, dup_params).fetchone():
        return {"ok": False, "errors": ["این شماره فاکتور برای این تولیدی قبلاً ثبت شده است."]}

    reported_total = data.get("reported_total")
    warnings = extract.check_invoice({"reported_total": reported_total, "total": reported_total, "items": clean_items})

    try:
        buyer = norm(data.get("buyer")) or ledger.DEFAULT_BUYER
        owner = norm(data.get("owner")) or None
        seller_rep = norm(data.get("seller_rep")) or None

        if inv_id:
            ledger.update_invoice(con, int(inv_id), supplier, invoice_no, jdate, seller_rep,
                                  clean_items, buyer=buyer, owner=owner, reported_total=reported_total)
        else:
            ledger.add_invoice(con, supplier, invoice_no, jdate, seller_rep,
                               clean_items, buyer=buyer, owner=owner, reported_total=reported_total)

        if data.get("raw_ocr"):
            fixed_snapshot = {
                "supplier": supplier,
                "owner": owner,
                "seller_rep": seller_rep,
                "items": clean_items,
            }
            ledger.record_ocr_learning(con, "invoice", supplier, data["raw_ocr"], fixed_snapshot)

        con.commit()
    except (sqlite3.Error, ValueError) as e:
        con.rollback()
        return {"ok": False, "errors": [f"خطا در ذخیره: {e}"]}
    return {"ok": True, "errors": [], "warnings": warnings}


def save_payment_api(con, data):
    pay_id = data.get("id")
    supplier = norm(data.get("supplier"))
    errs = []
    if not supplier:
        errs.append("نام تولیدی خالی است.")
    else:
        row = con.execute("SELECT id FROM suppliers WHERE name=?", (supplier,)).fetchone()
        if not row:
            errs.append("تولیدی پیدا نشد. نام را از لیست انتخاب کنید.")
    try:
        amount = int(norm(data.get("amount")).replace(",", ""))
        if amount <= 0:
            raise ValueError
    except ValueError:
        amount = 0
        errs.append("مبلغ باید عدد مثبت باشد.")
    try:
        jdate = jalali.parse_jdate(data.get("jdate"))
    except ValueError as e:
        jdate = ""
        errs.append(str(e))
    if errs:
        return {"ok": False, "errors": errs}

    tracking = norm(data.get("tracking")) or None
    note = norm(data.get("note")) or None
    try:
        if pay_id:
            ledger.update_payment(con, int(pay_id), supplier, jdate, amount, tracking, note)
        else:
            ledger.add_payment(con, supplier, jdate, amount, tracking, note)
        con.commit()
    except (sqlite3.Error, ValueError) as e:
        con.rollback()
        return {"ok": False, "errors": [f"خطا در ذخیره پرداخت: {e}"]}
    return {"ok": True, "errors": []}


def save_expense_api(con, data):
    exp_id = data.get("id")
    category = norm(data.get("category"))
    errs = []
    if not category:
        errs.append("دسته‌بندی هزینه خالی است.")
    try:
        amount = int(norm(data.get("amount")).replace(",", ""))
        if amount <= 0:
            raise ValueError
    except ValueError:
        amount = 0
        errs.append("مبلغ هزینه باید عدد مثبت باشد.")
    try:
        jdate = jalali.parse_jdate(data.get("jdate"))
    except ValueError as e:
        jdate = ""
        errs.append(str(e))
    if errs:
        return {"ok": False, "errors": errs}

    vendor = norm(data.get("vendor")) or None
    tracking = norm(data.get("tracking")) or None
    note = norm(data.get("note")) or None
    try:
        if exp_id:
            ledger.update_expense(con, int(exp_id), category, jdate, amount, vendor, tracking, note)
        else:
            ledger.add_expense(con, category, jdate, amount, vendor, tracking, note)
        if data.get("raw_ocr"):
            ledger.record_ocr_learning(
                con, "expense", category, data["raw_ocr"],
                {"category": category, "vendor": vendor}
            )
        con.commit()
    except (sqlite3.Error, ValueError) as e:
        con.rollback()
        return {"ok": False, "errors": [f"خطا در ذخیره هزینه: {e}"]}
    return {"ok": True, "errors": []}


def save_sale_api(con, data):
    sale_id = data.get("id")
    errs = []
    try:
        jdate = jalali.parse_jdate(data.get("jdate"))
    except ValueError as e:
        jdate = ""
        errs.append(str(e))

    items = data.get("items") or []
    if not items:
        errs.append("حداقل یک ردیف فروش لازم است.")
    clean_items = []
    for i, it in enumerate(items, 1):
        model = norm(it.get("model"))
        qty = int(it.get("qty") or 0)
        price = int(it.get("sale_price") or 0)
        disc = int(it.get("discount") or 0)
        if not model:
            errs.append(f"ردیف {i}: مدل کیف یا کفش خالی است.")
        if qty <= 0 or price <= 0:
            errs.append(f"ردیف {i}: تعداد و قیمت فروش باید بیشتر از صفر باشند.")
        clean_items.append({
            "model": model,
            "color": norm(it.get("color")) or None,
            "size_range": norm(it.get("size_range")) or None,
            "qty": qty,
            "sale_price": price,
            "discount": disc,
        })
    if errs:
        return {"ok": False, "errors": errs}

    reported_total = data.get("reported_total")
    warnings = extract.check_sale({"reported_total": reported_total, "items": clean_items})
    staff_name = norm(data.get("staff_name")) or None
    note = norm(data.get("note")) or None

    try:
        if sale_id:
            ledger.update_daily_sale(con, int(sale_id), jdate, clean_items, staff_name, reported_total, note)
        else:
            ledger.add_daily_sale(con, jdate, clean_items, staff_name, reported_total, note)
        if data.get("raw_ocr"):
            ledger.record_ocr_learning(
                con, "sale", staff_name or "فروش_روزانه", data["raw_ocr"],
                {"staff_name": staff_name, "items": clean_items}
            )
        con.commit()
    except (sqlite3.Error, ValueError) as e:
        con.rollback()
        return {"ok": False, "errors": [f"خطا در ثبت فروش: {e}"]}
    return {"ok": True, "errors": [], "warnings": warnings}


def export_xlsx(con):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="0F766E")
    head_font = Font(bold=True, color="FFFFFF")

    def sheet(ws, headers, rows):
        ws.append(headers)
        for c in ws[1]:
            c.fill, c.font = head_fill, head_font
        for r in rows:
            ws.append(list(r))
        ws.freeze_panes = "A2"
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 18
        ws.sheet_view.rightToLeft = True

    ws = wb.active
    ws.title = "مانده‌ها"
    sheet(ws, ["تولیدی", "تعداد خرید", "مبلغ خرید", "تعداد فروش محصولاتش", "مبلغ فروش محصولاتش", "پرداختی ما", "مانده بدهی"],
          [(r["name"], r["bought_qty"], r["invoiced"], r["sold_qty"], r["sold_amount"], r["paid"], r["balance"])
           for r in ledger.supplier_stats(con)])

    sheet(wb.create_sheet("فاکتورها"),
          ["ID", "تولیدی", "شماره فاکتور", "تاریخ", "خریدار", "مسئول فروش", "جمع", "تخفیف", "مبلغ نهایی"],
          con.execute("""SELECT i.id, s.name, i.invoice_no, i.jdate, i.buyer, i.seller_rep,
                                i.subtotal, i.discount, i.total
                         FROM invoices i JOIN suppliers s ON s.id=i.supplier_id
                         ORDER BY s.name, i.jdate, i.invoice_no""").fetchall())

    sheet(wb.create_sheet("ردیف‌ها"),
          ["ID", "تولیدی", "شماره فاکتور", "تاریخ", "مدل", "رنگ", "سایز", "تعداد", "قیمت واحد",
           "درصد تخفیف", "مبلغ تخفیف", "مبلغ نهایی", "قیمت واحد بعد از تخفیف"],
          [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10], r[11],
            round(r[11] / r[7]) if r[7] else 0)
           for r in con.execute("""SELECT it.id, s.name, i.invoice_no, i.jdate, it.model, it.color, it.size_range,
                                          it.qty, it.unit_price, it.discount_pct, it.discount, it.line_total
                                   FROM invoice_items it JOIN invoices i ON i.id=it.invoice_id
                                   JOIN suppliers s ON s.id=i.supplier_id
                                   ORDER BY s.name, i.jdate, i.invoice_no""")])

    sheet(wb.create_sheet("پرداخت‌ها"),
          ["ID", "تولیدی", "تاریخ", "مبلغ", "شماره پیگیری", "توضیحات"],
          con.execute("""SELECT p.id, s.name, p.jdate, p.amount, p.tracking, p.note
                         FROM payments p JOIN suppliers s ON s.id=p.supplier_id
                         ORDER BY p.jdate, p.id""").fetchall())

    sheet(wb.create_sheet("هزینه‌ها"),
          ["ID", "دسته‌بندی", "تاریخ", "مبلغ", "طرف حساب", "شماره پیگیری", "توضیحات"],
          con.execute("""SELECT e.id, c.name, e.jdate, e.amount, e.vendor, e.tracking, e.note
                         FROM expenses e JOIN expense_categories c ON c.id=e.category_id
                         ORDER BY e.jdate, e.id""").fetchall())

    sheet(wb.create_sheet("موجودی_انبار"),
          ["مدل کیف/کفش", "تعداد ورود", "مبلغ خرید", "تعدیل", "تعداد فروش", "مبلغ فروش", "موجودی فعلی", "میانگین خرید", "میانگین فروش", "سود ناخالص"],
          [(x["model"], x["bought_qty"], x["bought_amount"], x["adj_qty"], x["sold_qty"], x["sold_amount"], x["stock_qty"],
            x["avg_buy"], x["avg_sell"], x["gross_profit"]) for x in ledger.inventory_summary(con)])

    sheet(wb.create_sheet("فروش‌ها"),
          ["ID", "تاریخ", "فروشنده", "مدل", "رنگ", "سایز", "تعداد", "قیمت فروش", "تخفیف", "جمع ردیف"],
          con.execute("""SELECT si.id, ds.jdate, ds.staff_name, si.model, si.color, si.size_range,
                                si.qty, si.sale_price, si.discount, si.line_total
                         FROM sale_items si JOIN daily_sales ds ON ds.id=si.sale_id
                         ORDER BY ds.jdate, si.id""").fetchall())

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


ARABIC_FORMS = {
    "\u0622": ("\uFE81", "\uFE82", "\uFE81", "\uFE82"),
    "\u0627": ("\uFE8D", "\uFE8E", "\uFE8D", "\uFE8E"),
    "\u0628": ("\uFE8F", "\uFE90", "\uFE91", "\uFE92"),
    "\u067E": ("\uFB56", "\uFB57", "\uFB58", "\uFB59"),
    "\u062A": ("\uFE95", "\uFE96", "\uFE97", "\uFE98"),
    "\u062B": ("\uFE99", "\uFE9A", "\uFE9B", "\uFE9C"),
    "\u062C": ("\uFE9D", "\uFE9E", "\uFE9F", "\uFEA0"),
    "\u0686": ("\uFB7A", "\uFB7B", "\uFB7C", "\uFB7D"),
    "\u062D": ("\uFEA1", "\uFEA2", "\uFEA3", "\uFEA4"),
    "\u062E": ("\uFEA5", "\uFEA6", "\uFEA7", "\uFEA8"),
    "\u062F": ("\uFEA9", "\uFEAA", "\uFEA9", "\uFEAA"),
    "\u0630": ("\uFEAB", "\uFEAC", "\uFEAB", "\uFEAC"),
    "\u0631": ("\uFEAD", "\uFEAE", "\uFEAD", "\uFEAE"),
    "\u0632": ("\uFEAF", "\uFEB0", "\uFEAF", "\uFEB0"),
    "\u0698": ("\uFB8A", "\uFB8B", "\uFB8A", "\uFB8B"),
    "\u0633": ("\uFEB1", "\uFEB2", "\uFEB3", "\uFEB4"),
    "\u0634": ("\uFEB5", "\uFEB6", "\uFEB7", "\uFEB8"),
    "\u0635": ("\uFEB9", "\uFEBA", "\uFEBB", "\uFEBC"),
    "\u0636": ("\uFEBD", "\uFEBE", "\uFEBF", "\uFEC0"),
    "\u0637": ("\uFEC1", "\uFEC2", "\uFEC3", "\uFEC4"),
    "\u0638": ("\uFEC5", "\uFEC6", "\uFEC7", "\uFEC8"),
    "\u0639": ("\uFEC9", "\uFECA", "\uFECB", "\uFECC"),
    "\u063A": ("\uFECD", "\uFECE", "\uFECD", "\uFED0"),
    "\u0641": ("\uFED1", "\uFED2", "\uFED3", "\uFED4"),
    "\u0642": ("\uFED5", "\uFED6", "\uFED7", "\uFED8"),
    "\u06A9": ("\uFB8E", "\uFB8F", "\uFB90", "\uFB91"),
    "\u0643": ("\uFB8E", "\uFB8F", "\uFB90", "\uFB91"),
    "\u06AF": ("\uFB92", "\uFB93", "\uFB94", "\uFB95"),
    "\u0644": ("\uFEDD", "\uFEDE", "\uFEDF", "\uFEE0"),
    "\u0645": ("\uFEE1", "\uFEE2", "\uFEE3", "\uFEE4"),
    "\u0646": ("\uFEE5", "\uFEE6", "\uFEE7", "\uFEE8"),
    "\u0648": ("\uFEED", "\uFEEE", "\uFEED", "\uFEEE"),
    "\u0647": ("\uFEE9", "\uFEEA", "\uFEEB", "\uFEEC"),
    "\u06CC": ("\uFBFC", "\uFBFD", "\uFBFE", "\uFBFF"),
    "\u064A": ("\uFBFC", "\uFBFD", "\uFBFE", "\uFBFF"),
    "\u0626": ("\uFE89", "\uFE8A", "\uFE8B", "\uFE8C"),
}
NON_CONNECTING_LEFT = {"\u0622", "\u0627", "\u062F", "\u0630", "\u0631", "\u0632", "\u0698", "\u0648"}


def shape_persian_line(text):
    s = str(text or "")
    chars = list(s)
    shaped = []
    n = len(chars)
    for i, ch in enumerate(chars):
        if ch not in ARABIC_FORMS:
            shaped.append(ch)
            continue
        prev_c = chars[i - 1] if i > 0 else ""
        next_c = chars[i + 1] if i + 1 < n else ""
        can_prev = (prev_c in ARABIC_FORMS) and (prev_c not in NON_CONNECTING_LEFT)
        can_next = (next_c in ARABIC_FORMS) and (ch not in NON_CONNECTING_LEFT)
        forms = ARABIC_FORMS[ch]
        if can_prev and can_next:
            shaped.append(forms[3])
        elif can_prev:
            shaped.append(forms[1])
        elif can_next:
            shaped.append(forms[2])
        else:
            shaped.append(forms[0])

    tokens = re.findall(r"[0-9A-Za-z/,.:%-]+|[^0-9A-Za-z/,.:%-]+", "".join(shaped))
    out = []
    for tok in reversed(tokens):
        if re.match(r"^[0-9A-Za-z/,.:%-]+$", tok):
            out.append(tok)
        else:
            out.append(tok[::-1])
    return "".join(out)


def _read_ttf_metrics(ttf_bytes):
    import struct
    num_tables = struct.unpack(">H", ttf_bytes[4:6])[0]
    tables = {}
    for i in range(num_tables):
        off = 12 + i * 16
        tag = ttf_bytes[off:off + 4].decode("ascii")
        t_off, t_len = struct.unpack(">II", ttf_bytes[off + 8:off + 16])
        tables[tag] = (t_off, t_len)

    head_off = tables["head"][0]
    units_per_em = struct.unpack(">H", ttf_bytes[head_off + 18:head_off + 20])[0]
    hhea_off = tables["hhea"][0]
    num_hmetrics = struct.unpack(">H", ttf_bytes[hhea_off + 34:hhea_off + 36])[0]

    hmtx_off = tables["hmtx"][0]
    adv_widths = []
    for i in range(num_hmetrics):
        w = struct.unpack(">H", ttf_bytes[hmtx_off + i * 4:hmtx_off + i * 4 + 2])[0]
        adv_widths.append(round(w * 1000 / units_per_em))

    cmap_off = tables["cmap"][0]
    num_sub = struct.unpack(">H", ttf_bytes[cmap_off + 2:cmap_off + 4])[0]
    sub_off = None
    for i in range(num_sub):
        rec = cmap_off + 4 + i * 8
        pid, eid, s_off = struct.unpack(">HHI", ttf_bytes[rec:rec + 8])
        if (pid == 3 and eid == 1) or pid == 0:
            sub_off = cmap_off + s_off
            break

    char_to_gid = {}
    if sub_off is not None:
        fmt_id = struct.unpack(">H", ttf_bytes[sub_off:sub_off + 2])[0]
        if fmt_id == 4:
            seg_count = struct.unpack(">H", ttf_bytes[sub_off + 6:sub_off + 8])[0] // 2
            end_codes = struct.unpack(f">{seg_count}H", ttf_bytes[sub_off + 14:sub_off + 14 + 2 * seg_count])
            start_off = sub_off + 16 + 2 * seg_count
            start_codes = struct.unpack(f">{seg_count}H", ttf_bytes[start_off:start_off + 2 * seg_count])
            delta_off = start_off + 2 * seg_count
            id_deltas = struct.unpack(f">{seg_count}h", ttf_bytes[delta_off:delta_off + 2 * seg_count])
            range_off = delta_off + 2 * seg_count
            id_range_offsets = struct.unpack(f">{seg_count}H", ttf_bytes[range_off:range_off + 2 * seg_count])
            for i in range(seg_count):
                sc, ec, delta, ro = start_codes[i], end_codes[i], id_deltas[i], id_range_offsets[i]
                if sc == 0xFFFF:
                    break
                for cp in range(sc, ec + 1):
                    if ro == 0:
                        gid = (cp + delta) & 0xFFFF
                    else:
                        idx_addr = range_off + 2 * i + ro + 2 * (cp - sc)
                        gid = struct.unpack(">H", ttf_bytes[idx_addr:idx_addr + 2])[0]
                        if gid != 0:
                            gid = (gid + delta) & 0xFFFF
                    if gid != 0:
                        char_to_gid[cp] = gid
    return char_to_gid, adv_widths


def build_persian_pdf(lines):
    font_path = STATIC / "fonts" / "Vazir.ttf"
    if not font_path.exists():
        return b""
    ttf_bytes = font_path.read_bytes()
    char_to_gid, adv_widths = _read_ttf_metrics(ttf_bytes)

    pages_ops = []
    cur_ops = []
    y = 790
    for text, size, bold in lines:
        if y < 55:
            pages_ops.append("\n".join(cur_ops))
            cur_ops = []
            y = 790
        shaped = shape_persian_line(text)
        hex_gids = []
        total_w = 0
        for ch in shaped:
            gid = char_to_gid.get(ord(ch), 0)
            hex_gids.append(f"{gid:04X}")
            w = adv_widths[gid] if gid < len(adv_widths) else 500
            total_w += w
        text_width_pt = (total_w * size) / 1000.0
        x = max(40.0, 555.0 - text_width_pt)
        cur_ops.append(f"BT /F1 {size} Tf 1 0 0 1 {x:.1f} {y:.1f} Tm <{''.join(hex_gids)}> Tj ET")
        y -= (size + 8)
    if cur_ops or not pages_ops:
        pages_ops.append("\n".join(cur_ops))

    objs = []

    def add_obj(data_bytes):
        objs.append(data_bytes)
        return len(objs)

    add_obj(b"")
    add_obj(b"")

    comp_ttf = zlib.compress(ttf_bytes)
    font_stream_id = add_obj(
        f"<< /Length {len(comp_ttf)} /Length1 {len(ttf_bytes)} /Filter /FlateDecode >>\nstream\n".encode()
        + comp_ttf + b"\nendstream"
    )

    fd_id = add_obj(
        f"<< /Type /FontDescriptor /FontName /Vazir /Flags 32 /FontBBox [-200 -300 1200 1000] "
        f"/ItalicAngle 0 /Ascent 900 /Descent -250 /CapHeight 700 /StemV 80 /FontFile2 {font_stream_id} 0 R >>".encode()
    )

    w_entries = [f"{gid} [{w}]" for gid, w in enumerate(adv_widths)]
    w_str = " ".join(w_entries)

    cid_id = add_obj(
        f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Vazir /CIDToGIDMap /Identity "
        f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
        f"/FontDescriptor {fd_id} 0 R /DW 500 /W [{w_str}] >>".encode()
    )

    font_id = add_obj(
        f"<< /Type /Font /Subtype /Type0 /BaseFont /Vazir /Encoding /Identity-H "
        f"/DescendantFonts [{cid_id} 0 R] >>".encode()
    )

    page_ids = []
    for ops in pages_ops:
        ops_bytes = ops.encode("ascii")
        content_id = add_obj(f"<< /Length {len(ops_bytes)} >>\nstream\n".encode() + ops_bytes + b"\nendstream")
        p_id = add_obj(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>".encode()
        )
        page_ids.append(p_id)

    kids_str = " ".join(f"{pid} 0 R" for pid in page_ids)
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[1] = f"<< /Type /Pages /Kids [{kids_str}] /Count {len(page_ids)} >>".encode()

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for idx, obj in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{idx} 0 obj\n".encode())
        out.write(obj)
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF".encode())
    return out.getvalue()


def generate_report_pdf(con, query_params):
    kind = query_params.get("kind", ["all"])[0]
    ref = query_params.get("date", [jalali.today_jdate()])[0]
    lines = [
        ("گزارش جامع حسابرسی فروشگاه کیف و کفش", 16, True),
        (f"تاریخ چاپ گزارش: {jalali.today_jdate()}", 11, False),
        ("------------------------------------------------------------", 10, False),
    ]
    if kind in ("day", "week", "month", "year"):
        s_d, e_d, title = jalali.period_range(kind, ref)
        lines.append((f"بازه گزارش: {title} ({s_d} تا {e_d})", 12, True))
        inv_s = con.execute("SELECT COUNT(*) AS c, COALESCE(SUM(total),0) AS t FROM invoices WHERE jdate>=? AND jdate<=?", (s_d, e_d)).fetchone()
        sal_s = con.execute("SELECT COALESCE(SUM(total_qty),0) AS q, COALESCE(SUM(total_amount),0) AS t FROM daily_sales WHERE jdate>=? AND jdate<=?", (s_d, e_d)).fetchone()
        pay_s = con.execute("SELECT COALESCE(SUM(amount),0) AS t FROM payments WHERE jdate>=? AND jdate<=?", (s_d, e_d)).fetchone()
        exp_s = con.execute("SELECT COALESCE(SUM(amount),0) AS t FROM expenses WHERE jdate>=? AND jdate<=?", (s_d, e_d)).fetchone()
        lines.append((f"خرید دوره: {fmt(inv_s['t'])} تومان  |  فروش دوره ({sal_s['q']} عدد): {fmt(sal_s['t'])} تومان", 11, False))
        lines.append((f"پرداخت به تولیدی‌ها: {fmt(pay_s['t'])} تومان  |  هزینه‌های مغازه: {fmt(exp_s['t'])} تومان", 11, False))
        lines.append(("------------------------------------------------------------", 10, False))

    lines.append(("مانده حساب و عملکرد تولیدی‌ها (تومان):", 13, True))
    for r in ledger.supplier_stats(con):
        lines.append((
            f"• {r['name']} | خرید: {fmt(r['invoiced'])} | فروش محصولاتش: {fmt(r['sold_amount'])} | پرداختی: {fmt(r['paid'])} | مانده: {fmt(r['balance'])}",
            9.5, False
        ))

    lines.append(("------------------------------------------------------------", 10, False))
    lines.append(("وضعیت موجودی انبار (تعداد / مبلغ):", 13, True))
    for it in ledger.inventory_summary(con):
        lines.append((
            f"• {it['model']} | ورود: {it['bought_qty']} ({fmt(it['bought_amount'])}) | فروش: {it['sold_qty']} ({fmt(it['sold_amount'])}) | موجودی: {it['stock_qty']}",
            9.5, False
        ))

    issues = ledger.detect_all_discrepancies(con)
    lines.append(("------------------------------------------------------------", 10, False))
    lines.append((f"مغایرت‌ها و هشدارهای حسابرسی ({len(issues)} مورد):", 13, True))
    if not issues:
        lines.append(("• هیچ مغایرتی ثبت نشده است.", 10, False))
    else:
        for iss in issues[:20]:
            lines.append((f"• [{iss['section']}] {iss['title']}: {iss['detail']}", 9, False))

    return build_persian_pdf(lines)


MANIFEST_JSON = json.dumps({
    "name": "حسابرسی فروشگاه کیف و کفش",
    "short_name": "حسابرسی",
    "start_url": "/",
    "display": "standalone",
    "background_color": "#0f766e",
    "theme_color": "#0f766e",
    "dir": "rtl",
    "lang": "fa"
}, ensure_ascii=False).replace('</', '<\\/')

SW_JS = "self.addEventListener('fetch', function(e){});"


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="text/html; charset=utf-8", headers=None):
        inject = getattr(self, "_review_inject", "")
        if inject and isinstance(body, str) and "</body>" in body:
            body = body.replace("</body>", inject + "</body>", 1)
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        if getattr(self, "_extra", None) and isinstance(obj, dict):
            obj = dict(obj, **self._extra)
        self._send(code, json.dumps(obj, ensure_ascii=False).replace('</', '<\\/'), "application/json; charset=utf-8")

    def _redirect(self, location, headers=None):
        h = {"Location": location}
        h.update(headers or {})
        self._send(302, b"", "text/plain; charset=utf-8", h)

    def _authed(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "sid" and hmac.compare_digest(v, SESSION):
                return True
        return False

    def _static(self, path):
        rel = path[len("/static/"):]
        target = (STATIC / rel).resolve()
        if STATIC.resolve() not in target.parents or not target.is_file():
            self._send(404, "not found", "text/plain; charset=utf-8")
            return
        ctype = "font/ttf" if target.suffix == ".ttf" else "application/octet-stream"
        self._send(200, target.read_bytes(), ctype, {"Cache-Control": "max-age=86400"})

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/manifest.json":
            return self._send(200, MANIFEST_JSON, "application/manifest+json; charset=utf-8")
        if path == "/sw.js":
            return self._send(200, SW_JS, "application/javascript; charset=utf-8")
        if path.startswith("/static/"):
            return self._static(path)
        if path == "/login":
            return self._send(200, login_page())
        if path == "/logout":
            return self._redirect("/login", {"Set-Cookie": "sid=; Max-Age=0; Path=/; HttpOnly"})
        if not self._authed():
            return self._redirect("/login")

        con = ledger.connect()
        try:
            self._review_inject = review_script(con, path, qs)
            issues = ledger.detect_all_discrepancies(con)
            if path == "/":
                self._send(200, page_home(con, issues))
            elif path == "/dashboard":
                self._send(200, page_dashboard(con, issues))
            elif path == "/discrepancies":
                self._send(200, page_discrepancies(issues))
            elif path == "/batch":
                self._send(200, page_batch())
            elif path in ("/review", "/batch"):
                self._redirect("/invoice/new")
            elif path == "/documents/edit":
                self._send(200, page_document_edit(con, qs, issues))
            elif path == "/documents":
                self._send(200, page_documents(con, qs))
            elif path == "/documents/file":
                doc_id = (qs.get("id", ["0"])[0] or "0")
                doc = con.execute("SELECT rel_path FROM documents WHERE id = ?", (int(doc_id) if doc_id.isdigit() else 0,)).fetchone()
                fp = (ledger.ARCHIVE_ROOT / doc["rel_path"]).resolve() if doc else None
                root = ledger.ARCHIVE_ROOT.resolve()
                if not fp or root not in fp.parents or not fp.exists():
                    self._send(404, "پیدا نشد", "text/plain; charset=utf-8")
                else:
                    ctype = {".png": "image/png", ".webp": "image/webp"}.get(fp.suffix.lower(), "image/jpeg")
                    self._send(200, fp.read_bytes(), ctype)
            elif path == "/reports":
                self._send(200, page_reports(con, qs, issues))
            elif path == "/invoice/new":
                self._send(200, page_invoice_form(con, issues, None))
            elif path == "/invoice/edit":
                inv_id = int(qs.get("id", [0])[0] or 0)
                self._send(200, page_invoice_form(con, issues, inv_id))
            elif path == "/invoices":
                self._send(200, page_invoices(con, issues))
            elif path == "/payment/new":
                self._send(200, page_payment_form(con, issues, None))
            elif path == "/payment/edit":
                pay_id = int(qs.get("id", [0])[0] or 0)
                self._send(200, page_payment_form(con, issues, pay_id))
            elif path == "/expenses":
                edit_id = int(qs.get("edit", [0])[0] or 0) or None
                self._send(200, page_expenses(con, issues, edit_id))
            elif path == "/sales":
                self._send(200, page_sales(con, qs, issues))
            elif path == "/inventory":
                self._send(200, page_inventory(con, qs, issues))
            elif path == "/excel":
                self._send(200, page_excel_pdf(issues))
            elif path == "/logs":
                self._send(200, page_logs_settings(con, issues))
            elif path == "/export.xlsx":
                self._send(200, export_xlsx(con),
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           {"Content-Disposition": "attachment; filename=hesab.xlsx"})
            elif path == "/report.xlsx":
                self._send(200, export_period_xlsx(con, qs),
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           {"Content-Disposition": "attachment; filename=gozaresh.xlsx"})
            elif path == "/report.pdf":
                pdf_bytes = generate_report_pdf(con, qs)
                self._send(200, pdf_bytes, "application/pdf",
                           {"Content-Disposition": "attachment; filename=gozaresh.pdf"})
            elif path == "/backup.db":
                if ledger.DB_PATH.exists():
                    today_tag = jalali.today_jdate().replace("/", "-")
                    self._send(200, ledger.DB_PATH.read_bytes(), "application/octet-stream",
                               {"Content-Disposition": f"attachment; filename=ledger_{today_tag}.db"})
                else:
                    self._send(404, "فایل دیتابیس پیدا نشد.")
            else:
                self._send(404, layout("یافت نشد", "", "<p>صفحه پیدا نشد.</p>", issue_count=len(issues)))
        finally:
            con.close()

    def do_POST(self):
        path = urlparse(self.path).path
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))

        if path == "/bale/webhook":
            try:
                import bale_webhook
            except ImportError:
                return self._json(500, {"ok": False, "errors": ["فایل bale_webhook.py پیدا نشد."]})
            if not bale_webhook.verify_secret(self.headers):
                return self._json(403, {"ok": False, "errors": ["Forbidden"]})
            try:
                payload = json.loads(raw.decode("utf-8") or "{}")
                bale_webhook.process_update(payload)
                return self._json(200, {"ok": True})
            except Exception as e:
                return self._json(500, {"ok": False, "errors": [str(e)]})

        if path == "/login":
            pw = parse_qs(raw.decode("utf-8", errors="replace")).get("password", [""])[0]
            if hmac.compare_digest(pw, PASSWORD):
                return self._redirect("/", {"Set-Cookie": f"sid={SESSION}; Path=/; HttpOnly; SameSite=Strict"})
            return self._send(401, login_page("رمز اشتباه است."))

        if not self._authed():
            if path.startswith("/api/"):
                return self._json(401, {"ok": False, "errors": ["ابتدا وارد شوید."]})
            return self._redirect("/login")

        con = ledger.connect()
        try:
            if path == "/api/archive-upload":
                req = json.loads(raw)
                img = base64.b64decode(req["image"])
                dup_msg, doc_id = ledger.store_pending_document(
                    con, img, req.get("media_type", "image/jpeg"), req.get("doc_type", "invoice"))
                if dup_msg:
                    self._json(200, {"ok": False, "errors": [dup_msg]})
                else:
                    self._json(200, {"ok": True, "doc_id": doc_id, "errors": []})

            elif path == "/api/document-meta":
                req = json.loads(raw)
                doc_id = int(req["id"])
                row = con.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
                if not row:
                    self._json(200, {"ok": False, "errors": ["سند پیدا نشد."]})
                else:
                    entity = norm(req.get("entity") or "").strip()
                    ref = norm(req.get("ref") or "").strip()
                    jd_raw = norm(req.get("jdate") or "").strip()
                    jdate = ""
                    if jd_raw:
                        try:
                            jdate = jalali.parse_jdate(jd_raw, allow_future=True)
                        except ValueError:
                            self._json(200, {"ok": False, "errors": ["تاریخ معتبر نیست. مثلاً 1405/09/11 بنویسید."]})
                            return
                    if req.get("finalize") and not entity:
                        self._json(200, {"ok": False, "errors": ["برای بایگانی، نام تولیدی یا مبنا را وارد کنید."]})
                        return
                    ledger.update_document_meta(con, doc_id, entity, ref, jdate)
                    if req.get("finalize"):
                        ledger.finalize_document(con, doc_id, row["doc_type"], entity, ref, jdate)
                    con.commit()
                    self._json(200, {"ok": True, "errors": []})

            elif path == "/api/batch-item":
                req = json.loads(raw)
                img = base64.b64decode(req["image"])
                media = req.get("media_type", "image/jpeg")
                doc_type = req.get("doc_type", "invoice")
                dup_msg, doc_id = ledger.store_pending_document(con, img, media, doc_type)
                if dup_msg:
                    self._json(200, {"ok": False, "errors": [dup_msg]})
                else:
                    try:
                        extractor = {"invoice": extract.extract_invoice, "payment": extract.extract_payment,
                                     "expense": extract.extract_expense, "sale": extract.extract_sale}[doc_type]
                        data = extractor(img, _ext_for(media))
                        warnings = []
                        if doc_type == "invoice":
                            warnings = extract.check_invoice(data)
                        elif doc_type == "sale":
                            warnings = extract.check_sale(data)
                        entity, ref, jdate = document_fields(doc_type, data)
                        ledger.save_extracted(con, doc_id, data, None, entity, ref, jdate)
                        con.commit()
                        self._json(200, {"ok": True, "doc_id": doc_id, "summary": batch_summary(doc_type, data),
                                         "errors": warnings})
                    except Exception as e:
                        ledger.save_extracted(con, doc_id, None, str(e), None, None, None)
                        con.commit()
                        self._json(200, {"ok": True, "doc_id": doc_id, "summary": "", "errors": ["خوانده نشد: " + str(e)]})

            elif path in ("/api/extract-invoice", "/api/extract-payment", "/api/extract-expense", "/api/extract-sale"):
                req = json.loads(raw)
                img = base64.b64decode(req["image"])
                media = req.get("media_type", "image/jpeg")
                doc_kind = path.rsplit("-", 1)[-1]
                dup_msg, doc_id = ledger.store_pending_document(con, img, media, doc_kind)
                if dup_msg:
                    return self._json(200, {"ok": False, "errors": [dup_msg]})
                self._extra = {"doc_id": doc_id}
                try:
                    if path.endswith("invoice"):
                        sup_hint = norm(req.get("supplier"))
                        hints = ledger.get_ocr_hints(con, "invoice", sup_hint)
                        inv = extract.extract_invoice(img, _ext_for(media), hints=hints)
                        if not sup_hint and inv.get("supplier"):
                            more_hints = ledger.get_ocr_hints(con, "invoice", inv["supplier"])
                            if more_hints:
                                inv = extract.extract_invoice(img, _ext_for(media), hints=more_hints)
                        self._json(200, {"ok": True, "invoice": inv, "errors": extract.check_invoice(inv)})
                    elif path.endswith("payment"):
                        pay = extract.extract_payment(img, _ext_for(media))
                        errs = []
                        if pay.get("ai_error"):
                            errs.append("خواندن با هوش مصنوعی ناموفق بود و OCR محلی استفاده شد: " + pay["ai_error"])
                        if not pay.get("supplier"):
                            errs.append("نام تولیدی روی رسید خوانده نشد.")
                        if not pay.get("amount"):
                            errs.append("مبلغ روی رسید خوانده نشد.")
                        if pay.get("unit_seen") == "rial":
                            errs.append("رسید به ریال بود و مبلغ بر ۱۰ تقسیم شد. آن را بررسی کنید.")
                        self._json(200, {"ok": True, "payment": pay, "errors": errs})
                    elif path.endswith("expense"):
                        cat_hint = norm(req.get("category"))
                        hints = ledger.get_ocr_hints(con, "expense", cat_hint)
                        exp = extract.extract_expense(img, _ext_for(media), hints=hints)
                        errs = []
                        if exp.get("ai_error"):
                            errs.append("خواندن با هوش مصنوعی ناموفق بود و OCR محلی استفاده شد: " + exp["ai_error"])
                        if not exp.get("amount"):
                            errs.append("مبلغ روی فاکتور/رسید خوانده نشد.")
                        if exp.get("unit_seen") == "rial":
                            errs.append("مبلغ به ریال بود و بر ۱۰ تقسیم شد. آن را بررسی کنید.")
                        self._json(200, {"ok": True, "expense": exp, "errors": errs})
                    else:
                        staff_hint = norm(req.get("staff_name")) or "فروش_روزانه"
                        hints = ledger.get_ocr_hints(con, "sale", staff_hint)
                        sale = extract.extract_sale(img, _ext_for(media), hints=hints)
                        self._json(200, {"ok": True, "sale": sale, "errors": extract.check_sale(sale)})
                except Exception as e:
                    self._json(500, {"ok": False, "errors": [str(e)]})

            elif path == "/api/save-invoice":
                self._json(200, save_with_archive(con, "invoice", save_invoice_api, json.loads(raw)))

            elif path == "/api/delete-invoice":
                req = json.loads(raw)
                ledger.delete_invoice(con, int(req["id"]))
                con.commit()
                self._json(200, {"ok": True, "errors": []})

            elif path == "/api/save-payment":
                self._json(200, save_with_archive(con, "payment", save_payment_api, json.loads(raw)))

            elif path == "/api/delete-payment":
                req = json.loads(raw)
                ledger.delete_payment(con, int(req["id"]))
                con.commit()
                self._json(200, {"ok": True, "errors": []})

            elif path == "/api/save-expense":
                self._json(200, save_with_archive(con, "expense", save_expense_api, json.loads(raw)))

            elif path == "/api/delete-expense":
                req = json.loads(raw)
                ledger.delete_expense(con, int(req["id"]))
                con.commit()
                self._json(200, {"ok": True, "errors": []})

            elif path == "/api/save-sale":
                self._json(200, save_with_archive(con, "sale", save_sale_api, json.loads(raw)))

            elif path == "/api/delete-sale":
                req = json.loads(raw)
                ledger.delete_daily_sale(con, int(req["id"]))
                con.commit()
                self._json(200, {"ok": True, "errors": []})

            elif path == "/api/save-adjustment":
                req = json.loads(raw)
                model = norm(req.get("model"))
                reason = norm(req.get("reason"))
                try:
                    jdate = jalali.parse_jdate(req.get("jdate"))
                    delta = int(norm(req.get("qty_delta")))
                except ValueError as e:
                    return self._json(200, {"ok": False, "errors": [str(e)]})
                if not model or not reason or delta == 0:
                    return self._json(200, {"ok": False, "errors": ["مدل، تعداد تغییر (غیرصفر) و علت را وارد کنید."]})
                ledger.add_stock_adjustment(con, jdate, model, delta, reason)
                con.commit()
                self._json(200, {"ok": True, "errors": []})

            elif path == "/api/delete-adjustment":
                req = json.loads(raw)
                ledger.delete_stock_adjustment(con, int(req["id"]))
                con.commit()
                self._json(200, {"ok": True, "errors": []})

            elif path == "/api/import-xlsx":
                req = json.loads(raw)
                xlsx_bytes = base64.b64decode(req["file_b64"])
                res = ledger.sync_from_xlsx(con, xlsx_bytes)
                con.commit()
                self._json(200, res)

            else:
                self._send(404, "not found", "text/plain; charset=utf-8")
        except (json.JSONDecodeError, KeyError, ValueError) as e:
            con.rollback()
            self._json(400, {"ok": False, "errors": [f"داده نامعتبر: {e}"]})
        finally:
            con.close()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ledger.connect().close()
    auto_backup_db()
    PASSWORD = load_password()
    ip = lan_ip()
    print("برنامه اجرا شد. برای بستن: Ctrl+C")
    print(f"از همین کامپیوتر:   http://localhost:{PORT}")
    print(f"از گوشی (همان Wi-Fi): http://{ip}:{PORT}")
    print("اگر ویندوز پیغام فایروال داد، دسترسی را روی Private Network تأیید کنید.")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
