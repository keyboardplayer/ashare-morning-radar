"""最小 HTTP 客户端：只依赖标准库，带按域名限速与指数退避重试。"""
import gzip
import json
import time
import urllib.request
from urllib.parse import urlparse

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


class HttpClient:
    def __init__(self, gap=0.9, timeout=15, retries=4, backoff=1.6):
        self.gap = gap
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self._last = {}
        self.calls = 0

    def _throttle(self, host):
        now = time.time()
        last = self._last.get(host, 0.0)
        wait = self.gap - (now - last)
        if wait > 0:
            time.sleep(wait)
        self._last[host] = time.time()

    def get(self, url, headers=None, encoding="utf-8"):
        host = urlparse(url).netloc
        err = None
        for i in range(self.retries):
            self._throttle(host)
            h = {"User-Agent": UA, "Accept": "*/*",
                 "Accept-Language": "zh-CN,zh;q=0.9"}
            if headers:
                h.update(headers)
            try:
                req = urllib.request.Request(url, headers=h)
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read()
                    if resp.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                self.calls += 1
                return raw.decode(encoding, errors="replace")
            except Exception as e:  # noqa: BLE001
                err = e
                time.sleep(self.backoff * (i + 1))
        raise RuntimeError(f"GET failed: {url} :: {err}")

    def json(self, url, headers=None, encoding="utf-8"):
        return json.loads(self.get(url, headers, encoding))
