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

def fetch_concurso(jogo, numero=None):
 if jogo not in CFG: raise ValueError("Modalidade desconhecida: "+jogo)
 slug,guidi,_,_,_=CFG[jogo]
 endpoint="/ultimo" if numero is None else "/concurso/"+str(int(numero))
 erros=[]
 for tentativa in range(3):
  try: return validar(normalizar(get_json("https://lotogestao.com.br/v1/"+slug+endpoint),jogo),jogo,numero)
  except Exception as e:
   erros.append("LotoGestão: "+str(e))
   if tentativa<2: time.sleep(tentativa+1)
 endpoint="/"+guidi+"/ultimo" if numero is None else "/"+guidi+"/"+str(int(numero))
 for tentativa in range(3):
  try: return validar(get_json("https://api.guidi.dev.br/loteria"+endpoint),jogo,numero)
  except Exception as e:
   erros.append("Guidi: "+str(e))
   if tentativa<2: time.sleep(tentativa+1)
 print("[ERRO] "+jogo+" "+str(numero or "último")+": "+" | ".join(erros),file=sys.stderr)
 return None
