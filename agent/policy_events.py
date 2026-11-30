# Nhận tin "chính sách vừa đổi" từ back-end qua RabbitMQ (exchange fanout 'policies', back-end/policies.py),
# rồi nạp lại chính sách vào Qdrant. Chạy trong 1 thread nền của API (api.py lifespan).
# Queue 'agent.policies' bền (durable): agent tắt lúc back-end gửi tin thì bật lên vẫn nhận được.
import json
import logging
import threading
import time

import pika

from phone_sales.config import RABBITMQ_URL
from phone_sales.vector_db import get_vector_store, ingest, is_up_to_date

log = logging.getLogger('uvicorn.error')
EXCHANGE = 'policies'
QUEUE = 'agent.policies'
RETRY_S = 5


def _handle(channel, method, body: bytes) -> None:
    try:
        policy_id = json.loads(body).get('policy_id')
    except (ValueError, AttributeError):
        policy_id = None  # tin hỏng vẫn nạp lại: nạp lại toàn bộ nên không cần biết chính sách nào
    # Nhiều tin liên tiếp (sửa nhiều chính sách): tin sau thấy đã khớp thì bỏ qua, không embed lại
    if is_up_to_date():
        log.info('Chính sách %s: Qdrant đã khớp, bỏ qua', policy_id)
    else:
        n = ingest(get_vector_store())
        log.info('Chính sách %s đã đổi: nạp lại %d chunk vào Qdrant', policy_id, n)
    channel.basic_ack(method.delivery_tag)  # chỉ xác nhận khi đã nạp xong; lỗi thì tin được gửi lại


def _consume_forever() -> None:
    while True:
        try:
            with pika.BlockingConnection(pika.URLParameters(RABBITMQ_URL)) as connection:
                channel = connection.channel()
                channel.exchange_declare(EXCHANGE, exchange_type='fanout', durable=True)
                channel.queue_declare(QUEUE, durable=True)
                channel.queue_bind(QUEUE, EXCHANGE)
                channel.basic_qos(prefetch_count=1)
                log.info('Đang nghe cập nhật chính sách (RabbitMQ %s)', QUEUE)
                for method, _properties, body in channel.consume(QUEUE):
                    _handle(channel, method, body)
        except Exception as e:
            # RabbitMQ chưa chạy / mất kết nối / Qdrant lỗi khi nạp: tin chưa ack sẽ được gửi lại khi kết nối lại
            log.warning('Cập nhật chính sách qua RabbitMQ tạm dừng (%s), thử lại sau %ss', type(e).__name__, RETRY_S)
            time.sleep(RETRY_S)


def start() -> None:
    threading.Thread(target=_consume_forever, name='policy-events', daemon=True).start()
