"""Atualiza incrementalmente as quatro modalidades e gera seus dashboards."""
from __future__ import annotations
import argparse
import subprocess
import sys

JOGOS = {
 "lotofacil": ("lotofacil_atualizar.py", "lotofacil_bi.py"),
 "megasena": ("megasena_atualizar.py", "megasena_bi.py"),
 "lotomania": ("lotomania_atualizar.py", "lotomania_bi.py"),
 "duplasena": ("duplasena_atualizar.py", "duplasena_bi.py"),
}

def executar(comando, descricao):
 print("\n" + "=" * 65 + "\n" + descricao + "\n" + "=" * 65, flush=True)
 resultado = subprocess.run(comando, check=False)
 if resultado.returncode:
  print("[ERRO] " + descricao + ": código " + str(resultado.returncode), flush=True)
 return resultado.returncode == 0

def main():
 parser = argparse.ArgumentParser()
 parser.add_argument("--modalidade", choices=["todas", *JOGOS], default="todas")
 args = parser.parse_args()
 selecionadas = list(JOGOS) if args.modalidade == "todas" else [args.modalidade]
 falhas = []
 for jogo in selecionadas:
  atualizador, gerador = JOGOS[jogo]
  if not executar([sys.executable, atualizador], "Atualizar " + jogo):
   falhas.append(jogo + ": coleta")
  if not executar([sys.executable, gerador, "--source", "supabase"], "Gerar dashboard " + jogo):
   falhas.append(jogo + ": dashboard")
 if falhas:
  print("Falhas: " + ", ".join(falhas), flush=True)
  return 1
 print("Todas as modalidades selecionadas foram processadas.", flush=True)
 return 0

if __name__ == "__main__":
 raise SystemExit(main())
