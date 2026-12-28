"""LotoGestão (primária) + Guidi (fallback), com saída compatível com os parsers do projeto."""
from __future__ import annotations
import json, sys, time
from datetime import datetime
from urllib.request import Request, urlopen

CFG = {
 "lotofacil": ("lotofacil", "lotofacil", 15, 1, 25),
 "megasena": ("mega-sena", "megasena", 6, 1, 60),
 "lotomania": ("lotomania", "lotomania", 20, 0, 99),
 "duplasena": ("dupla-sena", "duplasena", 6, 1, 50),
}
def get_json(url):
 req=Request(url, headers={"User-Agent":"LoteriasBI/1.0","Accept":"application/json"})
 with urlopen(req, timeout=30) as r: obj=json.loads(r.read().decode("utf-8"))
 if not isinstance(obj, dict): raise ValueError("JSON inválido")
 return obj

def normalizar(obj, jogo):
 slug, _, qtd, minimo, maximo=CFG[jogo]
 if not obj.get("number") or not obj.get("draw_date"): raise ValueError("Número/data ausente")
 data=datetime.strptime(obj["draw_date"][:10], "%Y-%m-%d").strftime("%d/%m/%Y")
 grupos={}
 for item in obj.get("numbers") or []: grupos.setdefault(int(item.get("draw_index") or 1), []).append(item)
 def nums(i):
  itens=sorted(grupos.get(i, []), key=lambda x:int(x.get("position") or 0))
  return [str(x.get("value_text") or int(x["value"])) for x in itens]
 d1,d2=nums(1),nums(2)
 if len(d1)!=qtd or (jogo=="duplasena" and len(d2)!=6): raise ValueError("Quantidade de dezenas inválida")
 for grupo in (d1,d2):
  valores=[int(x) for x in grupo]
  if len(valores)!=len(set(valores)) or any(x<minimo or x>maximo for x in valores): raise ValueError("Dezenas inválidas")
 premios=[]
 for f in obj.get("prize_tiers") or []:
  n=int(f.get("tier") or 0)
  if n<1: continue
  if jogo=="duplasena" and int(f.get("draw_index") or 1)==2: n+=4
  cents=f.get("prize_cents")
  premios.append({"faixa":n,"descricaoFaixa":f.get("label") or "",
   "numeroDeGanhadores":f.get("winners"),
   "valorPremio":round(float(cents)/100,2) if cents is not None else None})
 return {"numero":int(obj["number"]),"dataApuracao":data,"acumulado":bool(obj.get("accumulated")),
  "listaDezenas":d1,"dezenasSorteadasOrdemSorteio":d1,
  "listaDezenasSegundoSorteio":d2,"listaRateioPremio":premios}

def validar(obj,jogo,numero):
 _,_,qtd,mi,ma=CFG[jogo]
 if not obj.get("numero") or (numero is not None and int(obj["numero"])!=int(numero)): raise ValueError("Concurso divergente")
 d1=obj.get("listaDezenas") or []; d2=obj.get("listaDezenasSegundoSorteio") or []
 if len(d1)!=qtd or (jogo=="duplasena" and len(d2)!=6): raise ValueError("Quantidade de dezenas inválida")
 for g in (d1,d2):
  v=[int(x) for x in g]
  if len(v)!=len(set(v)) or any(x<mi or x>ma for x in v): raise ValueError("Dezenas inválidas")
 return obj

def normalizar_lotoquant(payload, jogo):
 obj=payload.get("dados") or payload
 numero=obj.get("concurso") or obj.get("numero")
 data=obj.get("data") or obj.get("data_sorteio") or obj.get("dataApuracao")
 d1=obj.get("dezenas") or obj.get("listaDezenas") or []
 d2=(obj.get("dezenas_segundo_sorteio") or obj.get("dezenas_2")
     or obj.get("segundo_sorteio") or obj.get("listaDezenasSegundoSorteio") or [])
 def valores(lista):
  return [str(x.get("valor") or x.get("numero") or x.get("dezena")) if isinstance(x,dict) else str(x) for x in lista]
 if isinstance(data,str) and len(data)>=10 and data[4:5]=="-":
  data=datetime.strptime(data[:10],"%Y-%m-%d").strftime("%d/%m/%Y")
 elif isinstance(data,str) and len(data)>=10 and data[2:3]=="/":
  data=data[:10]
 else:
  raise ValueError("LotoQuant sem data reconhecível")
 rateios=[]
 for f in (obj.get("faixas") or obj.get("premiacoes") or obj.get("rateio") or []):
  faixa=f.get("faixa") or f.get("tier") or f.get("posicao")
  if faixa is None: continue
  valor=f.get("valor_premio")
  centavos=f.get("premio_centavos") or f.get("valor_centavos")
  if centavos is not None: valor=round(float(centavos)/100,2)
  rateios.append({"faixa":int(faixa),"descricaoFaixa":f.get("descricao") or f.get("nome") or f.get("label") or "",
   "numeroDeGanhadores":f.get("ganhadores") or f.get("numero_ganhadores"),
   "valorPremio":valor})
 return {"numero":int(numero),"dataApuracao":data,"acumulado":bool(obj.get("acumulou",obj.get("acumulado"))),
  "listaDezenas":valores(d1),"dezenasSorteadasOrdemSorteio":valores(d1),
  "listaDezenasSegundoSorteio":valores(d2),"listaRateioPremio":rateios}

CAIXA_SLUG={"lotofacil":"lotofacil","megasena":"megasena","lotomania":"lotomania","duplasena":"duplasena"}

def _fetch_caixa(jogo, numero):
 # API oficial da Caixa — resposta já no formato que montar_linha espera
 # (listaRateioPremio completo). Às vezes falha ou fica lenta, por isso as
 # outras fontes continuam como fallback.
 slug=CAIXA_SLUG[jogo]
 url="https://servicebus2.caixa.gov.br/portaldeloterias/api/"+slug
 if numero is not None: url+="/"+str(int(numero))
 req=Request(url, headers={"User-Agent":"Mozilla/5.0","Accept":"application/json"})
 for tentativa in range(3):
  try:
   with urlopen(req, timeout=20) as r: obj=json.loads(r.read().decode("utf-8"))
   return validar(obj,jogo,numero)
  except Exception as e:
   ultimo_erro=e
   if tentativa<2: time.sleep(tentativa+1)
 raise ultimo_erro

def _fetch_lotogestao(jogo, numero):
 slug=CFG[jogo][0]
 endpoint="/ultimo" if numero is None else "/concurso/"+str(int(numero))
 for tentativa in range(3):
  try: return validar(normalizar(get_json("https://lotogestao.com.br/v1/"+slug+endpoint),jogo),jogo,numero)
  except Exception as e:
   ultimo_erro=e
   if tentativa<2: time.sleep(tentativa+1)
 raise ultimo_erro

def _fetch_lotoquant(jogo, numero):
 slug_lotoquant={"lotofacil":"lotofacil","megasena":"megasena","lotomania":"lotomania","duplasena":"duplasena"}[jogo]
 url="https://lotoquant.com.br/v1/resultados/"+slug_lotoquant
 if numero is not None: url+="/"+str(int(numero))
 return validar(normalizar_lotoquant(get_json(url),jogo),jogo,numero)

def _fetch_guidi(jogo, numero):
 guidi=CFG[jogo][1]
 endpoint="/"+guidi+"/ultimo" if numero is None else "/"+guidi+"/"+str(int(numero))
 for tentativa in range(3):
  try: return validar(get_json("https://api.guidi.dev.br/loteria"+endpoint),jogo,numero)
  except Exception as e:
   ultimo_erro=e
   if tentativa<2: time.sleep(tentativa+1)
 raise ultimo_erro

def fetch_concurso(jogo, numero=None):
 if jogo not in CFG: raise ValueError("Modalidade desconhecida: "+jogo)
 fontes=(("Caixa",_fetch_caixa),("LotoGestão",_fetch_lotogestao),("LOTOQUANT",_fetch_lotoquant),("Guidi",_fetch_guidi))
 erros=[]
 # Para "último" consultamos todas as fontes e devolvemos a que tiver o maior
 # número — evita que uma API primária defasada faça o atualizador achar que
 # está tudo em dia e nunca tente os concursos mais novos nas fontes secundárias.
 if numero is None:
  melhor=None
  for nome,fonte in fontes:
   try:
    obj=fonte(jogo,None)
    if melhor is None or int(obj["numero"])>int(melhor["numero"]): melhor=obj
   except Exception as e:
    erros.append(nome+": "+str(e))
  if melhor is not None: return melhor
  print("[ERRO] "+jogo+" último: "+" | ".join(erros),file=sys.stderr)
  return None
 # Para um concurso específico, tenta todas as fontes e prefere a que trouxer
 # rateio de prêmio (algumas fontes devolvem o resultado sem o rateio pra
 # concursos recentes, o que zerava valor_premio/ganhadores no banco).
 primeiro_sucesso=None
 for nome,fonte in fontes:
  try:
   obj=fonte(jogo,numero)
   if obj.get("listaRateioPremio"): return obj
   if primeiro_sucesso is None: primeiro_sucesso=obj
  except Exception as e: erros.append(nome+": "+str(e))
 if primeiro_sucesso is not None: return primeiro_sucesso
 print("[ERRO] "+jogo+" "+str(numero)+": "+" | ".join(erros),file=sys.stderr)
 return None
