from urllib.request import Request, urlopen
import json, sys
URLS = [
    ("Caixa mega 3099",     "https://servicebus2.caixa.gov.br/portaldeloterias/api/megasena/3099"),
    ("LotoGestão mega 3099","https://lotogestao.com.br/v1/mega-sena/concurso/3099"),
    ("LotoQuant mega 3099", "https://lotoquant.com.br/v1/resultados/megasena/3099"),
    ("Guidi mega 3099",     "https://api.guidi.dev.br/loteria/megasena/3099"),
]
for nome, url in URLS:
    req = Request(url, headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"})
    try:
        with urlopen(req, timeout=20) as r:
            obj = json.loads(r.read())
        rateio = obj.get("listaRateioPremio") or obj.get("prize_tiers") or (obj.get("dados") or {}).get("faixas") or []
        print(f"OK  {nome}: {len(rateio)} faixas")
    except Exception as e:
        print(f"ERR {nome}: {e}")
