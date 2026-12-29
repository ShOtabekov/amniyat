from fastapi import Cookie, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import html as _html
import re
import secrets
import time
from datetime import date, timedelta

from fastapi.responses import HTMLResponse

from . import tutor
from .auth import hash_password, issue_token, user_for_token, verify_password
from .config import CORS_ORIGINS, FRONTEND, LANGS, SECURE_COOKIES
from .db import Course, Group, Lesson, Membership, Progress, Session, Token, User
from .seed import seed

app = FastAPI(title="AMNIYAT — Академия киберзащиты", version="0.1.0")
# CORS только для явно разрешённых источников (по умолчанию — ни одного;
# фронтенд раздаётся тем же сервером, поэтому кросс-домен не нужен).
if CORS_ORIGINS:
    app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS,
                       allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("Content-Security-Policy",
        "default-src 'self'; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        "font-src 'self' https://cdn.jsdelivr.net data:; script-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
    return resp


# ---------- защита: лимитер и блокировка входов ----------
_RL = {}            # ключ -> список меток времени
_FAILS = {}         # email -> (кол-во неудач, заблокировано до)
MAX_FAILED = 5
LOCK_SECONDS = 900  # 15 минут


def _client_ip(request: Request) -> str:
    return request.client.host if request and request.client else "?"


def _rate_limit(key: str, limit: int, window: int = 60):
    now = time.time()
    arr = [t for t in _RL.get(key, []) if now - t < window]
    arr.append(now)
    _RL[key] = arr
    if len(arr) > limit:
        raise HTTPException(429, "Слишком много запросов. Подождите немного.")


def _login_locked(email: str) -> bool:
    _, until = _FAILS.get(email, (0, 0))
    return time.time() < until


def _login_failed(email: str):
    cnt, _ = _FAILS.get(email, (0, 0))
    cnt += 1
    until = time.time() + LOCK_SECONDS if cnt >= MAX_FAILED else 0
    _FAILS[email] = (cnt, until)


def _login_ok(email: str):
    _FAILS.pop(email, None)


def _weak_password(pw: str) -> bool:
    pw = pw or ""
    return (len(pw) < 8 or not re.search(r"[A-Za-zА-Яа-яЁё]", pw) or not re.search(r"\d", pw))


def _set_session_cookie(response: Response, token: str):
    response.set_cookie("amniyat", token, httponly=True, samesite="lax", secure=SECURE_COOKIES)


@app.on_event("startup")
def _startup():
    seed()


# ---------- прогресс, активность, ранги ----------
RANKS = [(0, "novice"), (50, "student"), (150, "defender"), (300, "analyst"), (600, "expert")]


def _rank(points):
    key = "novice"
    for th, k in RANKS:
        if points >= th:
            key = k
    return key


def _record_activity(u):
    today = date.today().isoformat()
    if u.last_active == today:
        return
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    u.streak = (u.streak or 0) + 1 if u.last_active == yesterday else 1
    u.last_active = today
    if (u.streak or 0) > (u.best_streak or 0):
        u.best_streak = u.streak


def _complete_lesson(s, uid, lid):
    """Добавляет прогресс, если его нет, и фиксирует дневную активность."""
    if s.query(Progress).filter(Progress.user_id == uid, Progress.lesson_id == lid).first():
        return False
    s.add(Progress(user_id=uid, lesson_id=lid))
    u = s.get(User, uid)
    if u:
        _record_activity(u)
    s.commit()
    return True


# ---------- схемы ----------
class Reg(BaseModel):
    email: str
    name: str
    password: str
    lang: str = "ru"
    role: str = "student"


class Login(BaseModel):
    email: str
    password: str


def _course_json(c: Course, full=False):
    d = {"id": c.id, "slug": c.slug, "track": c.track, "level": c.level,
         "hours": c.hours, "title": c.title, "desc": c.desc,
         "lessons_count": len(c.lessons)}
    if full:
        d["lessons"] = [{"id": l.id, "ord": l.ord, "type": l.type,
                         "minutes": l.minutes, "title": l.title} for l in c.lessons]
    return d


# ---------- API ----------
@app.get("/api/health")
def health():
    return {"ok": True, "service": "amniyat", "langs": LANGS}


@app.get("/api/courses")
def courses(track: str | None = None, level: int | None = None):
    with Session() as s:
        q = s.query(Course)
        if track:
            q = q.filter(Course.track == track)
        if level:
            q = q.filter(Course.level == level)
        return [_course_json(c) for c in q.order_by(Course.level, Course.id)]


@app.get("/api/paths")
def paths(amniyat: str | None = Cookie(default=None)):
    from .content import PATHS
    u = user_for_token(amniyat)
    with Session() as s:
        done = set()
        if u:
            done = {p.lesson_id for p in s.query(Progress).filter(Progress.user_id == u.id)}
        cmap = {c.slug: c for c in s.query(Course)}
        out = []
        for pth in PATHS:
            courses, td, tt = [], 0, 0
            for sl in pth["courses"]:
                c = cmap.get(sl)
                if not c:
                    continue
                ids = {l.id for l in c.lessons}
                d = len(ids & done)
                td += d; tt += len(ids)
                courses.append({"slug": sl, "title": c.title, "level": c.level,
                                "track": c.track, "done": d, "total": len(ids)})
            out.append({"slug": pth["slug"], "icon": pth.get("icon"), "title": pth["title"],
                        "desc": pth["desc"], "courses": courses, "done": td, "total": tt})
        return out


@app.get("/api/courses/{slug}")
def course(slug: str):
    with Session() as s:
        c = s.query(Course).filter(Course.slug == slug).first()
        if not c:
            raise HTTPException(404, "course not found")
        return _course_json(c, full=True)


@app.post("/api/register")
def register(r: Reg, response: Response, request: Request):
    _rate_limit(f"reg:{_client_ip(request)}", 10, 60)
    if _weak_password(r.password):
        raise HTTPException(422, "weak password")
    with Session() as s:
        if s.query(User).filter(User.email == r.email).first():
            raise HTTPException(409, "email already registered")
        u = User(email=r.email, name=r.name, password=hash_password(r.password),
                 lang=r.lang if r.lang in LANGS else "ru",
                 role="teacher" if r.role == "teacher" else "student")
        s.add(u); s.commit(); s.refresh(u)
        uid = u.id
    tok = issue_token(uid)
    _set_session_cookie(response, tok)
    return {"id": uid, "name": r.name, "email": r.email}


@app.post("/api/login")
def login(r: Login, response: Response, request: Request):
    _rate_limit(f"login:{_client_ip(request)}", 10, 60)
    email = (r.email or "").strip()
    if _login_locked(email):
        raise HTTPException(429, "account temporarily locked")
    with Session() as s:
        u = s.query(User).filter(User.email == email).first()
        if not u or not verify_password(r.password, u.password):
            _login_failed(email)
            raise HTTPException(401, "invalid credentials")
        uid, name = u.id, u.name
    _login_ok(email)
    tok = issue_token(uid)
    _set_session_cookie(response, tok)
    return {"id": uid, "name": name, "email": r.email}


@app.get("/api/me")
def me(amniyat: str | None = Cookie(default=None)):
    u = user_for_token(amniyat)
    if not u:
        raise HTTPException(401, "not authenticated")
    with Session() as s:
        fresh = s.get(User, u.id)
        ids = [p.lesson_id for p in s.query(Progress).filter(Progress.user_id == u.id)]
    points = len(ids) * 10
    return {"id": u.id, "name": u.name, "email": u.email, "lang": u.lang,
            "role": u.role, "lessons_done": len(ids), "done_ids": ids,
            "points": points, "rank": _rank(points),
            "streak": (fresh.streak or 0) if fresh else 0,
            "best_streak": (fresh.best_streak or 0) if fresh else 0}


@app.get("/api/me/achievements")
def achievements(amniyat: str | None = Cookie(default=None)):
    u = user_for_token(amniyat)
    if not u:
        raise HTTPException(401, "not authenticated")
    with Session() as s:
        fresh = s.get(User, u.id)
        done = {p.lesson_id for p in s.query(Progress).filter(Progress.user_id == u.id)}
        types = {}
        if done:
            for lid, tp in s.query(Lesson.id, Lesson.type).filter(Lesson.id.in_(done)):
                types[lid] = tp
        completed = sum(1 for ids in _course_lessonsets(s).values() if ids and ids <= done)
    n = len(done)
    points = n * 10
    best = (fresh.best_streak or 0) if fresh else 0
    lab = any(t == "lab" for t in types.values())
    quiz = any(t == "quiz" for t in types.values())
    checks = {
        "first": n >= 1, "lessons5": n >= 5, "lessons20": n >= 20,
        "quiz1": quiz, "lab1": lab,
        "course1": completed >= 1, "course3": completed >= 3,
        "streak3": best >= 3, "streak7": best >= 7, "points100": points >= 100,
    }
    return [{"key": k, "earned": v} for k, v in checks.items()]


@app.get("/api/leaderboard")
def leaderboard(amniyat: str | None = Cookie(default=None)):
    me = user_for_token(amniyat)
    with Session() as s:
        counts = {}
        for (uid,) in s.query(Progress.user_id):
            counts[uid] = counts.get(uid, 0) + 1
        rows = []
        for uid, cnt in counts.items():
            usr = s.get(User, uid)
            if not usr:
                continue
            rows.append({"name": usr.name, "points": cnt * 10, "uid": uid})
        rows.sort(key=lambda x: x["points"], reverse=True)
        top = rows[:10]
        out = []
        for i, r in enumerate(top):
            out.append({"rank": i + 1, "name": r["name"], "points": r["points"],
                        "me": bool(me and r["uid"] == me.id)})
        return out


@app.get("/api/me/courses")
def my_courses(amniyat: str | None = Cookie(default=None)):
    """Прогресс пользователя по каждому курсу."""
    u = user_for_token(amniyat)
    if not u:
        raise HTTPException(401, "not authenticated")
    with Session() as s:
        done = {p.lesson_id for p in s.query(Progress).filter(Progress.user_id == u.id)}
        out = []
        for c in s.query(Course).order_by(Course.level, Course.id):
            total = len(c.lessons)
            d = sum(1 for l in c.lessons if l.id in done)
            out.append({"slug": c.slug, "track": c.track, "level": c.level,
                        "title": c.title, "done": d, "total": total})
    return out


@app.post("/api/logout")
def logout(response: Response, amniyat: str | None = Cookie(default=None)):
    if amniyat:
        with Session() as s:
            t = s.get(Token, amniyat)
            if t:
                s.delete(t); s.commit()
    response.delete_cookie("amniyat")
    return {"ok": True}


class Mark(BaseModel):
    lesson_id: int


@app.post("/api/progress")
def mark(m: Mark, amniyat: str | None = Cookie(default=None)):
    u = user_for_token(amniyat)
    if not u:
        raise HTTPException(401, "not authenticated")
    with Session() as s:
        if not s.get(Lesson, m.lesson_id):
            raise HTTPException(404, "lesson not found")
        _complete_lesson(s, u.id, m.lesson_id)
    return {"ok": True}


# ---------- квизы ----------
@app.get("/api/lessons/{lid}/quiz")
def get_quiz(lid: int):
    with Session() as s:
        l = s.get(Lesson, lid)
        if not l or l.type != "quiz" or not l.content:
            raise HTTPException(404, "quiz not found")
        qs = l.content.get("questions", [])
        return {"lesson_id": lid, "pass": l.content.get("pass", 70),
                "questions": [{"q": q["q"], "o": q["o"]} for q in qs]}


class QuizSub(BaseModel):
    answers: list[int]


@app.post("/api/lessons/{lid}/quiz")
def submit_quiz(lid: int, sub: QuizSub, amniyat: str | None = Cookie(default=None)):
    with Session() as s:
        l = s.get(Lesson, lid)
        if not l or l.type != "quiz" or not l.content:
            raise HTTPException(404, "quiz not found")
        qs = l.content.get("questions", [])
        correct = [q["a"] for q in qs]
        total = len(correct)
        right = sum(1 for i, a in enumerate(sub.answers) if i < total and a == correct[i])
        score = round(right / total * 100) if total else 0
        need = l.content.get("pass", 70)
        passed = score >= need
        saved = False
        u = user_for_token(amniyat)
        if passed and u:
            _complete_lesson(s, u.id, lid)
            saved = True
        return {"score": score, "right": right, "total": total,
                "passed": passed, "need": need, "correct": correct, "saved": saved}


# ---------- лаборатории / CTF ----------
@app.get("/api/lessons/{lid}/lab")
def get_lab(lid: int):
    with Session() as s:
        l = s.get(Lesson, lid)
        if not l or l.type != "lab" or not l.content:
            raise HTTPException(404, "lab not found")
        c = l.content
        return {"lesson_id": lid, "brief": c.get("brief", {}),
                "hint": c.get("hint", {}), "data": c.get("data", "")}


def _norm_flag(x: str) -> str:
    x = (x or "").strip().lower()
    if "{" in x and x.endswith("}"):
        x = x[x.index("{") + 1:-1]
    return x


class FlagSub(BaseModel):
    flag: str


@app.post("/api/lessons/{lid}/lab")
def submit_lab(lid: int, sub: FlagSub, request: Request, amniyat: str | None = Cookie(default=None)):
    _rate_limit(f"lab:{_client_ip(request)}:{lid}", 15, 60)  # защита от перебора флага
    with Session() as s:
        l = s.get(Lesson, lid)
        if not l or l.type != "lab" or not l.content:
            raise HTTPException(404, "lab not found")
        correct = _norm_flag(sub.flag) == _norm_flag(l.content.get("flag", ""))
        saved = False
        u = user_for_token(amniyat)
        if correct and u:
            _complete_lesson(s, u.id, lid)
            saved = True
        return {"correct": correct, "saved": saved}


# ---------- преподаватель ----------
def _require_teacher(tok):
    u = user_for_token(tok)
    if not u:
        raise HTTPException(401, "not authenticated")
    if u.role not in ("teacher", "admin"):
        raise HTTPException(403, "teacher role required")
    return u


def _i18n(v) -> dict:
    """Нормализует {tj,ru,uz}: заполняет пустые языки любым заданным."""
    v = v or {}
    filled = next((v.get(k) for k in LANGS if v.get(k)), "") or ""
    return {k: (v.get(k) or filled) for k in LANGS}


class NewCourse(BaseModel):
    slug: str
    track: str
    level: int = 1
    hours: int = 10
    title: dict
    desc: dict


class NewLesson(BaseModel):
    type: str = "read"
    minutes: int = 10
    title: dict


@app.get("/api/teacher/courses")
def teacher_courses(amniyat: str | None = Cookie(default=None)):
    u = _require_teacher(amniyat)
    with Session() as s:
        return [_course_json(c, full=True) for c in
                s.query(Course).filter(Course.author_id == u.id).order_by(Course.id.desc())]


@app.post("/api/courses")
def create_course(c: NewCourse, amniyat: str | None = Cookie(default=None)):
    u = _require_teacher(amniyat)
    slug = re.sub(r"[^a-z0-9-]", "", (c.slug or "").lower().strip().replace(" ", "-"))
    if not slug:
        raise HTTPException(422, "invalid slug")
    if c.track not in ("basics", "defense", "response", "dev"):
        raise HTTPException(422, "invalid track")
    with Session() as s:
        if s.query(Course).filter(Course.slug == slug).first():
            raise HTTPException(409, "slug already exists")
        course = Course(slug=slug, track=c.track, level=max(1, min(3, c.level)),
                        hours=max(1, c.hours), title=_i18n(c.title), desc=_i18n(c.desc),
                        author_id=u.id)
        s.add(course); s.commit(); s.refresh(course)
        return _course_json(course, full=True)


@app.post("/api/courses/{slug}/lessons")
def add_lesson(slug: str, l: NewLesson, amniyat: str | None = Cookie(default=None)):
    u = _require_teacher(amniyat)
    with Session() as s:
        c = s.query(Course).filter(Course.slug == slug).first()
        if not c:
            raise HTTPException(404, "course not found")
        if c.author_id != u.id and u.role != "admin":
            raise HTTPException(403, "not your course")
        ordn = (max([x.ord for x in c.lessons], default=0)) + 1
        les = Lesson(course_id=c.id, ord=ordn,
                     type=l.type if l.type in ("video", "read", "lab", "quiz") else "read",
                     minutes=max(1, l.minutes), title=_i18n(l.title))
        s.add(les); s.commit()
        s.refresh(c)
        return _course_json(c, full=True)


# ---------- сертификат ----------
CERT_T = {
 "ru": {"h": "СЕРТИФИКАТ", "sub": "настоящим подтверждается, что",
        "verb": "успешно завершил(а) курс", "date": "Дата",
        "foot": "Академия киберзащиты AMNIYAT · Центр ИИ ХГУ · OriyoTech",
        "print": "Печать / Сохранить в PDF", "level": "уровень", "hours": "часов",
        "incomplete": "Курс ещё не завершён — пройдите все уроки, чтобы получить сертификат."},
 "tj": {"h": "ШАҲОДАТНОМА", "sub": "бо ин тасдиқ мешавад, ки",
        "verb": "курсро бомуваффақият анҷом дод", "date": "Сана",
        "foot": "Академияи киберамният AMNIYAT · Маркази ИИ ДДХ · OriyoTech",
        "print": "Чоп / Нигоҳдорӣ дар PDF", "level": "сатҳ", "hours": "соат",
        "incomplete": "Курс ҳанӯз анҷом наёфтааст — барои шаҳодатнома ҳамаи дарсҳоро гузаред."},
 "uz": {"h": "СЕРТИФИКАТ", "sub": "шу билан тасдиқланадики,",
        "verb": "курсни муваффақиятли якунлади", "date": "Сана",
        "foot": "AMNIYAT киберхавфсизлик академияси · ХДУ СИ Маркази · OriyoTech",
        "print": "Чоп / PDFга сақлаш", "level": "даража", "hours": "соат",
        "incomplete": "Курс ҳали якунланмаган — сертификат учун барча дарсларни ўтинг."},
}


def _cert_page(name, title, meta, t):
    e = _html.escape
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<title>AMNIYAT — {e(t['h'])}</title><style>
@page{{size:A4 landscape;margin:0}}
*{{box-sizing:border-box}} body{{margin:0;font-family:"Segoe UI",system-ui,sans-serif;background:#e9edf4;color:#16203a}}
.sheet{{width:297mm;height:210mm;margin:0 auto;background:#fff;position:relative;padding:22mm 24mm;
  background:linear-gradient(135deg,#fff 0%,#f7faff 100%)}}
.frame{{position:absolute;inset:10mm;border:2px solid #1b3a6e;border-radius:6px}}
.frame:before{{content:"";position:absolute;inset:3mm;border:1px solid #c08a24;border-radius:4px}}
.in{{position:relative;height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}}
.mark{{font-weight:800;letter-spacing:.12em;font-size:20pt;color:#0f1f3d}}.mark b{{color:#c08a24}}
.mark small{{display:block;font-size:9pt;letter-spacing:.06em;color:#5a6782;font-weight:600;margin-top:2mm}}
h1{{font-size:30pt;letter-spacing:.18em;color:#1b3a6e;margin:9mm 0 2mm}}
.sub{{color:#5a6782;font-size:12pt}}
.name{{font-size:30pt;font-weight:700;color:#0f1f3d;margin:6mm 0 2mm;border-bottom:2px solid #c08a24;padding-bottom:3mm}}
.verb{{color:#5a6782;font-size:12pt;margin-top:4mm}}
.course{{font-size:18pt;font-weight:700;color:#16203a;margin:3mm 0}}
.meta{{color:#5a6782;font-size:11pt;margin-top:1mm}}
.foot{{position:absolute;left:0;right:0;bottom:10mm;text-align:center;color:#5a6782;font-size:9.5pt}}
.date{{position:absolute;left:0;bottom:16mm;width:100%;text-align:center;color:#16203a;font-size:11pt}}
.seal{{width:26mm;height:26mm;border-radius:50%;border:2px solid #c08a24;color:#1b3a6e;display:flex;align-items:center;
  justify-content:center;font-weight:800;font-size:13pt;margin:7mm auto 0;background:#f6e6c4}}
.bar{{position:fixed;top:0;left:0;right:0;background:#0f1f3d;color:#fff;padding:10px 16px;text-align:center}}
.bar button{{font:inherit;font-weight:700;background:#e0a93c;color:#1b1402;border:0;border-radius:8px;padding:9px 18px;cursor:pointer}}
@media print{{.bar{{display:none}} body{{background:#fff}}}}
</style></head><body>
<div class="bar"><button onclick="window.print()">{e(t['print'])}</button></div>
<div class="sheet"><div class="frame"></div><div class="in">
  <div class="mark">AMN<b>I</b>YAT<small>CYBER DEFENSE ACADEMY</small></div>
  <h1>{e(t['h'])}</h1>
  <div class="sub">{e(t['sub'])}</div>
  <div class="name">{e(name)}</div>
  <div class="verb">{e(t['verb'])}</div>
  <div class="course">«{e(title)}»</div>
  <div class="meta">{e(meta)}</div>
  <div class="seal">AMNIYAT</div>
  <div class="date">{e(t['date'])}: {date.today().strftime('%d.%m.%Y')}</div>
  <div class="foot">{e(t['foot'])}</div>
</div></div></body></html>"""


@app.get("/api/courses/{slug}/certificate", response_class=HTMLResponse)
def certificate(slug: str, lang: str = "ru", amniyat: str | None = Cookie(default=None)):
    lang = lang if lang in LANGS else "ru"
    t = CERT_T[lang]
    u = user_for_token(amniyat)
    if not u:
        raise HTTPException(401, "not authenticated")
    with Session() as s:
        c = s.query(Course).filter(Course.slug == slug).first()
        if not c:
            raise HTTPException(404, "course not found")
        done = {p.lesson_id for p in s.query(Progress).filter(Progress.user_id == u.id)}
        total = len(c.lessons)
        complete = total > 0 and all(l.id in done for l in c.lessons)
        if not complete:
            return HTMLResponse(f"<body style='font-family:sans-serif;padding:40px'>{t['incomplete']}</body>",
                                status_code=403)
        lv = {1: "1", 2: "2", 3: "3"}.get(c.level, str(c.level))
        meta = f"{c.hours} {t['hours']} · {t['level']} {lv}"
        return HTMLResponse(_cert_page(u.name, c.title.get(lang, ""), meta, t))


# ---------- группы / классы ----------
def _course_lessonsets(s):
    """{course_id: set(lesson_ids)} — для подсчёта завершённых курсов."""
    out = {}
    for c in s.query(Course):
        out[c.id] = {l.id for l in c.lessons}
    return out


def _student_stats(s, uid, lessonsets):
    done = {p.lesson_id for p in s.query(Progress).filter(Progress.user_id == uid)}
    completed = sum(1 for ids in lessonsets.values() if ids and ids <= done)
    return {"lessons_done": len(done), "points": len(done) * 10, "courses_completed": completed}


class NewGroup(BaseModel):
    name: str


@app.post("/api/groups")
def create_group(g: NewGroup, amniyat: str | None = Cookie(default=None)):
    u = _require_teacher(amniyat)
    name = (g.name or "").strip() or "Группа"
    with Session() as s:
        for _ in range(20):
            code = "AMN-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(5))
            if not s.query(Group).filter(Group.code == code).first():
                break
        grp = Group(name=name[:190], code=code, teacher_id=u.id)
        s.add(grp); s.commit(); s.refresh(grp)
        return {"id": grp.id, "name": grp.name, "code": grp.code, "members": 0}


@app.get("/api/groups")
def my_groups(amniyat: str | None = Cookie(default=None)):
    u = _require_teacher(amniyat)
    with Session() as s:
        out = []
        for g in s.query(Group).filter(Group.teacher_id == u.id).order_by(Group.id.desc()):
            m = s.query(Membership).filter(Membership.group_id == g.id).count()
            out.append({"id": g.id, "name": g.name, "code": g.code, "members": m})
        return out


@app.get("/api/groups/{gid}")
def group_stats(gid: int, amniyat: str | None = Cookie(default=None)):
    u = _require_teacher(amniyat)
    with Session() as s:
        g = s.get(Group, gid)
        if not g:
            raise HTTPException(404, "group not found")
        if g.teacher_id != u.id and u.role != "admin":
            raise HTTPException(403, "not your group")
        lessonsets = _course_lessonsets(s)
        students = []
        for m in s.query(Membership).filter(Membership.group_id == gid):
            st = s.get(User, m.user_id)
            if not st:
                continue
            stats = _student_stats(s, st.id, lessonsets)
            students.append({"name": st.name, "email": st.email, **stats})
        students.sort(key=lambda x: x["points"], reverse=True)
        return {"id": g.id, "name": g.name, "code": g.code, "students": students}


class JoinGroup(BaseModel):
    code: str


@app.post("/api/groups/join")
def join_group(j: JoinGroup, amniyat: str | None = Cookie(default=None)):
    u = user_for_token(amniyat)
    if not u:
        raise HTTPException(401, "not authenticated")
    code = (j.code or "").strip().upper()
    with Session() as s:
        g = s.query(Group).filter(Group.code == code).first()
        if not g:
            raise HTTPException(404, "group not found")
        if not s.query(Membership).filter(Membership.group_id == g.id,
                                          Membership.user_id == u.id).first():
            s.add(Membership(group_id=g.id, user_id=u.id)); s.commit()
        return {"id": g.id, "name": g.name}


@app.get("/api/me/groups")
def my_member_groups(amniyat: str | None = Cookie(default=None)):
    u = user_for_token(amniyat)
    if not u:
        raise HTTPException(401, "not authenticated")
    with Session() as s:
        out = []
        for m in s.query(Membership).filter(Membership.user_id == u.id):
            g = s.get(Group, m.group_id)
            if not g:
                continue
            tch = s.get(User, g.teacher_id)
            out.append({"id": g.id, "name": g.name, "code": g.code,
                        "teacher": tch.name if tch else ""})
        return out


# ---------- ИИ-тьютор (RAG по материалам курса) ----------
class Ask(BaseModel):
    message: str
    lang: str = "ru"
    course_slug: str | None = None
    lesson_id: int | None = None


def _tokens(text: str) -> set:
    return {w for w in re.findall(r"[\w\u0400-\u04FF]+", (text or "").lower()) if len(w) >= 4}


def _course_corpus(c, lang):
    """Текстовые фрагменты курса для извлечения (без флагов/ответов лабораторий)."""
    chunks = []
    for l in c.lessons:
        txt = l.title.get(lang, "") or ""
        if l.content:
            if l.type == "quiz":
                for q in l.content.get("questions", []):
                    txt += " " + (q.get("q", {}).get(lang, "") or "")
            elif l.type == "lab":
                txt += " " + (l.content.get("brief", {}).get(lang, "") or "")
        chunks.append((l.title.get(lang, ""), txt))
    return chunks


def _retrieve(chunks, query, k=3):
    qt = _tokens(query)
    scored = [(len(qt & _tokens(txt)), title, txt) for title, txt in chunks]
    scored.sort(key=lambda x: x[0], reverse=True)
    return [(t, txt) for sc, t, txt in scored[:k] if sc > 0]


@app.post("/api/tutor")
def ask_tutor(a: Ask, request: Request):
    _rate_limit(f"tutor:{_client_ip(request)}", 20, 60)
    msg = (a.message or "").strip()
    if not msg:
        raise HTTPException(422, "empty message")
    context, lesson_title = "", ""
    if a.course_slug:
        lang = a.lang if a.lang in LANGS else "ru"
        with Session() as s:
            c = s.query(Course).filter(Course.slug == a.course_slug).first()
            if c:
                if a.lesson_id:
                    l = s.get(Lesson, a.lesson_id)
                    if l and l.course_id == c.id:
                        lesson_title = l.title.get(lang, "") or ""
                top = _retrieve(_course_corpus(c, lang), msg)
                parts = [f"Курс: {c.title.get(lang, '')}."]
                if lesson_title:
                    parts.append(f"Текущий урок: {lesson_title}.")
                if top:
                    parts.append("Связанные материалы — " +
                                 " | ".join(f"{t}: {txt}" for t, txt in top))
                context = "\n".join(parts)[:1500]
    return tutor.answer(msg[:1000], a.lang, context, lesson_title)


# ---------- статика (фронтенд) ----------
if FRONTEND.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND), html=True), name="frontend")
