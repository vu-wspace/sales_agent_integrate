"""Store policies (table policies) and tell the sales agent when one changes (RabbitMQ fanout exchange "policies").

The agent keeps policies as vectors in Qdrant for its search_policy tool; on each message it reloads them from
GET /internal/policies. A message lost while RabbitMQ is down is harmless: the agent also compares its vectors
with the current policies every time it (re)connects to RabbitMQ.
"""
import json
import logging
import os
from pathlib import Path

import pika
from psycopg.rows import dict_row

EXCHANGE = "policies"
log = logging.getLogger("uvicorn.error")


def title_of(markdown: str) -> str:
    return markdown.splitlines()[0].removeprefix("# ").strip() if markdown.strip() else ""


def seed_policies(db, policy_dir: Path) -> None:
    """Load policy files the table does not have yet; edits saved through the API are kept."""
    for path in sorted(policy_dir.glob("*.md")):
        markdown = path.read_text(encoding="utf-8-sig")
        db.execute("INSERT INTO policies (id, title, markdown) VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING",
                   (path.stem, title_of(markdown), markdown))


def list_policies(db, with_markdown: bool = False) -> list[dict]:
    columns = "id, title, markdown, updated_at" if with_markdown else "id, title"
    with db.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(f"SELECT {columns} FROM policies ORDER BY id").fetchall()


def get_policy(db, policy_id: str) -> dict | None:
    with db.cursor(row_factory=dict_row) as cursor:
        return cursor.execute("SELECT id, title, markdown FROM policies WHERE id = %s", (policy_id,)).fetchone()


def save_policy(db, policy_id: str, markdown: str) -> dict:
    with db.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(
            """INSERT INTO policies (id, title, markdown) VALUES (%s, %s, %s)
               ON CONFLICT (id) DO UPDATE SET title = EXCLUDED.title, markdown = EXCLUDED.markdown,
                                              updated_at = CURRENT_TIMESTAMP
               RETURNING id, title, updated_at""",
            (policy_id, title_of(markdown), markdown)).fetchone()


def publish_update(policy_id: str) -> bool:
    """Send {"policy_id"} to the agent. False (and a log line) when RabbitMQ cannot be reached."""
    params = pika.URLParameters(os.getenv("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/"))
    params.socket_timeout = params.blocked_connection_timeout = 5
    try:
        with pika.BlockingConnection(params) as connection:
            channel = connection.channel()
            channel.exchange_declare(EXCHANGE, exchange_type="fanout", durable=True)
            channel.basic_publish(
                EXCHANGE, routing_key="", body=json.dumps({"policy_id": policy_id}),
                properties=pika.BasicProperties(content_type="application/json", delivery_mode=2),  # persistent
            )
        return True
    except (pika.exceptions.AMQPError, OSError) as e:
        log.warning("Policy %s saved but not announced to the agent (RabbitMQ: %s)", policy_id, type(e).__name__)
        return False
