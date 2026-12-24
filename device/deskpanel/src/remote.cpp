#include "remote.h"
#include "logic.h"

namespace {

RemoteHooks hooks;   // copy of the hooks given to remoteBegin

// Strict integer parse: optional leading '-', then digits only, at least one digit.
bool parseInt(const String& s, int& out) {
    if (s.length() == 0 || s.length() > 7) return false;
    unsigned i = 0;
    bool neg = false;
    if (s[0] == '-') { neg = true; i = 1; }
    if (i >= s.length()) return false;
    long v = 0;
    for (; i < s.length(); i++) {
        if (s[i] < '0' || s[i] > '9') return false;
        v = v * 10 + (s[i] - '0');
    }
    out = (int)(neg ? -v : v);
    return true;
}

const char INDEX_HTML[] PROGMEM = R"HTML(<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>DeskPanel</title>
<style>
body{font-family:system-ui,sans-serif;background:#111;color:#eee;margin:0;padding:12px;max-width:520px}
h1{font-size:20px;margin:4px 0 10px}h2{font-size:13px;color:#8ab;margin:14px 0 6px;letter-spacing:.5px}
.card{background:#1c1c1c;border-radius:8px;padding:10px;margin-bottom:10px}
.row{display:flex;justify-content:space-between;gap:8px;font-size:14px;padding:2px 0}
.bar{height:8px;background:#333;border-radius:4px;overflow:hidden;margin:4px 0 8px}
.bar>i{display:block;height:100%}
.g{color:#4c4}.y{color:#eb3}.r{color:#e55}.dim{color:#888}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px}
.items{display:grid;grid-template-columns:1fr 1fr;gap:4px 12px;font-size:13px;margin-top:6px}
.btns{display:flex;gap:6px;margin:6px 0}
button{background:#2a2a2a;color:#eee;border:1px solid #444;border-radius:6px;padding:9px 6px;font-size:15px;flex:1}
button.on{background:#245;border-color:#58c}button.danger{border-color:#a44;color:#f99}
input[type=range]{width:100%}
</style></head><body>
<h1>DeskPanel <span id="conn" class="r"></span></h1>
<div class="card"><div class="btns">
<button id="p0" onclick="pg(0)">Claude</button><button id="p1" onclick="pg(1)">Status</button><button id="p2" onclick="pg(2)">PC</button>
</div><div class="btns"><button onclick="step('prev')">&larr; Prev</button><button onclick="step('next')">Next &rarr;</button></div></div>
<div class="card"><div class="row"><span>Brightness</span><span id="bv"></span></div>
<input type="range" min="5" max="100" id="bri" oninput="$('bv').textContent=this.value+'%'" onchange="post('/api/brightness?v='+this.value)"></div>
<h2>CLAUDE USAGE</h2><div class="card" id="usage">--</div>
<h2>BKK SMARTSTREET</h2><div class="card" id="status">--</div>
<h2>PC (WINDOWS)</h2><div class="card" id="pc">--</div>
<div class="card"><div class="row"><span id="info" class="dim"></span></div>
<div class="btns"><button class="danger" onclick="reboot()">Reboot panel</button></div></div>
<script>
function $(i){return document.getElementById(i)}
function el(tag,cls,text){var e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e}
function lvl(p){return p<70?'g':p<90?'y':'r'}
function col(p){return p<70?'#4c4':p<90?'#eb3':'#e55'}
function pct(v){return v==null?'--':Math.round(v)+'%'}
function pl(v){return v==null?'dim':lvl(v)}
function gbs(u,t){return u==null||t==null?'':'  '+(u/1024).toFixed(1)+'/'+(t/1024).toFixed(1)+' GB'}
function row(a,b,bc){var r=el('div','row');r.appendChild(el('span','',a));r.appendChild(el('span',bc,b));return r}
function render(st){
 var d=st.desk||{};
 ['p0','p1','p2'].forEach(function(id,i){$(id).className=st.page==i?'on':''});
 var u=$('usage');u.textContent='';
 if(d.usage){var x=d.usage;
   [['5h',x.h5],['7d',x.d7]].forEach(function(p){
     var pc=p[1]&&p[1].pct, has=pc!=null&&pc>=0;
     u.appendChild(row(p[0]+(p[1]&&p[1].reset?'  reset '+p[1].reset:''),has?pc+'%':'--',has?lvl(pc):'dim'));
     var b=el('div','bar'),i=el('i');i.style.width=(has?Math.min(100,pc):0)+'%';i.style.background=has?col(pc):'#555';b.appendChild(i);u.appendChild(b);
   });
   u.appendChild(el('div','dim',(x.pet||'--')+'  updated '+(x.hm||'--')+' ('+(x.age_s||0)+'s ago)'));
 } else u.textContent='no usage data';
 var s=$('status');s.textContent='';
 if(d.status){var y=d.status;
   s.appendChild(row((y.ok?'ALL OK ':'DOWN ')+(y.up||0)+'/'+(y.total||0),'',y.ok?'g':'r'));
   var g=el('div','items');
   (y.items||[]).forEach(function(it){var c=el('div');var dt=el('span','dot');dt.style.background=it.ok?'#4c4':'#e55';c.appendChild(dt);c.appendChild(el('span','',it.name));g.appendChild(c)});
   s.appendChild(g);s.appendChild(el('div','dim','updated '+(y.hm||'--')));
 } else s.textContent='no status data';
 var pc=$('pc');pc.textContent='';
 var q=d.pc;
 if(!q){pc.textContent='PC offline';}
 else{
   var on=(q.age_s||0)<=30;
   if(!on)pc.appendChild(el('div','dim','PC offline (last seen '+q.age_s+'s ago)'));
   pc.appendChild(row('CPU',pct(q.cpu),pl(q.cpu)));
   pc.appendChild(row('RAM',pct(q.ram)+gbs(q.ram_used_mb,q.ram_total_mb),pl(q.ram)));
   pc.appendChild(row('GPU',pct(q.gpu),pl(q.gpu)));
   pc.appendChild(row('VRAM',pct(q.vram)+gbs(q.vram_used_mb,q.vram_total_mb),pl(q.vram)));
   pc.appendChild(row('GPU temp',q.temp_c==null?'--':q.temp_c+'C'));
   pc.appendChild(el('div','dim','updated '+(q.age_s||0)+'s ago'));
 }
 var pi=d.pi?'  Pi '+(d.pi.temp_c==null?'--':d.pi.temp_c+'C')+' CPU '+d.pi.cpu+'% RAM '+d.pi.ram+'%':'';
 $('info').textContent=(st.pi_reachable?'Pi online':'Pi OFFLINE')+(st.alarm?'  ALARM':'')+pi+'  fw '+st.fw+'  '+st.ip+'  up '+st.uptime_s+'s  heap '+st.free_heap+'  poll '+st.since_poll_s+'s ago';
 $('conn').textContent='';
 if(document.activeElement!==$('bri'))$('bri').value=st.brightness;
 $('bv').textContent=st.brightness+'%';
}
function poll(){fetch('/api/state').then(function(r){return r.json()}).then(render).catch(function(){$('conn').textContent='offline'})}
function post(u){return fetch(u,{method:'POST'}).then(poll)}
function pg(n){post('/api/page?n='+n)}
function step(d){post('/api/page?dir='+d)}
function reboot(){if(confirm('Reboot the panel?'))post('/api/reboot')}
poll();setInterval(poll,5000);
</script></body></html>)HTML";

}  // namespace

void remoteBegin(WebServer& server, const RemoteHooks& h) {
    hooks = h;

    server.on("/", HTTP_GET, [&server]() { server.send_P(200, "text/html", INDEX_HTML); });

    server.on("/api/state", HTTP_GET, [&server]() {
        String body;
        if (hooks.getStateJson) hooks.getStateJson(body);
        server.send(200, "application/json", body);
    });

    server.on("/api/page", HTTP_POST, [&server]() {
        if (server.hasArg("n")) {
            int n;
            if (!parseInt(server.arg("n"), n) || n < 0 || n > 2) { server.send(400, "text/plain", "bad page"); return; }
            hooks.setPage(n);
        } else if (server.hasArg("dir")) {
            String dir = server.arg("dir");
            if (dir == "next") hooks.nextPage();
            else if (dir == "prev") hooks.prevPage();
            else { server.send(400, "text/plain", "bad dir"); return; }
        } else {
            server.send(400, "text/plain", "need n or dir");
            return;
        }
        server.send(204);
    });

    server.on("/api/brightness", HTTP_POST, [&server]() {
        int v;
        if (!server.hasArg("v") || !parseInt(server.arg("v"), v)) { server.send(400, "text/plain", "bad v"); return; }
        hooks.setBrightness(clampBrightness(v));
        server.send(204);
    });

    server.on("/api/reboot", HTTP_POST, [&server]() {
        server.send(204);
        hooks.reboot();
    });
}
