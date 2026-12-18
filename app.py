import hashlib
import hmac
import os
import re
import secrets
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
from functools import wraps
from threading import Lock

import psycopg2
from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from psycopg2 import errors
from psycopg2.extras import RealDictCursor

load_dotenv()
load_dotenv(".env.local")

app = Flask(__name__)
DATABASE_URL = os.getenv("DATABASE_URL")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
app.secret_key = os.getenv("SECRET_KEY") or hashlib.sha256(
    f"{DATABASE_URL}:{ADMIN_PASSWORD}".encode("utf-8")
).hexdigest()

BUSINESS_TZ = timezone(timedelta(hours=-3))
OPENING_HOUR = 9
CLOSING_HOUR = 19
SLOT_HOURS = list(range(OPENING_HOUR, CLOSING_HOUR))
DB_INIT_LOCK = Lock()
DB_INITIALIZED = False

DEFAULT_SERVICES = (
    ("Corte", "Corte personalizado, tesoura ou máquina.", 45, 60.00),
    ("Barba", "Desenho, toalha quente e acabamento preciso.", 30, 45.00),
    ("Corte + Barba", "O visual completo, do cabelo à barba.", 75, 95.00),
    ("Acabamento", "Pezinho e contornos para manter o corte em dia.", 15, 25.00),
)


@contextmanager
def database_connection():
    if not DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL não foi configurada. Defina-a no ambiente ou no arquivo .env."
        )
    connection = psycopg2.connect(DATABASE_URL, connect_timeout=10)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_database():
    global DB_INITIALIZED
    if DB_INITIALIZED:
        return

    with DB_INIT_LOCK:
        if DB_INITIALIZED:
            return
        try:
            with database_connection() as connection:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_xact_lock(%s)", (739102641,))
                    cursor.execute(
                        """
                        CREATE TABLE IF NOT EXISTS servicos (
                            id SERIAL PRIMARY KEY,
                            nome VARCHAR(100) NOT NULL,
                            descricao TEXT NOT NULL,
                            duracao_min INTEGER NOT NULL CHECK (duracao_min > 0),
                            preco NUMERIC(10, 2) NOT NULL CHECK (preco >= 0)
                        )
                        """
                    )
                    cursor.execute(
                        """
                        CREATE TABLE IF NOT EXISTS agendamentos (
                            id SERIAL PRIMARY KEY,
                            cliente_nome VARCHAR(120) NOT NULL,
                            cliente_telefone VARCHAR(30) NOT NULL,
                            servico_id INTEGER NOT NULL REFERENCES servicos(id),
                            data_hora TIMESTAMP NOT NULL UNIQUE,
                            status VARCHAR(20) NOT NULL DEFAULT 'confirmado'
                                CHECK (status IN ('confirmado', 'concluido'))
                        )
                        """
                    )
                    cursor.execute("SELECT COUNT(*) FROM servicos")
                    if cursor.fetchone()[0] == 0:
                        cursor.executemany(
                            """
                            INSERT INTO servicos (nome, descricao, duracao_min, preco)
                            VALUES (%s, %s, %s, %s)
                            """,
                            DEFAULT_SERVICES,
                        )
            DB_INITIALIZED = True
        except psycopg2.Error as exc:
            raise RuntimeError(
                "Não foi possível inicializar o banco de dados. "
                "Confira a variável DATABASE_URL e a conexão com o PostgreSQL."
            ) from exc


@app.before_request
def ensure_database():
    initialize_database()


def csrf_token():
    token = session.get("_csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


app.jinja_env.globals["csrf_token"] = csrf_token


def verify_csrf():
    submitted = request.form.get("csrf_token", "")
    expected = session.get("_csrf_token", "")
    if not expected or not hmac.compare_digest(submitted, expected):
        abort(400, description="Formulário expirado. Atualize a página e tente novamente.")


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not ADMIN_PASSWORD:
            abort(503, description="Configure ADMIN_PASSWORD para habilitar o painel.")
        authorization = request.authorization
        supplied = (authorization.password or "") if authorization else ""
        if not hmac.compare_digest(supplied, ADMIN_PASSWORD):
            return (
                "Acesso restrito.",
                401,
                {"WWW-Authenticate": 'Basic realm="Painel da barbearia", charset="UTF-8"'},
            )
        return view(*args, **kwargs)

    return wrapped


def parse_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def appointment_times(selected_date):
    if selected_date.weekday() == 6:
        return []
    now = datetime.now(BUSINESS_TZ).replace(tzinfo=None)
    return [
        datetime.combine(selected_date, time(hour))
        for hour in SLOT_HOURS
        if datetime.combine(selected_date, time(hour)) > now
    ]


@app.route("/")
def home():
    with database_connection() as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                "SELECT id, nome, descricao, duracao_min, preco FROM servicos ORDER BY id"
            )
            services = cursor.fetchall()
    today = datetime.now(BUSINESS_TZ).date().isoformat()
    return render_template("index.html", services=services, today=today)


@app.route("/api/horarios")
def available_times():
    selected_date = parse_date(request.args.get("data"))
    if selected_date is None:
        return jsonify(error="Informe uma data válida no formato YYYY-MM-DD."), 400
    if selected_date < datetime.now(BUSINESS_TZ).date():
        return jsonify(data=selected_date.isoformat(), horarios=[])

    slots = appointment_times(selected_date)
    if not slots:
        return jsonify(data=selected_date.isoformat(), horarios=[])

    with database_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT data_hora
                FROM agendamentos
                WHERE data_hora >= %s AND data_hora < %s
                """,
                (
                    datetime.combine(selected_date, time.min),
                    datetime.combine(selected_date + timedelta(days=1), time.min),
                ),
            )
            booked = {row[0] for row in cursor.fetchall()}

    return jsonify(
        data=selected_date.isoformat(),
        horarios=[slot.strftime("%H:%M") for slot in slots if slot not in booked],
    )


@app.route("/agendar", methods=["POST"])
def book_appointment():
    verify_csrf()
    name = request.form.get("cliente_nome", "").strip()
    phone = request.form.get("cliente_telefone", "").strip()
    phone_digits = re.sub(r"\D", "", phone)
    selected_date = parse_date(request.form.get("data"))
    selected_time = request.form.get("horario", "")
    try:
        service_id = int(request.form.get("servico_id", ""))
    except (TypeError, ValueError):
        service_id = 0

    if not name or len(name) > 120:
        flash("Informe seu nome (até 120 caracteres).", "error")
        return redirect(url_for("home"))
    if len(phone_digits) < 8 or len(phone_digits) > 15:
        flash("Informe um telefone válido com DDD.", "error")
        return redirect(url_for("home"))
    if selected_date is None:
        flash("Escolha uma data válida para o agendamento.", "error")
        return redirect(url_for("home"))
    try:
        slot_time = time.fromisoformat(selected_time)
    except (TypeError, ValueError):
        slot_time = None

    if (
        slot_time is None
        or slot_time.tzinfo is not None
        or slot_time.minute != 0
        or slot_time.second != 0
        or slot_time.hour not in SLOT_HOURS
        or datetime.combine(selected_date, slot_time) not in appointment_times(selected_date)
    ):
        flash("Esse horário não está disponível. Escolha outro.", "error")
        return redirect(url_for("home"))

    appointment = datetime.combine(selected_date, slot_time)
    try:
        with database_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1 FROM servicos WHERE id = %s", (service_id,))
                if cursor.fetchone() is None:
                    flash("Selecione um serviço válido.", "error")
                    return redirect(url_for("home"))
                cursor.execute(
                    """
                    INSERT INTO agendamentos
                        (cliente_nome, cliente_telefone, servico_id, data_hora)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (name, phone, service_id, appointment),
                )
    except errors.UniqueViolation:
        flash("Esse horário acabou de ser reservado. Escolha outro, por favor.", "error")
        return redirect(url_for("home"))

    flash("Agendamento confirmado! Esperamos você na barbearia.", "success")
    return redirect(url_for("home"))


@app.route("/admin")
@admin_required
def admin():
    selected_date = parse_date(request.args.get("data")) or datetime.now(
        BUSINESS_TZ
    ).date()
    with database_connection() as connection:
        with connection.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT a.id, a.cliente_nome, a.cliente_telefone, a.data_hora, a.status,
                       s.nome AS servico, s.preco
                FROM agendamentos a
                JOIN servicos s ON s.id = a.servico_id
                WHERE a.data_hora >= %s AND a.data_hora < %s
                ORDER BY a.data_hora
                """,
                (
                    datetime.combine(selected_date, time.min),
                    datetime.combine(selected_date + timedelta(days=1), time.min),
                ),
            )
            bookings = cursor.fetchall()
    return render_template(
        "admin.html",
        bookings=bookings,
        selected_date=selected_date.isoformat(),
    )


@app.route("/admin/agendamentos/<int:booking_id>/<action>", methods=["POST"])
@admin_required
def update_booking(booking_id, action):
    verify_csrf()
    if action not in ("concluir", "cancelar"):
        abort(404)
    with database_connection() as connection:
        with connection.cursor() as cursor:
            if action == "cancelar":
                # data_hora is UNIQUE; deleting the cancelled row releases its slot.
                cursor.execute(
                    "DELETE FROM agendamentos WHERE id = %s AND status = 'confirmado'",
                    (booking_id,),
                )
            else:
                cursor.execute(
                    """
                    UPDATE agendamentos
                    SET status = 'concluido'
                    WHERE id = %s AND status = 'confirmado'
                    """,
                    (booking_id,),
                )
            if cursor.rowcount == 0:
                abort(404)
    flash(
        "Agendamento cancelado e horário liberado."
        if action == "cancelar"
        else "Agendamento marcado como concluído.",
        "success",
    )
    return redirect(url_for("admin", data=request.form.get("data", "")))


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG") == "1")
