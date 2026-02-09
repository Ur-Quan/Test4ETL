#!/usr/bin/env python3
"""
ETL-скрипт: загрузка плана выручки из Google Sheets (CSV) в MySQL с UPSERT.
"""

import io
import os
import sys
from datetime import datetime

import pandas as pd
import requests
from dotenv import load_dotenv
import mysql.connector
from mysql.connector import Error as MySQLError

# Загружаем переменные из .env
load_dotenv()

# Настройки из .env
MYSQL_HOST = os.getenv("MYSQL_HOST", "localhost")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "")
SHEETS_CSV_URL = os.getenv("SHEETS_CSV_URL", "")

REQUIRED_COLUMNS = ("month", "club_id", "club_name", "plan_revenue")


def get_mysql_connection():
    """Создаёт подключение к MySQL."""
    return mysql.connector.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        database=MYSQL_DATABASE,
    )


def fetch_sheets_df(url: str) -> pd.DataFrame:
    """Скачивает CSV из Google Sheets (разделитель — запятая), возвращает DataFrame."""
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()
    text = resp.text.strip("\ufeff")
    df = pd.read_csv(io.StringIO(text), sep=",", dtype=str)
    df.columns = df.columns.str.strip().str.lower().str.replace(" ", "_")
    return df


def _parse_month(val: str) -> str | None:
    """Парсит месяц в YYYY-MM-DD. Возвращает None при ошибке."""
    if not val or not str(val).strip():
        return None
    val = str(val).strip()
    try:
        dt = pd.to_datetime(val, format="mixed")
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return None


def _parse_club_id(val: str) -> int | None:
    if val is None or (isinstance(val, str) and not val.strip()):
        return None
    try:
        x = float(str(val).replace(",", "."))
        if x != int(x) or x < 0:
            return None
        return int(x)
    except (ValueError, TypeError):
        return None


def _parse_plan_revenue(val: str) -> float | None:
    if val is None or (isinstance(val, str) and not val.strip()):
        return None
    try:
        return float(str(val).replace(",", "."))
    except (ValueError, TypeError):
        return None


def prepare_and_validate_df(df: pd.DataFrame) -> tuple[pd.DataFrame, list[tuple[int, str]]]:
    """
    Проверяет наличие и типы колонок, валидирует содержимое строк.
    Возвращает (DataFrame с валидными строками, список (номер_строки, причина) для пропущенных).
    Номер строки — 1-based (строка 2 = первая строка данных после заголовка).
    """
    missing = set(REQUIRED_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"В CSV не найдены колонки: {missing}. Есть: {list(df.columns)}")

    df = df[list(REQUIRED_COLUMNS)].copy()
    valid_rows: list[tuple[str, int, str, float]] = []
    skipped: list[tuple[int, str]] = []

    for idx, row in df.iterrows():
        row_num = int(idx) + 2  # заголовок = 1, первая строка данных = 2

        month_val = row.get("month")
        month = _parse_month(month_val) if pd.notna(month_val) else None
        if month is None:
            skipped.append((row_num, "month: пусто или неверный формат даты (ожидается YYYY-MM-DD)"))
            continue

        club_id = _parse_club_id(row.get("club_id"))
        if club_id is None:
            skipped.append((row_num, "club_id: должно быть непустое целое число"))
            continue

        club_name = row.get("club_name")
        if club_name is None or (isinstance(club_name, str) and not club_name.strip()):
            skipped.append((row_num, "club_name: колонка должна быть заполнена"))
            continue
        club_name = str(club_name).strip()

        plan_revenue = _parse_plan_revenue(row.get("plan_revenue"))
        if plan_revenue is None or plan_revenue < 0:
            skipped.append((row_num, "plan_revenue: должно быть непустое неотрицательное число"))
            continue

        valid_rows.append((month, club_id, club_name, plan_revenue))

    result_df = pd.DataFrame(valid_rows, columns=list(REQUIRED_COLUMNS))
    return result_df, skipped


def main() -> int:
    if not MYSQL_USER or not MYSQL_DATABASE:
        print("Задайте MYSQL_USER и MYSQL_DATABASE в .env", file=sys.stderr)
        return 1

    # Подключение к MySQL в первую очередь
    print("Подключение к MySQL...")
    try:
        conn = get_mysql_connection()
    except MySQLError as e:
        print(f"Ошибка подключения к MySQL: {e}", file=sys.stderr)
        return 1

    now = datetime.now().replace(microsecond=0)

    try:
        print("Загрузка данных из Google Sheets...")
        df = fetch_sheets_df(SHEETS_CSV_URL)
    except requests.RequestException as e:
        print(f"Ошибка загрузки CSV: {e}", file=sys.stderr)
        return 1

    missing = set(REQUIRED_COLUMNS) - set(df.columns)
    if missing:
        print(f"В CSV не найдены колонки: {missing}. Есть: {list(df.columns)}", file=sys.stderr)
        return 1

    df = df.dropna(how="all")
    if df.empty:
        print("В таблице нет данных.")
        return 0

    try:
        df, skipped = prepare_and_validate_df(df)
    except ValueError as e:
        print(f"Ошибка разбора CSV: {e}", file=sys.stderr)
        return 1

    for row_num, reason in skipped:
        print(f"Строка {row_num}: пропуск — {reason}", file=sys.stderr)

    if df.empty:
        print("Нет строк для загрузки (все строки отброшены по валидации).")
        return 0

    print(f"К загрузке строк: {len(df)}. Запись в БД через временную таблицу...")

    try:
        cursor = conn.cursor()

        cursor.execute("""
            CREATE TEMPORARY TABLE tmp_revenue_plan (
                month        DATE NOT NULL,
                club_id      INT NOT NULL,
                club_name    VARCHAR(255) NOT NULL,
                plan_revenue DECIMAL(12,2) NOT NULL
            )
        """)

        insert_tmp = """
            INSERT INTO tmp_revenue_plan (month, club_id, club_name, plan_revenue)
            VALUES (%s, %s, %s, %s)
        """
        rows = [
            (row["month"], int(row["club_id"]), row["club_name"], float(row["plan_revenue"]))
            for _, row in df.iterrows()
        ]
        cursor.executemany(insert_tmp, rows)

        cursor.execute("""
            INSERT INTO revenue_plan (month, club_id, club_name, plan_revenue, created_at, updated_at)
            SELECT month, club_id, club_name, plan_revenue, %s, %s
            FROM tmp_revenue_plan
            ON DUPLICATE KEY UPDATE
                club_name   = VALUES(club_name),
                plan_revenue = VALUES(plan_revenue),
                updated_at   = VALUES(updated_at)
        """, (now, now))

        conn.commit()
        print("Готово.")
    except MySQLError as e:
        conn.rollback()
        print(f"Ошибка MySQL: {e}", file=sys.stderr)
        return 1
    finally:
        cursor.close()
        conn.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
