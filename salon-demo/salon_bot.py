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
from zoneinfo import ZoneInfo
import requests

SALON = {
    "name": "Rose Beauty Salon (Demo)",
    "address": "123 High Street, London W1",
    "phone": "+44 20 0000 0000",
    "instagram": "@rose_salon_demo",
    "currency": "$",
    "tz": "Europe/London",
    "open": "09:00", "close": "19:00", "closed_weekday": 6,   # Sunday (Mon=0)
    "services": [
        {"id": "hair", "name": "Haircut & Style", "price": 45, "min": 45},
        {"id": "color", "name": "Hair Colour", "price": 120, "min": 120},
        {"id": "brow", "name": "Brow Shaping", "price": 20, "min": 30},
        {"id": "nail", "name": "Gel Nails", "price": 55, "min": 90},
        {"id": "makeup", "name": "Make-up", "price": 80, "min": 90},
    ],
    "staff": [
        {"id": "sara", "name": "Sarah", "about": "colour & highlights, 8 years", "services": ["hair", "color"]},
        {"id": "neda", "name": "Nina", "about": "nails & brows", "services": ["brow", "nail"]},
        {"id": "mina", "name": "Mia", "about": "bridal make-up & cuts", "services": ["hair", "makeup", "brow"]},
    ],
}
TZ = ZoneInfo(SALON["tz"])
WD = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
WDL = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
STEP = 30  # minutes between start times

TOKEN = os.environ["BOT_TOKEN"]
API = f"https://api.telegram.org/bot{TOKEN}/"
OWNER = os.getenv("OWNER_CHAT_ID", "").strip()
GEMINI = os.getenv("GEMINI_API_KEY", "").strip()
DATA = os.getenv("DATA_FILE", "data/salon.json")
DEMO = os.getenv("DEMO", "1") == "1"
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("salon")


def fa(x): return str(x)
def toman(k): return f"{SALON['currency']}{k:,}"
def svc(i): return next(s for s in SALON["services"] if s["id"] == i)
def stf(i): return next(s for s in SALON["staff"] if s["id"] == i)
def now(): return datetime.now(TZ)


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


MAIN = [[b("📅 Book an appointment", "book")], [b("💇 Services & prices", "svc"), b("👩‍🎨 Our stylists", "staff")],
        [b("🗓 My bookings", "mine"), b("📍 Location & hours", "info")]]
BACK = [[b("🏠 Main menu", "home")]]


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


def day_label(iso):
    d = datetime.fromisoformat(iso).date()
    rel = {0: "Today", 1: "Tomorrow"}.get((d - now().date()).days)
    return (rel + ", " if rel else "") + WD[d.weekday()] + " " + d.strftime("%d %b").lstrip("0")


def bk_text(x):
    return (f"💇 {svc(x['service'])['name']} — {stf(x['staff'])['name']}\n"
            f"🗓 {day_label(x['day'])} at {fa(x['time'])}\n💰 {toman(svc(x['service'])['price'])}")


# ---------------- AI answers ----------------
def ai_answer(q):
    if not GEMINI:
        return None
    info = json.dumps(SALON, ensure_ascii=False)
    prompt = ("You are the friendly, concise receptionist of this beauty salon. Answer only from the info below, "
              "in the customer's language (English by default), in 1-3 short sentences, plain text. "
              "If you don't know, ask them to call the salon. To book, tell them to tap 'Book an appointment'.\n"
              f"Salon info: {info}\nCustomer: {q}")
    try:
        r = requests.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent",
                          params={"key": GEMINI}, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=30).json()
        return r["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception as e:
        log.warning("gemini: %s", e)


# ---------------- handlers ----------------
def home(chat, name=""):
    send(chat, f"Hi{(' ' + html.escape(name)) if name else ''} 🌸\nWelcome to <b>{SALON['name']}</b>.\n"
               "Book in a few taps below, or just type your question.", MAIN)


def on_message(db, m):
    chat = m["chat"]["id"]; uid = str(chat); text = (m.get("text") or "").strip()
    dr = db["draft"].get(uid)
    if m.get("contact") or (dr and dr.get("step") == "phone" and text and text.replace("+", "").replace(" ", "").isdigit()):
        if dr and dr.get("step") == "phone":
            phone = m["contact"]["phone_number"] if m.get("contact") else text
            return finish_booking(db, chat, m["from"], phone)
    if text in ("/start", "menu", "Menu", "/menu"):
        if (db["draft"].pop(uid, None) or {}).get("step") == "phone":
            r = call("sendMessage", chat_id=chat, text="…", reply_markup={"remove_keyboard": True})
            if r: call("deleteMessage", chat_id=chat, message_id=r["message_id"])
        return home(chat, m["from"].get("first_name", ""))
    if text == "/today" and (uid == OWNER or DEMO):
        return send(chat, today_list(db) or "No bookings for today.")
    if text == "/id":
        return send(chat, f"<code>{chat}</code>")
    if text:
        call("sendChatAction", chat_id=chat, action="typing")
        a = ai_answer(text)
        send(chat, html.escape(a) if a else f"Thanks for your message 🙏 For a quick answer call {SALON['phone']}, or use the menu.",
             [[b("📅 Book an appointment", "book"), b("🏠 Menu", "home")]])


def today_list(db):
    t = now().date().isoformat()
    xs = sorted((x for x in db["bookings"] if x["day"] == t and x["status"] in ("pending", "ok")), key=lambda x: x["time"])
    if not xs: return ""
    return "📋 <b>Today's bookings</b>\n\n" + "\n".join(
        f"{fa(x['time'])} | {svc(x['service'])['name']} | {stf(x['staff'])['name']} | {html.escape(x['name'])} {fa(x['phone'])}"
        + (" ⏳" if x["status"] == "pending" else " ✅") for x in xs)


def on_callback(db, q):
    chat = q["message"]["chat"]["id"]; mid = q["message"]["message_id"]; uid = str(chat); d = q["data"]
    call("answerCallbackQuery", callback_query_id=q["id"])
    dr = db["draft"].setdefault(uid, {})
    if d == "home":
        db["draft"].pop(uid, None)
        return edit(chat, mid, f"<b>{SALON['name']}</b>\nHow can we help?", MAIN)
    if d == "svc":
        t = "💇 <b>Services & prices</b>\n\n" + "\n".join(
            f"• {s['name']}: {toman(s['price'])} ({s['min']} min)" for s in SALON["services"])
        return edit(chat, mid, t, [[b("📅 Book an appointment", "book")]] + BACK)
    if d == "staff":
        t = "👩‍🎨 <b>Our stylists</b>\n\n" + "\n".join(
            f"• <b>{s['name']}</b>: {s['about']}" for s in SALON["staff"]) + f"\n\nSee their work on Instagram {SALON['instagram']}"
        return edit(chat, mid, t, [[b("📅 Book an appointment", "book")]] + BACK)
    if d == "info":
        cl = WDL[SALON["closed_weekday"]]
        t = (f"📍 {SALON['address']}\n☎️ {SALON['phone']}\n🕙 {SALON['open']}–{SALON['close']} daily, "
             f"closed on {cl}s\n📸 {SALON['instagram']}")
        return edit(chat, mid, t, BACK)
    if d == "mine":
        xs = [x for x in db["bookings"] if x["user"] == uid and x["status"] in ("pending", "ok") and x["day"] >= now().date().isoformat()]
        if not xs:
            return edit(chat, mid, "You have no upcoming bookings.", [[b("📅 Book an appointment", "book")]] + BACK)
        t = "🗓 <b>My bookings</b>\n\n" + "\n\n".join(
            f"#{fa(x['id'])} {'✅ Confirmed' if x['status'] == 'ok' else '⏳ Awaiting confirmation'}\n" + bk_text(x) for x in xs)
        return edit(chat, mid, t, [[b(f"❌ Cancel #{x['id']}", f"cx:{x['id']}")] for x in xs] + BACK)
    if d.startswith("cx:"):
        x = next((x for x in db["bookings"] if x["id"] == int(d[3:]) and x["user"] == uid), None)
        if x and x["status"] in ("pending", "ok"):
            x["status"] = "cancelled"
            for o in owners(uid): send(o, f"❌ Customer cancelled booking #{x['id']}\n" + bk_text(x))
        return edit(chat, mid, "Your booking has been cancelled.", BACK)
    if d == "book":
        dr.clear(); dr["step"] = "service"
        return edit(chat, mid, "Step 1/4 — Which service?",
                    [[b(f"{s['name']} — {toman(s['price'])}", "s:" + s["id"])] for s in SALON["services"]] + BACK)
    if d.startswith("s:"):
        dr.update(service=d[2:], step="staff")
        st = [s for s in SALON["staff"] if dr["service"] in s["services"]]
        return edit(chat, mid, f"Step 2/4 — {svc(dr['service'])['name']}: which stylist?",
                    [[b(s["name"], "p:" + s["id"])] for s in st] + [[b("No preference", "p:any")]] + BACK)
    if d.startswith("p:"):
        dr.update(staff=d[2:], step="day")
        return edit(chat, mid, "Step 3/4 — Which day?", [[b(day_label(x.isoformat()), "d:" + x.isoformat())] for x in days()] + BACK)
    if d.startswith("d:"):
        dr.update(day=d[2:], step="time")
        pool = [dr["staff"]] if dr["staff"] != "any" else [s["id"] for s in SALON["staff"] if dr["service"] in s["services"]]
        times = sorted({t for p in pool for t in free_slots(db, p, dr["service"], dr["day"])})
        if not times:
            return edit(chat, mid, "No free times that day — please pick another day.",
                        [[b(day_label(x.isoformat()), "d:" + x.isoformat())] for x in days()] + BACK)
        rows = [times[i:i + 4] for i in range(0, len(times), 4)]
        return edit(chat, mid, f"Step 4/4 — {day_label(dr['day'])}: what time?",
                    [[b(fa(t), "t:" + t) for t in r] for r in rows] + BACK)
    if d.startswith("t:"):
        t = d[2:]
        pool = [dr["staff"]] if dr.get("staff") != "any" else [s["id"] for s in SALON["staff"] if dr["service"] in s["services"]]
        who = next((p for p in pool if t in free_slots(db, p, dr["service"], dr["day"])), None)
        if not who:
            return edit(chat, mid, "Sorry, that time was just taken 😕 Please pick another.", [[b("Choose again", "d:" + dr["day"])]])
        dr.update(time=t, staff=who, step="phone")
        edit(chat, mid, "Almost done ✨\n" + bk_text(dr))
        return send(chat, "To confirm, share your phone number with the button below (or type it):",
                    reply_kb={"keyboard": [[{"text": "📱 Share my number", "request_contact": True}]],
                              "resize_keyboard": True, "one_time_keyboard": True})
    if d.startswith("ok:") or d.startswith("no:"):
        x = next((x for x in db["bookings"] if x["id"] == int(d[3:])), None)
        if not x or x["status"] != "pending":
            return
        if uid != OWNER and not (DEMO and uid == x["user"]):
            return
        x["status"] = "ok" if d[:2] == "ok" else "rejected"
        edit(chat, mid, ("✅ Confirmed\n" if x["status"] == "ok" else "❌ Declined\n") + bk_text(x) + f"\n👤 {html.escape(x['name'])} {fa(x['phone'])}")
        if x["status"] == "ok":
            send(x["user"], "🎉 Your appointment is confirmed!\n" + bk_text(x) + f"\n📍 {SALON['address']}\nWe'll remind you the day before.")
        else:
            send(x["user"], "Sorry, the salon can't take this slot 🙏 Please choose another time.", [[b("📅 Book again", "book")]])


def owners(uid):
    o = [OWNER] if OWNER else []
    if DEMO and uid not in o: o.append(uid)
    return o


def finish_booking(db, chat, user, phone):
    uid = str(chat); dr = db["draft"].pop(uid)
    if dr["time"] not in free_slots(db, dr["staff"], dr["service"], dr["day"]):
        call("sendMessage", chat_id=chat, text="Sorry, that time was just taken 😕", reply_markup={"remove_keyboard": True})
        return send(chat, "Please choose another time:", [[b("📅 Book again", "book")]])
    x = {"id": db["next"], "user": uid, "name": user.get("first_name", "") + " " + user.get("last_name", ""),
         "phone": phone, "service": dr["service"], "staff": dr["staff"], "day": dr["day"], "time": dr["time"],
         "status": "pending", "reminded": False, "created": int(time.time())}
    db["next"] += 1; db["bookings"].append(x)
    call("sendMessage", chat_id=chat, text=f"Request received ✅ (#{x['id']})\n" + bk_text(x) +
         "\nWe'll message you as soon as the salon confirms.", parse_mode="HTML", reply_markup={"remove_keyboard": True})
    for o in owners(uid):
        head = "🔔 <b>New booking</b>" + ("\n<i>(Demo preview: this is what the salon owner receives)</i>" if o != OWNER else "")
        send(o, f"{head}\n#{fa(x['id'])}\n" + bk_text(x) + f"\n👤 {html.escape(x['name'])} — {fa(phone)}",
             [[b("✅ Confirm", f"ok:{x['id']}"), b("❌ Decline", f"no:{x['id']}")]])


def reminders(db):
    t = (now() + timedelta(days=1)).date().isoformat()
    if now().hour < 10: return
    for x in db["bookings"]:
        if x["day"] == t and x["status"] == "ok" and not x["reminded"]:
            send(x["user"], "⏰ Reminder: your appointment is tomorrow\n" + bk_text(x) + f"\n📍 {SALON['address']}",
                 [[b("❌ I can't make it (cancel)", f"cx:{x['id']}")]])
            x["reminded"] = True


def main():
    db = load()
    stop = time.time() + int(os.getenv("RUN_MINUTES", "0")) * 60
    call("setMyCommands", commands=[{"command": "start", "description": "Main menu"}])
    call("setMyName", name=SALON["name"])
    call("setMyShortDescription", short_description=f"Book at {SALON['name']} online, 24/7 — no phone calls needed")
    call("setMyDescription", description=(f"🌸 {SALON['name']}\n\n📅 Book an appointment in seconds\n💇 Services & prices\n"
                                          "⏰ Reminder the day before\n\nTap START to begin."))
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
