# Client API nội bộ của back-end (back-end/internal_api.py): agent không kết nối PostgreSQL trực tiếp.
import httpx

from phone_sales.config import BACKEND_URL, INTERNAL_TOKEN

_client = httpx.Client(base_url=BACKEND_URL, headers={'X-Internal-Token': INTERNAL_TOKEN}, timeout=10)


class BackendError(Exception):
    """Không gọi được back-end (mất kết nối, lỗi 5xx, sai token): lỗi hệ thống, không phải lỗi của khách."""


class Conflict(Exception):
    """Back-end trả 409: lý do cho khách (hết hàng, mã khuyến mãi không dùng được...), giữ nguyên câu chữ."""


def request(method: str, path: str, **kwargs):
    try:
        r = _client.request(method, path, **kwargs)
    except httpx.HTTPError as e:
        raise BackendError(f'{method} {path}: {type(e).__name__}') from e
    if r.status_code == 409:
        raise Conflict(r.json().get('detail', 'Không thực hiện được yêu cầu.'))
    if r.status_code >= 400:
        raise BackendError(f'{method} {path}: HTTP {r.status_code}')
    return r.json() if r.content else None


def get(path: str, **params):
    return request('GET', path, params=params or None)


def post(path: str, body: dict):
    return request('POST', path, json=body)


def put(path: str, body: dict):
    return request('PUT', path, json=body)
