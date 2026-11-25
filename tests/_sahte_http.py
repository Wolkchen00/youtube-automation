"""Ucretsiz yayin testleri icin sahte HTTP: hicbir istek aga cikmaz.

`core.ucretsiz_yayin.ortak._gonder` (tek gecit) bununla degistirilir. Taninmayan her
istek AssertionError verir, yani test beklenmedik bir platform cagrisini sessizce
yutamaz.
"""
from __future__ import annotations

import json


class Yanit:
    def __init__(self, status=200, body=None, headers=None, text=None):
        self.status_code = status
        self._body = body
        self.headers = dict(headers or {})
        if text is None:
            text = json.dumps(body) if body is not None else ""
        self.text = text
        self.content = text.encode("utf-8")

    def json(self):
        if self._body is None:
            raise ValueError("govde JSON degil")
        return self._body

    def close(self):
        pass


class SahteHTTP:
    def __init__(self):
        self.kurallar: list[list] = []
        self.cagrilar: list[tuple[str, str, dict]] = []

    @staticmethod
    def _eslesir(parca, url):
        # Sonda '$' = adres bununla BITMELI ('.../media$', '.../media_publish' ile karismasin).
        return url.endswith(parca[:-1]) if parca.endswith("$") else parca in url

    def ekle(self, yontem, parca, *yanitlar, kosul=None):
        """`parca` adreste gecmeli; `kosul(kw)` verilirse o da tutmali. Yanitlar sirayla,
        sonuncusu tekrar eder. Yanit bir istisna ise firlatilir, cagrilabilirse cagrilir."""
        self.kurallar.append([yontem, parca, kosul, list(yanitlar)])
        return self

    def __call__(self, yontem, url, **kw):
        self.cagrilar.append((yontem, url, kw))
        for kural_yontem, parca, kosul, yanitlar in self.kurallar:
            if kural_yontem != yontem or not self._eslesir(parca, url):
                continue
            if kosul is not None and not kosul(kw):
                continue
            yanit = yanitlar.pop(0) if len(yanitlar) > 1 else yanitlar[0]
            if isinstance(yanit, BaseException):
                raise yanit
            if callable(yanit):
                return yanit(yontem, url, **kw)
            return yanit
        raise AssertionError(f"beklenmeyen istek: {yontem} {url}")

    def bul(self, yontem, parca, kosul=None):
        return [(y, u, kw) for y, u, kw in self.cagrilar
                if y == yontem and self._eslesir(parca, u) and (kosul is None or kosul(kw))]


class SahteSaat:
    def __init__(self):
        self.an = 1000.0
        self.uykular: list[float] = []

    def monotonic(self):
        return self.an

    def sleep(self, sn):
        self.uykular.append(sn)
        self.an += sn


def graphql_sorgu(kw) -> str:
    return str((kw.get("json") or {}).get("query") or "")


def graphql_icerir(*parcalar):
    return lambda kw: all(p in graphql_sorgu(kw) for p in parcalar)
