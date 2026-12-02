"""The SSANTE INF desktop app shell: one self-contained dashboard."""

from __future__ import annotations

HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>SSANTE INF</title>
<style>
  :root{
    --bg:#05070b;
    --bg2:#080c13;
    --panel:rgba(14,20,30,.72);
    --line:rgba(126,160,200,.14);
    --line2:rgba(126,160,200,.26);
    --text:#e8eef7;
    --muted:#8a97aa;
    --faint:#5b6678;
    --accent:#7cf6d4;
    --accent2:#57a6ff;
    --danger:#ff6b7d;
    --warn:#ffc66d;
    --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace;
    --sans:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;
  }
  *{box-sizing:border-box}
  html,body{height:100%}
  body{
    margin:0;background:
      radial-gradient(1100px 600px at 78% -10%,rgba(87,166,255,.13),transparent 60%),
      radial-gradient(900px 500px at 10% 110%,rgba(124,246,212,.10),transparent 60%),
      linear-gradient(180deg,#05070b,#060a10 60%,#04060a);
    color:var(--text);font-family:var(--sans);-webkit-font-smoothing:antialiased;
    overflow-x:hidden;
  }
  body:before{
    content:"";position:fixed;inset:0;pointer-events:none;opacity:.5;
    background-image:linear-gradient(rgba(126,160,200,.05) 1px,transparent 1px),linear-gradient(90deg,rgba(126,160,200,.05) 1px,transparent 1px);
    background-size:44px 44px;mask-image:radial-gradient(ellipse at 50% 0%,black,transparent 75%);
  }
  .shell{position:relative;display:grid;grid-template-columns:220px 1fr;min-height:100vh}
  .rail{border-right:1px solid var(--line);padding:26px 18px;display:flex;flex-direction:column;gap:8px;background:rgba(6,9,14,.55);backdrop-filter:blur(12px)}
  .brand{display:flex;align-items:center;gap:11px;padding:4px 6px 24px}
  .mark{width:34px;height:34px;border-radius:10px;background:conic-gradient(from 210deg,#7cf6d4,#57a6ff,#a78bfa,#7cf6d4);position:relative;box-shadow:0 0 28px rgba(124,246,212,.25)}
  .mark:after{content:"";position:absolute;inset:3px;border-radius:7px;background:#070b11}
  .mark:before{content:"IV";position:absolute;inset:0;display:grid;place-items:center;font-family:var(--mono);font-size:11px;font-weight:700;letter-spacing:.12em;color:#dffcf5;z-index:1}
  .brand b{font-size:15px;letter-spacing:.16em;font-weight:650}
  .brand span{display:block;font-family:var(--mono);font-size:9px;color:var(--faint);letter-spacing:.22em;margin-top:3px}
  .nav{display:flex;flex-direction:column;gap:4px;margin-top:10px}
  .nav a{display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:9px;color:var(--muted);text-decoration:none;font-size:13px;border:1px solid transparent}
  .nav a:hover{color:var(--text);background:rgba(126,160,200,.06)}
  .nav a.on{color:var(--text);background:linear-gradient(90deg,rgba(124,246,212,.11),rgba(87,166,255,.06));border-color:rgba(124,246,212,.18)}
  .nav svg{width:16px;height:16px;opacity:.85}
  .railfoot{margin-top:auto;padding:14px 8px 0;border-top:1px solid var(--line);font-family:var(--mono);font-size:10px;color:var(--faint);line-height:1.7}
  .dot{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--accent);margin-right:6px;box-shadow:0 0 10px var(--accent)}
  .main{padding:26px 30px 30px;min-width:0}
  header{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;margin-bottom:20px}
  h1{margin:0;font-size:22px;font-weight:600;letter-spacing:.01em}
  .sub{font-family:var(--mono);font-size:10px;letter-spacing:.26em;color:var(--faint);margin-top:7px;text-transform:uppercase}
  .header-actions{display:flex;align-items:center;gap:8px}
  .pill{font-family:var(--mono);font-size:10px;letter-spacing:.1em;padding:6px 9px;border-radius:999px;border:1px solid var(--line2);color:var(--muted);background:rgba(10,15,23,.6)}
  .btn{border:1px solid var(--line2);background:rgba(16,23,34,.72);color:var(--text);border-radius:9px;padding:8px 12px;font-size:12.5px;cursor:pointer;display:inline-flex;align-items:center;gap:7px;transition:.15s}
  .btn:hover{border-color:rgba(124,246,212,.4);transform:translateY(-1px)}
  .btn.primary{background:linear-gradient(180deg,rgba(124,246,212,.18),rgba(87,166,255,.12));border-color:rgba(124,246,212,.45);box-shadow:0 0 30px rgba(124,246,212,.12)}
  .btn.danger:hover{border-color:rgba(255,107,125,.5)}
  .btn:disabled{opacity:.45;cursor:not-allowed;transform:none}
  .btn svg{width:14px;height:14px}
  .grid{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(300px,.85fr);gap:16px}
  .card{position:relative;border:1px solid var(--line);border-radius:14px;background:var(--panel);backdrop-filter:blur(14px);overflow:hidden}
  .card:before{content:"";position:absolute;inset:0 0 auto;height:1px;background:linear-gradient(90deg,transparent,rgba(124,246,212,.4),rgba(87,166,255,.35),transparent);opacity:.5}
  .card .hd{display:flex;align-items:center;justify-content:space-between;padding:14px 16px;border-bottom:1px solid var(--line)}
  .card .hd h2{margin:0;font-size:12px;font-weight:550;letter-spacing:.16em;text-transform:uppercase;color:var(--muted);font-family:var(--mono)}
  .card .bd{padding:16px}
  .hero{display:grid;grid-template-columns:190px 1fr;gap:8px;align-items:center;padding:22px 20px}
  .orb{width:178px;height:178px;border-radius:50%;position:relative;margin:0 auto;display:grid;place-items:center;background:radial-gradient(circle at 50% 45%,rgba(124,246,212,.12),transparent 60%)}
  .orb:before{content:"";position:absolute;inset:0;border-radius:50%;background:conic-gradient(from 0deg,rgba(124,246,212,.0),rgba(124,246,212,.65),rgba(87,166,255,.55),rgba(167,139,250,.4),rgba(124,246,212,0));filter:blur(.2px);animation:spin 7s linear infinite;mask:radial-gradient(farthest-side,transparent calc(100% - 3px),black calc(100% - 2px))}
  .orb:after{content:"";position:absolute;inset:16px;border-radius:50%;border:1px solid rgba(124,246,212,.22);box-shadow:inset 0 0 45px rgba(124,246,212,.06)}
  .orb .core{width:112px;height:112px;border-radius:50%;background:radial-gradient(circle at 38% 30%,#16232f,#070b10 70%);border:1px solid rgba(124,246,212,.25);display:grid;place-items:center;font-family:var(--mono);font-size:10px;letter-spacing:.2em;color:var(--accent);text-shadow:0 0 18px rgba(124,246,212,.5);z-index:1}
  .orb.off{filter:saturate(.15) brightness(.75)}
  .orb.off:before{animation:none;opacity:.3}
  .orb.busy .core{animation:pulse 1.1s ease-in-out infinite}
  @keyframes spin{to{transform:rotate(360deg)}}
  @keyframes pulse{50%{opacity:.45}}
  .hero h3{margin:0 0 6px;font-size:26px;font-weight:600}
  .hero .ip{font-family:var(--mono);font-size:19px;letter-spacing:.02em;color:var(--accent);word-break:break-all}
  .hero .meta{display:flex;gap:18px;margin-top:12px;flex-wrap:wrap}
  .hero .meta div{font-family:var(--mono);font-size:10px;color:var(--faint);letter-spacing:.14em;text-transform:uppercase}
  .hero .meta b{display:block;color:var(--muted);font-size:12px;letter-spacing:.03em;margin-top:4px;text-transform:none;font-family:var(--mono)}
  .hero .actions{display:flex;gap:8px;margin-top:18px;flex-wrap:wrap}
  .statgrid{display:grid;grid-template-columns:repeat(4,1fr);border-top:1px solid var(--line)}
  .stat{padding:13px 16px;border-right:1px solid var(--line)}
  .stat:last-child{border-right:0}
  .stat span{font-family:var(--mono);font-size:9px;letter-spacing:.16em;color:var(--faint);text-transform:uppercase}
  .stat b{display:block;margin-top:6px;font-family:var(--mono);font-size:14px;color:var(--text);font-weight:500}
  .stack{display:flex;flex-direction:column;gap:16px;min-width:0}
  .exits{padding:6px 0}
  .exit{display:grid;grid-template-columns:14px minmax(0,1fr) 80px 70px 30px;gap:10px;align-items:center;padding:11px 16px;border-bottom:1px solid rgba(126,160,200,.07);font-size:12.5px}
  .exit:last-child{border-bottom:0}
  .exit .state{width:7px;height:7px;border-radius:50%;background:var(--faint)}
  .exit .state.ok{background:var(--accent);box-shadow:0 0 9px rgba(124,246,212,.7)}
  .exit .state.bad{background:var(--danger)}
  .exit .url{font-family:var(--mono);font-size:11.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--muted)}
  .exit .url b{color:var(--text);font-weight:500}
  .exit .lat{font-family:var(--mono);font-size:10.5px;color:var(--faint);text-align:right}
  .exit .tag{font-family:var(--mono);font-size:9px;letter-spacing:.1em;color:var(--accent);text-align:right}
  .iconbtn{border:0;background:transparent;color:var(--faint);cursor:pointer;padding:4px;border-radius:6px;display:grid;place-items:center}
  .iconbtn:hover{color:var(--danger);background:rgba(255,107,125,.08)}
  .iconbtn svg{width:14px;height:14px}
  .addrow{display:flex;gap:8px;padding:12px 16px;border-top:1px solid var(--line)}
  input,select{background:rgba(7,11,17,.8);border:1px solid var(--line2);color:var(--text);border-radius:8px;padding:8px 10px;font-family:var(--mono);font-size:11.5px;outline:none;min-width:0}
  input:focus,select:focus{border-color:rgba(124,246,212,.5);box-shadow:0 0 0 2px rgba(124,246,212,.08)}
  .addrow input{flex:1}
  .shield{display:flex;gap:13px;align-items:flex-start}
  .shield .ico{width:38px;height:38px;border-radius:10px;display:grid;place-items:center;background:rgba(124,246,212,.1);border:1px solid rgba(124,246,212,.28);color:var(--accent);flex-shrink:0}
  .shield p{margin:0;font-size:12px;line-height:1.55;color:var(--muted)}
  .shield p b{color:var(--text);font-weight:500}
  .kv{display:flex;flex-direction:column;gap:9px;margin-top:14px}
  .kv .row{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:12px;color:var(--muted)}
  .kv .row b{font-family:var(--mono);font-size:11px;color:var(--text);font-weight:500}
  .events{padding:2px 0 6px;max-height:150px;overflow:auto;scrollbar-width:thin}
  .event{display:flex;gap:10px;padding:6px 16px;font-family:var(--mono);font-size:10.5px;color:var(--faint)}
  .event time{color:var(--faint);flex-shrink:0}
  .event .k{width:48px;flex-shrink:0;color:var(--accent)}
  .event .k.error{color:var(--danger)}
  .event .k.rotate{color:var(--accent2)}
  .toast{position:fixed;right:22px;bottom:22px;border:1px solid var(--line2);background:rgba(12,18,27,.96);border-radius:10px;padding:10px 13px;font-size:12px;color:var(--text);opacity:0;transform:translateY(8px);transition:.2s;pointer-events:none;max-width:380px}
  .toast.show{opacity:1;transform:none}
  .spin{animation:spin 1s linear infinite}
  footer{display:flex;justify-content:space-between;gap:12px;margin-top:16px;font-family:var(--mono);font-size:9.5px;letter-spacing:.14em;color:var(--faint);text-transform:uppercase}
  a{color:inherit}
  @media(max-width:1080px){.grid{grid-template-columns:1fr}.shell{grid-template-columns:1fr}.rail{display:none}.hero{grid-template-columns:150px 1fr}}
  @media(max-width:640px){.main{padding:18px}.hero{grid-template-columns:1fr;text-align:center}.hero .actions{justify-content:center}.statgrid{grid-template-columns:repeat(2,1fr)}.stat:nth-child(2){border-right:0}.exit{grid-template-columns:12px minmax(0,1fr) 60px 26px}.exit .tag{display:none}}
</style>
</head>
<body>
<div class="shell">
  <aside class="rail">
    <div class="brand"><span class="mark"></span><div><b>SSANTE INF</b><span>EXIT NETWORK</span></div></div>
    <nav class="nav">
      <a class="on" href="#"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M4 13a8 8 0 1 1 16 0"/><path d="M12 13l4-4"/><circle cx="12" cy="13" r="1.4"/></svg>Exit</a>
      <a href="#exits"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M4 7h16M4 12h16M4 17h16"/></svg>Pool</a>
      <a href="#shield"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M12 3l7 3v6c0 4.4-3 7.4-7 9-4-1.6-7-4.6-7-9V6z"/></svg>Limit shield</a>
      <a href="#fork"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M12 3v12"/><path d="M8 7l4-4 4 4"/><path d="M5 21h14"/></svg>Fork</a>
    </nav>
    <div class="railfoot"><span class="dot"></span>gateway local<br><span id="railendpoint">127.0.0.1</span><br><span id="railversion">SSANTE INF</span></div>
  </aside>
  <main class="main">
    <header>
      <div>
        <h1>Rotating exit</h1>
        <div class="sub">smart tunnel · usage-limit shield · localhost only</div>
      </div>
      <div class="header-actions">
        <span class="pill" id="clock">--:--:--</span>
        <span class="pill" id="health">CHECKING</span>
        <a class="btn" id="forklink" href="https://github.com/justvoiden/IV" target="_blank" rel="noreferrer">
          <svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 .5C5.7.5.5 5.7.5 12c0 5.1 3.3 9.4 7.9 10.9.6.1.8-.3.8-.6v-2c-3.2.7-3.9-1.5-3.9-1.5-.5-1.3-1.3-1.7-1.3-1.7-1-.7.1-.7.1-.7 1.1.1 1.7 1.1 1.7 1.1 1 1.7 2.7 1.2 3.3.9.1-.7.4-1.2.7-1.5-2.6-.3-5.3-1.3-5.3-5.8 0-1.3.5-2.3 1.2-3.2-.1-.3-.5-1.5.1-3.1 0 0 1-.3 3.2 1.2a11 11 0 0 1 5.8 0c2.2-1.5 3.2-1.2 3.2-1.2.6 1.6.2 2.8.1 3.1.8.9 1.2 1.9 1.2 3.2 0 4.5-2.7 5.5-5.3 5.8.4.4.8 1.1.8 2.2v3.3c0 .3.2.7.8.6A11.5 11.5 0 0 0 23.5 12C23.5 5.7 18.3.5 12 .5z"/></svg>
          OpenCode fork
        </a>
      </div>
    </header>

    <div class="grid">
      <section class="card">
        <div class="hero">
          <div class="orb" id="orb"><div class="core" id="orbcore">SSANTE INF</div></div>
          <div>
            <h3 id="stateTitle">Connecting…</h3>
            <div class="ip" id="exitip">—</div>
            <div class="meta">
              <div>Latency<b id="latency">—</b></div>
              <div>Rotation<b id="rotation">—</b></div>
              <div>Strategy<b id="strategy">—</b></div>
              <div>Endpoint<b id="endpoint">—</b></div>
            </div>
            <div class="actions">
              <button class="btn primary" id="toggle">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 3v9"/><path d="M6.6 6.6a8 8 0 1 0 10.8 0"/></svg>
                <span id="togglelabel">Disconnect</span>
              </button>
              <button class="btn" id="rotate">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M20 11a8 8 0 1 0-2.3 6.7"/><path d="M20 4v7h-7"/></svg>
                Rotate now
              </button>
              <button class="btn" id="check">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 12h4l2 5 4-10 2 5h4"/></svg>
                Check exit
              </button>
              <button class="btn" id="copy">Copy endpoint</button>
            </div>
          </div>
        </div>
        <div class="statgrid">
          <div class="stat"><span>Exits</span><b id="exitcount">0</b></div>
          <div class="stat"><span>Rotations</span><b id="rotations">0</b></div>
          <div class="stat"><span>Proxied</span><b id="proxied">0</b></div>
          <div class="stat"><span>Uptime</span><b id="uptime">0s</b></div>
        </div>
      </section>

      <div class="stack">
        <section class="card" id="shield">
          <div class="hd"><h2>Limit shield</h2><span class="pill" id="shieldpill">ARMED</span></div>
          <div class="bd">
            <div class="shield">
              <div class="ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" width="19" height="19"><path d="M12 3l7 3v6c0 4.4-3 7.4-7 9-4-1.6-7-4.6-7-9V6z"/><path d="M9 12l2 2 4-4"/></svg></div>
              <p><b>On “limit reached”, the fork rotates this exit, revives the session id and re-prompts.</b><br>SSANTE INF rotates on the timer and on HTTP 429, so the retry leaves on a different address.</p>
            </div>
            <div class="kv">
              <div class="row"><span>Auto-rotate on 429</span><b id="auto429">ON</b></div>
              <div class="row"><span>Rotate on HTTP</span><b id="rotatestatus">429</b></div>
              <div class="row"><span>Session renew</span><b>fork-side · auto</b></div>
            </div>
          </div>
        </section>

        <section class="card" id="fork">
          <div class="hd"><h2>OpenCode fork</h2><span class="pill">NETWORK EXIT</span></div>
          <div class="bd">
            <p style="margin:0 0 10px;font-size:12px;line-height:1.55;color:var(--muted)">Select <b style="color:var(--text)">SSANTE INF</b> in Ivy → Network Exits, or point any app at the endpoint on the left. The fork calls <span style="font-family:var(--mono)">/rotate</span> when a free limit lands.</p>
            <a class="btn" href="https://github.com/justvoiden/IV" target="_blank" rel="noreferrer">github.com/justvoiden/IV</a>
          </div>
        </section>
      </div>
    </div>

    <div class="grid" style="margin-top:16px" id="exits">
      <section class="card">
        <div class="hd"><h2>Exit pool</h2><button class="btn" id="probeall">Probe all</button></div>
        <div class="exits" id="exitlist"><div class="exit"><span class="state"></span><span class="url">no exits yet</span><span class="lat">—</span><span class="tag"></span><span></span></div></div>
        <form class="addrow" id="addform">
          <input id="addurl" placeholder="http://user:pass@host:port or socks5://host:port" spellcheck="false" />
          <button class="btn primary" type="submit">Add exit</button>
        </form>
      </section>
      <section class="card">
        <div class="hd"><h2>Tunnel settings</h2></div>
        <div class="bd">
          <div class="kv">
            <div class="row"><span>Strategy</span>
              <select id="strategySel">
                <option value="smart">Smart</option>
                <option value="rotate">Rotate</option>
                <option value="sticky">Sticky</option>
              </select>
            </div>
            <div class="row"><span>Rotation seconds</span><input id="intervalInput" style="width:88px" inputmode="decimal" /></div>
            <div class="row"><span>Sticky seconds</span><input id="stickyInput" style="width:88px" inputmode="decimal" /></div>
            <div class="row"><span>Pool file</span><b id="poolfile" style="max-width:190px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">—</b></div>
          </div>
          <div style="display:flex;justify-content:flex-end;margin-top:12px"><button class="btn" id="savecfg">Save settings</button></div>
        </div>
      </section>
    </div>

    <section class="card" style="margin-top:16px">
      <div class="hd"><h2>Live log</h2><span class="pill" id="logcount">0</span></div>
      <div class="events" id="events"></div>
    </section>

    <footer><span>SSANTE INF · local proxy · no telemetry</span><span id="footstate">direct</span></footer>
  </main>
</div>
<div class="toast" id="toast"></div>

<script>
const $ = (id) => document.getElementById(id);
let state = null;
let busy = false;
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[c]));
const toast = (msg) => { const t = $("toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(t._t); t._t = setTimeout(() => t.classList.remove("show"), 2600); };
const api = async (path, opts = {}) => {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const type = res.headers.get("content-type") || "";
  const data = type.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error((data && data.error) || String(data) || ("HTTP " + res.status));
  return data;
};
const fmtUptime = (s) => { s = Math.floor(s || 0); if (s < 60) return s + "s"; const m = Math.floor(s/60), h = Math.floor(m/60); return h ? h + "h " + (m%60) + "m" : m + "m " + (s%60) + "s"; };
const fmtClock = (epoch) => { const d = new Date(epoch * 1000); return d.toLocaleTimeString([], { hour12: false }); };
const mask = (ip) => ip ? ip.replace(/[0-9a-fA-F]/g, "•") : "—";

function render() {
  if (!state) return;
  const enabled = !!state.enabled;
  const ip = state.active_exit_ip || null;
  const exits = state.exits || [];
  const connected = enabled && exits.length > 0;
  $("stateTitle").textContent = enabled ? (connected ? "Connected" : "No exit") : "Disconnected";
  $("exitip").textContent = ip ? ip : (enabled ? "waiting for exit" : "direct connection");
  $("exitip").onclick = () => { if (ip) { $("exitip").textContent = $("exitip").textContent.includes("•") ? ip : mask(ip); } };
  $("latency").textContent = state.active_latency_ms != null ? Math.round(state.active_latency_ms) + " ms" : "—";
  $("rotation").textContent = (state.rotation_seconds || 0) + " s";
  $("strategy").textContent = state.strategy || "—";
  $("endpoint").textContent = state.proxy_endpoint || "—";
  $("exitcount").textContent = exits.length;
  $("rotations").textContent = state.rotation_count ?? 0;
  $("proxied").textContent = (state.stats && state.stats.proxied) || 0;
  $("uptime").textContent = fmtUptime(state.uptime_seconds);
  $("orb").className = "orb" + (enabled ? "" : " off") + (busy ? " busy" : "");
  $("orbcore").textContent = enabled ? (ip ? "LIVE" : "IDLE") : "OFF";
  $("togglelabel").textContent = enabled ? "Disconnect" : "Connect";
  $("health").textContent = enabled ? (ip ? "SECURE" : "ARMED") : "DIRECT";
  $("footstate").textContent = enabled ? "rotating" : "direct";
  $("auto429").textContent = state.rotate_on_status && state.rotate_on_status.includes(429) ? "ON" : "OFF";
  $("rotatestatus").textContent = (state.rotate_on_status || []).join(", ") || "off";
  $("poolfile").textContent = state.exits_file || "—";
  $("railendpoint").textContent = state.proxy_endpoint || "127.0.0.1";
  $("railversion").textContent = "v" + state.version;
  $("forklink").href = state.fork_url || $("forklink").href;
  $("logcount").textContent = (state.events || []).length;
  $("intervalInput").value = state.rotation_seconds ?? "";
  $("stickyInput").value = Math.round(state.sticky_seconds ?? 0);
  $("strategySel").value = state.strategy || "smart";

  const list = $("exitlist");
  if (!exits.length) {
    list.innerHTML = '<div class="exit"><span class="state"></span><span class="url">no exits yet — add one below or edit proxies.txt</span><span class="lat">—</span><span class="tag"></span><span></span></div>';
  } else {
    list.innerHTML = exits.map((e) => `
      <div class="exit">
        <span class="state ${e.alive ? "ok" : "bad"}"></span>
        <span class="url"><b>${esc(e.proxy)}</b></span>
        <span class="lat">${e.alive ? (e.latency_ms != null ? Math.round(e.latency_ms) + " ms" : "ok") : (e.cooldown_remaining ? "cool " + e.cooldown_remaining + "s" : "down")}</span>
        <span class="tag">${e.active ? "ACTIVE" : (e.alive ? "READY" : "DOWN")}</span>
        <button class="iconbtn" title="Remove" data-remove="${esc(e.proxy)}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 7h16"/><path d="M9 7V5h6v2"/><path d="M6 7l1 13h10l1-13"/></svg></button>
      </div>`).join("");
    list.querySelectorAll("[data-remove]").forEach((btn) => btn.onclick = async () => {
      try { await api("/exits", { method: "DELETE", body: JSON.stringify({ url: btn.dataset.remove }) }); toast("Exit removed"); await load(); }
      catch (err) { toast(err.message); }
    });
  }
  const ev = (state.events || []).slice(-40).reverse();
  $("events").innerHTML = ev.length ? ev.map((e) => `<div class="event"><time>${fmtClock(e.at)}</time><span class="k ${esc(e.kind)}">${esc(e.kind)}</span><span>${esc(e.text)}</span></div>`).join("") : '<div class="event"><time>—</time><span class="k">idle</span><span>waiting for the first event</span></div>';
}

async function load() {
  try { state = await api("/status"); render(); }
  catch (err) { $("health").textContent = "OFFLINE"; }
}

async function act(fn, after) {
  if (busy) return; busy = true; render();
  try { await fn(); if (after) toast(after); await load(); }
  catch (err) { toast(err.message); }
  finally { busy = false; render(); }
}

$("toggle").onclick = () => act(() => api(state?.enabled ? "/disconnect" : "/connect", { method: "POST" }), state?.enabled ? "Direct connection" : "Tunnel connected");
$("rotate").onclick = () => act(() => api("/rotate", { method: "POST" }), "Exit rotated");
$("check").onclick = () => act(async () => { const r = await api("/check"); state = await api("/status"); if (!r.exits || !r.exits.length) throw new Error("no exit to probe"); toast("Exit checked"); });
$("probeall").onclick = () => act(async () => { await api("/check?all=1"); await load(); toast("Pool probed"); });
$("copy").onclick = async () => { try { await navigator.clipboard.writeText("http://" + (state?.proxy_endpoint || location.host)); toast("Endpoint copied"); } catch { toast("Copy failed"); } };
$("addform").onsubmit = (e) => { e.preventDefault(); const url = $("addurl").value.trim(); if (!url) return; act(async () => { await api("/exits", { method: "POST", body: JSON.stringify({ url }) }); $("addurl").value = ""; }, "Exit added"); };
$("savecfg").onclick = () => act(async () => {
  const payload = { rotation_seconds: Number($("intervalInput").value), strategy: $("strategySel").value, sticky_seconds: Number($("stickyInput").value) };
  await api("/config", { method: "POST", body: JSON.stringify(payload) });
}, "Settings saved");
setInterval(() => { const d = new Date(); $("clock").textContent = d.toLocaleTimeString([], { hour12: false }); }, 1000);
setInterval(load, 2000);
load();
</script>
</body>
</html>
"""
