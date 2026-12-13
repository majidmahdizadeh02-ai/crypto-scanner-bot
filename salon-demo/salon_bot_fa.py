"""
Salon booking bot (demo) - Majid Studio
Telegram Bot API over plain HTTPS (requests only). Long polling.

Customer: services & prices, stylists, book (service -> stylist -> day -> free time -> phone),
          my bookings / cancel, hours & address, free questions answered by AI (Gemini, optional).
Owner:    instant alert with Confirm / Reject buttons, /today list, reminder to client the day before.
DEMO=1:   every customer also gets the owner's alert (marked as preview) so a prospect can try both sides.

Env: BOT_TOKEN (required), OWNER_CHAT_ID (optional), GEMINI_API_KEY (optional),
     DATA_FILE (default data/salon.json), DEMO (default 1), RUN_MINUTES (0 = forever)
Edit SALON below for a real client.
"""
import json, os, time, logging, html
from datetime import datetime, timedelta, timezone
import requests

SALON = {
    "name": "سالن زیبایی رز (نمونه)",
    "address": "تهران، خیابان ولیعصر، نرسیده به پارک ساعی، پلاک ۱۲۳",
    "phone": "021-00000000",
    "instagram": "@rose_salon_demo",
    "open": "10:00", "close": "20:00", "closed_weekday": 4,   # Friday (Mon=0)
    "services": [
        {"id": "hair", "name": "کوتاهی مو", "price": 350, "min": 45},
        {"id": "color", "name": "رنگ مو", "price": 1800, "min": 120},
        {"id": "brow", "name": "اصلاح ابرو", "price": 150, "min": 30},
        {"id": "nail", "name": "کاشت ناخن", "price": 900, "min": 90},
        {"id": "makeup", "name": "میکاپ", "price": 2500, "min": 90},
    ],
    "staff": [
        {"id": "sara", "name": "سارا", "about": "رنگ و لایت، ۸ سال سابقه", "services": ["hair", "color"]},
        {"id": "neda", "name": "ندا", "about": "ناخن و ابرو", "services": ["brow", "nail"]},
        {"id": "mina", "name": "مینا", "about": "میکاپ عروس و کوتاهی", "services": ["hair", "makeup", "brow"]},
    ],
}
TEHRAN = timezone(timedelta(hours=3, minutes=30))
FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
WD = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه", "شنبه", "یکشنبه"]
STEP = 30  # minutes between start times

TOKEN = os.environ["BOT_TOKEN"]
API = f"https://api.telegram.org/bot{TOKEN}/"
OWNER = os.getenv("OWNER_CHAT_ID", "").strip()
GEMINI = os.getenv("GEMINI_API_KEY", "").strip()
DATA = os.getenv("DATA_FILE", "data/salon.json")
DEMO = os.getenv("DEMO", "1") == "1"
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("salon")


def fa(x): return str(x).translate(FA)
def toman(k): return fa(f"{k * 1000:,}").replace(",", "٬") + " تومان"
def svc(i): return next(s for s in SALON["services"] if s["id"] == i)
def stf(i): return next(s for s in SALON["staff"] if s["id"] == i)
def now(): return datetime.now(TEHRAN)


# ---------------- storage ----------------
def load():
    try:
        return json.load(open(DATA, encoding="utf-8"))
    except Exception:
        return {"offset": 0, "bookings": [], "next": 1, "draft": {}}


def save(db):
    os.makedirs(os.path.dirname(DATA) or ".", exist_ok=True)
    tmp = DATA + ".tmp"
    json.dump(db, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    os.replace(tmp, DATA)


# ---------------- telegram ----------------
def call(method, **p):
    try:
        r = requests.post(API + method, json=p, timeout=60).json()
        if not r.get("ok"):
            log.warning("%s: %s", method, r.get("description"))
        return r.get("result")
    except Exception as e:
        log.warning("%s failed: %s", method, e)


def send(chat, text, kb=None, reply_kb=None):
    p = {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if kb: p["reply_markup"] = {"inline_keyboard": kb}
    if reply_kb: p["reply_markup"] = reply_kb
    return call("sendMessage", **p)


def edit(chat, mid, text, kb=None):
    p = {"chat_id": chat, "message_id": mid, "text": text, "parse_mode": "HTML"}
    if kb: p["reply_markup"] = {"inline_keyboard": kb}
    call("editMessageText", **p)


def b(t, d): return {"text": t, "callback_data": d}


MAIN = [[b("📅 رزرو نوبت", "book")], [b("💇 خدمات و قیمت‌ها", "svc"), b("👩‍🎨 آرایشگرها", "staff")],
        [b("🗓 نوبت‌های من", "mine"), b("📍 آدرس و ساعت کاری", "info")]]
BACK = [[b("🏠 منوی اصلی", "home")]]


# ---------------- availability ----------------
def hm(s): h, m = s.split(":"); return int(h) * 60 + int(m)


def days():
    out, d = [], now().date()
    while len(out) < 6:
        if d.weekday() != SALON["closed_weekday"]:
            out.append(d)
        d += timedelta(days=1)
    return out


def free_slots(db, staff, service, day):
    dur = svc(service)["min"]
    busy = [(hm(x["time"]), hm(x["time"]) + svc(x["service"])["min"]) for x in db["bookings"]
            if x["staff"] == staff and x["day"] == day and x["status"] in ("pending", "ok")]
    start, end = hm(SALON["open"]), hm(SALON["close"])
    if day == now().date().isoformat():
        n = now(); start = max(start, (n.hour * 60 + n.minute) // STEP * STEP + 2 * STEP)
    out = []
    for t in range(start, end - dur + 1, STEP):
        if all(t + dur <= a or t >= z for a, z in busy):
            out.append(f"{t // 60:02d}:{t % 60:02d}")
    return out


def jalali(d):
    gy, gm, gd = d.year, d.month, d.day
    g = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days_ = 355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 + gd + g[gm - 1]
    jy = -1595 + 33 * (days_ // 12053); days_ %= 12053
    jy += 4 * (days_ // 1461); days_ %= 1461
    if days_ > 365:
        jy += (days_ - 1) // 365; days_ = (days_ - 1) % 365
    jm = 1 + days_ // 31 if days_ < 186 else 7 + (days_ - 186) // 30
    jd = 1 + (days_ % 31 if days_ < 186 else (days_ - 186) % 30)
    return jy, jm, jd


JM = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]


def day_label(iso):
    d = datetime.fromisoformat(iso).date()
    rel = {0: "امروز", 1: "فردا"}.get((d - now().date()).days)
    _, jm, jd = jalali(d)
    return (rel + " " if rel else "") + WD[d.weekday()] + " " + fa(jd) + " " + JM[jm - 1]


def bk_text(x):
    return (f"💇 {svc(x['service'])['name']} — {stf(x['staff'])['name']}\n"
            f"🗓 {day_label(x['day'])} ساعت {fa(x['time'])}\n💰 {toman(svc(x['service'])['price'])}")


# ---------------- AI answers ----------------
def ai_answer(q):
    if not GEMINI:
        return None
    info = json.dumps(SALON, ensure_ascii=False)
    prompt = ("تو منشی مؤدب و کوتاه‌گوی این سالن زیبایی هستی. فقط با این اطلاعات به فارسی جواب بده، "
              "قیمت‌ها به هزار تومان است. اگر جواب را نمی‌دانی بگو با شمارهٔ سالن تماس بگیرند. "
              f"برای رزرو بگو دکمهٔ «رزرو نوبت» را بزنند.\nاطلاعات: {info}\nسؤال مشتری: {q}")
    try:
        r = requests.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent",
                          params={"key": GEMINI}, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=30).json()
        return r["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception as e:
        log.warning("gemini: %s", e)


# ---------------- handlers ----------------
def home(chat, name=""):
    send(chat, f"سلام{(' ' + html.escape(name)) if name else ''} 🌸\nبه <b>{SALON['name']}</b> خوش اومدی.\n"
               "از منوی زیر نوبت بگیر، یا سؤالت رو همین‌جا بنویس.", MAIN)


def on_message(db, m):
    chat = m["chat"]["id"]; uid = str(chat); text = (m.get("text") or "").strip()
    dr = db["draft"].get(uid)
    if m.get("contact") or (dr and dr.get("step") == "phone" and text and text.replace("+", "").replace(" ", "").isdigit()):
        if dr and dr.get("step") == "phone":
            phone = m["contact"]["phone_number"] if m.get("contact") else text
            return finish_booking(db, chat, m["from"], phone)
    if text in ("/start", "منو", "/menu"):
        if (db["draft"].pop(uid, None) or {}).get("step") == "phone":
            r = call("sendMessage", chat_id=chat, text="…", reply_markup={"remove_keyboard": True})
            if r: call("deleteMessage", chat_id=chat, message_id=r["message_id"])
        return home(chat, m["from"].get("first_name", ""))
    if text == "/today" and (uid == OWNER or DEMO):
        return send(chat, today_list(db) or "امروز نوبتی ثبت نشده.")
    if text == "/id":
        return send(chat, f"<code>{chat}</code>")
    if text:
        call("sendChatAction", chat_id=chat, action="typing")
        a = ai_answer(text)
        send(chat, html.escape(a) if a else f"سؤالت رسید 🙏 برای جواب سریع با {fa(SALON['phone'])} تماس بگیر یا از منو استفاده کن.",
             [[b("📅 رزرو نوبت", "book"), b("🏠 منو", "home")]])


def today_list(db):
    t = now().date().isoformat()
    xs = sorted((x for x in db["bookings"] if x["day"] == t and x["status"] in ("pending", "ok")), key=lambda x: x["time"])
    if not xs: return ""
    return "📋 <b>نوبت‌های امروز</b>\n\n" + "\n".join(
        f"{fa(x['time'])} | {svc(x['service'])['name']} | {stf(x['staff'])['name']} | {html.escape(x['name'])} {fa(x['phone'])}"
        + (" ⏳" if x["status"] == "pending" else " ✅") for x in xs)


def on_callback(db, q):
    chat = q["message"]["chat"]["id"]; mid = q["message"]["message_id"]; uid = str(chat); d = q["data"]
    call("answerCallbackQuery", callback_query_id=q["id"])
    dr = db["draft"].setdefault(uid, {})
    if d == "home":
        db["draft"].pop(uid, None)
        return edit(chat, mid, f"<b>{SALON['name']}</b>\nچه کاری برات انجام بدم؟", MAIN)
    if d == "svc":
        t = "💇 <b>خدمات و قیمت‌ها</b>\n\n" + "\n".join(
            f"• {s['name']}: {toman(s['price'])} ({fa(s['min'])} دقیقه)" for s in SALON["services"])
        return edit(chat, mid, t, [[b("📅 رزرو نوبت", "book")]] + BACK)
    if d == "staff":
        t = "👩‍🎨 <b>آرایشگرها</b>\n\n" + "\n".join(
            f"• <b>{s['name']}</b>: {s['about']}" for s in SALON["staff"]) + f"\n\nنمونه‌کارها در اینستاگرام {SALON['instagram']}"
        return edit(chat, mid, t, [[b("📅 رزرو نوبت", "book")]] + BACK)
    if d == "info":
        cl = WD[SALON["closed_weekday"]]
        t = (f"📍 {SALON['address']}\n☎️ {fa(SALON['phone'])}\n🕙 هر روز {fa(SALON['open'])} تا {fa(SALON['close'])}، "
             f"{cl}ها تعطیل\n📸 {SALON['instagram']}")
        return edit(chat, mid, t, BACK)
    if d == "mine":
        xs = [x for x in db["bookings"] if x["user"] == uid and x["status"] in ("pending", "ok") and x["day"] >= now().date().isoformat()]
        if not xs:
            return edit(chat, mid, "نوبت فعالی نداری.", [[b("📅 رزرو نوبت", "book")]] + BACK)
        t = "🗓 <b>نوبت‌های من</b>\n\n" + "\n\n".join(
            f"#{fa(x['id'])} {'✅ تأیید شده' if x['status'] == 'ok' else '⏳ منتظر تأیید'}\n" + bk_text(x) for x in xs)
        return edit(chat, mid, t, [[b(f"❌ لغو #{fa(x['id'])}", f"cx:{x['id']}")] for x in xs] + BACK)
    if d.startswith("cx:"):
        x = next((x for x in db["bookings"] if x["id"] == int(d[3:]) and x["user"] == uid), None)
        if x and x["status"] in ("pending", "ok"):
            x["status"] = "cancelled"
            for o in owners(uid): send(o, f"❌ مشتری نوبت #{fa(x['id'])} را لغو کرد\n" + bk_text(x))
        return edit(chat, mid, "نوبتت لغو شد.", BACK)
    if d == "book":
        dr.clear(); dr["step"] = "service"
        return edit(chat, mid, "۱/۴ — چه خدمتی می‌خوای؟",
                    [[b(f"{s['name']} — {toman(s['price'])}", "s:" + s["id"])] for s in SALON["services"]] + BACK)
    if d.startswith("s:"):
        dr.update(service=d[2:], step="staff")
        st = [s for s in SALON["staff"] if dr["service"] in s["services"]]
        return edit(chat, mid, f"۲/۴ — {svc(dr['service'])['name']} با کدوم آرایشگر؟",
                    [[b(s["name"], "p:" + s["id"])] for s in st] + [[b("فرقی نمی‌کنه", "p:any")]] + BACK)
    if d.startswith("p:"):
        dr.update(staff=d[2:], step="day")
        return edit(chat, mid, "۳/۴ — چه روزی؟", [[b(day_label(x.isoformat()), "d:" + x.isoformat())] for x in days()] + BACK)
    if d.startswith("d:"):
        dr.update(day=d[2:], step="time")
        pool = [dr["staff"]] if dr["staff"] != "any" else [s["id"] for s in SALON["staff"] if dr["service"] in s["services"]]
        times = sorted({t for p in pool for t in free_slots(db, p, dr["service"], dr["day"])})
        if not times:
            return edit(chat, mid, "این روز وقت خالی نداره، یه روز دیگه انتخاب کن.",
                        [[b(day_label(x.isoformat()), "d:" + x.isoformat())] for x in days()] + BACK)
        rows = [times[i:i + 4] for i in range(0, len(times), 4)]
        return edit(chat, mid, f"۴/۴ — {day_label(dr['day'])}، چه ساعتی؟",
                    [[b(fa(t), "t:" + t) for t in r] for r in rows] + BACK)
    if d.startswith("t:"):
        t = d[2:]
        pool = [dr["staff"]] if dr.get("staff") != "any" else [s["id"] for s in SALON["staff"] if dr["service"] in s["services"]]
        who = next((p for p in pool if t in free_slots(db, p, dr["service"], dr["day"])), None)
        if not who:
            return edit(chat, mid, "این ساعت همین الان پر شد 😕 یکی دیگه انتخاب کن.", [[b("انتخاب دوباره", "d:" + dr["day"])]])
        dr.update(time=t, staff=who, step="phone")
        edit(chat, mid, "تقریباً تمومه ✨\n" + bk_text(dr))
        return send(chat, "برای ثبت نهایی، شماره‌ت رو با دکمهٔ زیر بفرست (یا تایپ کن):",
                    reply_kb={"keyboard": [[{"text": "📱 ارسال شماره", "request_contact": True}]],
                              "resize_keyboard": True, "one_time_keyboard": True})
    if d.startswith("ok:") or d.startswith("no:"):
        x = next((x for x in db["bookings"] if x["id"] == int(d[3:])), None)
        if not x or x["status"] != "pending":
            return
        if uid != OWNER and not (DEMO and uid == x["user"]):
            return
        x["status"] = "ok" if d[:2] == "ok" else "rejected"
        edit(chat, mid, ("✅ تأیید شد\n" if x["status"] == "ok" else "❌ رد شد\n") + bk_text(x) + f"\n👤 {html.escape(x['name'])} {fa(x['phone'])}")
        if x["status"] == "ok":
            send(x["user"], "🎉 نوبتت تأیید شد!\n" + bk_text(x) + f"\n📍 {SALON['address']}\nیه روز قبل یادآوری می‌کنم.")
        else:
            send(x["user"], "متأسفانه سالن این نوبت رو نتونست قبول کنه 🙏 لطفاً ساعت دیگه‌ای انتخاب کن.", [[b("📅 رزرو دوباره", "book")]])


def owners(uid):
    o = [OWNER] if OWNER else []
    if DEMO and uid not in o: o.append(uid)
    return o


def finish_booking(db, chat, user, phone):
    uid = str(chat); dr = db["draft"].pop(uid)
    if dr["time"] not in free_slots(db, dr["staff"], dr["service"], dr["day"]):
        call("sendMessage", chat_id=chat, text="این ساعت پر شد 😕", reply_markup={"remove_keyboard": True})
        return send(chat, "یه ساعت دیگه انتخاب کن:", [[b("📅 رزرو دوباره", "book")]])
    x = {"id": db["next"], "user": uid, "name": user.get("first_name", "") + " " + user.get("last_name", ""),
         "phone": phone, "service": dr["service"], "staff": dr["staff"], "day": dr["day"], "time": dr["time"],
         "status": "pending", "reminded": False, "created": int(time.time())}
    db["next"] += 1; db["bookings"].append(x)
    call("sendMessage", chat_id=chat, text=f"درخواستت ثبت شد ✅ (#{fa(x['id'])})\n" + bk_text(x) +
         "\nبه‌محض تأیید سالن خبرت می‌کنم.", parse_mode="HTML", reply_markup={"remove_keyboard": True})
    for o in owners(uid):
        head = "🔔 <b>نوبت جدید</b>" + ("\n<i>(پیش‌نمایش: این پیام برای صاحب سالن می‌رود)</i>" if o != OWNER else "")
        send(o, f"{head}\n#{fa(x['id'])}\n" + bk_text(x) + f"\n👤 {html.escape(x['name'])} — {fa(phone)}",
             [[b("✅ تأیید", f"ok:{x['id']}"), b("❌ رد", f"no:{x['id']}")]])


def reminders(db):
    t = (now() + timedelta(days=1)).date().isoformat()
    if now().hour < 10: return
    for x in db["bookings"]:
        if x["day"] == t and x["status"] == "ok" and not x["reminded"]:
            send(x["user"], "⏰ یادآوری: فردا نوبت داری\n" + bk_text(x) + f"\n📍 {SALON['address']}",
                 [[b("❌ نمی‌تونم بیام (لغو)", f"cx:{x['id']}")]])
            x["reminded"] = True


def main():
    db = load()
    stop = time.time() + int(os.getenv("RUN_MINUTES", "0")) * 60
    call("setMyCommands", commands=[{"command": "start", "description": "منوی اصلی"}])
    call("setMyName", name=SALON["name"])
    call("setMyShortDescription", short_description=f"نوبت‌دهی آنلاین {SALON['name']} — ۲۴ ساعته، بدون تماس تلفنی")
    call("setMyDescription", description=(f"🌸 {SALON['name']}\n\n📅 رزرو نوبت در چند ثانیه\n💇 خدمات و قیمت‌ها\n"
                                          "⏰ یادآوری یک روز قبل از نوبت\n\nبرای شروع دکمهٔ «شروع» را بزنید."))
    last_rem = 0
    while not int(os.getenv("RUN_MINUTES", "0")) or time.time() < stop:
        ups = call("getUpdates", offset=db["offset"], timeout=50, allowed_updates=["message", "callback_query"]) or []
        for u in ups:
            db["offset"] = u["update_id"] + 1
            try:
                if "message" in u: on_message(db, u["message"])
                elif "callback_query" in u: on_callback(db, u["callback_query"])
            except Exception as e:
                log.exception("update failed: %s", e)
        if time.time() - last_rem > 600:
            reminders(db); last_rem = time.time()
        save(db)


if __name__ == "__main__":
    main()
