"""Pure rules: facts in, Thai findings out. No I/O. Secrets never reach here, only lengths and booleans.

Finding = {"area": "attack"|"web"|"config"|"host", "level": "ok"|"info"|"warn"|"fail",
           "title": str, "detail": str, "fix": str, "cmd": str}
"""
import re

KIND_TH = {
    "probe": "สแกนหาช่องโหว่",
    "bad_path": "path อันตราย",
    "docs_probe": "แอบดูหน้าเอกสาร API",
    "control_denied": "สั่งปุ่มควบคุมจากนอกบ้าน",
    "cross_site": "เว็บอื่นแอบสั่งผ่านเบราว์เซอร์",
    "not_browser": "สคริปต์ดึง API",
    "no_session": "เรียก API ไม่ผ่านหน้าเว็บ",
    "rate_limited": "ยิงถี่เกิน",
    "chat_limited": "ใช้แชท AI ถี่เกิน",
    "report_limited": "แจ้งเหตุถี่เกิน",
    "too_large": "ส่งข้อมูลใหญ่เกิน",
    "dropped": "นับไม่ทัน (ทิ้ง)",
}

KNOWN_PORTS = {22: "SSH", 8000: "เว็บ", 5050: "ENVIRO", 9101: "pistats", 8090: "monitor"}
WAF = "Cloudflare → Security → WAF"


def _f(area, level, title, detail="", fix="", cmd=""):
    if level in ("ok", "info"):
        fix = cmd = ""
    return {"area": area, "level": level, "title": title, "detail": detail, "fix": fix, "cmd": cmd}


def owner_total(rows, owners):
    """Sum of n over rows ({ip, n}) whose ip is an owner IP (same /64 counts)."""
    if not owners:
        return 0
    t = 0
    for x in rows or []:
        try:
            if _same_home(str(x.get("ip", "")), owners):
                t += int(x.get("n", 0))
        except (AttributeError, TypeError, ValueError):
            continue
    return t


def evaluate_attacks(summary, owner_ips=()):
    a = "attack"
    if summary is None:
        return [_f(a, "info", "ต่อ Pi ไม่ได้ ดูยอดโจมตีไม่ได้")]
    raw_total = summary.get("total") or 0
    if raw_total == 0:
        return [_f(a, "ok", "ยังไม่มีข้อมูล / ไม่พบการโจมตี")]
    all_ips = summary.get("top_ips") or []
    own = min(owner_total(all_ips, owner_ips), raw_total)
    total = raw_total - own
    if total == 0:
        return [_f(a, "ok", "ไม่พบการโจมตีจากนอกบ้าน", f"{own} ครั้งที่ถูกบล็อกมาจากเจ้าของเครื่อง ไม่นับ")]
    by_kind = summary.get("by_kind") or {}
    if own:  # per-kind counts have no IP; scale them down by the owner share
        by_kind = {k: round(n * total / raw_total) for k, n in by_kind.items()}
    days = summary.get("days")
    out = []
    top = sorted(((k, n) for k, n in by_kind.items() if n), key=lambda kv: -kv[1])[:3]
    top_txt = ", ".join(f"{KIND_TH.get(k, k)} {n}" for k, n in top)
    span = f" ใน {days} วัน" if days else ""
    out.append(_f(a, "info", f"ถูกบล็อก {total} ครั้ง{span}", top_txt))

    probe = by_kind.get("probe", 0)
    if probe >= 100:
        paths = ", ".join(p["path"] for p in (summary.get("top_paths") or [])[:3])
        out.append(_f(a, "warn", "มีการสแกนหาช่องโหว่บ่อย", f"{probe} ครั้ง" + (f" เช่น {paths}" if paths else ""),
                      f"เพิ่มกฎใน {WAF} → Custom rules ให้บล็อก path ที่โดนบ่อย หรือบล็อก IP ที่ยิงมากสุด"))

    ips = [x for x in all_ips if not (owner_ips and _same_home(str(x.get("ip", "")), owner_ips))]
    if ips and ips[0]["n"] >= 50 and ips[0]["n"] * 2 >= total:
        ip = ips[0]
        out.append(_f(a, "warn", f"IP {ip['ip']} ยิงมากผิดปกติ", f"{ip['n']} จาก {total} ครั้ง",
                      f"บล็อก IP นี้ใน {WAF} → Tools → IP Access Rules"))

    lim = by_kind.get("rate_limited", 0) + by_kind.get("chat_limited", 0)
    if lim >= 500:
        out.append(_f(a, "warn", "มีคนยิงถี่เกินกำหนดมาก", f"{lim} ครั้ง",
                      "เปิด Rate Limiting ที่ Cloudflare → Security → WAF → Rate limiting rules"))

    if by_kind.get("dropped", 0) > 0:
        out.append(_f(a, "info", "มีบางครั้งนับไม่ทัน", f"ทิ้ง {by_kind['dropped']} ครั้ง ตัวเลขจริงอาจมากกว่านี้"))
    return out


_SEC_HEADERS = ("content-security-policy", "strict-transport-security", "x-frame-options",
                "x-content-type-options", "referrer-policy")
_HEADER_FIX = {
    "content-security-policy": "ตั้ง Content-Security-Policy ที่ middleware ของเซิร์ฟเวอร์",
    "strict-transport-security": "ตั้ง Strict-Transport-Security (HSTS) ที่ Cloudflare → SSL/TLS → Edge Certificates",
    "x-frame-options": "ตั้ง X-Frame-Options: DENY ที่ middleware ของเซิร์ฟเวอร์",
    "x-content-type-options": "ตั้ง X-Content-Type-Options: nosniff ที่ middleware ของเซิร์ฟเวอร์",
    "referrer-policy": "ตั้ง Referrer-Policy: strict-origin-when-cross-origin ที่ middleware ของเซิร์ฟเวอร์",
}


def _is_html(ctype):
    return "text/html" in (ctype or "").lower()


def evaluate_web(checks, trusted_origin=False):
    a = "web"
    out = []
    headers = checks.get("headers")
    if headers is not None:
        for h in _SEC_HEADERS:
            if h not in headers:
                out.append(_f(a, "fail", f"ขาด header {h}", "หน้าเว็บไม่ส่ง header ป้องกันนี้", _HEADER_FIX[h]))
        server = headers.get("server", "")
        if re.search(r"\d+\.\d+", server):
            out.append(_f(a, "info", "header server บอกเลขเวอร์ชัน", server))
    status = {} if trusted_origin else (checks.get("status") or {})
    for path in ("/docs", "/openapi.json"):
        if path in status:
            code, ctype, _body = status[path]
            if code == 200 and not _is_html(ctype):
                out.append(_f(a, "fail", f"หน้าเอกสาร API เปิดให้คนนอกดู ({path})", f"ตอบ 200 ชนิด {ctype}",
                              "ปิด docs ของเซิร์ฟเวอร์ (docs_url=None, openapi_url=None) หรือบล็อก path นี้ที่ Cloudflare"))
    for path in ("/.env", "/.git/HEAD"):
        if path in status:
            code, ctype, _body = status[path]
            if code == 200 and not _is_html(ctype):
                out.append(_f(a, "fail", f"ไฟล์ลับเปิดให้โหลดได้ ({path})", f"ตอบ 200 ชนิด {ctype}",
                              "บล็อก path นี้ทันทีที่เซิร์ฟเวอร์และ Cloudflare แล้วเปลี่ยนรหัสลับทุกตัว"))
    api = "/api/traffic/summary"
    if api in status and status[api][0] == 200:
        out.append(_f(a, "warn", "เรียก API ได้โดยไม่ต้องมี cookie", f"{api} ตอบ 200",
                      "เปิด API_SESSION=1 ใน .env ของ production แล้วรีสตาร์ตเซิร์ฟเวอร์"))
    days = checks.get("cert_days_left")
    if days is not None:
        fix = "ตรวจ Cloudflare → SSL/TLS → Edge Certificates ว่าต่ออายุอัตโนมัติหรือไม่"
        if days < 3:
            out.append(_f(a, "fail", f"ใบรับรอง HTTPS ใกล้หมดมาก (เหลือ {days} วัน)", "", fix))
        elif days < 14:
            out.append(_f(a, "warn", f"ใบรับรอง HTTPS เหลือ {days} วัน", "", fix))
    return out


def evaluate_config(flags):
    a = "config"
    if flags is None:
        return [_f(a, "info", "อ่านค่าตั้งไม่ได้")]
    out = []
    n = flags.get("admin_token_len")
    if n is not None:
        if n == 0:
            out.append(_f(a, "warn", "ยังไม่ตั้งรหัสปุ่มควบคุม", "ตอนนี้สั่งได้เฉพาะในวง LAN",
                          "ตั้ง ADMIN_TOKEN ใน .env เป็นตัวอักษรสุ่ม 32 ตัวขึ้นไป ถ้าจะสั่งจากนอกบ้าน"))
        elif n < 24:
            out.append(_f(a, "fail", "รหัสปุ่มควบคุมสั้นเกินไป", f"ยาว {n} ตัว",
                          "เปลี่ยน ADMIN_TOKEN ใน .env เป็นตัวอักษรสุ่ม 32 ตัวขึ้นไป"))
        else:
            out.append(_f(a, "ok", "รหัสปุ่มควบคุมยาวพอ", f"ยาว {n} ตัว"))
    if flags.get("api_session") is False:
        out.append(_f(a, "warn", "API_SESSION ปิดอยู่", "คนนอกเรียก API ตรงๆ ได้โดยไม่ผ่านหน้าเว็บ",
                      "ตั้ง API_SESSION=1 ใน .env แล้วรีสตาร์ตเซิร์ฟเวอร์"))
    if flags.get("api_browser_only") is False:
        out.append(_f(a, "warn", "API_BROWSER_ONLY ปิดอยู่", "สคริปต์ที่ไม่ใช่เบราว์เซอร์เรียก API ได้",
                      "ตั้ง API_BROWSER_ONLY=1 ใน .env แล้วรีสตาร์ตเซิร์ฟเวอร์"))
    if flags.get("general_rate_per_min") == 0:
        out.append(_f(a, "warn", "ไม่จำกัดจำนวนครั้งต่อนาที", "ใครก็ยิงถี่ได้",
                      "ตั้งค่าจำกัดต่อนาที (general rate) ใน .env ให้มากกว่า 0"))
    if flags.get("chat_rate_per_day") == 0:
        out.append(_f(a, "warn", "ไม่จำกัดแชท AI ต่อวัน", "เสี่ยงค่า AI พุ่ง",
                      "ตั้งค่าจำกัดแชทต่อวัน (chat rate) ใน .env ให้มากกว่า 0"))
    return out


def _is_loopback(host):
    return host.startswith("127.") or host in ("[::1]", "::1")


def _split_addr(addr):
    host, _, port = addr.rpartition(":")
    host = host.split("%", 1)[0]
    try:
        return host, int(port)
    except ValueError:
        return host, None


def evaluate_host(raw):
    a = "host"
    if raw is None:
        return [_f(a, "info", "ต่อ Pi ไม่ได้")]
    out = []
    sshd = raw.get("sshd")
    if sshd and sshd.get("_denied"):
        out.append(_f(a, "info", "อ่านค่า SSH ไม่ได้ (ต้องใช้ sudo)", "ตรวจรหัสผ่าน SSH ไม่ได้ในรอบนี้"))
    elif sshd:
        if sshd.get("passwordauthentication") == "yes":
            out.append(_f(a, "fail", "SSH ยังเข้าด้วยรหัสผ่านได้", "คนเดารหัสผ่านได้",
                          "แก้ /etc/ssh/sshd_config เป็น PasswordAuthentication no (กุญแจใช้ได้อยู่แล้ว) แล้วรีสตาร์ต SSH",
                          "sudo systemctl restart ssh"))
        root = sshd.get("permitrootlogin")
        # "without-password" is the old name of "prohibit-password" (root by key only); Debian's sshd -T prints it
        if root is not None and root not in ("no", "prohibit-password", "without-password"):
            out.append(_f(a, "fail", "SSH เปิดให้ root เข้าได้", f"PermitRootLogin = {root}",
                          "แก้ /etc/ssh/sshd_config เป็น PermitRootLogin no แล้วรีสตาร์ต SSH",
                          "sudo systemctl restart ssh"))
    fw = raw.get("firewall")
    if fw == "denied":
        out.append(_f(a, "info", "อ่านสถานะไฟร์วอลล์ไม่ได้ (ต้องใช้ sudo)", "ตรวจไฟร์วอลล์ไม่ได้ในรอบนี้"))
    elif fw is not None and fw != "active":
        out.append(_f(a, "warn", "ไฟร์วอลล์ยังไม่เปิด", f"สถานะ: {fw}",
                      "อนุญาตวง LAN แล้วเปิดไฟร์วอลล์",
                      "sudo ufw allow from 192.168.1.0/24\nsudo ufw enable"))
    seen = set()
    open_ports = []
    for addr in raw.get("listen") or []:
        host, port = _split_addr(addr)
        if port is None or _is_loopback(host) or port in seen:
            continue
        seen.add(port)
        if port == 5900:
            out.append(_f(a, "warn", "VNC เปิดให้ทั้งวง LAN", "พอร์ต 5900",
                          "ปิด VNC (sudo raspi-config → Interface Options → VNC) หรือจำกัดด้วย ufw"))
        elif port not in KNOWN_PORTS:
            open_ports.append(port)
    if open_ports:
        open_ports.sort()
        out.append(_f(a, "warn", f"มี {len(open_ports)} พอร์ตเปิดให้ทั้งวง LAN",
                      "พอร์ต " + ", ".join(str(p) for p in open_ports),
                      "ถ้าไม่ได้ใช้ ให้ปิดโปรแกรมนั้น หรือบล็อกด้วย ufw",
                      "\n".join(f"sudo ufw insert 1 deny {p}" for p in open_ports)))
    up = raw.get("upgradable")
    if up is not None and up >= 20:
        out.append(_f(a, "warn", f"มีอัปเดตค้าง {up} รายการ", "",
                      "อัปเดตแพ็กเกจที่ค้างอยู่", "sudo apt update && sudo apt upgrade"))
    if raw.get("unattended") is False:
        out.append(_f(a, "info", "ยังไม่ได้เปิดอัปเดตความปลอดภัยอัตโนมัติ", "แนะนำ: sudo apt install unattended-upgrades"))
    if raw.get("reboot_required"):
        out.append(_f(a, "warn", "ต้องรีบูต Pi เพื่อใช้อัปเดต", "", "รีบูตตอนไม่มีคนใช้", "sudo reboot"))
    if raw.get("fail2ban") is False:
        out.append(_f(a, "info", "ยังไม่ได้ลง fail2ban", "แนะนำ: sudo apt install fail2ban"))
    return out


def _same_home(ip, owners):
    """True when ip is an owner IP or shares its /64 (home IPv6 uses many addresses in one /64)."""
    import ipaddress
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for o in owners:
        try:
            b = ipaddress.ip_address(o)
        except ValueError:
            continue
        if a == b or (a.version == 6 and b.version == 6 and (int(a) >> 64) == (int(b) >> 64)):
            return True
    return False


def evaluate_ssh_log(d, lan_prefix="192.168.1.", owner_ips=(), password_auth=None):
    a = "host"
    if d is None:
        return [_f(a, "info", "อ่าน log SSH ไม่ได้")]
    out = []
    acc = d.get("accepted") or []

    def local(ip):
        return str(ip).startswith(lan_prefix) or _is_loopback(str(ip)) or _same_home(str(ip), owner_ips)
    outside = [x for x in acc if not local(x.get("ip", ""))]
    if outside:
        who = ", ".join(f"{x['ip']} (ผู้ใช้ {x.get('user', '?')}, {x.get('n', 1)} ครั้ง)" for x in outside[:5])
        out.append(_f(a, "fail", "มีคนเข้า SSH สำเร็จจากนอกบ้าน", who,
                      "เปลี่ยนกุญแจใน ~/.ssh/authorized_keys ทันที, ดูประวัติด้วยคำสั่ง last, "
                      "ถ้าไม่แน่ใจให้ลงระบบ Pi ใหม่"))
    pw = [x for x in acc if x.get("method") == "password"]
    if pw and password_auth == "no":
        out.append(_f(a, "info", "เคยเข้า SSH ด้วยรหัสผ่าน (ตอนนี้ปิดแล้ว)",
                      ", ".join(f"{x['ip']} ({x.get('user', '?')})" for x in pw[:5])))
    elif pw:
        out.append(_f(a, "warn", "มีคนเข้า SSH ด้วยรหัสผ่าน",
                      ", ".join(f"{x['ip']} ({x.get('user', '?')})" for x in pw[:5]),
                      "ปิดการเข้าด้วยรหัสผ่าน: ตั้ง PasswordAuthentication no ใน /etc/ssh/sshd_config"))
    fips = d.get("failed_ips") or []
    tries = max(0, (d.get("failed") or 0) + (d.get("invalid_user") or 0) - owner_total(fips, owner_ips))
    if tries >= 50:
        others = [x for x in fips if not _same_home(str(x.get("ip", "")), owner_ips)]
        top = ", ".join(f"{x['ip']} ({x['n']})" for x in others[:3])
        out.append(_f(a, "warn", f"มีคนพยายามเดารหัส SSH {tries} ครั้ง", f"IP ที่ลองมากสุด: {top}" if top else "",
                      "SSH ใช้กุญแจอย่างเดียวและเข้าได้เฉพาะในบ้านอยู่แล้ว" + ("; ถ้าอยากบล็อก IP ให้ใช้คำสั่งนี้" if others else ""),
                      f"sudo ufw insert 1 deny from {others[0]['ip']}" if others else ""))
    if not any(x["level"] in ("warn", "fail") for x in out):
        out.append(_f(a, "ok", "SSH ไม่มีคนแปลกหน้าเข้าได้"))
    return out


def overall(findings):
    levels = {f["level"] for f in findings}
    if "fail" in levels:
        return "fail"
    if "warn" in levels:
        return "warn"
    return "ok"
