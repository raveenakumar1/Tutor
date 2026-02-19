import sqlite3
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs
from string import Template

from init_db import create_tables, DB_PATH

TEMPLATE_PATH = Path(__file__).parent / "templates" / "index.html"
STATIC_PATH = Path(__file__).parent / "static"


def ensure_db() -> None:
    if not DB_PATH.exists():
        create_tables()


def db_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def trend_summary(conn: sqlite3.Connection) -> str:
    rows = conn.execute(
        "SELECT score FROM performance ORDER BY created_at DESC LIMIT 10"
    ).fetchall()
    scores = [r[0] for r in rows]
    if len(scores) < 6:
        return "Not enough data for trend analysis."
    last5 = scores[:5]
    prev5 = scores[5:10]
    avg_last5 = sum(last5) / len(last5)
    avg_prev5 = sum(prev5) / len(prev5)
    diff = avg_last5 - avg_prev5
    if diff > 2:
        direction = "Improving"
    elif diff < -2:
        direction = "Declining"
    else:
        direction = "Stable"
    return f"{direction} (Δ {diff:+.2f} over recent 5 vs previous 5)"


def build_page() -> bytes:
    with db_connection() as conn:
        total_students = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        total_records = conn.execute("SELECT COUNT(*) FROM performance").fetchone()[0]
        avg_score = conn.execute("SELECT AVG(score) FROM performance").fetchone()[0]
        avg_score_display = f"{avg_score:.2f}" if avg_score is not None else "—"

        students = conn.execute(
            """
            SELECT s.id, s.name,
                   COALESCE(AVG(p.score), 0) AS avg_score,
                   MAX(p.created_at) AS last_activity
            FROM students s
            LEFT JOIN performance p ON p.student_id = s.id
            GROUP BY s.id, s.name
            ORDER BY s.name;
            """
        ).fetchall()

        recent = conn.execute(
            """
            SELECT p.created_at, s.name, p.score, p.difficulty
            FROM performance p
            JOIN students s ON s.id = p.student_id
            ORDER BY p.created_at DESC
            LIMIT 10;
            """
        ).fetchall()

        students_options = "".join(
            f"<option value=\"{sid}\">{name}</option>" for sid, name, *_ in students
        )

        students_table_rows = "".join(
            "<tr>"
            f"<td>{name}</td>"
            f"<td>{avg_score:.2f}</td>"
            f"<td>{last_activity or '—'}</td>"
            "</tr>"
            for _, name, avg_score, last_activity in students
        )

        recent_rows = "".join(
            "<tr>"
            f"<td>{created_at}</td>"
            f"<td>{name}</td>"
            f"<td>{score:.2f}</td>"
            f"<td>{difficulty}</td>"
            "</tr>"
            for created_at, name, score, difficulty in recent
        )

        summary = trend_summary(conn)

    template = Template(TEMPLATE_PATH.read_text(encoding="utf-8"))
    html = template.substitute(
        total_students=total_students,
        total_records=total_records,
        avg_score=avg_score_display,
        trend_summary=summary,
        students_options=students_options or "<option disabled>—</option>",
        students_table=students_table_rows or "<tr><td colspan=\"3\">No students yet</td></tr>",
        records_table=recent_rows or "<tr><td colspan=\"4\">No records yet</td></tr>",
    )
    return html.encode("utf-8")


class TutorHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/static/"):
            self.serve_static()
            return
        if self.path != "/":
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not Found")
            return

        content = build_page()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8")
        data = parse_qs(body)

        if self.path == "/add_student":
            name = (data.get("name") or [""])[0].strip()
            if name:
                with db_connection() as conn:
                    conn.execute("INSERT OR IGNORE INTO students (name) VALUES (?)", (name,))
                    conn.commit()
        elif self.path == "/remove_student":
            student_id = (data.get("student_id") or [""])[0]
            try:
                with db_connection() as conn:
                    conn.execute("DELETE FROM students WHERE id = ?", (int(student_id),))
                    conn.commit()
            except (ValueError, sqlite3.IntegrityError):
                pass
        elif self.path == "/add_record":
            student_id = (data.get("student_id") or [""])[0]
            score = (data.get("score") or [""])[0]
            difficulty = (data.get("difficulty") or [""])[0]
            try:
                with db_connection() as conn:
                    conn.execute(
                        "INSERT INTO performance (student_id, score, difficulty) VALUES (?, ?, ?)",
                        (int(student_id), float(score), int(difficulty)),
                    )
                    conn.commit()
            except (ValueError, sqlite3.IntegrityError):
                pass
        else:
            self.send_response(404)
            self.end_headers()
            return

        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()

    def serve_static(self) -> None:
        rel = self.path.replace("/static/", "")
        file_path = STATIC_PATH / rel
        if not file_path.exists():
            self.send_response(404)
            self.end_headers()
            return
        content = file_path.read_bytes()
        mime = "text/css" if file_path.suffix == ".css" else "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


if __name__ == "__main__":
    ensure_db()
    server = HTTPServer(("127.0.0.1", 8000), TutorHandler)
    print("Server running at http://127.0.0.1:8000")
    server.serve_forever()
