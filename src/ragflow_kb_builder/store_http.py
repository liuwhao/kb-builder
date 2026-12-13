"""HTTP transport for JSON vector stores. Never forward credentials across redirects."""

import json

import requests

from .config import validate_vector_url
from .http_auth import explicit_headers
from .providers import ProviderError


class StoreHTTP:
    def __init__(self, target, label, *, scheme="Bearer"):
        validate_vector_url(target.base_url)
        self.target = target
        self.label = label
        self.session = requests.Session()
        self.session.auth = explicit_headers
        if target.api_key:
            self.session.headers["Authorization"] = f"{scheme} {target.api_key}"

    def close(self):
        self.session.close()

    def request(self, method, route, body=None, *, missing=False):
        url = self.target.base_url.rstrip("/") + route
        try:
            with self.session.request(method, url, json=body, timeout=(6, 90),
                                      allow_redirects=False, stream=True) as response:
                code = response.status_code
                if missing and code == 404:
                    return None
                if not 200 <= code < 300:
                    hint = "请检查凭据和权限" if code in (401, 403) else "请检查地址、版本及集合配置"
                    raise ProviderError(f"{self.label} 返回 HTTP {code}，{hint}。")
                raw = bytearray()
                for block in response.iter_content(65536):
                    raw.extend(block)
                    if len(raw) > 96 * 1024 * 1024:
                        raise ProviderError(f"{self.label} 响应超过 96 MiB，请缩小查询范围。")
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    raise ValueError
                return payload
        except requests.RequestException:
            raise ProviderError(f"{self.label} 连接失败，请核对地址、端口和证书。") from None
        except (ValueError, RecursionError):
            raise ProviderError(f"{self.label} 返回了无效的 JSON 响应。") from None
