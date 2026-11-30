"""Auditoria somente leitura do Supabase contra fontes públicas independentes."""
from __future__ import annotations

import os
import sys
from datetime import datetime

import lotofacil_db
import megasena_db
import lotomania_db
import duplasena_db
from lotogestao_coletor import fetch_concurso

JOGOS = {
    "lotofacil": (lotofacil_db, 15),
    "megasena": (megasena_db, 6),
    "lotomania": (lotomania_db, 20),
    "duplasena": (duplasena_db, 6),
}
AMOSTRA_RECENTE = 5


def normalizar(valor):
    if isinstance(valor, bool):
        return int(valor)
    if isinstance(valor, (int, float)):
        return round(valor, 2)
    return valor


def auditar(nome, modulo, qtd):
    db = None
    erros = []
    try:
        tabela = getattr(modulo, "TABELA", "sorteios")
        db = modulo.Database.supabase(URL, KEY)
        registros = db.carregar_todos()
        if not registros:
            return [f"[FALHA] {nome}: tabela {tabela} vazia"]

        por_numero = {int(r["concurso"]): r for r in registros}
        numeros = sorted(por_numero)
        ultimo_db = numeros[-1]
        faltantes = sorted(set(range(numeros[0], ultimo_db + 1)) - set(numeros))
        print(f"\n[{nome.upper()}] tabela={tabela} | registros={len(registros)} | "
              f"primeiro={numeros[0]} | último={ultimo_db} | lacunas={len(faltantes)}")

        fonte_ultimo = fetch_concurso(nome)
        if not fonte_ultimo:
            erros.append(f"{nome}: não foi possível consultar último concurso na fonte")
        else:
            n_fonte = int(fonte_ultimo["numero"])
            print(f"  Fonte externa: concurso {n_fonte}")
            if n_fonte != ultimo_db:
                erros.append(f"{nome}: Supabase está no {ultimo_db}, fonte publica {n_fonte}")

        inicio = max(numeros[0], ultimo_db - AMOSTRA_RECENTE + 1)
        for concurso in range(inicio, ultimo_db + 1):
            salvo = por_numero.get(concurso)
            if salvo is None:
                erros.append(f"{nome}: concurso {concurso} ausente no Supabase")
                continue
            externo = fetch_concurso(nome, concurso)
            if externo is None:
                erros.append(f"{nome}: fonte externa indisponível para concurso {concurso}")
                continue
            esperado = modulo.montar_linha(externo)
            campos = list(getattr(modulo, "COLUNAS", []))
            divergencias = []
            for campo in campos:
                valor_fonte = esperado.get(campo)
                if valor_fonte is None:
                    continue
                valor_db = salvo.get(campo)
                if normalizar(valor_db) != normalizar(valor_fonte):
                    divergencias.append(f"{campo}: banco={valor_db!r}, fonte={valor_fonte!r}")
            if divergencias:
                erros.append(f"{nome}: concurso {concurso} divergente: " + "; ".join(divergencias[:8]))
            else:
                print(f"  OK concurso {concurso}: data e campos publicados conferem")

        if faltantes:
            erros.append(f"{nome}: {len(faltantes)} lacunas históricas; primeiras: {faltantes[:10]}")
    except Exception as exc:
        erros.append(f"{nome}: erro na auditoria: {type(exc).__name__}: {exc}")
    finally:
        if db:
            db.fechar()
    return erros


URL = os.environ.get("SUPABASE_URL")
KEY = os.environ.get("SUPABASE_SERVICE_KEY") or os.environ.get("SUPABASE_ANON_KEY")
if not URL or not KEY:
    print("[FALHA] Credenciais Supabase ausentes (SUPABASE_URL e chave).")
    raise SystemExit(2)

falhas = []
print("AUDITORIA READ-ONLY | Supabase x fontes públicas | "
      + datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC"))
for jogo, (modulo, qtd) in JOGOS.items():
    falhas.extend(auditar(jogo, modulo, qtd))

if falhas:
    print("\nRESULTADO: FALHA")
    for item in falhas:
        print(" - " + item)
    raise SystemExit(1)

print("\nRESULTADO: APROVADO | quatro tabelas auditadas, sem lacunas e últimos "
      f"{AMOSTRA_RECENTE} concursos conferidos contra a fonte externa.")
