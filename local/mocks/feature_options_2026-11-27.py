"""Static mock page: how a 7 am alert (item 2) and a live AI car count on the home page (item 3) could look."""
import os
import sys

OUT = sys.argv[1]

DOT = '<span class="dot" style="--c:{c}"></span>'
Y, G = '#ca8a04', '#1a7f37'


def verdict(extra=''):
    return f'''<div class="card verdict">
  <div class="vrow"><span class="dot big" style="--c:{Y}"></span><span class="vtitle">ออกได้ แต่ระวัง</span></div>
  <span class="sos">ฉุกเฉิน</span>
  <p class="vhead">ระวัง: อุบัติเหตุ 1 · คนแจ้งว่าน้ำท่วม 3 เรื่อง</p>
  <p class="muted">รถคล่องตัว</p>
  {extra}
</div>'''


def checks():
    rows = [('มีเหตุบนถนนไหม', 'อุบัติเหตุ 1', Y), ('รถติดไหม', 'คล่องตัว', G), ('ฝนและน้ำ', 'ปกติ', G)]
    li = ''.join(f'<li><span>{DOT.format(c=c)} {q}</span><b style="color:{c}">{a}</b></li>' for q, a, c in rows)
    return f'<div class="card"><p class="small muted">เช็กก่อนออก 6 เรื่อง</p><ul class="checks">{li}</ul></div>'


def phone(inner, caption):
    return f'<figure><div class="phone"><div class="bar">ภาพรวม</div>{inner}</div><figcaption>{caption}</figcaption></figure>'


LOCK = '''<div class="lock"><div class="clock">07:00</div><div class="date">วันศุกร์ 28 พฤศจิกายน</div>
<div class="notif"><div class="napp"><span class="nicon"></span>BKK StreetSmart · ตอนนี้</div>
<b>ออกได้ แต่ระวัง</b><p>ระวัง: อุบัติเหตุ 1 · ฝนตกเขตบางนา · แตะเพื่อดู</p></div></div>'''

A2 = verdict('<label class="toggle"><span class="sw on"></span>เตือนฉันทุกเช้า 7:00 น.</label>')
B2 = verdict() + '''<div class="card">
  <p class="ctitle">แจ้งเตือนตอนเช้า</p>
  <p class="muted small">ส่งสรุปทุกเช้าก่อนออกจากบ้าน</p>
  <div class="pills"><span class="pill">6:00</span><span class="pill on">7:00</span><span class="pill">8:00</span></div>
  <p class="small">เขต: <b>บางนา</b> · วันทำงานเท่านั้น <span class="sw on sm"></span></p>
  <span class="btn">เปิดแจ้งเตือน</span>
</div>'''

A3 = verdict() + '''<div class="strip"><span class="live"></span><span>สด · AI นับรถจากกล้อง กทม. <b>312</b> ตัว · ชั่วโมงนี้ <b>48,210</b> คัน</span></div>''' + checks()
B3 = verdict() + '''<div class="card cam">
  <div class="shot"><img src="/hero/benjakitti-960.webp" alt="">
    <span class="box" style="left:22%;top:58%;width:14%;height:16%"></span>
    <span class="box" style="left:48%;top:62%;width:12%;height:14%"></span>
    <span class="box" style="left:66%;top:55%;width:10%;height:13%"></span>
    <span class="tag"><span class="live"></span>สด · แยกอโศก</span></div>
  <p><b>AI เห็นรถ 18 คัน</b> · ถนนโล่ง</p>
  <p class="muted small">กล้อง กทม. · อัปเดตทุก 30 วินาที · แตะเพื่อดูกล้องอื่น</p>
</div>'''
C3 = verdict() + '''<div class="card counter">
  <p class="muted small">วันนี้ AI นับรถจากกล้อง กทม. ไปแล้ว</p>
  <p class="big num">1,204,331 <span class="unit">คัน</span></p>
  <p class="small"><span class="live"></span> ตัวเลขขึ้นเองทุก 30 วินาที · ตอนนี้ <b>812</b> คัน/นาที</p>
</div>'''

CSS = r"""
*{box-sizing:border-box}body{margin:0;font-family:"Noto Sans Thai Looped",system-ui,sans-serif;background:#fffaf0;color:#052812}
main{max-width:1150px;margin:0 auto;padding:24px}
h1,h2{font-family:"Fraunces","Noto Serif Thai",serif;font-weight:500}h1{font-size:2rem;margin:0 0 4px}
h2{font-size:1.5rem;margin:40px 0 4px;padding-top:24px;border-top:1px solid #e8e1cf}
.intro,.note{color:#5d7365}.note{font-size:.9rem;margin:0 0 16px}
.row{display:flex;flex-wrap:wrap;gap:28px;align-items:flex-start}
figure{margin:0}figcaption{margin-top:10px;font-weight:600;max-width:340px}figcaption span{display:block;font-weight:400;color:#5d7365;font-size:.9rem}
.phone{width:340px;border:10px solid #1d2a22;border-radius:34px;background:#fffaf0;overflow:hidden;padding:0 12px 16px;min-height:520px}
.bar{font-weight:700;padding:12px 2px;border-bottom:1px solid #e8e1cf;margin:0 -12px 12px;padding-left:14px;background:#fff}
.card{background:#fff;border:1px solid #e8e1cf;border-radius:14px;padding:14px;margin-bottom:10px;box-shadow:0 8px 24px -14px rgba(5,40,18,.16)}
.vrow{display:flex;align-items:center;gap:10px}.vtitle{font-size:1.6rem;font-weight:700;color:#854d0e}
.vhead{font-weight:700;font-size:1.05rem;margin:10px 0 2px}.muted{color:#5d7365;margin:0}.small{font-size:.82rem}
.sos{display:inline-block;margin-top:8px;background:#cf222e;color:#fff;border-radius:999px;padding:6px 16px;font-weight:700;font-size:.85rem}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--c)}.dot.big{width:14px;height:14px}
.checks{list-style:none;margin:6px 0 0;padding:0}.checks li{display:flex;justify-content:space-between;padding:9px 0;border-top:1px solid #f0eadb;font-size:.9rem}
.toggle{display:flex;align-items:center;gap:10px;margin-top:12px;padding-top:12px;border-top:1px solid #f0eadb;font-weight:600;font-size:.9rem}
.sw{display:inline-block;width:40px;height:22px;border-radius:999px;background:#d3ccb8;position:relative;vertical-align:middle}
.sw::after{content:"";position:absolute;top:3px;left:3px;width:16px;height:16px;border-radius:50%;background:#fff;transition:left .2s}
.sw.on{background:#24582a}.sw.on::after{left:21px}.sw.sm{width:34px;height:19px}.sw.sm::after{width:13px;height:13px}.sw.sm.on::after{left:18px}
.ctitle{font-weight:700;margin:0}.pills{display:flex;gap:6px;margin:10px 0}
.pill{border:1px solid #b4bfb8;border-radius:999px;padding:4px 12px;font-size:.85rem}.pill.on{background:#24582a;color:#fff;border-color:#24582a}
.btn{display:block;text-align:center;margin-top:10px;background:#24582a;color:#fff;border-radius:999px;padding:9px;font-weight:700}
.lock{width:340px;height:520px;border:10px solid #1d2a22;border-radius:34px;padding:40px 14px;color:#fff;
 background:linear-gradient(180deg,rgba(5,40,18,.55),rgba(5,40,18,.85)),url(/hero/benjakitti-960.webp) center/cover}
.clock{font-size:4rem;text-align:center;font-weight:300}.date{text-align:center;margin-bottom:28px}
.notif{background:rgba(255,255,255,.88);color:#052812;border-radius:16px;padding:10px 12px}.notif b{display:block;margin-top:4px}.notif p{margin:2px 0 0;font-size:.85rem}
.napp{display:flex;align-items:center;gap:6px;font-size:.75rem;color:#5d7365}.nicon{width:16px;height:16px;border-radius:4px;background:#24582a}
.strip{display:flex;gap:8px;align-items:center;font-size:.82rem;background:#e6eae7;border-radius:999px;padding:7px 12px;margin-bottom:10px}
.live{display:inline-block;width:8px;height:8px;border-radius:50%;background:#1a7f37;box-shadow:0 0 0 3px rgba(26,127,55,.25);flex:none}
.cam p{margin:6px 0 0}.shot{position:relative;border-radius:10px;overflow:hidden;aspect-ratio:16/9}
.shot img{width:100%;height:100%;object-fit:cover;display:block}
.box{position:absolute;border:2px solid #facc15;border-radius:3px}
.tag{position:absolute;left:8px;top:8px;background:rgba(5,40,18,.75);color:#fff;font-size:.75rem;border-radius:999px;padding:3px 10px;display:flex;align-items:center;gap:6px}
.counter .big{font-size:2rem;font-weight:700;margin:2px 0}.unit{font-size:1rem;font-weight:600;color:#5d7365}.num{font-family:"JetBrains Mono",monospace}
.counter p{margin:0}.badge{display:inline-block;background:#fef9c3;color:#854d0e;border-radius:999px;padding:2px 10px;font-size:.8rem;margin-left:6px}
"""

html = f'''<!doctype html><html lang="th"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ตัวอย่าง: แจ้งเตือนตอนเช้า และ AI นับรถบนหน้าแรก</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Noto+Sans+Thai+Looped:wght@400;600;700&family=Fraunces:opsz,wght@9..144,500&family=Noto+Serif+Thai:wght@500&family=JetBrains+Mono:wght@600&display=swap">
<style>{CSS}</style></head><body><main>
<h1>ตัวอย่างหน้าตา ข้อ 2 และ ข้อ 3</h1>
<p class="intro">เป็นภาพจำลองบนมือถือ ตัวเลขเป็นตัวอย่าง ยังไม่ใช่ข้อมูลจริง</p>

<h2>ข้อ 2 · แจ้งเตือนตอน 7 โมงเช้า</h2>
<p class="note">ทุกเช้าเว็บส่งสรุป "ออกได้ไหม" ไปที่มือถือ ใช้ระบบแจ้งเตือนที่หน้า "ประกาศเตือน" มีอยู่แล้ว · iPhone ต้องกด "เพิ่มไปยังหน้าจอโฮม" ก่อนถึงจะรับแจ้งเตือนได้</p>
<div class="row">
{phone(A2, 'แบบ A · สวิตช์ในกล่องคำตอบ<span>กดเปิดได้ทันทีตรงที่อ่านคำตอบ ง่ายสุด เวลาตายตัว 7:00</span>')}
{phone(B2, 'แบบ B · การ์ดตั้งค่าแยก<span>เลือกเวลา 6/7/8 โมง เลือกเขต และเฉพาะวันทำงาน ยืดหยุ่นกว่า แต่ยาวกว่า</span>')}
<figure>{LOCK}<figcaption>ที่จะเห็นบนมือถือตอน 7:00<span>หัวเรื่อง = คำตอบหลัก · บรรทัดล่าง = สาเหตุ · แตะแล้วเปิดหน้าภาพรวม</span></figcaption></figure>
</div>

<h2>ข้อ 3 · AI นับรถบนหน้าแรก</h2>
<p class="note">ให้คนเห็นว่าเว็บมีข้อมูลสดจากกล้องจริง ใช้ข้อมูลที่ระบบนับรถจากกล้อง กทม. มีอยู่แล้ว</p>
<div class="row">
{phone(A3, 'แบบ A · แถบบางใต้คำตอบ<span>บรรทัดเดียว ไม่กินพื้นที่ บอกว่ากล้องกี่ตัว นับได้กี่คัน</span>')}
{phone(B3, 'แบบ B · ภาพกล้องสด 1 ตัว<span>เห็นภาพจริงพร้อมกรอบรถที่ AI เห็น ดึงดูดสุด แต่ใช้เน็ตมากกว่า และกินที่หน้าจอ</span>')}
{phone(C3, 'แบบ C · ตัวเลขนับสะสมวันนี้<span>ตัวเลขใหญ่ขึ้นเรื่อย ๆ ดูมีชีวิต แต่ไม่ได้ช่วยตัดสินใจเรื่องออกจากบ้านโดยตรง</span>')}
</div>
</main></body></html>'''
open(os.path.join(OUT, 'feature-options.html'), 'w', encoding='utf-8').write(html)
print('ok')
