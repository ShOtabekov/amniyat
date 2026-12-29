from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from .config import DATABASE_URL

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {})
Session = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(190), unique=True)
    name: Mapped[str] = mapped_column(String(190))
    password: Mapped[str] = mapped_column(String(300))
    lang: Mapped[str] = mapped_column(String(2), default="ru")
    role: Mapped[str] = mapped_column(String(16), default="student")   # student | teacher | admin
    streak: Mapped[int] = mapped_column(Integer, default=0)
    best_streak: Mapped[int] = mapped_column(Integer, default=0)
    last_active: Mapped[str | None] = mapped_column(String(10), nullable=True)  # YYYY-MM-DD


class Course(Base):
    __tablename__ = "courses"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    track: Mapped[str] = mapped_column(String(16))      # basics|defense|response|dev
    level: Mapped[int] = mapped_column(Integer)         # 1..3
    hours: Mapped[int] = mapped_column(Integer)
    title: Mapped[dict] = mapped_column(JSON)           # {tj,ru,uz}
    desc: Mapped[dict] = mapped_column(JSON)
    author_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    lessons: Mapped[list["Lesson"]] = relationship(back_populates="course", order_by="Lesson.ord", cascade="all,delete")


class Lesson(Base):
    __tablename__ = "lessons"
    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id"))
    ord: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(16))       # video|read|lab|quiz
    minutes: Mapped[int] = mapped_column(Integer)
    title: Mapped[dict] = mapped_column(JSON)
    content: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # quiz/lab payload
    course: Mapped["Course"] = relationship(back_populates="lessons")


class Progress(Base):
    __tablename__ = "progress"
    __table_args__ = (UniqueConstraint("user_id", "lesson_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    lesson_id: Mapped[int] = mapped_column(ForeignKey("lessons.id"))


class Token(Base):
    __tablename__ = "tokens"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))


class Group(Base):
    __tablename__ = "groups"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(190))
    code: Mapped[str] = mapped_column(String(16), unique=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("users.id"))


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("group_id", "user_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))


def create_all():
    Base.metadata.create_all(engine)
    _migrate()


def _migrate():
    """Лёгкие миграции для уже существующих БД (добавление новых колонок)."""
    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as conn:
        cols = [r[1] for r in conn.exec_driver_sql("PRAGMA table_info(courses)")]
        if "author_id" not in cols:
            conn.exec_driver_sql("ALTER TABLE courses ADD COLUMN author_id INTEGER")
        lcols = [r[1] for r in conn.exec_driver_sql("PRAGMA table_info(lessons)")]
        if "content" not in lcols:
            conn.exec_driver_sql("ALTER TABLE lessons ADD COLUMN content JSON")
        ucols = [r[1] for r in conn.exec_driver_sql("PRAGMA table_info(users)")]
        if "streak" not in ucols:
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN streak INTEGER DEFAULT 0")
        if "best_streak" not in ucols:
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN best_streak INTEGER DEFAULT 0")
        if "last_active" not in ucols:
            conn.exec_driver_sql("ALTER TABLE users ADD COLUMN last_active VARCHAR(10)")
