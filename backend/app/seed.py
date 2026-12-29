from .content import COURSES, LAB, QUIZ
from .db import Course, Lesson, Session, create_all


def seed():
    create_all()
    with Session() as s:
        if not s.query(Course).count():
            for c in COURSES:
                course = Course(slug=c["slug"], track=c["track"], level=c["level"],
                                hours=c["hours"], title=c["title"], desc=c["desc"])
                for l in c["lessons"]:
                    course.lessons.append(Lesson(ord=l["ord"], type=l["type"],
                                                 minutes=l["minutes"], title=l["title"]))
                s.add(course)
            s.commit()
        _apply_content(s)


def _apply_content(s):
    """Наполняет квиз- и лаб-уроки контентом по направлению курса, если он пуст.
    Идемпотентно: работает и для свежей, и для уже существующей базы."""
    changed = False
    for c in s.query(Course):
        quiz, lab = QUIZ.get(c.track), LAB.get(c.track)
        lab_set = any(l.type == "lab" and l.content for l in c.lessons)
        for l in c.lessons:
            if l.type == "quiz" and not l.content and quiz:
                l.content = {"questions": quiz, "pass": 70}
                changed = True
            elif l.type == "lab" and not l.content and lab and not lab_set:
                l.content = lab
                lab_set = True
                changed = True
    if changed:
        s.commit()


if __name__ == "__main__":
    seed()
    print("seeded")
