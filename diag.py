"""Testa várias combinações de header pra tentar passar o WAF da Caixa."""
from urllib.request import Request, urlopen
import json

TARGETS = [
    ("https://servicebus2.caixa.gov.br/portaldeloterias/api/megasena/3099", "Caixa"),
    ("https://loteriascaixa-api.herokuapp.com/api/megasena/3099",           "LoteriasCaixa-API (Heroku)"),
    ("https://loteriascaixa-api.herokuapp.com/api/megasena/latest",         "LoteriasCaixa-API (last)"),
    ("https://api.loteriafeita.com.br/loterias/megasena/3099",              "LoteriaFeita"),
]
HEADERS_SETS = [
    {"User-Agent":"Mozilla/5.0","Accept":"application/json"},
    {"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0 Safari/537.36","Accept":"application/json, text/plain, */*","Accept-Language":"pt-BR,pt;q=0.9","Referer":"https://loterias.caixa.gov.br/"},
]
for url, nome in TARGETS:
    for i, hdrs in enumerate(HEADERS_SETS):
        req = Request(url, headers=hdrs)
        try:
            with urlopen(req, timeout=15) as r:
                obj = json.loads(r.read())
            rateio = obj.get("listaRateioPremio") or obj.get("premiacoes") or []
            print(f"OK  {nome} hdrs={i}: {len(rateio)} faixas")
        except Exception as e:
            print(f"ERR {nome} hdrs={i}: {e}")
