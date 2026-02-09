# ETL: загрузка плана выручки из Google Sheets в MySQL

Скрипт `load_plan_from_sheets.py` подключается к MySQL, затем читает данные из публично доступного Google Sheets (CSV с разделителем-запятой), загружает их во временную таблицу и выполняет один UPSERT в `revenue_plan` через `INSERT ... SELECT ... ON DUPLICATE KEY UPDATE`.

## Требования

- Python 3.10+
- MySQL 5.7+ / 8.0+
- Доступ в интернет (для загрузки CSV)

## Установка

```bash
sudo apt-get update
sudo apt-get install mysql python3 python3-pandas python3-venv python3-pip

python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Настройка

1. Скопируйте пример переменных окружения и отредактируйте под свою БД:

```bash
cp .env.example .env
```

2. В `.env` укажите:

- `MYSQL_HOST` — хост MySQL (по умолчанию `localhost`)
- `MYSQL_PORT` — порт (по умолчанию `3306`)
- `MYSQL_USER` — пользователь MySQL
- `MYSQL_PASSWORD` — пароль
- `MYSQL_DATABASE` — имя базы данных
- `SHEETS_CSV_URL` — ссылка на экспорт листа в CSV

3. Создайте таблицу в MySQL (один раз). Для UPSERT нужен уникальный ключ по `(month, club_id)`:

```sql
CREATE TABLE revenue_plan (
    id           INT AUTO_INCREMENT PRIMARY KEY,
    month        DATE NOT NULL,
    club_id      INT NOT NULL,
    club_name    VARCHAR(255) NOT NULL,
    plan_revenue DECIMAL(12,2) NOT NULL,
    created_at   DATETIME NOT NULL,
    updated_at   DATETIME NOT NULL,
    UNIQUE KEY uk_month_club (month, club_id)
);
```

4. Выдайте пользователю MySQL права на базу и временные таблицы (подставьте `your_user` и `your_database`):

```sql
-- Подключитесь под root или другим администратором и выполните:
GRANT SELECT, INSERT, UPDATE ON your_database.revenue_plan TO 'your_user'@'localhost';
GRANT CREATE TEMPORARY TABLES ON your_database.* TO 'your_user'@'localhost';
FLUSH PRIVILEGES;
```

- `SELECT`, `INSERT`, `UPDATE` — чтение и запись в `revenue_plan`.
- `CREATE TEMPORARY TABLES` — создание временной таблицы `tmp_revenue_plan` в рамках сессии.

Если пользователь подключается не с `localhost`, замените хост, например: `'your_user'@'%'` или `'your_user'@'192.168.1.100'`.

## Запуск

```bash
python load_plan_from_sheets.py
```

Код выхода: `0` — успех, `1` — ошибка (подключение, загрузка CSV, SQL).

## Формат листа Google Sheets

Все колонки обязательны и должны быть заполнены в каждой строке. Разделитель — запятая.

| month     | club_id | club_name | plan_revenue |
|-----------|--------|-----------|--------------|
| 2025-09-01 | 1     | Club A    | 5000000      |

- `month` — дата в формате `YYYY-MM-DD` (или `YYYY-MM`, будет дополнено до первого числа месяца)
- `club_id` — целое неотрицательное число
- `club_name` — непустая строка
- `plan_revenue` — неотрицательное число (дробная часть через точку или запятую)

Строки с пустыми полями или неверными типами пропускаются; в stderr выводится протокол: номер строки и причина пропуска.

## Поведение

- Сначала проверяется подключение к MySQL; при ошибке скрипт завершается.
- Если после загрузки CSV таблица пуста (нет строк данных) — ранний выход без вызова подготовки данных.
- Данные загружаются по публичной ссылке на экспорт в CSV (логин Google не нужен).
- Проверяются типы и заполненность всех колонок; невалидные строки отбрасываются с записью в stderr (номер строки и причина).
- Загрузка в БД — через временную таблицу (без полей `created_at`/`updated_at`) и один `INSERT ... SELECT ... ON DUPLICATE KEY UPDATE`.
- При обновлении меняются `club_name`, `plan_revenue` и `updated_at`; `created_at` сохраняется.
