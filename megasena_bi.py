"""
megasena_bi.py
---------------
Gera o dashboard HTML interativo da Mega-Sena (6 dezenas de 01-60) — mesmo
padrão visual e arquitetural de lotofacil_bi.py (Python pré-computa tudo por
período, JS só renderiza), mas SEM simulador de aposta nem ranking de jogos
pessoais (não faz sentido pra esse dashboard).

Uso:
    python megasena_bi.py --db megasena.db
    python megasena_bi.py --source supabase
    python megasena_bi.py --output megasena.html
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from itertools import combinations
from math import comb, exp
from pathlib import Path

JOGOS_MEGA = {
    "Jogo 01": [2, 8, 16, 18, 41, 48],
    "Jogo 02": [7, 9, 15, 44, 48, 58],
    "Jogo 03": [3, 6, 28, 35, 38, 58],
    "Jogo 04": [2, 6, 14, 15, 33, 39],
    "Jogo 05": [2, 13, 36, 42, 45, 46],
    "Jogo 06": [15, 18, 27, 29, 35, 38],
    "Jogo 07": [1, 11, 49, 52, 56, 60],
    "Jogo 08": [10, 14, 18, 22, 28, 45],
    "Jogo 09": [6, 7, 22, 25, 49, 58],
    "Jogo 10": [17, 23, 39, 52, 55, 60],
}

# fallback só para sorteios sem valor_quina/valor_quadra preenchido (não
# deveria acontecer após o backfill — sena/quina/quadra usam sempre o valor
# real daquele sorteio, ver calc_jogos_financeiro_mega).
PREMIOS_MEGA = {5: 55434.22, 4: 1106.60}
CUSTO_JOGO_MEGA = 5.00


# ─── carrega dados do banco (SQLite ou Supabase, via megasena_db.Database) ───

def carregar_de_database(db) -> list[dict]:
    """Mesma lógica de lotofacil_bi.carregar_de_database: linhas com 'data' em
    formato BR (igual ao que a UI espera) e 'data_iso' extra pro bucketing temporal."""
    registros = db.carregar_todos()
    rows = []
    for r in registros:
        linha = {k: v for k, v in r.items() if k not in ("data", "data_br")}
        linha["concurso"] = str(r["concurso"])
        linha["data_iso"] = r["data"]
        linha["data"] = r.get("data_br") or r["data"]
        rows.append(linha)
    return rows

def data_iso_de(row: dict) -> str:
    if row.get("data_iso"):
        return row["data_iso"]
    dia, mes, ano = row["data"].split("/")
    return f"{ano}-{mes}-{dia}"

def filtrar_por_periodo(rows: list[dict], periodo: str) -> list[dict]:
    return [r for r in rows if data_iso_de(r).startswith(periodo)]

def dezenas(row: dict) -> list[int]:
    return sorted(int(row[f"d{i:02d}"]) for i in range(1, 7))


# ─── análises (universo 01-60, 6 dezenas por sorteio) ────────────────────────

def calc_frequencia(sorteios):
    c = Counter()
    for s in sorteios:
        c.update(s)
    return c

def calc_atraso(sorteios):
    n = len(sorteios)
    ultimo = {}
    for i, s in enumerate(sorteios):
        for d in s:
            ultimo[d] = i
    return {d: n - 1 - ultimo.get(d, -1) for d in range(1, 61)}

def calc_pares_impares(sorteios):
    resultados = []
    for s in sorteios:
        p = sum(1 for d in s if d % 2 == 0)
        resultados.append({"pares": p, "impares": 6 - p})
    return resultados

def calc_faixas(sorteios):
    """Distribuição por faixa em cada sorteio — terços do universo 1-60."""
    resultados = []
    for s in sorteios:
        resultados.append({
            "baixo": sum(1 for d in s if 1 <= d <= 20),
            "medio": sum(1 for d in s if 21 <= d <= 40),
            "alto":  sum(1 for d in s if 41 <= d <= 60),
        })
    return resultados

def calc_soma(sorteios):
    return [sum(s) for s in sorteios]

def calc_coocorrencia(sorteios, top_n=20):
    c = Counter()
    for s in sorteios:
        for a, b in combinations(sorted(s), 2):
            c[(a, b)] += 1
    return c.most_common(top_n)

def calc_coocorrencia_completa(sorteios):
    c = Counter()
    for s in sorteios:
        for a, b in combinations(sorted(s), 2):
            c[(a, b)] += 1
    return c

def calc_anticorrelacao(cooc_completo, bottom_n=15):
    """Pares com menor co-ocorrência (só entre os que saíram juntos ao menos
    1 vez — pares com zero aparições já ficam fora do Counter)."""
    itens = sorted(cooc_completo.items(), key=lambda kv: kv[1])
    return itens[:bottom_n]


# ─── detector de sorteios com dezenas idênticas (curiosidade estatística) ────

TOTAL_COMBINACOES = comb(60, 6)  # universo de resultados possíveis da Mega-Sena

def detectar_repeticoes(rows: list[dict]) -> list[dict]:
    """Agrupa sorteios pelas 6 dezenas (ordenadas) e retorna só os grupos com
    mais de 1 concurso — mesma lógica de detectar_repeticoes da Lotofácil,
    calculada sobre o histórico completo (não depende de filtro de período)."""
    grupos = defaultdict(list)
    for r in rows:
        chave = tuple(sorted(int(r[f"d{i:02d}"]) for i in range(1, 7)))
        grupos[chave].append({
            "concurso": _to_int(r["concurso"]),
            "data": r.get("data_br") or r["data"],
        })

    repeticoes = []
    for numeros, sorteios in grupos.items():
        if len(sorteios) > 1:
            repeticoes.append({
                "numeros": list(numeros),
                "vezes": len(sorteios),
                "sorteios": sorted(sorteios, key=lambda x: x["concurso"]),
            })
    return sorted(repeticoes, key=lambda x: x["vezes"], reverse=True)

def prob_repeticao(n_sorteios: int, n_combinacoes: int) -> float:
    """Probabilidade aproximada (problema do aniversário) de pelo menos 1
    repetição depois de n_sorteios sorteios."""
    if n_sorteios < 2:
        return 0.0
    prob = 1 - exp(-n_sorteios * (n_sorteios - 1) / (2 * n_combinacoes))
    return round(prob * 100, 4)

def calc_sequencias_consecutivas(sorteios):
    """Runs de números consecutivos dentro de cada sorteio de 6 dezenas. Com
    só 6 números de 60, sequências longas são raras — as abas do dashboard só
    mostram tamanho 2, 3 e 4, mas dist_tamanho guarda qualquer tamanho
    encontrado (usado pelo KPI 'maior sequência vista')."""
    todas_runs = []
    dist_tamanho = Counter()

    for s in sorteios:
        ordenado = sorted(s)
        run_atual = [ordenado[0]]
        for d in ordenado[1:]:
            if d == run_atual[-1] + 1:
                run_atual.append(d)
            else:
                if len(run_atual) >= 2:
                    todas_runs.append(tuple(run_atual))
                    dist_tamanho[len(run_atual)] += 1
                run_atual = [d]
        if len(run_atual) >= 2:
            todas_runs.append(tuple(run_atual))
            dist_tamanho[len(run_atual)] += 1

    top_por_tamanho = {}
    for tam in range(2, 5):  # abas: 2, 3, 4
        runs_tam = [r for r in todas_runs if len(r) == tam]
        c = Counter(runs_tam)
        top_por_tamanho[tam] = [{"seq": list(r), "count": cnt} for r, cnt in c.most_common(10)]

    return dist_tamanho, top_por_tamanho

def calc_tendencia(sorteios, janela=30):
    """Frequência nos últimos `janela` sorteios vs. geral. Janela padrão 30
    (não 50 como na Lotofácil) — cada sorteio da Mega-Sena só cobre 6/60=10%
    do universo (vs. 15/25=60% da Lotofácil), então o sinal de tendência
    precisa de uma janela relativamente menor pra não diluir demais."""
    n = len(sorteios)
    freq_total = calc_frequencia(sorteios)
    freq_rec = calc_frequencia(sorteios[-janela:])
    dados = []
    for d in range(1, 61):
        ft = round(freq_total.get(d, 0) / n * 100, 1) if n else 0
        fr = round(freq_rec.get(d, 0) / min(janela, n) * 100, 1) if n else 0
        dados.append({"d": d, "total": ft, "recente": fr, "delta": round(fr - ft, 1)})
    return dados

def calc_ciclo_medio(sorteios):
    indices = defaultdict(list)
    for i, s in enumerate(sorteios):
        for d in s:
            indices[d].append(i)
    resultado = {}
    for d in range(1, 61):
        idx = indices.get(d, [])
        intervalos = [b - a for a, b in zip(idx, idx[1:])]
        resultado[d] = {
            "ciclo": round(sum(intervalos) / len(intervalos), 1) if intervalos else None,
            "aparicoes": len(idx),
        }
    return resultado

def calc_repeticao_anterior(sorteios):
    return [len(set(sorteios[i]) & set(sorteios[i - 1])) for i in range(1, len(sorteios))]


# ─── blocos de 10 (A: 01-10, B: 11-20, C: 21-30, D: 31-40, E: 41-50, F: 51-60) ─

BLOCOS_NOMES = ["A", "B", "C", "D", "E", "F"]

def bloco_de(d: int) -> int:
    return (d - 1) // 10

def _contagem_blocos(s) -> list:
    c = Counter(bloco_de(d) for d in s)
    return [c.get(i, 0) for i in range(6)]

def calc_blocos_freq_individual(sorteios):
    freq = calc_frequencia(sorteios)
    resultado = {}
    for i, nome in enumerate(BLOCOS_NOMES):
        inicio = i * 10 + 1
        resultado[nome] = {d: freq.get(d, 0) for d in range(inicio, inicio + 10)}
    return resultado

def calc_blocos_combinacoes(sorteios, top_n=15):
    """Assinaturas de distribuição mais frequentes, ex: '1-1-1-1-1-1' → sorteio
    perfeitamente distribuído entre os 6 blocos."""
    n = len(sorteios)
    contador = Counter()
    for s in sorteios:
        c = _contagem_blocos(s)
        contador["-".join(str(v) for v in c)] += 1
    return [
        {"combinacao": combo, "count": cnt, "pct": round(cnt / n * 100, 1) if n else 0}
        for combo, cnt in contador.most_common(top_n)
    ]

def calc_blocos_coocorrencia(sorteios):
    """Matriz 6×6: frequência com que cada par de blocos contribui com >=2
    dezenas no mesmo sorteio (diagonal = quantas vezes aquele bloco sozinho
    chegou a >=2 — threshold menor que a Lotofácil pois cada bloco só tem
    espaço pra no máximo 6 dezenas do sorteio, não 15)."""
    matriz = [[0] * 6 for _ in range(6)]
    for s in sorteios:
        c = _contagem_blocos(s)
        ativos = [i for i in range(6) if c[i] >= 2]
        for i in ativos:
            matriz[i][i] += 1
            for j in ativos:
                if i != j:
                    matriz[i][j] += 1
    return matriz

def calc_blocos_bundle(rows, sorteios):
    return {
        "freq_individual": calc_blocos_freq_individual(sorteios),
        "combinacoes": calc_blocos_combinacoes(sorteios, top_n=15),
        "coocorrencia": calc_blocos_coocorrencia(sorteios),
    }

def calc_blocos_periodo(rows, sorteios):
    """Média de dezenas por bloco, agrupado por mês (YYYY-MM) — histórico
    completo, não filtra por período do seletor (mesmo padrão da Lotofácil:
    o propósito é mostrar tendência AO LONGO do tempo)."""
    buckets = defaultdict(list)
    for row, s in zip(rows, sorteios):
        periodo = data_iso_de(row)[:7]
        buckets[periodo].append(_contagem_blocos(s))
    resultado = []
    for periodo in sorted(buckets):
        valores = buckets[periodo]
        medias = [round(sum(v[i] for v in valores) / len(valores), 2) for i in range(6)]
        resultado.append({"periodo": periodo, "medias": medias, "total": len(valores)})
    return resultado


# ─── resumo financeiro (mesmo padrão da Lotofácil: faixa 1 = prêmio maior) ───

def _to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None

def _to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None

def _acumulado_bool(v) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "sim")
    return False

def _meta_sorteio(row: dict) -> dict:
    """Metadados de um sorteio usados pelo simulador de aposta e pela mesclagem
    client-side de múltiplos anos: além de concurso/data, inclui valor_premio/
    acumulado — sem isso o JS não consegue recalcular o card financeiro nem o
    ganho estimado do simulador sobre um período mesclado. valor_quina/
    valor_quadra: valores reais por sorteio (ver CAMPO_VALOR_FAIXA_MEGA) —
    sem isso o JS cairia sempre no PREMIOS_REF_JS fixo num período mesclado."""
    return {
        "concurso": _to_int(row["concurso"]),
        "data": row["data"],
        "valor_premio": _to_float(row.get("valor_premio")),
        "ganhadores": _to_int(row.get("ganhadores")) or 0,
        "acumulado": _acumulado_bool(row.get("acumulado")),
        "valor_quina": _to_float(row.get("valor_quina")),
        "valor_quadra": _to_float(row.get("valor_quadra")),
    }

def calc_financeiro(rows_p: list[dict]) -> dict:
    registros = []
    for row in rows_p:
        valor = _to_float(row.get("valor_premio"))
        ganhadores = _to_int(row.get("ganhadores"))
        acumulado = _acumulado_bool(row.get("acumulado"))
        if valor is not None:
            registros.append({
                "concurso": _to_int(row["concurso"]),
                "data": row["data"],
                "valor": valor,
                "ganhadores": ganhadores or 0,
                "acumulado": acumulado,
            })

    total_premios_pagos = sum(r["valor"] * r["ganhadores"] for r in registros)
    media_premio_faixa1 = round(sum(r["valor"] for r in registros) / len(registros), 2) if registros else None
    maior = max(registros, key=lambda r: r["valor"], default=None)
    menor = min(registros, key=lambda r: r["valor"], default=None)
    total_acumulados = sum(1 for r in registros if r["acumulado"])

    def _resumo_premio(r):
        return None if r is None else {"valor": r["valor"], "concurso": r["concurso"], "data": r["data"]}

    return {
        "total_premios_pagos": round(total_premios_pagos, 2),
        "media_premio_faixa1": media_premio_faixa1,
        "maior_premio": _resumo_premio(maior),
        "menor_premio": _resumo_premio(menor),
        "total_acumulados": total_acumulados,
        "total_sorteios": len(rows_p),
        "pct_acumulados": round(total_acumulados / len(rows_p) * 100, 1) if rows_p else 0,
    }


CAMPO_VALOR_FAIXA_MEGA = {4: "valor_quadra", 5: "valor_quina"}

def calc_jogos_financeiro_mega(jogos_dict, rows_p, sorteios_p):
    """Validador financeiro completo de um dicionário {nome: [6 dezenas]} da
    Mega-Sena sobre um período — mesma arquitetura de calc_jogos_financeiro
    da Lotofácil, adaptada pra 3 faixas de prêmio (4/5/6 acertos em vez de
    11-15). Todas as faixas (4/5/6) usam o valor real daquele sorteio
    específico (valor_premio/valor_quina/valor_quadra) — a Mega-Sena não tem
    faixa fixa nenhuma, todo prêmio é rateio. PREMIOS_MEGA só entra como
    fallback pra sorteios antigos sem essas colunas preenchidas."""
    n = len(sorteios_p)
    resultado = []
    for nome, numeros in jogos_dict.items():
        conjunto = set(numeros)
        contagem = {4: 0, 5: 0, 6: 0}
        historico = []
        ganho = 0.0
        saldo_evolucao = []
        acumulado = 0.0
        melhor = {"acertos": 0, "concurso": None, "data": None}

        for row, s in zip(rows_p, sorteios_p):
            acertos = len(conjunto & set(s))
            premio = 0.0
            if acertos >= 4:
                contagem[acertos] += 1
                if acertos == 6:
                    premio = _to_float(row.get("valor_premio")) or 0.0
                else:
                    premio = _to_float(row.get(CAMPO_VALOR_FAIXA_MEGA[acertos]))
                    if premio is None:
                        premio = PREMIOS_MEGA[acertos]
                historico.append({
                    "concurso": _to_int(row["concurso"]),
                    "data": row["data"],
                    "acertos": acertos,
                    "premio": round(premio, 2),
                })
                ganho += premio
            if acertos > melhor["acertos"]:
                melhor = {"acertos": acertos, "concurso": _to_int(row["concurso"]), "data": row["data"]}
            acumulado += premio - CUSTO_JOGO_MEGA
            saldo_evolucao.append(round(acumulado, 2))

        gasto = round(CUSTO_JOGO_MEGA * n, 2)
        ganho = round(ganho, 2)
        saldo = round(ganho - gasto, 2)
        roi = round(saldo / gasto * 100, 1) if gasto else 0.0
        total_premiado = sum(contagem.values())

        resultado.append({
            "nome": nome,
            "numeros": sorted(numeros),
            "contagem": contagem,
            "total_premiado": total_premiado,
            "pct_premiado": round(total_premiado / n * 100, 1) if n else 0.0,
            "gasto": gasto,
            "ganho": ganho,
            "saldo": saldo,
            "roi": roi,
            "melhor": melhor,
            "historico": historico,
            "saldo_evolucao": saldo_evolucao,
        })

    resultado.sort(key=lambda x: x["saldo"], reverse=True)
    return resultado


# ─── seletor de período temporal (ano / semestre / trimestre / bimestre / mês) ─
# mesma lógica de bucketing por data da Lotofácil — não depende do tipo de loteria

MESES_PT = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set", "Out", "Nov", "Dez"]

def calcular_bundle_periodo(rows_p, sorteios_p):
    """Estatísticas completas de um período do seletor — mesmo conjunto de
    módulos exibido para 'Todos', recalculado sobre o subconjunto de sorteios."""
    n = len(sorteios_p)
    freq = calc_frequencia(sorteios_p)
    atraso = calc_atraso(sorteios_p)
    pi = calc_pares_impares(sorteios_p)
    faixas = calc_faixas(sorteios_p)
    dist_tam, top_por_tam = calc_sequencias_consecutivas(sorteios_p)
    cooc = calc_coocorrencia(sorteios_p, top_n=20)
    janela = max(1, min(30, n))
    tendencia = calc_tendencia(sorteios_p, janela=janela)
    somas = calc_soma(sorteios_p)
    repeticao_anterior = calc_repeticao_anterior(sorteios_p)
    ciclo_medio = calc_ciclo_medio(sorteios_p)
    cooc_completo_p = calc_coocorrencia_completa(sorteios_p)
    anticorrelacao = calc_anticorrelacao(cooc_completo_p, bottom_n=15)
    meus_jogos_p = calc_jogos_financeiro_mega(JOGOS_MEGA, rows_p, sorteios_p) if JOGOS_MEGA else None

    return {
        "meta": {
            "total": n,
            "inicio": rows_p[0]["data"] if n else None,
            "fim": rows_p[-1]["data"] if n else None,
        },
        "frequencia": {d: c for d, c in freq.items()},
        "atraso": atraso,
        "pares_impares": pi,
        "faixas": faixas,
        "seq_dist_tamanho": {str(k): v for k, v in sorted(dist_tam.items())},
        "seq_top_por_tamanho": {str(k): v for k, v in top_por_tam.items()},
        "coocorrencia": [[[a, b], c] for (a, b), c in cooc],
        "tendencia": tendencia,
        "somas": somas,
        "repeticao_anterior": repeticao_anterior,
        "ciclo_medio": ciclo_medio,
        "anticorrelacao": [[[a, b], c] for (a, b), c in anticorrelacao],
        "blocos": calc_blocos_bundle(rows_p, sorteios_p),
        "financeiro": calc_financeiro(rows_p),
        "meus_jogos": meus_jogos_p,
        "sorteios_raw": sorteios_p,
        "sorteios_meta": [_meta_sorteio(r) for r in rows_p],
    }

def gerar_periodos(rows, sorteios):
    grupos = defaultdict(list)
    labels = {}
    tipos = {}

    for i, row in enumerate(rows):
        iso = data_iso_de(row)
        ano, mes = int(iso[:4]), int(iso[5:7])

        pid = f"{ano}"
        grupos[pid].append(i); labels[pid] = str(ano); tipos[pid] = "ano"

        sem = 1 if mes <= 6 else 2
        pid = f"{ano}-S{sem}"
        grupos[pid].append(i); labels[pid] = f"{sem}º Sem {ano}"; tipos[pid] = "semestre"

        tri = (mes - 1) // 3 + 1
        pid = f"{ano}-T{tri}"
        grupos[pid].append(i); labels[pid] = f"T{tri} {ano}"; tipos[pid] = "trimestre"

        bim = (mes - 1) // 2 + 1
        pid = f"{ano}-B{bim}"
        grupos[pid].append(i); labels[pid] = f"Bim{bim} {ano}"; tipos[pid] = "bimestre"

        pid = f"{ano}-M{mes:02d}"
        grupos[pid].append(i); labels[pid] = f"{MESES_PT[mes - 1]} {ano}"; tipos[pid] = "mes"

    periodos = {}
    disponiveis = []
    for pid, indices in grupos.items():
        rows_p = [rows[i] for i in indices]
        sorteios_p = [sorteios[i] for i in indices]
        periodos[pid] = calcular_bundle_periodo(rows_p, sorteios_p)
        disponiveis.append({"id": pid, "label": labels[pid], "tipo": tipos[pid], "total": len(indices)})

    disponiveis.sort(key=lambda d: d["id"])
    return periodos, disponiveis


# ─── histórico em árvore (Ano → Mês → Sorteio) ────────────────────────────────

DIAS_SEMANA_PT = {
    0: "Segunda-feira", 1: "Terça-feira", 2: "Quarta-feira", 3: "Quinta-feira",
    4: "Sexta-feira", 5: "Sábado", 6: "Domingo",
}
MESES_COMPLETOS_PT = [
    "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
    "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
]

def calc_historico(rows: list[dict], sorteios: list[list[int]]) -> dict:
    from datetime import datetime

    arvore: dict = {}
    for row, s in zip(rows, sorteios):
        iso = data_iso_de(row)
        ano, mes = iso[:4], iso[5:7]
        dia_semana = DIAS_SEMANA_PT[datetime.strptime(iso, "%Y-%m-%d").weekday()]

        sorteio_info = {
            "concurso": _to_int(row["concurso"]),
            "data_iso": iso,
            "data_br": row["data"],
            "dia_semana": dia_semana,
            "dezenas": s,
            "acumulado": _acumulado_bool(row.get("acumulado")),
            "ganhadores": _to_int(row.get("ganhadores")),
            "premio": _to_float(row.get("valor_premio")),
        }

        ano_node = arvore.setdefault(ano, {"label": ano, "total": 0, "meses": {}})
        ano_node["total"] += 1
        mes_node = ano_node["meses"].setdefault(mes, {
            "label": MESES_COMPLETOS_PT[int(mes) - 1], "total": 0, "sorteios": [],
        })
        mes_node["total"] += 1
        mes_node["sorteios"].append(sorteio_info)

    for ano_node in arvore.values():
        for mes_node in ano_node["meses"].values():
            mes_node["sorteios"].sort(key=lambda x: x["concurso"], reverse=True)

    return {
        "ultimo_concurso": _to_int(rows[-1]["concurso"]),
        "ultima_data": rows[-1]["data"],
        "total": len(rows),
        "arvore": arvore,
    }


# ─── geração do HTML ──────────────────────────────────────────────────────────
# Mesma paleta/arquitetura visual "Dark Analytics App" da Lotofácil (CSS quase
# idêntico — só numgrid/blocos-grid mudam de proporção pra 60 números em 6
# blocos de 10, em vez de 25 números em 5 blocos de 5).

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1.0"/>
<title>Mega-Sena BI — {titulo}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<style>
  :root {
    /* base surface tokens (new) */
    --bg0: #0a0a0f;
    --bg1: #111118;
    --bg2: #0f1018;
    --bg3: #161824;
    --text: #e8e8f0;
    --text-2: #a0a0b8;
    --text-3: #8f93ab;
    --border: #2a2a3a;
    --border-2: #3a3a4f;
    --shadow: 0 4px 24px rgba(0,0,0,0.4);
    --font: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
    --font-mono: 'JetBrains Mono', 'Fira Code', monospace;
    --r-sm: 6px; --r-md: 10px; --r-lg: 14px; --r-xl: 20px;

    /* Mega-Sena accent — green (this dashboard's identity color) */
    --accent: #10b981;
    --accent2: #34d399;
    --accent3-green: #047857;
    --neon: rgba(16,185,129,0.15);

    /* status colors */
    --green: #22c55e;
    --red: #ef4444;
    --neg: #94a3b8;
    --gold: #f59e0b;
    --yellow: #f59e0b;
    --blue: #3b82f6;

    /* back-compat aliases — hundreds of existing rules use these old names */
    --bg: var(--bg0);
    --card: var(--bg1);
    --muted: var(--text-3);
    --accent3: var(--green);
    --accent4: var(--gold);
    --accent5: var(--red);
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html { scroll-behavior: smooth; }
  body {
    background: radial-gradient(ellipse 1200px 800px at 15% -10%, #0f3d2e 0%, transparent 60%),
                radial-gradient(ellipse 900px 700px at 100% 0%, #0d2b3d 0%, transparent 55%),
                var(--bg);
    background-attachment: fixed;
    color: var(--text);
    font-family: var(--font);
    font-size: 14px;
    line-height: 1.6;
    -webkit-font-smoothing: antialiased;
  }
  @media (max-width: 640px) { body { font-size: 13px; } }
  a.voltar-menu {
    color: var(--text); text-decoration: none; font-size: 13px; font-weight: 600;
    display: inline-flex; align-items: center; gap: 6px; flex-shrink: 0; order: -1;
    background: var(--bg3); border: 1px solid var(--border); border-radius: var(--r-sm);
    padding: 8px 14px; transition: border-color .15s, color .15s;
  }
  a.voltar-menu:hover { border-color: var(--accent); color: var(--accent2); text-decoration: none; }
  .modo-simples-btn {
    color: var(--text); font-size: 12px; font-weight: 600; cursor: pointer;
    display: inline-flex; align-items: center; gap: 6px; flex-shrink: 0;
    background: var(--bg3); border: 1px solid var(--border); border-radius: var(--r-sm);
    padding: 8px 14px; transition: border-color .15s, color .15s, background .15s;
  }
  .modo-simples-btn:hover { border-color: var(--accent); color: var(--accent2); }
  .modo-simples-btn[aria-pressed="true"] { background: var(--accent); border-color: var(--accent); color: #fff; }
  /* "Modo simples" — preferência opcional (salva no navegador) que aumenta
     fonte e reforça contraste nas áreas de maior leitura, sem mudar o tema.
     Pensado para usuários com dificuldade de leitura de texto pequeno. */
  body.modo-simples { font-size: 16px; }
  body.modo-simples td, body.modo-simples th { font-size: 15px !important; }
  body.modo-simples .resultado-badge { font-size: 13px !important; padding: 6px 12px !important; }
  body.modo-simples .mini-stats b { font-size: 19px !important; }
  body.modo-simples .mini-stats > div { font-size: 13px !important; }
  body.modo-simples .explicacao { font-size: 15px !important; }
  body.modo-simples .jogos-resumo-titulo { font-size: 16px !important; }
  body.modo-simples .page-tab { font-size: 13px !important; }
  body.modo-simples .btn-primary, body.modo-simples .btn-secondary,
  body.modo-simples .modo-simples-btn, body.modo-simples .voltar-menu {
    font-size: 14px !important; padding: 11px 18px !important;
  }
  body.modo-simples .card h2 { font-size: 15px !important; }
  body.modo-simples .kpi .value { font-size: 32px !important; }
  body.modo-simples .numgrid-cell { font-size: 16px !important; }
  body.modo-simples .simball-cell { font-size: 15px !important; }
  /* glossário tocável — balão que aparece ao tocar/clicar em cabeçalhos com
     explicação (ex: "Sena", "Retorno"), já que o title nativo não funciona
     por toque no celular. */
  th[title] { cursor: help; text-decoration: underline dotted; text-decoration-color: var(--text-3); text-underline-offset: 3px; }
  .tap-tooltip {
    position: fixed; z-index: 200; background: var(--card); border: 1px solid var(--border);
    border-radius: var(--r-sm); padding: 9px 13px; font-size: 12px; line-height: 1.4;
    color: var(--text); max-width: 240px; box-shadow: var(--shadow); pointer-events: none;
  }
  header {
    position: sticky; top: 0; z-index: 50;
    background: rgba(15,16,24,0.72);
    backdrop-filter: blur(20px); -webkit-backdrop-filter: blur(20px);
    border-bottom: 1px solid var(--border);
    padding: 16px 28px; display: flex; align-items: center; gap: 16px; flex-wrap: wrap;
  }
  header h1 { font-size: 20px; font-weight: 700; color: var(--text); letter-spacing: -0.3px; display: flex; align-items: center; gap: 8px; }
  .concurso-badge {
    margin: 0 auto; display: flex; align-items: center; gap: 8px;
    background: var(--bg3); border: 1px solid var(--border); border-radius: 999px;
    padding: 6px 16px; font-size: 12px; color: var(--muted); white-space: nowrap;
  }
  .concurso-badge b { color: var(--text); font-weight: 600; }
  .concurso-badge .dot { width: 5px; height: 5px; border-radius: 50%; background: var(--muted); flex-shrink: 0; }
  @media (max-width: 640px) {
    header { padding: 14px 16px; gap: 10px; }
    header h1 { font-size: 17px; }
    .concurso-badge { order: 3; width: 100%; justify-content: center; font-size: 11px; padding: 6px 10px; }
    #supabase-status { margin-left: 0 !important; width: 100%; }
  }
  #supabase-status { margin-left: auto; display: flex; align-items: center; gap: 10px; font-size: 12px; flex-wrap: wrap; }
  #supabase-status .msg { color: var(--muted); }
  #supabase-status .msg.novo { color: #fbbf24; font-weight: 700; }
  #supabase-status .msg.atualizado { color: var(--green); }
  #supabase-status button { flex-shrink: 0; }
  .btn-primary, .btn-secondary {
    border-radius: 8px; min-height: 40px; padding: 0 18px; font-weight: 600; font-size: 13px;
    cursor: pointer; transition: background .15s, border-color .15s, box-shadow .15s, transform .1s;
    display: inline-flex; align-items: center; justify-content: center; gap: 6px;
  }
  .btn-primary { background: var(--accent); border: 1px solid var(--accent); color: #fff; }
  .btn-primary:hover:not(:disabled) { background: #047857; box-shadow: 0 0 0 3px rgba(5,150,105,.25); }
  .btn-primary:active:not(:disabled) { transform: scale(.97); }
  .btn-secondary { background: transparent; border: 1px solid var(--accent); color: var(--accent2); }
  .btn-secondary:hover:not(:disabled) { background: rgba(5,150,105,.12); }
  .btn-secondary:active:not(:disabled) { transform: scale(.97); }
  .btn-primary:disabled, .btn-secondary:disabled { opacity: .5; cursor: not-allowed; transform: none; box-shadow: none; }
  @media (max-width: 640px) { .btn-primary, .btn-secondary { flex: 1 1 auto; } }
  .gh-token-dot { width: 8px; height: 8px; border-radius: 50%; background: #6b7280; display: inline-block; flex-shrink: 0; }
  .gh-token-dot.ativo { background: var(--green); box-shadow: 0 0 6px rgba(16,185,129,.7); }
  .gh-gear-btn { background: transparent !important; border: 1px solid var(--border) !important; border-radius: 6px; padding: 5px 8px !important; cursor: pointer; font-size: 13px !important; color: var(--muted) !important; }
  .gh-gear-btn:hover { border-color: var(--accent) !important; color: var(--accent2) !important; }
  .gh-feedback { margin: 10px 24px 0; padding: 10px 16px; border-radius: 8px; font-size: 13px; font-weight: 600; }
  .gh-feedback.ok { background: rgba(16,185,129,.12); border: 1px solid var(--green); color: var(--green); }
  .gh-feedback.erro { background: rgba(239,68,68,.12); border: 1px solid var(--red); color: var(--red); }
  .gh-modal-overlay { position: fixed; inset: 0; background: rgba(0,0,0,.6); display: flex; align-items: center; justify-content: center; z-index: 1000; padding: 20px; animation: ghModalFadeIn .18s ease; }
  .gh-modal { background: var(--card); border: 1px solid var(--border); border-radius: 16px; padding: 24px; max-width: 440px; width: 100%; max-height: 90vh; overflow-y: auto; box-shadow: 0 20px 60px rgba(0,0,0,.5); animation: ghModalSlideUp .22s cubic-bezier(.16,1,.3,1); }
  @keyframes ghModalFadeIn { from { opacity: 0; } to { opacity: 1; } }
  @keyframes ghModalSlideUp { from { opacity: 0; transform: translateY(18px) scale(.98); } to { opacity: 1; transform: translateY(0) scale(1); } }
  @media (max-width: 640px) { .gh-modal { max-width: 90vw; padding: 20px; } }
  .gh-modal h3 { font-size: 16px; margin-bottom: 12px; color: var(--accent2); }
  .gh-modal p { font-size: 13px; color: var(--text); margin-bottom: 12px; line-height: 1.5; }
  .gh-modal-steps { background: #0f1117; border-radius: 8px; padding: 12px 14px; margin-bottom: 14px; font-size: 12px; color: var(--muted); }
  .gh-modal-steps strong { color: var(--text); display: block; margin-bottom: 6px; }
  .gh-modal-steps ol { padding-left: 18px; }
  .gh-modal-steps li { margin-bottom: 3px; }
  .gh-modal label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 6px; }
  .gh-token-input-wrap { display: flex; gap: 6px; margin-bottom: 12px; }
  .gh-token-input-wrap input { flex: 1; min-width: 0; background: #0f1117; border: 1px solid var(--border); border-radius: 6px; padding: 9px 12px; color: var(--text); font-size: 13px; font-family: monospace; }
  .gh-token-input-wrap input:focus { outline: none; border-color: var(--accent); }
  .gh-token-input-wrap button { background: #1e2130; border: 1px solid var(--border); border-radius: 6px; padding: 0 12px; cursor: pointer; color: var(--text); flex-shrink: 0; }
  .gh-modal-aviso { font-size: 11px; color: #fbbf24; background: rgba(245,158,11,.1); border-radius: 6px; padding: 8px 10px; margin-bottom: 14px; line-height: 1.4; }
  .gh-modal-erro { font-size: 12px; color: var(--red); margin-bottom: 10px; }
  .gh-modal-acoes { display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; }
  .gh-modal-acoes button { padding: 0 16px; min-height: 40px; border-radius: 8px; font-size: 13px; font-weight: 600; cursor: pointer; border: none; transition: background .15s, transform .1s; }
  .gh-modal-acoes button:active { transform: scale(.97); }
  #gh-modal-cancelar { background: transparent; border: 1px solid var(--border); color: var(--text); }
  #gh-modal-salvar { background: var(--accent); color: #fff; }
  #gh-modal-salvar:hover { background: #047857; }
  #gh-modal-remover { background: transparent; border: 1px solid var(--red); color: var(--red); margin-right: auto; }
  #gh-modal-remover:hover { background: rgba(239,68,68,.1); }
  @media (max-width: 640px) {
    .gh-modal-acoes { flex-direction: column-reverse; }
    .gh-modal-acoes button { width: 100%; margin-right: 0 !important; }
  }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 14px; padding: 24px 24px 0; }
  .kpi { background: var(--bg1); border: 1px solid var(--border); border-radius: var(--r-lg); padding: 20px 24px; box-shadow: var(--shadow); transition: transform .15s, box-shadow .15s; }
  .kpi:hover { transform: translateY(-2px); box-shadow: 0 8px 28px rgba(0,0,0,.35); }
  .kpi .kpi-icon { font-size: 18px; margin-bottom: 6px; display: block; opacity: .9; }
  .kpi .label { font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em; color: var(--text-3); font-weight: 500; line-height: 1.4; }
  .kpi .value { font-size: 28px; font-weight: 700; margin-top: 4px; color: var(--text); font-family: var(--font-mono); line-height: 1.1; }
  .kpi .sub { font-size: 12px; color: var(--text-2); margin-top: 4px; }
  @media (max-width: 640px) {
    .kpis { grid-template-columns: repeat(2, 1fr); gap: 10px; padding: 16px 16px 0; }
    .kpi { padding: 14px; border-radius: 12px; }
    .kpi .value { font-size: 24px; }
  }
  .grid { display: grid; gap: 20px; padding: 24px; }
  .grid-2 { grid-template-columns: 1fr 1fr; }
  .grid-3 { grid-template-columns: 1fr 1fr 1fr; }
  .grid-13 { grid-template-columns: 1.4fr 1fr; }
  .grid-31 { grid-template-columns: 1fr 1.4fr; }
  @media (max-width: 1024px) { .grid-3 { grid-template-columns: 1fr 1fr; } }
  @media (max-width: 640px) { .grid-2, .grid-3, .grid-13, .grid-31 { grid-template-columns: 1fr; } .grid { gap: 14px; padding: 16px; } }
  .card { background: var(--bg1); border: 1px solid var(--border); border-radius: var(--r-lg); padding: 20px 24px; box-shadow: var(--shadow); transition: border-color .2s ease, box-shadow .2s ease; }
  .card:hover { border-color: rgba(16,185,129,.3); box-shadow: var(--shadow), 0 0 0 1px rgba(16,185,129,.08); }
  .card h2 { font-size: 13px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-3); margin-bottom: 16px; display: flex; align-items: center; gap: 8px; }
  @media (max-width: 640px) { .card { padding: 16px; border-radius: 12px; } }
  .page-content { animation: pageFadeIn .25s ease; }
  @keyframes pageFadeIn { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: translateY(0); } }
  canvas { max-height: 280px; }
  .heatcell { border-radius: 10px; padding: 14px 4px; text-align: center; font-weight: 800; font-size: 16px; font-family: var(--font-mono); transition: transform .15s; cursor: default; }
  .heatcell:hover { transform: scale(1.12); z-index: 2; position: relative; }
  .heatcell .freq { font-size: 11px; font-weight: 500; opacity: .8; display: block; margin-top: 3px; }
  @media (max-width: 640px) {
    .heatcell { padding: 10px 2px; font-size: 13px; border-radius: 8px; }
    .heatcell .freq { font-size: 9px; }
  }
  /* grade interativa 6×10 (60 números) — substitui o mapa de calor estático */
  .numgrid { display: grid; grid-template-columns: repeat(10, 1fr); gap: 8px; max-width: 620px; margin: 0 auto; }
  .numgrid-cell {
    aspect-ratio: 1; border-radius: 50%; display: flex; align-items: center; justify-content: center;
    font-weight: 800; font-size: 12px; font-family: var(--font-mono); color: #fff; cursor: pointer; border: 2px solid transparent;
    transition: transform .15s ease, box-shadow .15s ease, border-color .15s ease;
  }
  .numgrid-cell:hover { transform: scale(1.1); box-shadow: 0 4px 16px rgba(16,185,129,0.3); }
  .numgrid-cell.selecionada { border-color: var(--accent2); box-shadow: 0 0 0 4px var(--neon), 0 0 18px rgba(52,211,153,.55); transform: scale(1.06); }
  .numgrid-footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 18px; flex-wrap: wrap; }
  .numgrid-hint { font-size: 12px; color: var(--muted); flex: 1 1 260px; }
  @media (max-width: 640px) {
    .numgrid { grid-template-columns: repeat(5, 1fr); max-width: 320px; gap: 10px; }
    .numgrid-cell { font-size: 14px; }
    .numgrid-footer { flex-direction: column; align-items: stretch; }
    .simball-grid { grid-template-columns: repeat(auto-fill, minmax(46px, 1fr)); gap: 10px; }
  }
  /* simulador de jogo — seleção visual por bolinhas (reusa o cálculo do
     simulador de aposta por texto, só troca o método de entrada) */
  .simball-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(38px, 1fr)); gap: 8px; margin-bottom: 16px; }
  .simball-cell {
    aspect-ratio: 1; border-radius: 50%; display: flex; align-items: center; justify-content: center;
    font-weight: 700; font-size: 13px; font-family: var(--font-mono); color: var(--text-2);
    background: var(--bg3); border: 2px solid var(--border); cursor: pointer;
    transition: transform .12s ease, background .12s ease, border-color .12s ease, color .12s ease;
    user-select: none;
  }
  .simball-cell:hover { border-color: var(--accent2); transform: scale(1.08); }
  .simball-cell.selecionada { background: var(--accent); border-color: var(--accent); color: #fff; transform: scale(1.05); }
  .simball-cell.desabilitada { opacity: .35; cursor: not-allowed; }
  .simball-cell.desabilitada:hover { transform: none; border-color: var(--border); }
  .simball-footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 14px; }
  .simball-contador { font-size: 13px; color: var(--text-2); font-weight: 600; }
  .simball-contador.completo { color: var(--accent2); }
  /* fluxo guiado do Simulador de Jogo — 2 passos (escolher dezenas → ver
     resultado) em vez de mostrar grid e resultado juntos na mesma tela. */
  .sim-step-indicator { display: flex; gap: 16px; margin-bottom: 18px; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .04em; }
  .sim-step { color: var(--text-3); padding-bottom: 6px; border-bottom: 2px solid var(--border); }
  .sim-step.active { color: var(--accent2); border-bottom-color: var(--accent); }
  .sim-step-voltar { margin-bottom: 16px; }
  /* analisador de jogo — medidor visual, traços com mini-termômetro e seções */
  .analise-card { background: var(--bg3); border: 1px solid var(--border); border-radius: var(--r-md); padding: 16px; margin-bottom: 18px; }
  .analise-head { display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
  .analise-titulo { font-size: 14px; font-weight: 700; color: var(--text); }
  .analise-periodo { font-size: 11px; color: var(--text-3); }
  .analise-topo { display: flex; gap: 20px; align-items: center; flex-wrap: wrap; margin-bottom: 14px; }
  .gauge-box { width: 220px; max-width: 100%; text-align: center; }
  .gauge { width: 100%; display: block; }
  .gauge-nivel { font-size: 20px; font-weight: 800; margin-top: -4px; }
  .analise-resumo { flex: 1; min-width: 220px; }
  .indice-grande { font-size: 34px; font-weight: 800; color: var(--text); line-height: 1.1; font-family: var(--font-mono); }
  .indice-leg { font-size: 13px; color: var(--text-2); margin: 4px 0 8px; }
  .indice-leg b, .termo-motivo b { color: var(--text); }
  .termo-motivo { font-size: 12px; color: var(--text-2); margin-bottom: 8px; }
  .termo-legenda { display: flex; flex-wrap: wrap; gap: 12px; font-size: 11px; color: var(--text-3); }
  .termo-legenda i { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 4px; vertical-align: -1px; }
  .analise-sec { border-top: 1px solid var(--border); padding: 10px 0; overflow-x: auto; }
  .analise-card { min-width: 0; }
  #page-simulador .grid > * { min-width: 0; }
  .analise-tab th { white-space: normal; }
  .analise-sec summary { cursor: pointer; font-size: 13px; font-weight: 700; color: var(--text); list-style: none; }
  .analise-sec summary::before { content: '▸ '; color: var(--text-3); }
  .analise-sec[open] summary::before { content: '▾ '; }
  .analise-corpo { margin-top: 10px; display: flex; flex-direction: column; gap: 10px; }
  .analise-corpo p { font-size: 13px; color: var(--text-2); line-height: 1.5; }
  .analise-corpo p b { color: var(--text); }
  .analise-fonte { display: block; font-size: 11px; color: var(--text-3); margin-top: 2px; }
  .analise-nota { font-size: 11px !important; color: var(--text-3) !important; }
  .traco-linha { display: grid; grid-template-columns: 1fr 150px 64px; gap: 12px; align-items: center; }
  .traco-txt { display: flex; flex-direction: column; font-size: 13px; color: var(--text-2); }
  .traco-txt b { color: var(--text); font-size: 13px; }
  .traco-txt span { font-size: 11px; color: var(--text-3); }
  .traco-pct { text-align: right; font-weight: 700; font-size: 13px; font-family: var(--font-mono); }
  .mini-termo { position: relative; display: block; height: 10px; border-radius: 6px;
    background: linear-gradient(90deg, #16a34a 0 25%, #ca8a04 25% 50%, #ea580c 50% 75%, #8b5cf6 75% 100%); opacity: .85; }
  .mt-marca { position: absolute; top: 50%; width: 16px; height: 16px; border-radius: 50%; transform: translate(-50%, -50%); border: 3px solid var(--bg3); box-shadow: 0 0 0 1px rgba(255,255,255,.35); }
  .analise-tab { width: 100%; border-collapse: collapse; font-size: 12px; }
  .analise-tab th { text-align: left; color: var(--text-3); font-weight: 600; padding: 4px 8px 4px 0; font-size: 11px; }
  .analise-tab td { padding: 5px 8px 5px 0; color: var(--text-2); border-top: 1px dashed var(--border); font-size: 12px; }
  .analise-rodape { font-size: 11px; color: var(--text-3); margin-top: 12px; line-height: 1.5; }
  @media (max-width: 640px) { .traco-linha { grid-template-columns: 1fr 64px; } .traco-linha .mini-termo { grid-column: 1 / -1; grid-row: 2; } .gauge-box { margin: 0 auto; } }
  body.modo-simples .analise-corpo p, body.modo-simples .traco-txt { font-size: 15px !important; }
  body.modo-simples .analise-tab td, body.modo-simples .analise-tab th { font-size: 14px !important; }
  .sim-historico { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; max-height: 200px; overflow-y: auto; }
  .sim-hist-item { background: var(--bg2); border: 1px solid var(--border); border-radius: var(--r-sm); padding: 4px 10px; font-size: 11px; font-family: var(--font-mono); color: var(--text-2); white-space: nowrap; }
  .sim-hist-item span.concurso { color: var(--accent2); font-weight: 600; }
  .tabs { display: flex; gap: 0; margin-bottom: 14px; flex-wrap: wrap; border-bottom: 1px solid var(--border); }
  .tab { padding: 7px 16px; border-radius: 0; border: none; border-bottom: 2px solid transparent; background: transparent; color: var(--muted); cursor: pointer; font-size: 12px; font-weight: 600; transition: color .15s, border-bottom-color .15s; margin-bottom: -1px; }
  .tab.active { background: transparent; border-bottom-color: var(--accent); color: var(--text); }
  .tab-content { display: none; }
  .tab-content.active { display: block; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th { padding: 10px 14px; text-align: left; font-size: 10px; text-transform: uppercase; letter-spacing: 0.08em; color: var(--text-3); font-weight: 600; border-bottom: 1px solid var(--border); position: sticky; top: 0; background: var(--card); z-index: 1; }
  td { padding: 10px 14px; color: var(--text-2); font-family: var(--font-mono); font-size: 13px; border-bottom: 1px solid var(--border); }
  .jogos-tabela td:nth-child(2) { font-family: var(--font); color: var(--text); }
  tbody tr:nth-child(even) td { background: rgba(255,255,255,.025); }
  tr:hover td { background: var(--bg2); }
  tr:last-child td { border-bottom: none; }
  @media (max-width: 640px) { table { font-size: 12px; } td, th { padding: 7px 6px; } }
  .badge { display: inline-flex; align-items: center; gap: 3px; background: #1e2130; border-radius: 4px; padding: 2px 6px; font-size: 11px; font-weight: 700; }
  .badge.up { color: var(--green); }
  .badge.down { color: var(--red); }
  .badge.flat { color: var(--muted); }
  .seq-tag { display: inline-block; background: var(--bg3); border: 1px solid var(--border-2); color: var(--accent2); border-radius: var(--r-sm); padding: 2px 7px; font-weight: 600; font-size: 12px; margin-right: 3px; font-family: var(--font-mono); }
  .bar-row { display: flex; align-items: center; gap: 8px; margin-bottom: 5px; }
  .bar-row .label { width: 90px; font-size: 12px; color: var(--muted); text-align: right; flex-shrink: 0; }
  .bar-row .bar { height: 18px; border-radius: 4px; background: var(--accent); min-width: 4px; transition: width .4s; }
  .bar-row .val { font-size: 12px; color: var(--text); flex-shrink: 0; }
  footer { text-align: center; color: var(--muted); font-size: 11px; padding: 16px; border-top: 1px solid var(--border); margin-top: 8px; }
  .mini-stats { display: flex; gap: 24px; margin-top: 14px; font-size: 12px; color: var(--muted); flex-wrap: wrap; }
  .mini-stats b { color: var(--text); font-size: 16px; display: block; }
  .mini-stats b.money-pos { color: var(--green); }
  .mini-stats b.money-neg { color: var(--neg); }
  .mini-stats .explicacao { font-size: 12px; color: var(--text-3); margin-top: 10px; }
  .status-tag { font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 10px; }
  .status-tag.dentro { background: rgba(16,185,129,.15); color: var(--green); }
  .status-tag.alem { background: rgba(239,68,68,.15); color: var(--red); }
  /* grade labeled heatmap (10 colunas) */
  .grade-wrap { display: grid; grid-template-columns: 32px repeat(10, 1fr); gap: 4px; align-items: center; }
  .grade-wrap .rowhead, .grade-wrap .colhead { text-align: center; font-size: 10px; color: var(--muted); font-weight: 700; }
  .grade-wrap .heatcell { padding: 8px 2px; font-size: 12px; }
  /* blocos — ranking de frequência individual por número (6 blocos de 10) */
  .blocos-grid { display: grid; grid-template-columns: repeat(6, 1fr); gap: 12px; }
  @media (max-width: 1200px) { .blocos-grid { grid-template-columns: repeat(3, 1fr); } }
  @media (max-width: 900px) { .blocos-grid { grid-template-columns: repeat(2, 1fr); } }
  @media (max-width: 560px) { .blocos-grid { grid-template-columns: 1fr; } }
  .bloco-card { background: #10131c; border: 1px solid var(--border); border-radius: 10px; padding: 14px; }
  .bloco-card h3 { font-size: 12px; font-weight: 700; color: var(--accent2); margin-bottom: 12px; text-transform: uppercase; letter-spacing: .5px; }
  .bloco-rank-row { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; font-size: 11px; }
  .bloco-rank-row .medalha { width: 14px; flex-shrink: 0; text-align: center; font-size: 12px; }
  .bloco-num { display: inline-flex; align-items: center; justify-content: center; width: 26px; height: 26px; border-radius: 6px; background: #0f1117; border: 1px solid var(--border); font-weight: 700; font-size: 11px; flex-shrink: 0; }
  .bloco-num.top { background: linear-gradient(135deg,#f59e0b,#fbbf24); color: #1a1300; border-color: #f59e0b; }
  .bloco-num.bottom { background: rgba(239,68,68,.15); color: #fca5a5; border-color: rgba(239,68,68,.5); }
  .bloco-bar-wrap { flex: 1; background: #0f1117; border-radius: 4px; height: 12px; overflow: hidden; }
  .bloco-bar { height: 100%; background: var(--accent); border-radius: 4px; }
  .bloco-rank-row.top .bloco-bar { background: linear-gradient(90deg,#f59e0b,#fbbf24); }
  .bloco-rank-row.bottom .bloco-bar { background: rgba(239,68,68,.6); }
  .bloco-rank-row .contagem { width: 82px; text-align: right; color: var(--muted); flex-shrink: 0; }
  .window-btns { display: flex; gap: 6px; margin-bottom: 14px; }
  .hotcold-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(88px, 1fr)); gap: 8px; margin-top: 4px; }
  .hotcold-card { border-radius: 8px; padding: 10px 6px; text-align: center; border: 1px solid var(--border); background: #1e2130; }
  .hotcold-card.quente { background: rgba(239,68,68,.15); border-color: var(--red); }
  .hotcold-card.frio { background: rgba(52,211,153,.15); border-color: var(--accent2); }
  .hotcold-card .num { font-size: 16px; font-weight: 700; }
  .hotcold-card .status { font-size: 14px; }
  .hotcold-card .pct { font-size: 10px; color: var(--muted); margin-top: 2px; }
  .hotcold-legend { display: flex; gap: 18px; margin-bottom: 12px; font-size: 12px; color: var(--muted); }
  .money-pos { color: var(--green); font-weight: 700; }
  .money-neg { color: var(--neg); font-weight: 700; }
  .resultado-badge { display: inline-flex; align-items: center; gap: 5px; padding: 4px 10px; border-radius: 999px; font-size: 11px; font-weight: 700; white-space: nowrap; }
  .resultado-badge.lucro { background: rgba(34,197,94,.15); color: var(--green); }
  .resultado-badge.prejuizo { background: rgba(148,163,184,.15); color: var(--neg); }
  /* legenda explicativa abaixo de gráficos — traduz o gráfico em uma frase
     de leitura direta, com o resultado principal em destaque. */
  .chart-caption { font-size: 12px; color: var(--text-3); margin-top: 12px; line-height: 1.5; }
  .chart-caption b { color: var(--text); font-weight: 700; }
  /* validador financeiro de jogos ("Meus jogos") */
  .jogos-resumo-titulo { font-size: 15px; font-weight: 700; color: var(--text); margin-bottom: 2px; }
  .jogos-resumo-sub { font-size: 12px; color: var(--muted); margin-bottom: 12px; }
  .jogos-tabela th[data-col] { cursor: pointer; user-select: none; white-space: nowrap; }
  .jogos-tabela th[data-col]:hover { color: var(--text); }
  .jogos-tabela th .sort-arrow { display: inline-block; width: 10px; opacity: .6; }
  .jogos-row { cursor: pointer; }
  .jogos-row.saldo-pos td { background: rgba(16,185,129,.06); }
  .jogos-row.saldo-neg td { background: rgba(239,68,68,.06); }
  .jogos-row:hover td { filter: brightness(1.15); }
  .jogos-row .jogos-dezenas { font-family: monospace; font-size: 11px; color: var(--muted); }
  .jogos-detail-row td { padding: 0; border-bottom: 1px solid #1e2130; }
  /* "Meus Jogos" em cards no mobile (em vez de tabela com scroll horizontal)
     — usa data-label nos <td> pra desenhar o rótulo de cada campo; a linha
     de detalhe expansível fica fora do padrão de 2 colunas, só vira bloco
     normal. */
  @media (max-width: 760px) {
    table.jogos-cards-table thead { display: none; }
    table.jogos-cards-table, table.jogos-cards-table tbody { display: block; width: 100%; }
    table.jogos-cards-table tr.jogos-row,
    table.jogos-cards-table tr.sim-compare-row {
      display: block; background: var(--card); border: 1px solid var(--border);
      border-radius: var(--r-md); margin-bottom: 14px; padding: 10px 12px;
    }
    table.jogos-cards-table tr.jogos-row td,
    table.jogos-cards-table tr.sim-compare-row td {
      display: flex; justify-content: space-between; align-items: center; gap: 10px;
      padding: 7px 2px; border-bottom: 1px dashed var(--border); text-align: right; font-size: 13px;
    }
    table.jogos-cards-table tr.jogos-row td:last-child,
    table.jogos-cards-table tr.sim-compare-row td:last-child { border-bottom: none; }
    table.jogos-cards-table tr.jogos-row td::before,
    table.jogos-cards-table tr.sim-compare-row td::before {
      content: attr(data-label); font-weight: 600; color: var(--text-3); text-align: left; flex-shrink: 0;
    }
    table.jogos-cards-table tr.jogos-detail-row { display: block; }
    table.jogos-cards-table tr.jogos-detail-row td { display: block; padding: 0; border: none; }
  }
  .jogos-detail-inner { max-height: 0; overflow: hidden; transition: max-height .25s ease; padding: 0 16px; }
  .jogos-detail-inner.aberto { max-height: 900px; padding: 16px; }
  .jogos-detail-grid { display: grid; grid-template-columns: 1.2fr 1fr; gap: 20px; margin-bottom: 16px; }
  @media (max-width: 900px) { .jogos-detail-grid { grid-template-columns: 1fr; } }
  .jogos-detail-grid canvas { max-height: 200px; }
  .jogos-detail-titulo { font-size: 11px; text-transform: uppercase; letter-spacing: .5px; color: var(--muted); margin-bottom: 10px; }
  /* card "Sorteios repetidos" */
  .repet-ok { display: flex; align-items: flex-start; gap: 10px; padding: 4px 0; }
  .repet-ok .icone { font-size: 20px; line-height: 1; }
  .repet-ok p { margin: 0; font-size: 13px; color: var(--text); }
  .repet-ok .prob { margin-top: 6px; font-size: 12px; color: var(--muted); }
  .repet-item { border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; margin-bottom: 12px; background: var(--bg3); }
  .repet-item:last-child { margin-bottom: 0; }
  .repet-item-titulo { font-size: 12px; font-weight: 700; color: var(--accent2); margin-bottom: 8px; }
  .repet-numeros { font-family: monospace; font-size: 13px; color: var(--text); letter-spacing: .5px; margin-bottom: 10px; }
  .repet-sorteio { font-size: 12px; color: var(--muted); padding: 3px 0; }
  .repet-sorteio b { color: var(--text); }
  /* simulador de aposta */
  .sim-error { color: var(--red); font-size: 12px; margin: -6px 0 12px; }
  .sim-qtd-selector { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; margin-bottom: 16px; font-size: 13px; }
  .sim-qtd-selector label { display: flex; align-items: center; gap: 5px; cursor: pointer; color: var(--text); }
  .sim-qtd-selector input { accent-color: var(--accent); cursor: pointer; }
  .sim-qtd-label { font-weight: 700; color: var(--muted); text-transform: uppercase; font-size: 11px; letter-spacing: .5px; }
  .sim-acoes { display: flex; gap: 10px; margin-bottom: 14px; }
  .sim-acoes button { background: var(--accent); border: none; border-radius: 6px; padding: 9px 18px; color: #fff; font-weight: 600; cursor: pointer; font-size: 13px; letter-spacing: .5px; }
  .sim-acoes button:hover { background: #047857; }
  .megasim-jogo { border: 1px solid var(--border); border-radius: 10px; padding: 16px 18px; margin-bottom: 14px; background: var(--bg3); }
  .megasim-jogo:last-child { margin-bottom: 0; }
  .megasim-jogo-titulo { font-size: 13px; font-weight: 700; color: var(--text); margin-bottom: 12px; font-family: monospace; letter-spacing: .5px; }
  .megasim-stats { display: flex; gap: 24px; flex-wrap: wrap; margin-bottom: 12px; font-size: 12px; color: var(--muted); }
  .megasim-stats b { color: var(--text); font-size: 15px; display: block; }
  .megasim-fin { display: flex; gap: 24px; flex-wrap: wrap; font-size: 12px; color: var(--muted); padding-top: 10px; border-top: 1px solid var(--border); }
  .megasim-fin b { display: block; font-size: 15px; }
  .megasim-sena { margin-top: 12px; padding: 10px 14px; border-radius: 8px; background: rgba(245,158,11,.15); border: 1px solid rgba(245,158,11,.4); color: #fbbf24; font-size: 13px; font-weight: 700; }
  .megasim-sena div { font-weight: 400; font-size: 12px; color: var(--muted); margin-top: 4px; }
  /* seletor de período — card com grupos empilhados por tipo */
  .period-selector-wrap { padding: 14px 24px 0; position: sticky; top: 65px; z-index: 40; }
  .period-card { background: var(--bg1); border: 1px solid var(--border); border-radius: var(--r-xl); padding: 20px 24px; box-shadow: var(--shadow); }
  .period-card-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
  .period-card-title { font-size: 10px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.1em; color: var(--text-3); }
  .period-row { display: flex; align-items: flex-start; gap: 10px; margin-bottom: 10px; }
  .period-row:last-child { margin-bottom: 0; }
  .period-row .tipo-label { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .5px; width: 90px; flex-shrink: 0; padding-top: 5px; }
  .period-row-scroll { display: flex; gap: 6px; overflow-x: auto; flex-wrap: nowrap; scrollbar-width: none; -ms-overflow-style: none; padding-bottom: 2px; }
  .period-row-scroll::-webkit-scrollbar { display: none; }
  .period-btn {
    background: var(--bg3); border: 1px solid var(--border); border-radius: var(--r-sm);
    padding: 5px 12px; font-size: 12px; color: var(--text-2); cursor: pointer;
    flex-shrink: 0; white-space: nowrap; transition: all .15s;
  }
  .period-btn:hover { border-color: var(--accent2); color: var(--accent2); }
  .period-btn.active { background: var(--accent); border-color: var(--accent); color: #fff; }
  .period-btn:disabled { opacity: .35; cursor: not-allowed; }
  .period-btn:disabled:hover { border-color: var(--border); }
  /* nível 2 (radio "Ano completo/Semestre/Trimestre/Bimestre/Mês") e a
     animação de entrada dos níveis 2/3 quando aparecem em cascata */
  .period-nivel2-opcoes { display: flex; gap: 16px; flex-wrap: wrap; align-items: center; }
  .period-radio { display: flex; align-items: center; gap: 5px; cursor: pointer; font-size: 12px; color: var(--text); }
  .period-radio input { accent-color: var(--accent); cursor: pointer; }
  .period-nivel { animation: periodNivelIn .2s ease; }
  @keyframes periodNivelIn { from { opacity: 0; transform: translateY(-6px); } to { opacity: 1; transform: translateY(0); } }
  /* Melhoria 2 — Ano(s) multi-select (checkboxes) + "Ver todos os anos" */
  .period-anos-wrap { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }
  .period-ano-check { display: flex; align-items: center; gap: 5px; cursor: pointer; font-size: 12px; color: var(--text-2); background: var(--bg3); border: 1px solid var(--border); border-radius: var(--r-sm); padding: 5px 12px; transition: all .15s; }
  .period-ano-check:hover { border-color: var(--accent2); color: var(--accent2); }
  .period-ano-check.selecionado,
  .period-ano-check:has(input:checked) { background: var(--accent); border-color: var(--accent); color: #fff; }
  .period-ano-check input { accent-color: #fff; cursor: pointer; }
  .period-ver-todos-btn { background: transparent; border: none; color: var(--accent2); font-size: 11px; cursor: pointer; padding: 4px 0; text-decoration: underline; }
  @media (max-width: 640px) {
    .period-selector-wrap { top: 57px; padding: 10px 16px 0; }
    .period-card { padding: 12px 14px; }
    .period-row { flex-direction: column; align-items: stretch; gap: 4px; }
    .period-row .tipo-label { width: auto; padding-top: 0; }
    .period-btn { font-size: 11px; padding: 3px 8px; }
    .period-nivel2-opcoes { gap: 12px; }
    .period-anos-wrap { gap: 8px; }
  }
  .periodo-banner { margin: 12px 24px 0; padding: 8px 14px; border-radius: var(--r-sm); font-size: 12px; font-weight: 600; }
  /* banner "período ativo" (⚡ Exibindo: ...) — verde, na identidade do dashboard */
  #periodo-banner { background: rgba(16,185,129,0.08); border: 1px solid rgba(16,185,129,0.2); color: var(--accent2); }
  /* #update-banner reaproveita a caixa .periodo-banner mas é um aviso de
     atualização disponível (semântica distinta) — mantém o dourado original */
  #update-banner { background: rgba(245,158,11,.12); border: 1px solid var(--accent4); color: #fbbf24; }
  .update-banner { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  .update-banner button { background: #f59e0b; border: none; border-radius: 8px; min-height: 36px; padding: 0 16px; color: #1a1300; font-weight: 700; cursor: pointer; font-size: 12px; flex-shrink: 0; transition: background .15s, transform .1s; }
  .update-banner button:hover { background: #fbbf24; }
  .update-banner button:active { transform: scale(.97); }
  .fin-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 14px; }
  .fin-item { background: #10131c; border: 1px solid var(--border); border-radius: 10px; padding: 14px; }
  .fin-item .label { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .5px; margin-bottom: 6px; }
  .fin-item .value { font-size: 18px; font-weight: 700; color: var(--accent2); }
  .fin-item .sub { font-size: 11px; color: var(--muted); margin-top: 4px; }
  .page-tabs { display: flex; gap: 0; padding: 0 24px; border-bottom: 1px solid var(--border); overflow-x: auto; -webkit-overflow-scrolling: touch; scrollbar-width: thin; }
  .page-tab { padding: 14px 20px; border: none; border-bottom: 2px solid transparent; border-radius: 0; background: transparent; color: var(--muted); cursor: pointer; font-size: 13px; font-weight: 600; white-space: nowrap; flex-shrink: 0; transition: color .15s, border-bottom-color .15s; margin-bottom: -1px; }
  .page-tab:hover { color: var(--text); background: transparent; }
  .page-tab.active { color: var(--accent2); border-bottom-color: var(--accent); box-shadow: none; }
  .page-tab.page-tab-destaque { color: #fff; background: linear-gradient(135deg, var(--accent), var(--accent3-green)); border-radius: var(--r-sm) var(--r-sm) 0 0; margin: 8px 6px 0 0; border-bottom: none; box-shadow: 0 2px 10px rgba(16,185,129,.35); }
  .page-tab.page-tab-destaque:hover { color: #fff; background: linear-gradient(135deg, var(--accent), var(--accent3-green)); opacity: .92; }
  .page-tab.page-tab-destaque.active { color: #fff; border-bottom-color: transparent; }
  @media (max-width: 640px) {
    /* menu inferior fixo (bottom nav) — mais fácil de alcançar e reconhecer
       no celular do que abas horizontais que podem ficar cortadas da tela. */
    .page-tabs {
      position: fixed; bottom: 0; left: 0; right: 0; z-index: 60;
      background: rgba(15,16,24,.94); backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px);
      border-top: 1px solid var(--border); border-bottom: none;
      padding: 6px 4px calc(6px + env(safe-area-inset-bottom, 0px));
      display: flex; justify-content: space-around; gap: 2px; overflow-x: visible;
    }
    .page-tab {
      flex: 1 1 0; min-width: 0; display: flex; align-items: center; justify-content: center;
      padding: 10px 4px; font-size: 11px; line-height: 1.2; text-align: center; white-space: normal;
      border-bottom: none; border-radius: var(--r-sm);
    }
    .page-tab.active { background: rgba(255,255,255,.08); border-bottom: none; }
    .page-tab.page-tab-destaque {
      margin: 0; border-radius: var(--r-sm); box-shadow: none;
      background: rgba(16,185,129,.18); color: var(--accent2);
    }
    .page-tab.page-tab-destaque.active { background: linear-gradient(135deg, var(--accent), var(--accent3-green)); color: #fff; }
    body { padding-bottom: 68px; }
  }
  .hist-header { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; padding: 20px 24px 0; }
  .hist-header-info { display: flex; gap: 28px; flex-wrap: wrap; }
  .hist-header-info .label { display: block; color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .5px; }
  .hist-header-info b { font-size: 18px; color: var(--accent2); }
  .hist-controles { margin: 20px 24px 0; display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; align-items: end; }
  @media (max-width: 900px) { .hist-controles { grid-template-columns: 1fr; } }
  .hist-controle-grupo label { display: block; font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: .5px; margin-bottom: 6px; }
  .hist-ano { border-bottom: 1px solid var(--border); }
  .hist-ano:last-child { border-bottom: none; }
  .hist-ano-header, .hist-mes-header { display: flex; align-items: center; gap: 10px; padding: 12px 8px; cursor: pointer; user-select: none; }
  .hist-ano-header:hover, .hist-mes-header:hover { background: #1e2130; border-radius: 8px; }
  .hist-arrow { display: inline-block; width: 14px; color: var(--muted); transition: transform .2s; flex-shrink: 0; }
  .hist-arrow.open { transform: rotate(90deg); }
  .hist-ano-header .hist-titulo { font-size: 15px; font-weight: 700; color: var(--text); }
  .hist-mes-header .hist-titulo { font-size: 13px; font-weight: 600; color: #cbd5e1; }
  .hist-contador { color: var(--muted); font-size: 12px; margin-left: auto; }
  .hist-meses, .hist-sorteios { max-height: 0; overflow: hidden; transition: max-height .28s ease; }
  .hist-meses { padding-left: 14px; }
  .hist-mes { border-top: 1px solid #1e2130; }
  .hist-sorteios { padding-left: 20px; }
  .hist-sorteio-row { display: flex; align-items: center; gap: 10px; padding: 7px 8px; cursor: pointer; border-radius: 6px; font-size: 12px; color: var(--text); }
  .hist-sorteio-row:hover { background: #1e2130; }
  .hist-sorteio-row .hist-concurso { color: var(--muted); }
  .hist-sorteio-row.hist-match { background: rgba(16,185,129,.12); }
  .hist-sorteio-row.hist-filtrado-fora { display: none; }
  .hist-mes.hist-fora-periodo, .hist-ano.hist-fora-periodo { display: none; }
  .hist-sorteio-row.hist-highlight { animation: histFlash 1.6s ease; }
  @keyframes histFlash { 0%, 100% { background: transparent; } 30% { background: rgba(5,150,105,.35); } }
  .hist-sorteio-detail { max-height: 0; overflow: hidden; transition: max-height .25s ease; margin-left: 24px; }
  .hist-detail-inner { padding: 10px 12px 14px; }
  .hist-detail-titulo { font-size: 12px; color: var(--muted); margin-bottom: 10px; }
  .hist-badges { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
  .hist-badge { display: inline-flex; align-items: center; justify-content: center; width: 32px; height: 32px; border-radius: 50%; background: var(--bg3); border: 1px solid var(--border-2); font-family: var(--font-mono); font-size: 12px; font-weight: 600; color: var(--text); margin: 2px; }
  .hist-detail-meta { display: flex; gap: 20px; flex-wrap: wrap; font-size: 12px; color: var(--muted); }
  .hist-detail-meta b { color: var(--text); }
  /* UX: densidade e distribuição consistentes em monitores desktop */
  @media (min-width: 1025px) {
    #ultimo-resultado-destaque,
    .period-selector-wrap,
    .grid,
    .kpis {
      max-width: 1680px;
      margin-left: auto;
      margin-right: auto;
    }
    .grid { gap: 18px; padding-top: 20px; padding-bottom: 20px; }
    .kpis { gap: 12px; padding-top: 20px; }
    .numgrid-card {
      width: min(100%, 760px);
      margin-left: auto;
      margin-right: auto;
    }
  }

  /* Corrige o contêiner da grade: a coluna do grid também precisa ser limitada */
  @media (min-width: 1025px) {
    .grid:has(> .numgrid-card) {
      grid-template-columns: minmax(0, 760px) !important;
      justify-content: center;
    }
    .grid > .numgrid-card {
      width: 100%;
      max-width: 760px;
      min-width: 0;
      justify-self: center;
    }
  }

  /* Distribuição dos gráficos: evita três colunas apertadas em desktops médios */
  @media (min-width: 1025px) and (max-width: 1439px) {
    .grid-3 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (min-width: 1440px) {
    .grid-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  }
  .grid > .card,
  .grid > div { min-width: 0; }
  .card canvas { max-width: 100%; }

  /* UX mobile: navegação, filtros e cartões confortáveis ao toque */
  @media (max-width: 640px) {
    html, body { max-width: 100%; overflow-x: hidden; }
    header {
      position: relative;
      padding: 12px;
      gap: 8px;
      align-items: center;
    }
    header h1 { font-size: 16px; }
    .voltar-menu, .modo-simples-btn { min-height: 42px; padding: 9px 12px; }
    .concurso-badge {
      order: 3;
      width: 100%;
      max-width: 100%;
      white-space: normal;
      text-align: center;
      line-height: 1.35;
      margin: 2px 0 0;
    }
    #supabase-status {
      width: 100%;
      margin: 0 !important;
      justify-content: flex-start;
      gap: 8px;
    }
    #supabase-status button { min-height: 42px; }
    .period-selector-wrap {
      position: relative;
      top: auto;
      padding: 10px 12px 0;
    }
    .period-card { padding: 14px; border-radius: 14px; }
    .period-card-header { align-items: flex-start; flex-wrap: wrap; }
    .period-row { gap: 8px; }
    .period-row .tipo-label { width: 72px; font-size: 10px; }
    .period-row-scroll { min-width: 0; max-width: calc(100vw - 112px); }
    .period-btn {
      min-height: 40px;
      padding: 8px 12px;
      font-size: 12px;
    }
    .period-nivel2-opcoes { gap: 10px; }
    .page-tabs {
      padding: 0 10px;
      overflow-x: auto;
      overscroll-behavior-x: contain;
      scroll-snap-type: x proximity;
      scrollbar-width: none;
    }
    .page-tabs::-webkit-scrollbar { display: none; }
    .page-tab {
      min-height: 46px;
      padding: 11px 14px;
      scroll-snap-align: start;
    }
    .grid { gap: 12px; padding: 12px; }
    .grid > .card, .grid > div { min-width: 0; }
    .card { padding: 14px; border-radius: 12px; }
    .card h2 { font-size: 12px; line-height: 1.4; margin-bottom: 12px; }
    .kpis { gap: 10px; padding: 12px; }
    .kpi { min-width: 0; }
    canvas { max-width: 100%; max-height: 240px; }
    .btn-primary, .btn-secondary { min-height: 44px; padding: 0 14px; }
    input, select, textarea { max-width: 100%; }
    table { min-width: 560px; }
    .table-wrap, .table-container, .historico-table-wrap {
      max-width: 100%;
      overflow-x: auto;
      -webkit-overflow-scrolling: touch;
    }
  }

</style>
</head>
<body>
<header>
  <h1>💰 Mega-Sena BI</h1>
  <div class="concurso-badge"><span class="dot"></span><b>{subtitulo}</b></div>
  <a class="voltar-menu" href="index.html">← Menu</a>
  <button id="modo-simples-btn" class="modo-simples-btn" type="button" aria-pressed="false" title="Aumenta o tamanho do texto e o contraste em todas as telas">🔍 Modo simples</button>
  <div id="supabase-status" style="display:none;"></div>
</header>

<section id="ultimo-resultado-destaque" aria-label="Último resultado" style="margin:18px 24px 22px;padding:20px 22px;border:1px solid var(--border);border-radius:16px;background:linear-gradient(135deg,var(--bg2),var(--bg3));">
  <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:14px;">
    <div><div style="font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);font-weight:700;">Resultado mais recente</div><h2 id="ultimo-resultado-titulo" style="font-size:20px;margin:4px 0 0;">Carregando resultado...</h2></div>
    <span id="ultimo-resultado-data" style="font-size:13px;color:var(--muted);"></span>
  </div>
  <div id="ultimo-resultado-rodadas" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px;"></div>
  <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-top:14px;">
    <span id="ultimo-resultado-resumo" style="font-size:12px;color:var(--muted);">Resultado carregado a partir dos dados do dashboard</span>
    <button type="button" class="btn-secondary" onclick="document.getElementById('page-tab-historico')?.click()">Ver histórico completo →</button>
  </div>
</section>

<div class="period-selector-wrap">
  <div class="period-card">
    <div class="period-card-header">
      <span class="period-card-title">Período de análise</span>
      <button type="button" class="period-btn active" id="period-todos-btn" data-periodo="__todos__">Todos os dados</button>
    </div>
    <div id="period-selector"></div>
  </div>
</div>
<div class="periodo-banner" id="periodo-banner" style="display:none;"></div>
<div class="periodo-banner update-banner" id="update-banner" style="display:none;"></div>
<div class="gh-feedback" id="gh-feedback" style="display:none;"></div>

<div class="gh-modal-overlay" id="gh-modal-overlay" style="display:none;">
  <div class="gh-modal">
    <h3>🔑 Configure seu GitHub Token</h3>
    <p>Para atualizar direto daqui, você precisa de um token do GitHub com permissão "workflow".</p>
    <div class="gh-modal-steps">
      <strong>Como criar:</strong>
      <ol>
        <li>Acesse github.com/settings/tokens</li>
        <li>"Generate new token (classic)"</li>
        <li>Marque apenas a permissão: workflow</li>
        <li>Clique em Generate e copie o código</li>
      </ol>
    </div>
    <label for="gh-token-input">Cole seu token aqui:</label>
    <div class="gh-token-input-wrap">
      <input type="password" id="gh-token-input" placeholder="ghp_..." autocomplete="off"/>
      <button type="button" id="gh-token-toggle">👁</button>
    </div>
    <div class="gh-modal-aviso">⚠️ Salvo apenas no seu navegador (localStorage). Nunca enviado para nenhum servidor nosso — só direto para a API do GitHub. Esse token é compartilhado com o dashboard da Lotofácil (mesmo repositório).</div>
    <div class="gh-modal-erro" id="gh-modal-erro" style="display:none;"></div>
    <div class="gh-modal-acoes">
      <button type="button" id="gh-modal-remover" style="display:none;">Remover token</button>
      <button type="button" id="gh-modal-cancelar">Cancelar</button>
      <button type="button" id="gh-modal-salvar">Salvar e atualizar</button>
    </div>
  </div>
</div>

<div class="page-tabs" role="tablist" aria-label="Navegação do dashboard">
  <button class="page-tab page-tab-destaque active" id="page-tab-simulador" role="tab" aria-selected="true" aria-controls="page-simulador" tabindex="0">🎯 Simulador</button>
  <button class="page-tab" id="page-tab-geral" role="tab" aria-selected="false" aria-controls="page-geral" tabindex="-1">Análises</button>
  <button class="page-tab" id="page-tab-blocos" role="tab" aria-selected="false" aria-controls="page-blocos" tabindex="-1">Blocos</button>
  <button class="page-tab" id="page-tab-historico" role="tab" aria-selected="false" aria-controls="page-historico" tabindex="-1">Histórico</button>
</div>

<div id="page-geral" class="page-content" style="display:none;">
<div class="analise-filtros" id="analise-filtros" style="display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:0 0 18px;padding:14px 16px;border:1px solid var(--border);border-radius:12px;background:var(--bg2);">
  <div style="flex:1 1 220px;min-width:180px;">
    <strong style="display:block;font-size:14px;">Explore as análises por objetivo</strong>
    <span style="font-size:12px;color:var(--muted);">Comece pelos indicadores principais ou abra as investigações e ferramentas.</span>
  </div>
  <div style="display:flex;flex-wrap:wrap;gap:6px;" role="group" aria-label="Filtrar análises">
    <button type="button" class="analise-filtro-btn active" style="border:1px solid var(--border);border-radius:999px;padding:8px 12px;background:transparent;color:var(--text);cursor:pointer;font-size:12px;" data-analise-filtro="essenciais" aria-pressed="true">Essenciais</button>
    <button type="button" class="analise-filtro-btn" style="border:1px solid var(--border);border-radius:999px;padding:8px 12px;background:transparent;color:var(--text);cursor:pointer;font-size:12px;" data-analise-filtro="avancadas" aria-pressed="false">Investigações</button>
    <button type="button" class="analise-filtro-btn" style="border:1px solid var(--border);border-radius:999px;padding:8px 12px;background:transparent;color:var(--text);cursor:pointer;font-size:12px;" data-analise-filtro="ferramentas" aria-pressed="false">Ferramentas</button>
    <button type="button" class="analise-filtro-btn" style="border:1px solid var(--border);border-radius:999px;padding:8px 12px;background:transparent;color:var(--text);cursor:pointer;font-size:12px;" data-analise-filtro="todas" aria-pressed="false">Ver tudo</button>
  </div>
</div>
<!-- Grade interativa 6×10 — substitui o mapa de calor estático; clique filtra os gráficos abaixo -->
<div class="grid" style="grid-template-columns: 1fr;">
  <div class="card numgrid-card">
    <h2>🎯 Grade interativa — clique nas dezenas para filtrar os gráficos</h2>
    <div class="numgrid" id="numgrid"></div>
    <div class="numgrid-footer">
      <span class="numgrid-hint" id="numgrid-hint">Clique em uma ou mais dezenas para filtrar todos os gráficos abaixo pela combinação escolhida.</span>
      <button type="button" class="btn-secondary" id="numgrid-limpar" style="display:none;">Limpar seleção</button>
    </div>
  </div>
</div>
<div class="kpis">
  <div class="kpi"><span class="kpi-icon">📊</span><div class="label">Sorteios analisados</div><div class="value" id="kpi-total">—</div></div>
  <div class="kpi"><span class="kpi-icon">🔥</span><div class="label">Número mais frequente</div><div class="value" id="kpi-top1">—</div><div class="sub" id="kpi-top1-sub"></div></div>
  <div class="kpi"><span class="kpi-icon">❄️</span><div class="label">Número menos frequente</div><div class="value" id="kpi-bot1">—</div><div class="sub" id="kpi-bot1-sub"></div></div>
  <div class="kpi"><span class="kpi-icon">⚖️</span><div class="label">Média pares/sorteio</div><div class="value" id="kpi-pares">—</div></div>
  <div class="kpi"><span class="kpi-icon">➕</span><div class="label">Soma média das 6 dez.</div><div class="value" id="kpi-soma">—</div></div>
  <div class="kpi"><span class="kpi-icon">🔗</span><div class="label">Maior sequência vista</div><div class="value" id="kpi-seq">—</div><div class="sub">números consecutivos</div></div>
  <div class="kpi"><span class="kpi-icon">🔁</span><div class="label">Repetições do concurso anterior</div><div class="value" id="kpi-repeticao">—</div><div class="sub" id="kpi-repeticao-sub"></div></div>
</div>

<!-- Resumo financeiro do período selecionado -->
<div class="grid" style="grid-template-columns: 1fr;">
  <div class="card">
    <h2>💰 Resumo financeiro (prêmios da faixa 1 — sena, 6 acertos)</h2>
    <div class="fin-grid" id="financeiro-resumo"></div>
  </div>
</div>

<!-- Frequência + Atraso + Pares/Ímpares -->
<div class="grid grid-3">
  <div class="card">
    <h2>📊 Frequência por dezena</h2>
    <canvas id="chartFreq"></canvas>
    <div class="chart-caption" id="cap-freq"></div>
  </div>
  <div class="card">
    <h2>⏱️ Atraso atual — sorteios sem aparecer</h2>
    <canvas id="chartAtraso"></canvas>
  </div>
  <div class="card">
    <h2>⚖️ Pares vs. Ímpares</h2>
    <canvas id="chartPI"></canvas>
    <div style="margin-top:14px; display:flex; gap:24px; justify-content:center; font-size:13px;">
      <span><span style="color:#059669">■</span> Pares: <b id="pct-pares">—</b></span>
      <span><span style="color:#34d399">■</span> Ímpares: <b id="pct-impares">—</b></span>
    </div>
    <div class="chart-caption" id="cap-pi"></div>
  </div>
</div>

<!-- Distribuição por faixa + Soma -->
<div class="grid grid-2">
  <div class="card">
    <h2>📈 Distribuição por faixa (média por sorteio)</h2>
    <canvas id="chartFaixas"></canvas>
    <div class="chart-caption" id="cap-faixas"></div>
  </div>
  <div class="card">
    <h2>➕ Distribuição da soma das 6 dezenas</h2>
    <canvas id="chartSoma"></canvas>
  </div>
</div>


<!-- Auditoria estatística Mega-Sena: métricas observadas versus modelo aleatório -->
<section class="grid" style="grid-template-columns:1fr; margin-top:22px;">
  <div class="card">
    <h2>🧪 Auditoria estatística do histórico</h2>
    <p style="color:var(--muted);margin:6px 0 16px;">Comparação descritiva dos concursos com as probabilidades teóricas de um sorteio justo. Frequência passada não aumenta a chance futura de uma dezena.</p>
    <div class="grid grid-3" style="margin-bottom:18px;">
      <div class="card"><h3>Repetição entre concursos</h3><div id="audit-repeat"></div></div>
      <div class="card"><h3>Paridade</h3><div id="audit-parity"></div></div>
      <div class="card"><h3>Soma das dezenas</h3><div id="audit-sum"></div></div>
    </div>
    <div class="grid grid-2">
      <div><h3 style="margin-bottom:8px;">Frequência das dezenas: observado × esperado</h3><div id="audit-frequency" style="max-height:420px;overflow:auto;"></div></div>
      <div><h3 style="margin-bottom:8px;">Pares: ocorrências × expectativa</h3><p style="color:var(--muted);font-size:12px;margin-bottom:8px;">Cada par específico tem expectativa igual no modelo aleatório. O ranking é histórico, não preditivo.</p><div id="audit-pairs" style="max-height:420px;overflow:auto;"></div></div>
    </div>
    <div style="margin-top:18px;"><h3>Sequências consecutivas no mesmo concurso</h3><div id="audit-runs"></div></div>
    <p style="font-size:11px;color:var(--muted);margin-top:14px;">Modelo de referência: 6 dezenas distintas escolhidas uniformemente entre 01 e 60. As expectativas são matemáticas, não previsões. Diferenças históricas podem ocorrer naturalmente por flutuação amostral.</p>
  </div>
</section>

<!-- Sequências consecutivas -->
<div class="grid" style="grid-template-columns: 1fr;">
  <div class="card">
    <h2>🔗 Sequências de números consecutivos (tamanho 2, 3 e 4)</h2>
    <div class="tabs" id="seq-tabs"></div>
    <div id="seq-contents"></div>
  </div>
</div>

<!-- Co-ocorrência + Anti-correlação + Tendência -->
<div class="grid grid-3">
  <div class="card">
    <h2>🤝 Top 20 pares que mais saíram juntos</h2>
    <div id="cooc-list" style="overflow-y:auto; max-height:300px;"></div>
  </div>
  <div class="card">
    <h2>📉 Top 15 pares menos recorrentes (contagem bruta)</h2>
    <p style="color:var(--muted);font-size:11px;margin-bottom:8px;">Contagem bruta, sem ajuste estatístico. Pares raros não são menos prováveis no próximo sorteio.</p><div id="anticorr-list" style="overflow-y:auto; max-height:300px;"></div>
  </div>
  <div class="card">
    <h2>📉 Tendência — últimos 30 vs. total (% de aparição)</h2>
    <canvas id="chartTend"></canvas>
  </div>
</div>

<!-- Ciclo médio + Repetição do concurso anterior -->
<div class="grid grid-2">
  <div class="card">
    <h2>🔄 Ciclo médio por dezena (curto → longo)</h2>
    <div id="ciclo-list" style="overflow-y:auto; max-height:340px;"></div>
  </div>
  <div class="card">
    <h2>🔁 Repetição do concurso anterior</h2>
    <canvas id="chartRepeticao"></canvas>
    <div class="mini-stats">
      <div>Média<b id="rep-media">—</b></div>
      <div>Mínimo<b id="rep-min">—</b></div>
      <div>Máximo<b id="rep-max">—</b></div>
    </div>
  </div>
</div>

<!-- Números quentes e frios -->
<div class="grid" style="grid-template-columns: 1fr;">
  <div class="card">
    <h2>🌡️ Números quentes e frios</h2>
    <div class="window-btns" id="hotcold-btns">
      <button class="tab" data-janela="15">Últimos 15</button>
      <button class="tab active" data-janela="30">Últimos 30</button>
      <button class="tab" data-janela="50">Últimos 50</button>
    </div>
    <div class="hotcold-legend">
      <span>🔥 Quente: ≥20% acima da média do período</span>
      <span>❄️ Frio: ≥20% abaixo da média do período</span>
      <span>~ Normal: dentro da faixa</span>
    </div>
    <div class="hotcold-grid" id="hotcold-grid"></div>
  </div>
</div>

<!-- Simulador de aposta -->
<div class="grid" style="grid-template-columns: 1fr;">
  <div class="card" id="megasim-card">
    <h2>🎰 Simulador de aposta — Mega-Sena</h2>
    <p style="color:var(--muted); font-size:12px; margin-bottom:14px;">
      Informe 6 dezenas (01 a 60), separadas por espaço, vírgula, ponto, traço ou ponto-e-vírgula.
      Simula contra o período de análise ativo no momento.
    </p>

    <label for="megasim-input" style="display:block; font-size:12px; color:var(--muted); margin-bottom:6px;">Suas dezenas:</label>
    <input type="text" id="megasim-input" placeholder="ex: 05 17 23 38 42 59" style="width:100%; max-width:420px; background:var(--bg3); border:1px solid var(--border); border-radius:8px; padding:10px 12px; color:var(--text); font-size:14px; margin-bottom:14px;"/>

    <div class="sim-qtd-selector" id="megasim-qtd-selector">
      <span class="sim-qtd-label">Simular</span>
      <label><input type="radio" name="megasim-qtd" value="1" checked> 1 jogo</label>
      <label><input type="radio" name="megasim-qtd" value="5"> 5 jogos</label>
      <label><input type="radio" name="megasim-qtd" value="10"> 10 jogos</label>
      <label><input type="radio" name="megasim-qtd" value="20"> 20 jogos</label>
    </div>

    <div class="sim-acoes">
      <button id="megasim-btn" type="button">SIMULAR</button>
    </div>

    <div class="sim-error" id="megasim-error" style="display:none;"></div>
    <div id="megasim-result"></div>
  </div>
</div>

<!-- Meus jogos — validador financeiro -->
<div class="grid" style="grid-template-columns: 1fr;">
  <div class="card" id="jogos-card">
    <h2>💰 Meus jogos — validador financeiro</h2>
    <div id="jogos-resumo"></div>
    <div id="jogos-tabela-wrap" style="overflow-x:auto; margin-top:16px;"></div>
  </div>
</div>

<!-- Sorteios repetidos — curiosidade estatística, sempre histórico completo -->
<div class="grid" style="grid-template-columns: 1fr;">
  <div class="card" id="repeticoes-card">
    <h2>🔄 Sorteios repetidos</h2>
    <div id="repeticoes-conteudo"></div>
  </div>
</div>

</div><!-- /page-geral -->

<div id="page-blocos" class="page-content" style="display:none;">
<div class="kpis">
  <div class="kpi"><span class="kpi-icon">🏆</span><div class="label">Bloco A (01-10) — campeão</div><div class="value" id="kpi-bloco-a">—</div><div class="sub" id="kpi-bloco-a-sub"></div></div>
  <div class="kpi"><span class="kpi-icon">🏆</span><div class="label">Bloco B (11-20) — campeão</div><div class="value" id="kpi-bloco-b">—</div><div class="sub" id="kpi-bloco-b-sub"></div></div>
  <div class="kpi"><span class="kpi-icon">🏆</span><div class="label">Bloco C (21-30) — campeão</div><div class="value" id="kpi-bloco-c">—</div><div class="sub" id="kpi-bloco-c-sub"></div></div>
  <div class="kpi"><span class="kpi-icon">🏆</span><div class="label">Bloco D (31-40) — campeão</div><div class="value" id="kpi-bloco-d">—</div><div class="sub" id="kpi-bloco-d-sub"></div></div>
  <div class="kpi"><span class="kpi-icon">🏆</span><div class="label">Bloco E (41-50) — campeão</div><div class="value" id="kpi-bloco-e">—</div><div class="sub" id="kpi-bloco-e-sub"></div></div>
  <div class="kpi"><span class="kpi-icon">🏆</span><div class="label">Bloco F (51-60) — campeão</div><div class="value" id="kpi-bloco-f">—</div><div class="sub" id="kpi-bloco-f-sub"></div></div>
</div>

<!-- 1. Ranking de frequência individual por número, dentro de cada bloco -->
<div class="grid" style="grid-template-columns: 1fr;">
  <div class="card">
    <h2>🏅 Ranking de frequência por bloco (01-10, 11-20, ..., 51-60)</h2>
    <div class="blocos-grid" id="blocos-ranking-grid"></div>
  </div>
</div>

<!-- 2. Tabela comparativa campeão/lanterna -->
<div class="grid" style="grid-template-columns: 1fr;">
  <div class="card">
    <h2>📋 Comparativo dos 6 blocos — campeão e lanterna</h2>
    <div id="blocos-campeoes" style="overflow-x:auto;"></div>
  </div>
</div>

<!-- 3. Combinações de distribuição mais frequentes + co-ocorrência entre blocos -->
<div class="grid grid-2">
  <div class="card">
    <h2>🔢 Combinações de distribuição mais frequentes (A-B-C-D-E-F)</h2>
    <div id="blocos-combinacoes" style="overflow-x:auto;"></div>
  </div>
  <div class="card">
    <h2>🔗 Co-ocorrência entre blocos (≥2 dezenas no mesmo sorteio)</h2>
    <div class="grade-wrap" id="blocos-coocorrencia" style="grid-template-columns: 40px repeat(6, 1fr);"></div>
  </div>
</div>

<!-- 4. Blocos por período (histórico completo em "Todos", condensado ao
     período ativo quando há filtro, oculto quando o filtro é 1 mês só) -->
<div class="grid" style="grid-template-columns: 1fr;" id="blocos-mensal-wrap">
  <div class="card">
    <h2 id="blocos-heatmap-titulo">🗓️ Média por mês — histórico completo</h2>
    <div id="blocos-heatmap-periodo" style="overflow-x:auto;"></div>
  </div>
</div>
</div><!-- /page-blocos -->

<div id="page-historico" class="page-content" style="display:none;">

<div class="hist-header">
  <div class="hist-header-info">
    <div><span class="label">Último sorteio</span><b id="hist-ultimo">—</b></div>
    <div><span class="label">Total</span><b id="hist-total">—</b></div>
  </div>
</div>

<div class="card hist-controles">
  <div class="hist-controle-grupo">
    <label for="hist-busca-concurso">Buscar concurso</label>
    <div class="sim-box" style="margin-bottom:0; display:flex; gap:10px;">
      <input type="text" id="hist-busca-concurso" placeholder="ex: 2800" style="flex:1; min-width:0; background:#0f1117; border:1px solid var(--border); border-radius:6px; padding:9px 12px; color:var(--text); font-size:13px;"/>
      <button id="hist-btn-buscar" class="btn-secondary">Ir</button>
    </div>
    <div class="sim-error" id="hist-busca-erro" style="display:none; color:var(--red); font-size:12px; margin-top:6px;"></div>
  </div>
  <div class="hist-controle-grupo">
    <label for="hist-filtro-dezena">Filtrar por dezena (01-60)</label>
    <div class="sim-box" style="margin-bottom:0; display:flex; gap:10px;">
      <input type="text" id="hist-filtro-dezena" placeholder="ex: 07" style="flex:1; min-width:0; background:#0f1117; border:1px solid var(--border); border-radius:6px; padding:9px 12px; color:var(--text); font-size:13px;"/>
      <button id="hist-btn-limpar-filtro" class="btn-secondary">Limpar</button>
    </div>
  </div>
  <div class="hist-controle-grupo">
    <label>&nbsp;</label>
    <button class="tab" id="hist-btn-expandir-tudo">Expandir tudo</button>
  </div>
</div>

<div class="grid" style="grid-template-columns: 1fr;">
  <div class="card">
    <div id="historico-arvore"></div>
  </div>
</div>

</div><!-- /page-historico -->

<div id="page-simulador" class="page-content">
<div class="grid" style="grid-template-columns: 1fr;">
  <div class="card">
    <h2>🎱 Simulador de Jogo</h2>
    <div class="sim-step-indicator">
      <span class="sim-step active" id="simball-step1-label">1. Escolha suas dezenas</span>
      <span class="sim-step" id="simball-step2-label">2. Resultado</span>
    </div>
    <div id="simball-step1">
      <p style="color:var(--muted); font-size:12px; margin-bottom:14px;">
        Clique nas dezenas para montar seu jogo (6 números de 01 a 60) e veja como ele teria se saído contra o período selecionado.
      </p>
      <div class="simball-grid" id="simball-grid"></div>
      <div class="simball-footer">
        <span class="simball-contador" id="simball-contador">0/6 selecionados</span>
        <div style="display:flex; gap:8px;">
          <button class="btn-secondary" id="simball-limpar" type="button">Limpar</button>
          <button class="btn-primary" id="simball-btn" type="button" disabled>Simular ▶</button>
        </div>
      </div>
      <div class="sim-error" id="simball-error" style="display:none;"></div>
    </div>
    <div id="simball-step2" style="display:none;">
      <button class="btn-secondary sim-step-voltar" id="simball-novo" type="button">↩ Fazer novo jogo</button>
      <div id="simball-analise"></div>
      <div id="simball-result"></div>
    </div>
  </div>
</div>
</div><!-- /page-simulador -->

<footer>Dados: API oficial Caixa Econômica Federal • {gerado_em}</footer>

<script>
// ── "Modo simples" — fonte maior e mais contraste, opcional, salvo no
// navegador (compartilhado entre os 4 dashboards do mesmo domínio). ───────
{
  const MODO_SIMPLES_KEY = 'lotoBI_modoSimples';
  const btn = document.getElementById('modo-simples-btn');
  function aplicarModoSimples(ativo) {
    document.body.classList.toggle('modo-simples', ativo);
    btn.setAttribute('aria-pressed', ativo ? 'true' : 'false');
    btn.textContent = ativo ? '🔍 Modo simples ✓' : '🔍 Modo simples';
  }
  aplicarModoSimples(localStorage.getItem(MODO_SIMPLES_KEY) === '1');
  btn.addEventListener('click', () => {
    const ativo = !document.body.classList.contains('modo-simples');
    localStorage.setItem(MODO_SIMPLES_KEY, ativo ? '1' : '0');
    aplicarModoSimples(ativo);
  });
}

// ── Glossário tocável — qualquer cabeçalho com atributo title="..." (ex:
// "Sena", "Retorno") já explica o termo ao passar o mouse, mas title não
// funciona por toque no celular. Este listener global mostra a mesma
// explicação num balão ao tocar/clicar, sem precisar mexer em cada
// tabela individualmente. ───────────────────────────────────────────────
{
  let tip = null;
  function esconderTip() { if (tip) { tip.remove(); tip = null; } }
  document.addEventListener('click', (ev) => {
    const alvo = ev.target.closest('th[title]');
    if (!alvo) { esconderTip(); return; }
    const texto = alvo.getAttribute('title');
    if (!texto) { esconderTip(); return; }
    esconderTip();
    tip = document.createElement('div');
    tip.className = 'tap-tooltip';
    tip.textContent = texto;
    document.body.appendChild(tip);
    const r = alvo.getBoundingClientRect();
    const top = Math.min(r.bottom + 6, window.innerHeight - 60);
    const left = Math.max(8, Math.min(r.left, window.innerWidth - 250));
    tip.style.top = top + 'px';
    tip.style.left = left + 'px';
    setTimeout(esconderTip, 4000);
    ev.stopPropagation();
  });
}

const DATA = {data_json};

// ── Destaque do resultado mais recente ──────────────────────────────────────
(function renderUltimoResultado() {
  const alvo = document.getElementById('ultimo-resultado-rodadas');
  if (!alvo) return;
  const sorteios = DATA.sorteios_raw || [];
  const metadados = DATA.sorteios_meta || [];
  const registros = sorteios.map((numeros, i) => ({ numeros, meta: metadados[i] || {} }))
    .filter(x => Array.isArray(x.numeros) && x.numeros.length)
    .sort((a, b) => ((a.meta.concurso || 0) - (b.meta.concurso || 0)) || ((a.meta.rodada || 0) - (b.meta.rodada || 0)));
  if (!registros.length) {
    document.getElementById('ultimo-resultado-titulo').textContent = 'Resultado indisponível';
    alvo.innerHTML = '<p style="color:var(--muted);font-size:13px;">Não há dezenas disponíveis nos dados carregados.</p>';
    return;
  }
  const ultimo = registros[registros.length - 1];
  const concurso = ultimo.meta.concurso || DATA.meta?.concurso_fim || '—';
  const data = ultimo.meta.data || DATA.meta?.fim || '';
  const titulo = document.getElementById('ultimo-resultado-titulo');
  const dataEl = document.getElementById('ultimo-resultado-data');
  const resumo = document.getElementById('ultimo-resultado-resumo');
  const modalidade = 'Mega-Sena';
  titulo.textContent = 'Concurso ' + concurso;
  dataEl.textContent = data ? 'Data: ' + data : '';
  resumo.textContent = '6 dezenas sorteadas';
  const rodadas = 'megasena_bi.py' === 'duplasena_bi.py'
    ? registros.filter(x => x.meta.concurso === ultimo.meta.concurso)
    : [ultimo];
  alvo.innerHTML = '';
  rodadas.forEach((registro, indice) => {
    const rodada = registro.meta.rodada;
    const painel = document.createElement('div');
    painel.style.cssText = 'padding:14px;border:1px solid var(--border);border-radius:12px;background:rgba(0,0,0,.12);';
    const rotulo = document.createElement('div');
    rotulo.textContent = rodada ? 'Rodada ' + rodada : 'Dezenas sorteadas';
    rotulo.style.cssText = 'font-size:12px;color:var(--muted);font-weight:700;margin-bottom:10px;';
    const bolas = document.createElement('div');
    bolas.style.cssText = 'display:flex;flex-wrap:wrap;gap:7px;';
    registro.numeros.forEach(numero => {
      const bola = document.createElement('span');
      bola.textContent = String(numero).padStart(2, '0');
      bola.style.cssText = 'display:inline-flex;align-items:center;justify-content:center;width:36px;height:36px;border-radius:50%;background:var(--accent);color:#fff;font-weight:800;font-size:13px;font-variant-numeric:tabular-nums;box-shadow:0 2px 8px rgba(0,0,0,.18);';
      bolas.appendChild(bola);
    });
    painel.append(rotulo, bolas);
    alvo.appendChild(painel);
  });
})();

const C = (id) => document.getElementById(id).getContext('2d');
const chartDefaults = {
  responsive: true,
  maintainAspectRatio: true,
  plugins: { legend: { labels: { color: '#94a3b8', font: { size: 11 } } } },
  scales: {
    x: { ticks: { color: '#64748b', font: { size: 9 } }, grid: { color: '#1e2130' } },
    y: { ticks: { color: '#64748b', font: { size: 10 } }, grid: { color: '#1e2130' } }
  }
};

const chartRegistry = {};
function criarChart(id, config) {
  if (chartRegistry[id]) chartRegistry[id].destroy();
  chartRegistry[id] = new Chart(C(id), config);
  return chartRegistry[id];
}

function animarContador(el, valorFinal, decimais) {
  decimais = decimais || 0;
  el.textContent = decimais ? (0).toFixed(decimais) : '0';
  const passos = 40;
  let passoAtual = 0;
  let concluido = false;
  function finalizar() {
    if (concluido) return;
    concluido = true;
    el.textContent = decimais ? valorFinal.toFixed(decimais) : String(Math.round(valorFinal));
  }
  function frame() {
    if (concluido) return;
    passoAtual++;
    const p = Math.min(1, passoAtual / passos);
    const eased = 1 - Math.pow(1 - p, 3);
    const atual = valorFinal * eased;
    el.textContent = decimais ? atual.toFixed(decimais) : String(Math.round(atual));
    if (passoAtual < passos) requestAnimationFrame(frame);
    else finalizar();
  }
  requestAnimationFrame(frame);
  setTimeout(finalizar, 1500);
}

// ── módulos que reagem ao seletor de período ─────────────────────────────────

function renderKpisPeriodo(bundle) {
  const freq = bundle.frequencia;
  const sorted_freq = Object.entries(freq).map(([d,c])=>({d:+d,c})).sort((a,b)=>b.c-a.c);
  animarContador(document.getElementById('kpi-total'), bundle.meta.total);
  document.getElementById('kpi-top1').textContent = String(sorted_freq[0].d).padStart(2,'0');
  document.getElementById('kpi-top1-sub').textContent = sorted_freq[0].c + ' vezes (' + (sorted_freq[0].c/bundle.meta.total*100).toFixed(1) + '%)';
  document.getElementById('kpi-bot1').textContent = String(sorted_freq[sorted_freq.length-1].d).padStart(2,'0');
  document.getElementById('kpi-bot1-sub').textContent = sorted_freq[sorted_freq.length-1].c + ' vezes (' + (sorted_freq[sorted_freq.length-1].c/bundle.meta.total*100).toFixed(1) + '%)';
  const avgPares = bundle.pares_impares.reduce((a,b)=>a+b.pares,0)/bundle.pares_impares.length;
  animarContador(document.getElementById('kpi-pares'), avgPares, 1);
  animarContador(document.getElementById('kpi-soma'), bundle.somas.reduce((a,b)=>a+b,0)/bundle.somas.length, 0);
  const tamanhos = Object.keys(bundle.seq_dist_tamanho).map(Number);
  const maxSeq = tamanhos.length ? Math.max(...tamanhos) : 0;
  animarContador(document.getElementById('kpi-seq'), maxSeq, 0);
  const pctPares = (avgPares/6*100).toFixed(1);
  document.getElementById('pct-pares').textContent = pctPares + '%';
  document.getElementById('pct-impares').textContent = (100-pctPares).toFixed(1) + '%';
}

// grade interativa 6×10 — clique filtra os gráficos abaixo (mesma mecânica da
// Lotofácil, só que sobre 60 números em vez de 25)
let numerosSelecionados = new Set();
let hotcoldJanelaAtual = 30;

// "Meus jogos" — validador financeiro; constantes declaradas aqui (antes do
// bootstrapping da página) pra evitar TDZ, já que renderSeletorCascata()
// chama aplicarPeriodo() -> renderPeriodoCompleto() -> renderJogosSection()
// logo no carregamento do script.
const IDS_MEUS_JOGOS = { resumo: 'jogos-resumo', tabelaWrap: 'jogos-tabela-wrap', prefix: 'jogo' };
const ESTADO_ORDENACAO_JOGOS = {}; // por prefix: { coluna, direcao }
// espelham PREMIOS_MEGA/CUSTO_JOGO_MEGA do Python — usados por
// calcJogosFinanceiroJS quando o financeiro de "Meus jogos" precisa ser
// recalculado no cliente (filtro multi-ano da Melhoria 2)
const PREMIOS_REF_JS = { 4: 1106.60, 5: 55434.22 };
const CAMPO_VALOR_FAIXA_MEGA_JS = { 4: 'valor_quadra', 5: 'valor_quina' };
const CUSTO_JOGO_JS = 5.00;
const COLUNAS_JOGOS = [
  { key: 'resultado', label: 'Resultado', ordenavel: false },
  { key: 'idx', label: '#', ordenavel: false },
  { key: 'nome', label: 'Jogo', ordenavel: true },
  { key: 'dezenas', label: 'Dezenas', ordenavel: false },
  { key: 'p6', label: 'Sena', ordenavel: true },
  { key: 'p5', label: 'Quina', ordenavel: true },
  { key: 'p4', label: 'Quadra', ordenavel: true },
  { key: 'total_premiado', label: 'Total≥4', ordenavel: true },
  { key: 'pct_premiado', label: '% Premiado', ordenavel: true },
  { key: 'gasto', label: 'Gasto', ordenavel: true },
  { key: 'ganho', label: 'Ganho', ordenavel: true },
  { key: 'saldo', label: 'Saldo', ordenavel: true },
  { key: 'roi', label: 'Retorno', ordenavel: true },
  { key: 'melhor', label: 'Melhor resultado', ordenavel: false },
];

// ── paleta de calor percentil (8 tons, cinza → verde → dourado) — usada pela
// grade interativa de números e por qualquer outro heatmap por frequência do
// dashboard, para evitar a interpolação linear RGB antiga (muito saturada) ──
const HEAT_STOPS = [
  { bg: '#1a1a24', fg: '#404058' },
  { bg: '#132a22', fg: '#10b981' },
  { bg: '#153a2c', fg: '#34d399' },
  { bg: '#1a4a36', fg: '#5eead4' },
  { bg: '#215a40', fg: '#86efac' },
  { bg: '#2c6e4a', fg: '#bbf7d0' },
  { bg: '#c4973a', fg: '#fff8e8' },
  { bg: '#d4a830', fg: '#fff9e0' },
];
function stopFor(p) {
  if (p >= 0.90) return HEAT_STOPS[7];
  if (p >= 0.70) return HEAT_STOPS[6];
  if (p >= 0.55) return HEAT_STOPS[5];
  if (p >= 0.40) return HEAT_STOPS[4];
  if (p >= 0.25) return HEAT_STOPS[3];
  if (p >= 0.10) return HEAT_STOPS[2];
  if (p > 0)     return HEAT_STOPS[1];
  return HEAT_STOPS[0];
}
// calcula o rank percentil (0-1) de cada valor de um objeto/array de contagens
function rankPercentis(valoresPorChave) {
  const entradas = Object.entries(valoresPorChave).map(([k, c]) => ({ k, c }));
  const ordenado = [...entradas].sort((a, b) => a.c - b.c);
  return new Map(ordenado.map((e, i) => [e.k, ordenado.length > 1 ? i / (ordenado.length - 1) : 0]));
}

function renderNumGrid(bundle) {
  const grid = document.getElementById('numgrid');
  grid.innerHTML = '';
  const freq = bundle.frequencia;
  const entradas = Object.entries(freq).map(([d, c]) => ({ d: +d, c }));
  const ordenado = [...entradas].sort((a, b) => a.c - b.c);
  const rank = new Map(ordenado.map((e, i) => [e.d, i / Math.max(1, ordenado.length - 1)]));
  for (let d = 1; d <= 60; d++) {
    const cnt = freq[d] || 0;
    const p = rank.get(d) ?? 0;
    const { bg, fg } = stopFor(p);
    const cell = document.createElement('div');
    cell.className = 'numgrid-cell' + (numerosSelecionados.has(d) ? ' selecionada' : '');
    cell.dataset.num = String(d);
    cell.style.background = bg;
    cell.style.color = fg;
    cell.textContent = String(d).padStart(2, '0');
    const pct = bundle.meta.total ? (cnt/bundle.meta.total*100).toFixed(1) : '0.0';
    cell.title = `Dezena ${String(d).padStart(2,'0')}: ${cnt} vezes (${pct}%)`;
    grid.appendChild(cell);
  }
}

function renderPI(bundle) {
  const total_p = bundle.pares_impares.reduce((a,b)=>a+b.pares,0);
  const total_i = bundle.pares_impares.reduce((a,b)=>a+b.impares,0);
  criarChart('chartPI', {
    type: 'doughnut',
    data: {
      labels: ['Pares','Ímpares'],
      datasets: [{ data: [total_p, total_i], backgroundColor: ['#059669','#34d399'], borderWidth: 0 }]
    },
    options: { responsive: true, maintainAspectRatio: true, plugins: { legend: { labels: { color: '#94a3b8' } } }, cutout: '65%' }
  });
  const totalGeral = total_p + total_i;
  const capEl = document.getElementById('cap-pi');
  if (capEl && totalGeral) {
    const pctP = (total_p / totalGeral * 100).toFixed(1);
    const pctI = (total_i / totalGeral * 100).toFixed(1);
    capEl.innerHTML = `Nos sorteios analisados, <b>${pctP}%</b> das dezenas sorteadas foram pares e <b>${pctI}%</b> foram ímpares — próximo do equilíbrio esperado (50/50).`;
  }
}

function renderChartFreq(bundle) {
  const sorted_freq = Object.entries(bundle.frequencia).map(([d,c])=>({d:+d,c})).sort((a,b)=>b.c-a.c);
  const labels = sorted_freq.map(x => String(x.d).padStart(2,'0'));
  const values = sorted_freq.map(x => x.c);
  const colors = values.map((_,i) => i < 10 ? '#059669' : i > 49 ? '#ef4444' : '#334155');
  criarChart('chartFreq', {
    type: 'bar',
    data: { labels, datasets: [{ label: 'Vezes sorteada', data: values, backgroundColor: colors, borderRadius: 4 }] },
    options: { ...chartDefaults, plugins: { legend: { display: false } } }
  });
  const capEl = document.getElementById('cap-freq');
  if (capEl && sorted_freq.length) {
    const top = sorted_freq[0];
    const bottom = sorted_freq[sorted_freq.length - 1];
    capEl.innerHTML = `A dezena <b>${String(top.d).padStart(2,'0')}</b> foi a mais sorteada (${top.c} vezes); a <b>${String(bottom.d).padStart(2,'0')}</b> foi a menos sorteada (${bottom.c} vezes).`;
  }
}

function renderChartAtraso(bundle) {
  const atr = Object.entries(bundle.atraso).map(([d,a])=>({d:+d,a})).sort((a,b)=>b.a-a.a);
  const colors = atr.map(x => x.a >= 20 ? '#ef4444' : x.a >= 10 ? '#f59e0b' : '#10b981');
  criarChart('chartAtraso', {
    type: 'bar',
    data: {
      labels: atr.map(x => String(x.d).padStart(2,'0')),
      datasets: [{ label: 'Sorteios de atraso', data: atr.map(x=>x.a), backgroundColor: colors, borderRadius: 4 }]
    },
    options: { ...chartDefaults, plugins: { legend: { display: false } } }
  });
}

function renderChartFaixas(bundle) {
  const n = bundle.faixas.length;
  const media = { baixo: 0, medio: 0, alto: 0 };
  bundle.faixas.forEach(f => { media.baixo += f.baixo; media.medio += f.medio; media.alto += f.alto; });
  const mediaBaixo = media.baixo / n, mediaMedio = media.medio / n, mediaAlto = media.alto / n;
  criarChart('chartFaixas', {
    type: 'bar',
    data: {
      labels: ['Baixo (01-20)', 'Médio (21-40)', 'Alto (41-60)'],
      datasets: [{ label: 'Média de dezenas por sorteio', data: [mediaBaixo, mediaMedio, mediaAlto].map(v=>+v.toFixed(2)), backgroundColor: ['#34d399','#059669','#047857'], borderRadius: 4 }]
    },
    options: { ...chartDefaults, plugins: { legend: { display: false } } }
  });
  const capEl = document.getElementById('cap-faixas');
  if (capEl) {
    capEl.innerHTML = `Em média, cada sorteio tem <b>${mediaBaixo.toFixed(1)}</b> dezenas baixas (01-20), <b>${mediaMedio.toFixed(1)}</b> médias (21-40) e <b>${mediaAlto.toFixed(1)}</b> altas (41-60).`;
  }
}

function renderChartSoma(bundle) {
  const somas = bundle.somas;
  const min = Math.min(...somas), max = Math.max(...somas);
  const nBuckets = 12;
  const tamanho = Math.max(1, Math.ceil((max - min + 1) / nBuckets));
  const buckets = {};
  somas.forEach(s => {
    const b = min + Math.floor((s - min) / tamanho) * tamanho;
    buckets[b] = (buckets[b] || 0) + 1;
  });
  const labels = Object.keys(buckets).map(Number).sort((a,b)=>a-b);
  criarChart('chartSoma', {
    type: 'bar',
    data: {
      labels: labels.map(b => `${b}-${b+tamanho-1}`),
      datasets: [{ label: 'Sorteios', data: labels.map(b => buckets[b]), backgroundColor: '#059669', borderRadius: 4 }]
    },
    options: { ...chartDefaults, plugins: { legend: { display: false } } }
  });
}

function renderSeqTabs(bundle) {
  const tabsEl = document.getElementById('seq-tabs');
  const contentsEl = document.getElementById('seq-contents');
  tabsEl.innerHTML = '';
  contentsEl.innerHTML = '';
  const tops = bundle.seq_top_por_tamanho;
  const tamanhos = Object.keys(tops).map(Number).sort((a,b)=>a-b);

  tamanhos.forEach((tam, idx) => {
    const tab = document.createElement('button');
    tab.className = 'tab' + (idx === 0 ? ' active' : '');
    tab.textContent = tam + ' números';
    tab.dataset.tam = tam;
    tab.addEventListener('click', () => {
      tabsEl.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
      contentsEl.querySelectorAll('.tab-content').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      document.getElementById('seq-' + tam).classList.add('active');
    });
    tabsEl.appendChild(tab);

    const div = document.createElement('div');
    div.className = 'tab-content' + (idx === 0 ? ' active' : '');
    div.id = 'seq-' + tam;

    const items = tops[tam] || [];
    if (!items.length) {
      div.innerHTML = '<p style="color:var(--muted)">Nenhuma sequência deste tamanho encontrada.</p>';
    } else {
      const maxCount = items[0].count;
      items.forEach(item => {
        const row = document.createElement('div');
        row.className = 'bar-row';
        const tags = item.seq.map(n => `<span class="seq-tag">${String(n).padStart(2,'0')}</span>`).join('');
        const w = Math.round(item.count / maxCount * 100);
        row.innerHTML = `
          <div style="min-width:160px">${tags}</div>
          <div class="bar" style="width:${w}%; max-width:200px;"></div>
          <div class="val">${item.count}×</div>`;
        div.appendChild(row);
      });
    }
    contentsEl.appendChild(div);
  });
}

function renderCoocList(bundle) {
  const list = document.getElementById('cooc-list');
  list.innerHTML = '';
  const items = bundle.coocorrencia;
  if (!items.length) { list.innerHTML = '<p style="color:var(--muted)">Sem dados suficientes.</p>'; return; }
  const maxC = Math.max(...items.map(x => x[1]));
  items.forEach(([pair, cnt]) => {
    const [a, b] = pair;
    const w = Math.round(cnt / maxC * 100);
    const row = document.createElement('div');
    row.className = 'bar-row';
    row.innerHTML = `
      <div style="min-width:70px"><span class="seq-tag">${String(a).padStart(2,'0')}</span><span class="seq-tag">${String(b).padStart(2,'0')}</span></div>
      <div class="bar" style="width:${w}%; max-width:140px;"></div>
      <div class="val">${cnt}×</div>`;
    list.appendChild(row);
  });
}

function renderAntiCorr(bundle) {
  const list = document.getElementById('anticorr-list');
  list.innerHTML = '';
  const items = bundle.anticorrelacao;
  if (!items.length) { list.innerHTML = '<p style="color:var(--muted)">Sem dados suficientes neste período.</p>'; return; }
  const maxC = Math.max(...items.map(x => x[1]));
  items.forEach(([pair, cnt]) => {
    const [a, b] = pair;
    const w = Math.max(4, Math.round(cnt / maxC * 100));
    const row = document.createElement('div');
    row.className = 'bar-row';
    row.innerHTML = `
      <div style="min-width:70px"><span class="seq-tag">${String(a).padStart(2,'0')}</span><span class="seq-tag">${String(b).padStart(2,'0')}</span></div>
      <div class="bar" style="width:${w}%; max-width:140px; background:#06b6d4;"></div>
      <div class="val">${cnt}×</div>`;
    list.appendChild(row);
  });
}

function renderChartTend(bundle) {
  const dados = bundle.tendencia.slice().sort((a,b) => b.delta - a.delta);
  const colors = dados.map(x => x.delta >= 0 ? '#10b981' : '#ef4444');
  criarChart('chartTend', {
    type: 'bar',
    data: {
      labels: dados.map(x => String(x.d).padStart(2,'0')),
      datasets: [{ label: 'Δ recente vs. total (pp)', data: dados.map(x => x.delta), backgroundColor: colors, borderRadius: 4 }]
    },
    options: { ...chartDefaults, plugins: { legend: { display: false } } }
  });
}

function renderCicloMedio(bundle) {
  const list = document.getElementById('ciclo-list');
  list.innerHTML = '';
  const atrasoMap = bundle.atraso;
  const items = Object.entries(bundle.ciclo_medio)
    .map(([d, v]) => ({ d: +d, ciclo: v.ciclo, aparicoes: v.aparicoes, atraso: atrasoMap[d] }))
    .filter(x => x.ciclo !== null)
    .sort((a, b) => a.ciclo - b.ciclo);
  if (!items.length) {
    list.innerHTML = '<p style="color:var(--muted)">Sem dados suficientes neste período (nenhuma dezena repetiu).</p>';
    return;
  }
  const maxCiclo = Math.max(...items.map(x => x.ciclo));
  const table = document.createElement('table');
  table.innerHTML = `<thead><tr><th>Dezena</th><th>Ciclo médio</th><th>Atraso atual</th><th>Status</th></tr></thead>`;
  const tbody = document.createElement('tbody');
  items.forEach(item => {
    const w = Math.round(item.ciclo / maxCiclo * 100);
    const alem = item.atraso >= item.ciclo;
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><span class="seq-tag">${String(item.d).padStart(2,'0')}</span></td>
      <td><div class="bar-row" style="margin:0"><div class="bar" style="width:${w}%; max-width:120px;"></div><div class="val">${item.ciclo}</div></div></td>
      <td>${item.atraso}</td>
      <td><span class="status-tag ${alem ? 'alem' : 'dentro'}">${alem ? 'além do normal' : 'dentro do ciclo'}</span></td>`;
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  list.appendChild(table);
}

function renderRepeticao(bundle) {
  const rep = bundle.repeticao_anterior;
  const media = rep.length ? rep.reduce((a,b)=>a+b,0) / rep.length : 0;
  document.getElementById('rep-media').textContent = media.toFixed(1);
  document.getElementById('rep-min').textContent = rep.length ? Math.min(...rep) : 0;
  document.getElementById('rep-max').textContent = rep.length ? Math.max(...rep) : 0;
  animarContador(document.getElementById('kpi-repeticao'), media, 1);
  document.getElementById('kpi-repeticao-sub').textContent = 'dezenas repetidas em média';

  const dist = new Array(7).fill(0);
  rep.forEach(v => { if (v <= 6) dist[v]++; });
  criarChart('chartRepeticao', {
    type: 'bar',
    data: {
      labels: dist.map((_,i) => String(i)),
      datasets: [{ label: 'Sorteios', data: dist, backgroundColor: '#059669', borderRadius: 4 }]
    },
    options: { ...chartDefaults, plugins: { legend: { display: false } } }
  });
}

// ── Números quentes e frios — a janela de recência (15/30/50) e a linha de
// base de comparação usam só os sorteios do bundle ativo (bundle.sorteios_raw
// já vem pronto — precomputado por período no Python ou mesclado em JS pra
// múltiplos anos selecionados). ───────────────────────────────────────────────
function renderHotCold(bundle, janela) {
  hotcoldJanelaAtual = janela;
  const grid = document.getElementById('hotcold-grid');
  grid.innerHTML = '';
  const sorteiosPeriodo = bundle.sorteios_raw || [];
  const totalPeriodo = sorteiosPeriodo.length;
  const janelaEfetiva = Math.min(janela, totalPeriodo);
  const recentes = sorteiosPeriodo.slice(-janelaEfetiva);
  const freqRec = {};
  for (let d = 1; d <= 60; d++) freqRec[d] = 0;
  recentes.forEach(s => s.forEach(d => freqRec[d]++));

  for (let d = 1; d <= 60; d++) {
    const pctTotal = totalPeriodo ? (bundle.frequencia[d] || 0) / totalPeriodo * 100 : 0;
    const pctRec = janelaEfetiva ? freqRec[d] / janelaEfetiva * 100 : 0;
    const delta = pctTotal > 0 ? (pctRec - pctTotal) / pctTotal * 100 : 0;
    let status = 'normal', emoji = '~';
    if (delta >= 20) { status = 'quente'; emoji = '🔥'; }
    else if (delta <= -20) { status = 'frio'; emoji = '❄️'; }

    const card = document.createElement('div');
    card.className = 'hotcold-card ' + status;
    card.innerHTML = `
      <div class="num">${String(d).padStart(2,'0')}</div>
      <div class="status">${emoji}</div>
      <div class="pct">${pctRec.toFixed(0)}% (Δ${delta >= 0 ? '+' : ''}${delta.toFixed(0)}%)</div>`;
    grid.appendChild(card);
  }
}
{
  const btns = document.querySelectorAll('#hotcold-btns .tab');
  btns.forEach(btn => {
    btn.addEventListener('click', () => {
      btns.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      renderHotCold(resolverBundlePeriodo(periodoAtualId), +btn.dataset.janela);
    });
  });
}

function renderBlocos(bundle) {
  const b = bundle.blocos;
  const nomes = ['A','B','C','D','E','F'];
  const faixaLabel = { A: '01 a 10', B: '11 a 20', C: '21 a 30', D: '31 a 40', E: '41 a 50', F: '51 a 60' };
  const total = bundle.meta.total;

  const grid = document.getElementById('blocos-ranking-grid');
  grid.innerHTML = '';
  const campeoes = [];

  nomes.forEach(nome => {
    const ranking = Object.entries(b.freq_individual[nome])
      .map(([num, cnt]) => ({ num: +num, cnt }))
      .sort((x, y) => y.cnt - x.cnt);

    const maxCnt = ranking[0].cnt;
    const top = ranking[0];
    const bottom = ranking[ranking.length - 1];
    campeoes.push({ nome, top, bottom });

    const letra = nome.toLowerCase();
    document.getElementById('kpi-bloco-' + letra).textContent = String(top.num).padStart(2,'0');
    document.getElementById('kpi-bloco-' + letra + '-sub').textContent =
      `${top.cnt}x (${total ? (top.cnt/total*100).toFixed(1) : '0.0'}%)`;

    const card = document.createElement('div');
    card.className = 'bloco-card';
    const titulo = document.createElement('h3');
    titulo.textContent = `Bloco ${nome} — ${faixaLabel[nome]}`;
    card.appendChild(titulo);

    ranking.forEach((item, idx) => {
      const isTop = idx === 0;
      const isBottom = idx === ranking.length - 1 && ranking.length > 1;
      const pct = total ? (item.cnt / total * 100).toFixed(1) : '0.0';
      const w = maxCnt > 0 ? Math.round(item.cnt / maxCnt * 100) : 0;
      const row = document.createElement('div');
      row.className = 'bloco-rank-row' + (isTop ? ' top' : isBottom ? ' bottom' : '');
      const medalha = isTop ? '🥇' : isBottom ? '🔻' : '';
      row.innerHTML = `
        <div class="medalha">${medalha}</div>
        <div class="bloco-num ${isTop ? 'top' : isBottom ? 'bottom' : ''}">${String(item.num).padStart(2,'0')}</div>
        <div class="bloco-bar-wrap"><div class="bloco-bar" style="width:${w}%"></div></div>
        <div class="contagem">${item.cnt} · ${pct}%</div>`;
      card.appendChild(row);
    });

    grid.appendChild(card);
  });

  {
    const el = document.getElementById('blocos-campeoes');
    el.innerHTML = '';
    const table = document.createElement('table');
    table.innerHTML = `<thead><tr><th>Bloco</th><th>Mais sorteado</th><th>Menos sorteado</th></tr></thead>`;
    const tbody = document.createElement('tbody');
    campeoes.forEach(c => {
      const pctTop = total ? (c.top.cnt/total*100).toFixed(1) : '0.0';
      const pctBottom = total ? (c.bottom.cnt/total*100).toFixed(1) : '0.0';
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td>${c.nome} (${faixaLabel[c.nome]})</td>
        <td><span class="seq-tag">${String(c.top.num).padStart(2,'0')}</span> — ${c.top.cnt}x (${pctTop}%)</td>
        <td><span class="seq-tag">${String(c.bottom.num).padStart(2,'0')}</span> — ${c.bottom.cnt}x (${pctBottom}%)</td>`;
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    el.appendChild(table);
  }

  {
    const el = document.getElementById('blocos-combinacoes');
    el.innerHTML = '';
    if (!b.combinacoes.length) {
      el.innerHTML = '<p style="color:var(--muted)">Sem dados suficientes neste período.</p>';
    } else {
      const table = document.createElement('table');
      table.innerHTML = `<thead><tr><th>#</th><th>A-B-C-D-E-F</th><th>Vezes</th><th>%</th></tr></thead>`;
      const tbody = document.createElement('tbody');
      b.combinacoes.forEach((item, i) => {
        const tr = document.createElement('tr');
        tr.innerHTML = `<td style="color:var(--muted)">${i+1}</td><td><span class="seq-tag">${item.combinacao}</span></td><td>${item.count}</td><td>${item.pct}%</td>`;
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      el.appendChild(table);
    }
  }

  {
    const wrap = document.getElementById('blocos-coocorrencia');
    wrap.innerHTML = '';
    const vals = b.coocorrencia.flat();
    const ordenado = [...vals].sort((a, b2) => a - b2);
    // posição da primeira ocorrência de v no array ordenado (busca linear é
    // suficiente aqui: no máximo 36 células no bloco 6×6)
    const percentilDoValor = (v) => ordenado.length > 1 ? ordenado.indexOf(v) / (ordenado.length - 1) : 0;
    wrap.appendChild(document.createElement('div'));
    nomes.forEach(n => {
      const h = document.createElement('div');
      h.className = 'colhead';
      h.textContent = n;
      wrap.appendChild(h);
    });
    nomes.forEach((nomeLinha, i) => {
      const h = document.createElement('div');
      h.className = 'rowhead';
      h.textContent = nomeLinha;
      wrap.appendChild(h);
      nomes.forEach((nomeCol, j) => {
        const cnt = b.coocorrencia[i][j];
        const p = percentilDoValor(cnt);
        const { bg, fg } = stopFor(p);
        const cell = document.createElement('div');
        cell.className = 'heatcell';
        cell.style.background = bg;
        cell.style.color = fg;
        cell.style.fontFamily = 'var(--font-mono)';
        cell.style.fontSize = '12px';
        cell.textContent = cnt;
        cell.title = i === j
          ? `Bloco ${nomeLinha} sozinho com ≥2 dezenas: ${cnt} vezes`
          : `Blocos ${nomeLinha} e ${nomeCol} juntos com ≥2 dezenas cada: ${cnt} vezes`;
        wrap.appendChild(cell);
      });
    });
  }
}

function renderFinanceiro(bundle) {
  const el = document.getElementById('financeiro-resumo');
  el.innerHTML = '';
  const f = bundle.financeiro;
  if (!f || !f.total_sorteios) {
    el.innerHTML = '<p style="color:var(--muted)">Sem dados financeiros neste período.</p>';
    return;
  }
  const itens = [
    { label: 'Total de prêmios pagos', valor: formatarMoeda(f.total_premios_pagos) },
    { label: 'Prêmio médio (sena)', valor: f.media_premio_faixa1 != null ? formatarMoeda(f.media_premio_faixa1) : '—' },
    {
      label: 'Maior prêmio pago',
      valor: f.maior_premio ? formatarMoeda(f.maior_premio.valor) : '—',
      sub: f.maior_premio ? `Concurso ${f.maior_premio.concurso} — ${f.maior_premio.data}` : '',
    },
    {
      label: 'Menor prêmio pago',
      valor: f.menor_premio ? formatarMoeda(f.menor_premio.valor) : '—',
      sub: f.menor_premio ? `Concurso ${f.menor_premio.concurso} — ${f.menor_premio.data}` : '',
    },
    { label: 'Sorteios acumulados', valor: f.total_acumulados, sub: `${f.pct_acumulados}% do período` },
  ];
  itens.forEach(item => {
    const div = document.createElement('div');
    div.className = 'fin-item';
    div.innerHTML = `<div class="label">${item.label}</div><div class="value">${item.valor}</div>` +
      (item.sub ? `<div class="sub">${item.sub}</div>` : '');
    el.appendChild(div);
  });
}

function formatarMoeda(v) {
  return v.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
}

function formatarPct(v) {
  return (v >= 0 ? '+' : '') + v.toFixed(1) + '%';
}

// ── Meus jogos — validador financeiro. O cálculo (ganho/gasto/saldo/ROI,
// histórico de sorteios em que pontuou, evolução do saldo) já vem pronto do
// Python em bundle.meus_jogos — aqui só ordena e desenha. ───────────────────

function valorOrdenacaoJogo(jogo, coluna) {
  switch (coluna) {
    case 'nome': return jogo.nome;
    case 'p6': return jogo.contagem[6];
    case 'p5': return jogo.contagem[5];
    case 'p4': return jogo.contagem[4];
    case 'melhor': return jogo.melhor.acertos;
    default: return jogo[coluna];
  }
}

function renderJogosResumo(jogos, ids, nSorteios) {
  const el = document.getElementById(ids.resumo);
  const nJogos = jogos.length;
  const custoPorSorteio = nSorteios ? (jogos[0].gasto / nSorteios) * nJogos : 0;
  const gastoTotal = jogos.reduce((a, j) => a + j.gasto, 0);
  const ganhoTotal = jogos.reduce((a, j) => a + j.ganho, 0);
  const saldoTotal = +(ganhoTotal - gastoTotal).toFixed(2);
  const roiTotal = gastoTotal ? (saldoTotal / gastoTotal * 100) : 0;
  const explicacao = saldoTotal >= 0
    ? 'Somando esses jogos nesse período, o total recebido em prêmios superou o total apostado.'
    : 'Somando esses jogos nesse período, o total apostado foi maior do que o total recebido em prêmios — resultado esperado na maioria dos jogos de loteria.';
  el.innerHTML = `
    <div class="jogos-resumo-titulo">${nJogos} jogo${nJogos === 1 ? '' : 's'} · ${formatarMoeda(custoPorSorteio)} por sorteio</div>
    <div class="mini-stats">
      <div>Sorteios no período<b>${nSorteios}</b></div>
      <div>Total apostado<b>${formatarMoeda(gastoTotal)}</b></div>
      <div>Total ganho<b>${formatarMoeda(ganhoTotal)}</b></div>
      <div>Saldo<b class="${saldoTotal >= 0 ? 'money-pos' : 'money-neg'}">${formatarMoeda(saldoTotal)}</b></div>
      <div>Retorno (ROI)<b class="${roiTotal >= 0 ? 'money-pos' : 'money-neg'}">${formatarPct(roiTotal)}</b></div>
    </div>
    <div class="explicacao">${explicacao}</div>`;
}

function construirDetalheJogo(container, jogo, canvasIdBase) {
  const grid = document.createElement('div');
  grid.className = 'jogos-detail-grid';

  const graficosDiv = document.createElement('div');
  graficosDiv.innerHTML = `
    <div class="jogos-detail-titulo">Distribuição de acertos</div>
    <canvas id="${canvasIdBase}-dist"></canvas>
    <div class="jogos-detail-titulo" style="margin-top:16px">Evolução do saldo acumulado</div>
    <canvas id="${canvasIdBase}-evol"></canvas>`;

  const listaDiv = document.createElement('div');
  listaDiv.style.cssText = 'max-height:280px; overflow-y:auto;';
  const tituloLista = document.createElement('div');
  tituloLista.className = 'jogos-detail-titulo';
  tituloLista.textContent = `Sorteios em que pontuou (${jogo.historico.length})`;
  listaDiv.appendChild(tituloLista);
  if (!jogo.historico.length) {
    const p = document.createElement('p');
    p.style.cssText = 'color:var(--muted); font-size:12px;';
    p.textContent = 'Nenhum sorteio com 4+ acertos neste período.';
    listaDiv.appendChild(p);
  } else {
    const table = document.createElement('table');
    table.innerHTML = '<thead><tr><th>Concurso</th><th>Data</th><th>Acertos</th><th>Prêmio</th></tr></thead>';
    const tbody = document.createElement('tbody');
    [...jogo.historico].reverse().forEach(h => {
      const tr = document.createElement('tr');
      tr.innerHTML = `<td>${h.concurso}</td><td>${h.data}</td><td>${h.acertos}</td><td>${formatarMoeda(h.premio)}</td>`;
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    listaDiv.appendChild(table);
  }

  grid.appendChild(graficosDiv);
  grid.appendChild(listaDiv);
  container.appendChild(grid);

  // canvas precisa estar no DOM com layout resolvido antes do Chart.js medir
  requestAnimationFrame(() => {
    criarChart(`${canvasIdBase}-dist`, {
      type: 'bar',
      data: {
        labels: ['4', '5', '6'],
        datasets: [{ data: [4, 5, 6].map(p => jogo.contagem[p]), backgroundColor: '#059669', borderRadius: 4 }],
      },
      options: { ...chartDefaults, plugins: { legend: { display: false } } },
    });
    criarChart(`${canvasIdBase}-evol`, {
      type: 'line',
      data: {
        labels: jogo.saldo_evolucao.map((_, i) => i + 1),
        datasets: [{
          data: jogo.saldo_evolucao, borderColor: '#34d399', backgroundColor: 'rgba(5,150,105,.15)',
          fill: true, pointRadius: 0, borderWidth: 2, tension: .15,
        }],
      },
      options: { ...chartDefaults, plugins: { legend: { display: false } } },
    });
  });
}

function renderJogosTabela(jogos, ids, nSorteios) {
  const wrap = document.getElementById(ids.tabelaWrap);
  wrap.innerHTML = '';

  const estado = ESTADO_ORDENACAO_JOGOS[ids.prefix] || { coluna: 'saldo', direcao: -1 };
  ESTADO_ORDENACAO_JOGOS[ids.prefix] = estado;

  const ordenados = [...jogos].sort((a, b) => {
    const va = valorOrdenacaoJogo(a, estado.coluna), vb = valorOrdenacaoJogo(b, estado.coluna);
    if (typeof va === 'string') return va.localeCompare(vb) * estado.direcao;
    return (va - vb) * estado.direcao;
  });

  const melhorRoi = jogos.reduce((m, j) => (j.roi > m.roi ? j : m), jogos[0]);
  const maisPremiado = jogos.reduce((m, j) => (j.total_premiado > m.total_premiado ? j : m), jogos[0]);

  const table = document.createElement('table');
  table.className = 'jogos-tabela jogos-cards-table';
  const thead = document.createElement('thead');
  const trHead = document.createElement('tr');
  COLUNAS_JOGOS.forEach(col => {
    const th = document.createElement('th');
    if (col.ordenavel) {
      th.dataset.col = col.key;
      const seta = estado.coluna === col.key ? (estado.direcao === 1 ? '▲' : '▼') : '';
      th.innerHTML = `${col.label} <span class="sort-arrow">${seta}</span>`;
      th.addEventListener('click', () => {
        if (estado.coluna === col.key) estado.direcao *= -1;
        else { estado.coluna = col.key; estado.direcao = col.key === 'nome' ? 1 : -1; }
        renderJogosTabela(jogos, ids, nSorteios);
      });
    } else {
      th.textContent = col.label;
    }
    trHead.appendChild(th);
  });
  thead.appendChild(trHead);
  table.appendChild(thead);

  const tbody = document.createElement('tbody');
  ordenados.forEach((jogo, i) => {
    const tr = document.createElement('tr');
    const comLucro = jogo.saldo >= 0;
    tr.className = 'jogos-row ' + (comLucro ? 'saldo-pos' : 'saldo-neg');
    const dezenasTxt = jogo.numeros.map(n => String(n).padStart(2, '0')).join(' ');
    const melhorTxt = jogo.melhor.concurso ? `${jogo.melhor.acertos} pts (c.${jogo.melhor.concurso})` : '—';
    let nomeTxt = jogo.nome;
    if (jogo === melhorRoi) nomeTxt += ' 🏆';
    if (jogo === maisPremiado) nomeTxt += ' 🥇';
    const badge = comLucro
      ? '<span class="resultado-badge lucro">💰 Com lucro</span>'
      : '<span class="resultado-badge prejuizo">📉 Abaixo do investido</span>';
    tr.innerHTML = `
      <td data-label="">${badge}</td>
      <td style="color:var(--muted)" data-label="#">${i + 1}</td>
      <td data-label="Jogo">${nomeTxt}</td>
      <td class="jogos-dezenas" data-label="Dezenas">${dezenasTxt}</td>
      <td data-label="Sena">${jogo.contagem[6]}</td>
      <td data-label="Quina">${jogo.contagem[5]}</td>
      <td data-label="Quadra">${jogo.contagem[4]}</td>
      <td data-label="Total≥4">${jogo.total_premiado}</td>
      <td data-label="% Premiado">${jogo.pct_premiado}%</td>
      <td data-label="Gasto">${formatarMoeda(jogo.gasto)}</td>
      <td data-label="Ganho">${formatarMoeda(jogo.ganho)}</td>
      <td class="${comLucro ? 'money-pos' : 'money-neg'}" data-label="Saldo">${formatarMoeda(jogo.saldo)}</td>
      <td class="${jogo.roi >= 0 ? 'money-pos' : 'money-neg'}" data-label="Retorno">${formatarPct(jogo.roi)}</td>
      <td data-label="Melhor resultado">${melhorTxt}</td>`;
    tbody.appendChild(tr);

    const trDetail = document.createElement('tr');
    trDetail.className = 'jogos-detail-row';
    const tdDetail = document.createElement('td');
    tdDetail.colSpan = COLUNAS_JOGOS.length;
    const inner = document.createElement('div');
    inner.className = 'jogos-detail-inner';
    tdDetail.appendChild(inner);
    trDetail.appendChild(tdDetail);
    tbody.appendChild(trDetail);

    let construido = false;
    tr.addEventListener('click', () => {
      const aberto = inner.classList.contains('aberto');
      if (!aberto && !construido) {
        construirDetalheJogo(inner, jogo, ids.prefix + '-' + i);
        construido = true;
      }
      inner.classList.toggle('aberto', !aberto);
    });
  });
  table.appendChild(tbody);
  wrap.appendChild(table);
}

function renderJogosSection(jogos, ids, nSorteios) {
  const resumoEl = document.getElementById(ids.resumo);
  const tabelaWrapEl = document.getElementById(ids.tabelaWrap);
  if (!jogos || !jogos.length) {
    resumoEl.innerHTML = '<p style="color:var(--muted)">Nenhum jogo configurado.</p>';
    tabelaWrapEl.innerHTML = '';
    return;
  }
  renderJogosResumo(jogos, ids, nSorteios);
  renderJogosTabela(jogos, ids, nSorteios);
}

function renderBannerPeriodo(periodoId, bundle) {
  const banner = document.getElementById('periodo-banner');
  if (periodoId === '__todos__') {
    banner.style.display = 'none';
    return;
  }
  const info = (DATA.periodos_disponiveis || []).find(p => p.id === periodoId);
  const label = info ? info.label : periodoId;
  const inicio = bundle.meta.inicio || '—';
  const fim = bundle.meta.fim || '—';
  banner.textContent = `⚡ Exibindo: ${label} · ${bundle.meta.total} sorteios · ${inicio}–${fim}`;
  banner.style.display = 'block';
}

function renderPeriodoCompleto(bundle) {
  renderKpisPeriodo(bundle);
  renderPI(bundle);
  renderChartFreq(bundle);
  renderChartAtraso(bundle);
  renderChartFaixas(bundle);
  renderChartSoma(bundle);
  renderSeqTabs(bundle);
  renderCoocList(bundle);
  renderAntiCorr(bundle);
  renderChartTend(bundle);
  renderCicloMedio(bundle);
  renderRepeticao(bundle);
  renderHotCold(bundle, hotcoldJanelaAtual);
  renderBlocos(bundle);
  // meus_jogos não é recalculado pra combinações de dezenas da grade
  // interativa (mesma exceção documentada pra blocos/financeiro) — usa o
  // total do período de onde os dados vieram, não o do subconjunto filtrado
  const totalParaJogos = bundle.meta.totalPeriodoBase || bundle.meta.total;
  renderJogosSection(bundle.meus_jogos, IDS_MEUS_JOGOS, totalParaJogos);
}

// ── grade interativa 6×10 — filtro client-side por combinação de dezenas ────
// (mesma arquitetura da Lotofácil: recalcula em JS os módulos period-aware
// sobre o subconjunto de sorteios que contêm TODAS as dezenas selecionadas,
// porque não dá pra pré-computar todas as combinações possíveis no servidor.
// blocos e financeiro continuam mostrando o período ativo, não o subconjunto
// filtrado — mesma exceção documentada na Lotofácil.)

function calcFrequenciaJS(sorteios) {
  const freq = {};
  for (let d = 1; d <= 60; d++) freq[d] = 0;
  sorteios.forEach(s => s.forEach(d => freq[d]++));
  return freq;
}
function calcAtrasoJS(sorteios) {
  const n = sorteios.length, ultimo = {};
  sorteios.forEach((s, i) => s.forEach(d => { ultimo[d] = i; }));
  const atraso = {};
  for (let d = 1; d <= 60; d++) atraso[d] = (d in ultimo) ? (n - 1 - ultimo[d]) : n;
  return atraso;
}
function calcParesImparesJS(sorteios) {
  return sorteios.map(s => { const p = s.filter(d => d % 2 === 0).length; return { pares: p, impares: 6 - p }; });
}
function calcFaixasJS(sorteios) {
  return sorteios.map(s => ({
    baixo: s.filter(d => d >= 1 && d <= 20).length,
    medio: s.filter(d => d >= 21 && d <= 40).length,
    alto: s.filter(d => d >= 41 && d <= 60).length,
  }));
}
function calcSomaJS(sorteios) { return sorteios.map(s => s.reduce((a, b) => a + b, 0)); }
function calcSequenciasJS(sorteios) {
  const distTamanho = {}, contadorPorTamanho = {};
  sorteios.forEach(s => {
    const ordenado = [...s].sort((a, b) => a - b);
    let atual = [ordenado[0]];
    const runs = [];
    for (let i = 1; i < ordenado.length; i++) {
      if (ordenado[i] === atual[atual.length - 1] + 1) atual.push(ordenado[i]);
      else { if (atual.length >= 2) runs.push([...atual]); atual = [ordenado[i]]; }
    }
    if (atual.length >= 2) runs.push([...atual]);
    runs.forEach(r => {
      distTamanho[r.length] = (distTamanho[r.length] || 0) + 1;
      const key = r.join(',');
      contadorPorTamanho[r.length] = contadorPorTamanho[r.length] || new Map();
      contadorPorTamanho[r.length].set(key, (contadorPorTamanho[r.length].get(key) || 0) + 1);
    });
  });
  const topPorTamanho = {};
  Object.keys(contadorPorTamanho).forEach(tam => {
    if (+tam > 4) return; // abas só mostram tamanho 2, 3 e 4
    const arr = [...contadorPorTamanho[tam].entries()].map(([k, c]) => ({ seq: k.split(',').map(Number), count: c }));
    arr.sort((a, b) => b.count - a.count);
    topPorTamanho[tam] = arr.slice(0, 10);
  });
  return { distTamanho, topPorTamanho };
}
function calcCoocorrenciaJS(sorteios, topN) {
  const cont = new Map();
  sorteios.forEach(s => {
    const ordenado = [...s].sort((a, b) => a - b);
    for (let i = 0; i < ordenado.length; i++) for (let j = i + 1; j < ordenado.length; j++) {
      const key = ordenado[i] + ',' + ordenado[j];
      cont.set(key, (cont.get(key) || 0) + 1);
    }
  });
  const arr = [...cont.entries()].map(([k, c]) => ({ pair: k.split(',').map(Number), count: c }));
  arr.sort((a, b) => b.count - a.count);
  return arr.slice(0, topN || 20).map(x => [x.pair, x.count]);
}
function calcAntiCorrelacaoJS(sorteios, bottomN) {
  const cont = new Map();
  sorteios.forEach(s => {
    const ordenado = [...s].sort((a, b) => a - b);
    for (let i = 0; i < ordenado.length; i++) for (let j = i + 1; j < ordenado.length; j++) {
      const key = ordenado[i] + ',' + ordenado[j];
      cont.set(key, (cont.get(key) || 0) + 1);
    }
  });
  const arr = [...cont.entries()].map(([k, c]) => [k.split(',').map(Number), c]);
  arr.sort((a, b) => a[1] - b[1]);
  return arr.slice(0, bottomN || 15);
}
function calcTendenciaJS(sorteios) {
  const n = sorteios.length;
  const janela = Math.max(1, Math.min(30, n));
  const freqTotal = calcFrequenciaJS(sorteios);
  const freqRecente = calcFrequenciaJS(sorteios.slice(-janela));
  const dados = [];
  for (let d = 1; d <= 60; d++) {
    const ft = n ? +(freqTotal[d] / n * 100).toFixed(1) : 0;
    const fr = +(freqRecente[d] / janela * 100).toFixed(1);
    dados.push({ d, total: ft, recente: fr, delta: +(fr - ft).toFixed(1) });
  }
  return dados;
}
function calcCicloMedioJS(sorteios) {
  const indices = {};
  sorteios.forEach((s, i) => s.forEach(d => { (indices[d] = indices[d] || []).push(i); }));
  const resultado = {};
  for (let d = 1; d <= 60; d++) {
    const idx = indices[d] || [];
    const intervalos = [];
    for (let k = 1; k < idx.length; k++) intervalos.push(idx[k] - idx[k - 1]);
    resultado[d] = {
      ciclo: intervalos.length ? +(intervalos.reduce((a, b) => a + b, 0) / intervalos.length).toFixed(1) : null,
      aparicoes: idx.length,
    };
  }
  return resultado;
}
function calcRepeticaoAnteriorJS(sorteios) {
  const rep = [];
  for (let i = 1; i < sorteios.length; i++) {
    const anterior = new Set(sorteios[i - 1]);
    rep.push(sorteios[i].filter(d => anterior.has(d)).length);
  }
  return rep;
}

// ── funções de cálculo usadas na mesclagem client-side de múltiplos anos
// (Melhoria 2) — espelham calc_blocos_bundle/calc_financeiro/
// calc_jogos_financeiro_mega do Python, porque pré-computar todas as
// combinações possíveis de anos no servidor seria inviável (2^N combinações) ─

function calcBlocosJS(sorteios) {
  const blocoDe = d => Math.floor((d - 1) / 10);
  const nomes = ['A', 'B', 'C', 'D', 'E', 'F'];
  const freqIndividual = {};
  nomes.forEach((nome, i) => {
    const inicio = i * 10 + 1;
    freqIndividual[nome] = {};
    for (let d = inicio; d < inicio + 10; d++) freqIndividual[nome][d] = 0;
  });
  sorteios.forEach(s => s.forEach(d => { freqIndividual[nomes[blocoDe(d)]][d]++; }));

  function contagemBlocos(s) {
    const c = [0, 0, 0, 0, 0, 0];
    s.forEach(d => c[blocoDe(d)]++);
    return c;
  }
  const n = sorteios.length;
  const comboCont = new Map();
  sorteios.forEach(s => {
    const key = contagemBlocos(s).join('-');
    comboCont.set(key, (comboCont.get(key) || 0) + 1);
  });
  const combinacoes = [...comboCont.entries()]
    .map(([combinacao, count]) => ({ combinacao, count, pct: n ? +(count / n * 100).toFixed(1) : 0 }))
    .sort((a, b) => b.count - a.count)
    .slice(0, 15);

  const matriz = [0, 1, 2, 3, 4, 5].map(() => [0, 0, 0, 0, 0, 0]);
  sorteios.forEach(s => {
    const c = contagemBlocos(s);
    const ativos = [0, 1, 2, 3, 4, 5].filter(i => c[i] >= 3);
    ativos.forEach(i => {
      matriz[i][i]++;
      ativos.forEach(j => { if (i !== j) matriz[i][j]++; });
    });
  });

  return { freq_individual: freqIndividual, combinacoes, coocorrencia: matriz };
}

function calcFinanceiroJS(sorteiosMeta) {
  const registros = sorteiosMeta.filter(m => m.valor_premio != null);
  const totalPremiosPagos = registros.reduce((a, r) => a + r.valor_premio * (r.ganhadores || 0), 0);
  const mediaPremioFaixa1 = registros.length
    ? +(registros.reduce((a, r) => a + r.valor_premio, 0) / registros.length).toFixed(2) : null;
  const maior = registros.length ? registros.reduce((m, r) => (r.valor_premio > m.valor_premio ? r : m)) : null;
  const menor = registros.length ? registros.reduce((m, r) => (r.valor_premio < m.valor_premio ? r : m)) : null;
  const totalAcumulados = registros.filter(r => r.acumulado).length;
  const resumo = r => (r ? { valor: r.valor_premio, concurso: r.concurso, data: r.data } : null);
  const total = sorteiosMeta.length;
  return {
    total_premios_pagos: +totalPremiosPagos.toFixed(2),
    media_premio_faixa1: mediaPremioFaixa1,
    maior_premio: resumo(maior),
    menor_premio: resumo(menor),
    total_acumulados: totalAcumulados,
    total_sorteios: total,
    pct_acumulados: total ? +(totalAcumulados / total * 100).toFixed(1) : 0,
  };
}

function calcJogosFinanceiroJS(jogosDict, sorteiosRaw, sorteiosMeta, minAcertos, maxAcertos, premiosRef, custoJogo) {
  const n = sorteiosRaw.length;
  const resultado = [];
  Object.entries(jogosDict).forEach(([nome, numeros]) => {
    const conjunto = new Set(numeros);
    const contagem = {};
    for (let a = minAcertos; a <= maxAcertos; a++) contagem[a] = 0;
    const historico = [];
    let ganho = 0;
    const saldoEvolucao = [];
    let acumulado = 0;
    let melhor = { acertos: 0, concurso: null, data: null };
    sorteiosRaw.forEach((s, i) => {
      const acertos = s.filter(d => conjunto.has(d)).length;
      let premio = 0;
      const meta = sorteiosMeta[i] || {};
      if (acertos >= minAcertos) {
        contagem[acertos]++;
        if (acertos === maxAcertos) {
          premio = meta.valor_premio || 0;
        } else {
          const campo = CAMPO_VALOR_FAIXA_MEGA_JS[acertos];
          const real = campo ? meta[campo] : undefined;
          premio = (real !== undefined && real !== null) ? real : (premiosRef[acertos] || 0);
        }
        historico.push({ concurso: meta.concurso, data: meta.data, acertos, premio: +premio.toFixed(2) });
        ganho += premio;
      }
      if (acertos > melhor.acertos) melhor = { acertos, concurso: meta.concurso, data: meta.data };
      acumulado += premio - custoJogo;
      saldoEvolucao.push(+acumulado.toFixed(2));
    });
    const gasto = +(custoJogo * n).toFixed(2);
    ganho = +ganho.toFixed(2);
    const saldo = +(ganho - gasto).toFixed(2);
    const roi = gasto ? +(saldo / gasto * 100).toFixed(1) : 0;
    const totalPremiado = Object.values(contagem).reduce((a, b) => a + b, 0);
    resultado.push({
      nome, numeros: [...numeros].sort((a, b) => a - b), contagem,
      total_premiado: totalPremiado,
      pct_premiado: n ? +(totalPremiado / n * 100).toFixed(1) : 0,
      gasto, ganho, saldo, roi, melhor, historico, saldo_evolucao: saldoEvolucao,
    });
  });
  resultado.sort((a, b) => b.saldo - a.saldo);
  return resultado;
}

function montarBundleFiltradoPorNumeros(sorteios, bundleBase) {
  const { distTamanho, topPorTamanho } = calcSequenciasJS(sorteios);
  return {
    // totalPeriodoBase: total do período (não do subconjunto filtrado por
    // número) — meus_jogos não é recalculado pra essa combinação de
    // dezenas (mesma exceção documentada pra blocos/financeiro), então o %
    // e o "gasto" precisam continuar batendo com o total do período em que
    // os pct_total já foram calculados no Python.
    meta: { total: sorteios.length, totalPeriodoBase: bundleBase.meta.total },
    frequencia: calcFrequenciaJS(sorteios),
    atraso: calcAtrasoJS(sorteios),
    pares_impares: calcParesImparesJS(sorteios),
    faixas: calcFaixasJS(sorteios),
    somas: calcSomaJS(sorteios),
    seq_dist_tamanho: distTamanho,
    seq_top_por_tamanho: topPorTamanho,
    coocorrencia: calcCoocorrenciaJS(sorteios, 20),
    anticorrelacao: calcAntiCorrelacaoJS(sorteios, 15),
    tendencia: calcTendenciaJS(sorteios),
    ciclo_medio: calcCicloMedioJS(sorteios),
    repeticao_anterior: calcRepeticaoAnteriorJS(sorteios),
    blocos: bundleBase.blocos,
    meus_jogos: bundleBase.meus_jogos,
    sorteios_raw: sorteios,
  };
}

function obterIndicesSorteiosDoPeriodo(periodoId) {
  const meta = DATA.sorteios_meta || [];
  if (periodoId === '__todos__') return meta.map((_, i) => i);
  const indices = [];
  meta.forEach((m, i) => {
    const partes = (m.data || '').split('/'); // DD/MM/AAAA
    if (partes.length !== 3) return;
    const [, mesStr, anoStr] = partes;
    if (sorteioNoPeriodo(anoStr, +mesStr, periodoId)) indices.push(i);
  });
  return indices;
}

function aplicarFiltroNumeros() {
  const hint = document.getElementById('numgrid-hint');
  const btnLimpar = document.getElementById('numgrid-limpar');
  const bundleBase = bundleAtivo();
  if (!bundleBase) return;
  if (numerosSelecionados.size === 0) {
    btnLimpar.style.display = 'none';
    hint.textContent = 'Clique em uma ou mais dezenas para filtrar todos os gráficos abaixo pela combinação escolhida.';
    renderPeriodoCompleto(bundleBase);
    return;
  }
  btnLimpar.style.display = '';
  const selecionadas = [...numerosSelecionados].sort((a, b) => a - b);
  const rotulo = selecionadas.map(n => String(n).padStart(2, '0')).join(', ');
  // bundleBase.sorteios_raw já vem pronto (precomputado por período no Python,
  // ou mesclado em JS quando 2+ anos estão selecionados — ver bundleAtivo())
  const sorteiosFiltrados = (bundleBase.sorteios_raw || DATA.sorteios_raw)
    .filter(s => selecionadas.every(n => s.includes(n)));
  if (!sorteiosFiltrados.length) {
    hint.textContent = `Dezenas ${rotulo}: nenhum sorteio encontrado com essa combinação no período atual.`;
    return;
  }
  hint.textContent = `Dezenas ${rotulo}: ${sorteiosFiltrados.length} sorteio(s) encontrado(s) — gráficos abaixo filtrados por essa combinação.`;
  renderPeriodoCompleto(montarBundleFiltradoPorNumeros(sorteiosFiltrados, bundleBase));
}

{
  const grid = document.getElementById('numgrid');
  grid.addEventListener('click', (ev) => {
    const cell = ev.target.closest('.numgrid-cell');
    if (!cell) return;
    const n = +cell.dataset.num;
    if (numerosSelecionados.has(n)) numerosSelecionados.delete(n); else numerosSelecionados.add(n);
    cell.classList.toggle('selecionada', numerosSelecionados.has(n));
    aplicarFiltroNumeros();
  });
  document.getElementById('numgrid-limpar').addEventListener('click', () => {
    numerosSelecionados.clear();
    grid.querySelectorAll('.selecionada').forEach(c => c.classList.remove('selecionada'));
    aplicarFiltroNumeros();
  });
}

// ── função central: aplica um período a TODOS os elementos do dashboard ─────
let periodoAtualId = '__todos__';
let historicoInicializado = false;
// Melhoria 2 — quando 2+ anos são selecionados no filtro multi-ano, não existe
// um DATA.periodos[id] pré-computado pra essa combinação (2^N seria inviável
// no Python); em vez disso o bundle é montado em JS (calcularBundleCompletoJS)
// e guardado aqui — bundleAtivo() abstrai de onde vem o bundle corrente pros
// consumidores (numgrid, hot/cold, simulador etc.) não precisarem saber a diferença.
let modoMultiAno = false;
let bundleAtualMerged = null;

function resolverBundlePeriodo(periodoId) {
  return periodoId === '__todos__' ? DATA : DATA.periodos[periodoId];
}

function bundleAtivo() {
  return modoMultiAno ? bundleAtualMerged : resolverBundlePeriodo(periodoAtualId);
}

function aplicarPeriodo(periodoId) {
  const bundle = resolverBundlePeriodo(periodoId);
  if (!bundle) return;
  modoMultiAno = false;
  bundleAtualMerged = null;
  periodoAtualId = periodoId;
  numerosSelecionados.clear();
  const btnLimpar = document.getElementById('numgrid-limpar');
  const hint = document.getElementById('numgrid-hint');
  if (btnLimpar) btnLimpar.style.display = 'none';
  if (hint) hint.textContent = 'Clique em uma ou mais dezenas para filtrar todos os gráficos abaixo pela combinação escolhida.';
  renderNumGrid(bundle);
  renderPeriodoCompleto(bundle);
  renderFinanceiro(bundle);
  renderBannerPeriodo(periodoId, bundle);
  renderBlocosMensal(periodoId);
  aplicarFiltroPeriodoHistorico(periodoId);
}

// ── mesclagem client-side de múltiplos anos selecionados (Melhoria 2) ────────
function calcularBundleCompletoJS(sorteiosRaw, sorteiosMeta) {
  const n = sorteiosRaw.length;
  const { distTamanho, topPorTamanho } = calcSequenciasJS(sorteiosRaw);
  const jogosConfig = DATA.jogos_config || {};
  return {
    meta: {
      total: n,
      inicio: n ? sorteiosMeta[0].data : null,
      fim: n ? sorteiosMeta[n - 1].data : null,
    },
    frequencia: calcFrequenciaJS(sorteiosRaw),
    atraso: calcAtrasoJS(sorteiosRaw),
    pares_impares: calcParesImparesJS(sorteiosRaw),
    faixas: calcFaixasJS(sorteiosRaw),
    somas: calcSomaJS(sorteiosRaw),
    seq_dist_tamanho: distTamanho,
    seq_top_por_tamanho: topPorTamanho,
    coocorrencia: calcCoocorrenciaJS(sorteiosRaw, 20),
    anticorrelacao: calcAntiCorrelacaoJS(sorteiosRaw, 15),
    tendencia: calcTendenciaJS(sorteiosRaw),
    ciclo_medio: calcCicloMedioJS(sorteiosRaw),
    repeticao_anterior: calcRepeticaoAnteriorJS(sorteiosRaw),
    blocos: calcBlocosJS(sorteiosRaw),
    financeiro: calcFinanceiroJS(sorteiosMeta),
    meus_jogos: Object.keys(jogosConfig).length ? calcJogosFinanceiroJS(jogosConfig, sorteiosRaw, sorteiosMeta, 4, 6, PREMIOS_REF_JS, CUSTO_JOGO_JS) : null,
    sorteios_raw: sorteiosRaw,
    sorteios_meta: sorteiosMeta,
  };
}

function renderBannerPeriodoMulti(anos, bundle) {
  const banner = document.getElementById('periodo-banner');
  const label = [...anos].sort().join(' + ');
  banner.textContent = `⚡ Exibindo: ${label} · ${bundle.meta.total} sorteios`;
  banner.style.display = 'block';
}

function aplicarFiltroPeriodoHistoricoMulti(anos) {
  if (!historicoInicializado) return;
  const anosSet = new Set(anos);
  const raiz = document.getElementById('historico-arvore');
  raiz.querySelectorAll('.hist-mes').forEach(mesDiv => {
    mesDiv.classList.toggle('hist-fora-periodo', !anosSet.has(mesDiv.dataset.ano));
  });
  raiz.querySelectorAll('.hist-ano').forEach(anoDiv => {
    const algumMesVisivel = [...anoDiv.querySelectorAll('.hist-mes')]
      .some(mesDiv => !mesDiv.classList.contains('hist-fora-periodo'));
    anoDiv.classList.toggle('hist-fora-periodo', !algumMesVisivel);
  });
}

function aplicarPeriodoMultiAno(anos) {
  // funde sorteios_raw + sorteios_meta dos anos selecionados (cada
  // DATA.periodos[ano] já vem com os dois, precomputados no Python), ordena
  // por concurso pra manter a ordem cronológica (tendência depende disso) e
  // recalcula tudo no cliente com as mesmas funções calc*JS da grade interativa.
  const pares = [];
  anos.forEach(ano => {
    const p = DATA.periodos[ano];
    if (!p) return;
    p.sorteios_raw.forEach((s, i) => pares.push([s, p.sorteios_meta[i]]));
  });
  pares.sort((a, b) => a[1].concurso - b[1].concurso);
  const sorteiosRaw = pares.map(x => x[0]);
  const sorteiosMeta = pares.map(x => x[1]);

  modoMultiAno = true;
  periodoAtualId = 'MULTI:' + [...anos].sort().join(',');
  bundleAtualMerged = calcularBundleCompletoJS(sorteiosRaw, sorteiosMeta);

  numerosSelecionados.clear();
  const btnLimpar = document.getElementById('numgrid-limpar');
  const hint = document.getElementById('numgrid-hint');
  if (btnLimpar) btnLimpar.style.display = 'none';
  if (hint) hint.textContent = 'Clique em uma ou mais dezenas para filtrar todos os gráficos abaixo pela combinação escolhida.';
  renderNumGrid(bundleAtualMerged);
  renderPeriodoCompleto(bundleAtualMerged);
  renderFinanceiro(bundleAtualMerged);
  renderBannerPeriodoMulti(anos, bundleAtualMerged);
  renderBlocosMensalMulti(anos);
  aplicarFiltroPeriodoHistoricoMulti(anos);
}

// ── seletor de período cascateado: Ano(s) — multi-select (sempre visível) →
// tipo de período (Ano completo/Semestre/Trimestre/Bimestre/Mês, só aparece
// com EXATAMENTE 1 ano selecionado) → intervalo específico. 0 anos = "Todos
// os dados"; 2+ anos = mescla os anos selecionados (sem subdivisão). Trocar a
// seleção de anos sempre reseta os níveis seguintes pro padrão. ─────────────
let periodoCascata = { anos: new Set(), tipo: 'ano', subId: null };
let mostrarTodosAnos = false; // "Ver todos os anos" — relevante quando há muitos (Mega-Sena tem ~30)
const MESES_LABEL_CASCATA = ['Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez'];
const TIPOS_NIVEL2 = [
  ['ano', 'Ano completo'], ['semestre', 'Semestre'], ['trimestre', 'Trimestre'],
  ['bimestre', 'Bimestre'], ['mes', 'Mês'],
];
const PREFIXO_TIPO = { semestre: 'S', trimestre: 'T', bimestre: 'B', mes: 'M' };
const LIMITE_ANOS_SEM_EXPANDIR = 10;
const QTD_ANOS_RECENTES_PADRAO = 5;

function periodoFinalDaCascata() {
  if (periodoCascata.anos.size === 0) return '__todos__';
  const ano = [...periodoCascata.anos][0];
  if (periodoCascata.tipo === 'ano') return ano;
  return periodoCascata.subId || ano;
}

function toggleAnoSelecionado(ano) {
  if (periodoCascata.anos.has(ano)) periodoCascata.anos.delete(ano);
  else periodoCascata.anos.add(ano);
  periodoCascata.tipo = 'ano';
  periodoCascata.subId = null;
  renderSeletorCascata();
}

function renderSeletorCascata() {
  const container = document.getElementById('period-selector');
  const todosBtn = document.getElementById('period-todos-btn');
  container.innerHTML = '';
  todosBtn.classList.toggle('active', periodoCascata.anos.size === 0);

  const disponiveis = DATA.periodos_disponiveis || [];
  const anos = [...new Set(disponiveis.filter(p => p.tipo === 'ano').map(p => p.id))].sort().reverse();

  // Nível 1 — Ano(s), multi-select, sempre visível
  const linhaAno = document.createElement('div');
  linhaAno.className = 'period-row';
  const labelAno = document.createElement('span');
  labelAno.className = 'tipo-label';
  labelAno.textContent = 'Ano(s):';
  linhaAno.appendChild(labelAno);

  const wrapAnos = document.createElement('div');
  wrapAnos.className = 'period-anos-wrap';
  const precisaExpandir = anos.length > LIMITE_ANOS_SEM_EXPANDIR;
  const anosVisiveis = (precisaExpandir && !mostrarTodosAnos) ? anos.slice(0, QTD_ANOS_RECENTES_PADRAO) : anos;
  anosVisiveis.forEach(ano => {
    const lbl = document.createElement('label');
    lbl.className = 'period-ano-check' + (periodoCascata.anos.has(ano) ? ' selecionado' : '');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = periodoCascata.anos.has(ano);
    input.addEventListener('change', () => toggleAnoSelecionado(ano));
    lbl.appendChild(input);
    lbl.appendChild(document.createTextNode(ano));
    wrapAnos.appendChild(lbl);
  });
  if (precisaExpandir) {
    const btnVerTodos = document.createElement('button');
    btnVerTodos.type = 'button';
    btnVerTodos.className = 'period-ver-todos-btn';
    btnVerTodos.textContent = mostrarTodosAnos ? '▲ Ver menos anos' : `▼ Ver todos os anos (${anos.length})`;
    btnVerTodos.addEventListener('click', () => { mostrarTodosAnos = !mostrarTodosAnos; renderSeletorCascata(); });
    wrapAnos.appendChild(btnVerTodos);
  }
  linhaAno.appendChild(wrapAnos);
  container.appendChild(linhaAno);

  if (periodoCascata.anos.size === 0) {
    aplicarPeriodo('__todos__');
    return;
  }

  if (periodoCascata.anos.size > 1) {
    aplicarPeriodoMultiAno([...periodoCascata.anos]);
    return;
  }

  const anoUnico = [...periodoCascata.anos][0];

  // Nível 2 — tipo de período (radio), só aparece com exatamente 1 ano ativo
  const linhaTipo = document.createElement('div');
  linhaTipo.className = 'period-row period-nivel';
  const labelTipo = document.createElement('span');
  labelTipo.className = 'tipo-label';
  labelTipo.textContent = 'Período:';
  linhaTipo.appendChild(labelTipo);
  const opcoesTipo = document.createElement('div');
  opcoesTipo.className = 'period-nivel2-opcoes';
  TIPOS_NIVEL2.forEach(([valor, texto]) => {
    const lbl = document.createElement('label');
    lbl.className = 'period-radio';
    const input = document.createElement('input');
    input.type = 'radio';
    input.name = 'period-nivel2';
    input.checked = periodoCascata.tipo === valor;
    input.addEventListener('change', () => {
      periodoCascata.tipo = valor;
      periodoCascata.subId = null;
      renderSeletorCascata();
    });
    lbl.appendChild(input);
    lbl.appendChild(document.createTextNode(texto));
    opcoesTipo.appendChild(lbl);
  });
  linhaTipo.appendChild(opcoesTipo);
  container.appendChild(linhaTipo);

  if (periodoCascata.tipo === 'ano') {
    aplicarPeriodo(anoUnico);
    return;
  }

  // Nível 3 — intervalo específico, filtrado pro ano ativo
  const linhaSub = document.createElement('div');
  linhaSub.className = 'period-row period-nivel';
  const labelSub = document.createElement('span');
  labelSub.className = 'tipo-label';
  labelSub.innerHTML = '&nbsp;';
  linhaSub.appendChild(labelSub);
  const scrollSub = document.createElement('div');
  scrollSub.className = 'period-row-scroll';

  if (periodoCascata.tipo === 'mes') {
    // mostra os 12 meses sempre — desabilita em cinza os que não têm dados
    const idsExistentes = new Set(
      disponiveis.filter(p => p.tipo === 'mes' && p.id.startsWith(anoUnico + '-M')).map(p => p.id)
    );
    for (let m = 1; m <= 12; m++) {
      const id = `${anoUnico}-M${String(m).padStart(2, '0')}`;
      const existe = idsExistentes.has(id);
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'period-btn' + (periodoCascata.subId === id ? ' active' : '');
      btn.textContent = MESES_LABEL_CASCATA[m - 1];
      btn.dataset.periodo = id;
      btn.disabled = !existe;
      if (existe) {
        btn.addEventListener('click', () => { periodoCascata.subId = id; renderSeletorCascata(); });
      }
      scrollSub.appendChild(btn);
    }
    if (!periodoCascata.subId || !idsExistentes.has(periodoCascata.subId)) {
      periodoCascata.subId = idsExistentes.size ? [...idsExistentes].sort()[0] : null;
    }
  } else {
    const prefixo = PREFIXO_TIPO[periodoCascata.tipo];
    const opcoes = disponiveis
      .filter(p => p.tipo === periodoCascata.tipo && p.id.startsWith(anoUnico + '-' + prefixo))
      .sort((a, b) => a.id.localeCompare(b.id));
    if (!periodoCascata.subId || !opcoes.some(p => p.id === periodoCascata.subId)) {
      periodoCascata.subId = opcoes.length ? opcoes[0].id : null;
    }
    opcoes.forEach(p => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'period-btn' + (periodoCascata.subId === p.id ? ' active' : '');
      btn.textContent = p.label;
      btn.dataset.periodo = p.id;
      btn.addEventListener('click', () => { periodoCascata.subId = p.id; renderSeletorCascata(); });
      scrollSub.appendChild(btn);
    });
  }

  linhaSub.appendChild(scrollSub);
  container.appendChild(linhaSub);

  aplicarPeriodo(periodoFinalDaCascata());
}

document.getElementById('period-todos-btn').addEventListener('click', () => {
  periodoCascata = { anos: new Set(), tipo: 'ano', subId: null };
  renderSeletorCascata();
});

renderSeletorCascata();

// ── Simulador de aposta — Mega-Sena (client-side, respeita o período ativo) ──
// Prêmios de referência fixos (quadra/quina) — sena não tem valor fixo (varia
// muito por concurso, e o histórico não traz o valor por concurso pontuado
// nessa simulação ad-hoc), então só é sinalizada, não somada no ganho.
const MEGASIM_PREMIOS = { 4: 1106.60, 5: 55434.22 };
const MEGASIM_CUSTO = 5.00;

function megasimFormatarMoeda(v) {
  return v.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
}

function megasimParsearEntrada(texto) {
  return texto.split(/[\s,.\-;]+/).map(s => s.trim()).filter(Boolean).map(Number);
}

function megasimValidar(texto) {
  const numeros = megasimParsearEntrada(texto);
  const validos = numeros.filter(n => Number.isInteger(n) && n >= 1 && n <= 60);
  const unicos = new Set(validos);
  if (validos.length !== numeros.length || unicos.size !== 6 || validos.length !== 6) {
    return null;
  }
  return [...unicos].sort((a, b) => a - b);
}

function megasimGerarVariacao(base) {
  // troca 1-2 dezenas da base por "vizinhos" (±1..±3) ainda dentro de 01-60,
  // tentando algumas vezes até achar uma combinação de 6 únicos e distinta da base
  for (let tentativa = 0; tentativa < 30; tentativa++) {
    const jogo = new Set(base);
    const nTrocas = 1 + Math.floor(Math.random() * 2); // 1 ou 2
    const baseArr = [...base];
    for (let t = 0; t < nTrocas; t++) {
      const idx = Math.floor(Math.random() * baseArr.length);
      const original = baseArr[idx];
      const delta = (Math.floor(Math.random() * 3) + 1) * (Math.random() < 0.5 ? -1 : 1);
      let vizinho = original + delta;
      if (vizinho < 1) vizinho = 1 + (1 - vizinho);
      if (vizinho > 60) vizinho = 60 - (vizinho - 60);
      if (!jogo.has(vizinho)) { jogo.delete(original); jogo.add(vizinho); }
    }
    if (jogo.size === 6) {
      const arr = [...jogo].sort((a, b) => a - b);
      if (arr.join(',') !== base.join(',')) return arr;
    }
  }
  return base; // não conseguiu gerar variação distinta — devolve a base mesmo
}

function megasimSimularJogo(numeros, sorteiosRaw, sorteiosMeta) {
  const aposta = new Set(numeros);
  const pontos = { 4: 0, 5: 0, 6: 0 };
  const senas = [];
  sorteiosRaw.forEach((s, i) => {
    const acertos = s.filter(d => aposta.has(d)).length;
    if (acertos >= 4) {
      pontos[acertos] = (pontos[acertos] || 0) + 1;
      if (acertos === 6 && sorteiosMeta[i]) senas.push(sorteiosMeta[i]);
    }
  });
  const total = sorteiosRaw.length;
  const custo = MEGASIM_CUSTO * total;
  const ganho = pontos[4] * MEGASIM_PREMIOS[4] + pontos[5] * MEGASIM_PREMIOS[5];
  const saldo = ganho - custo;
  const roi = custo ? (saldo / custo * 100) : 0;
  return { numeros, pontos, senas, total, custo, ganho, saldo, roi };
}

function megasimRenderResultado(resultados, elId) {
  const el = document.getElementById(elId || 'megasim-result');
  el.innerHTML = '';
  resultados.forEach((r, i) => {
    const card = document.createElement('div');
    card.className = 'megasim-jogo';
    const dezenasTxt = r.numeros.map(n => String(n).padStart(2, '0')).join(' · ');
    let senaHtml = '';
    if (r.pontos[6] > 0) {
      // lista compacta: só #concurso e data (mesmo padrão do histórico de
      // premiações do simulador de 15/50/6 dezenas das outras loterias)
      const chips = r.senas.map(s => `<div class="sim-hist-item"><span class="concurso">#${s.concurso}</span> ${s.data}</div>`).join('');
      senaHtml = `<div class="megasim-sena">🏆 ACERTOU A SENA!<div class="sim-historico">${chips}</div></div>`;
    }
    card.innerHTML = `
      <div class="megasim-jogo-titulo">Jogo ${i + 1}: ${dezenasTxt}</div>
      <div class="megasim-stats">
        <div>Quadras (4 acertos)<b>${r.pontos[4]}</b></div>
        <div>Quinas (5 acertos)<b>${r.pontos[5]}</b></div>
        <div>Senas (6 acertos)<b>${r.pontos[6]}</b></div>
        <div>Sorteios analisados<b>${r.total}</b></div>
      </div>
      <div class="megasim-fin">
        <div>Custo total<b>${megasimFormatarMoeda(r.custo)}</b></div>
        <div>Ganho estimado<b>${megasimFormatarMoeda(r.ganho)}</b></div>
        <div>Saldo estimado<b class="${r.saldo >= 0 ? 'money-pos' : 'money-neg'}">${megasimFormatarMoeda(r.saldo)}</b></div>
        <div>Retorno (ROI)<b class="${r.roi >= 0 ? 'money-pos' : 'money-neg'}">${(r.roi >= 0 ? '+' : '') + r.roi.toFixed(1)}%</b></div>
      </div>
      ${senaHtml}`;
    el.appendChild(card);
  });
}

{
  const input = document.getElementById('megasim-input');
  const btn = document.getElementById('megasim-btn');
  const errEl = document.getElementById('megasim-error');
  const resultEl = document.getElementById('megasim-result');

  btn.addEventListener('click', () => {
    const base = megasimValidar(input.value);
    errEl.style.display = 'none';
    resultEl.innerHTML = '';
    if (!base) {
      errEl.textContent = 'Informe exatamente 6 números entre 01 e 60';
      errEl.style.display = 'block';
      return;
    }
    const bundle = bundleAtivo() || DATA;
    const sorteiosRaw = bundle.sorteios_raw || DATA.sorteios_raw;
    const sorteiosMeta = bundle.sorteios_meta || DATA.sorteios_meta || [];
    const qtdEl = document.querySelector('input[name="megasim-qtd"]:checked');
    const qtd = qtdEl ? +qtdEl.value : 1;

    const jogos = [base];
    for (let i = 1; i < qtd; i++) jogos.push(megasimGerarVariacao(base));

    const resultados = jogos.map(j => megasimSimularJogo(j, sorteiosRaw, sorteiosMeta));
    megasimRenderResultado(resultados);
  });
}

// ── Analisador de jogo — fatos do histórico sobre o jogo escolhido (todos
// calculados no período selecionado, exceto "já sorteado", que usa o histórico
// completo) e um medidor de raridade. Descritivo: não estima a chance de
// acerto, que é igual para qualquer combinação. ─────────────────────────────
const MEGA_NIVEIS = ['Comum', 'Incomum', 'Raro', 'Inédito'];
const MEGA_CORES = ['#16a34a', '#ca8a04', '#ea580c', '#8b5cf6'];
function megaNivel(frac) { return frac <= 0 ? 3 : frac < 0.05 ? 2 : frac < 0.20 ? 1 : 0; }
function megaPct(x) {
  return (x * 100).toLocaleString('pt-BR', { maximumFractionDigits: x < 0.1 ? 2 : 1 }) + '%';
}
function megaNum(x, d) { return x.toLocaleString('pt-BR', { maximumFractionDigits: d == null ? 1 : d }); }
// posição (0..1) no medidor: cada nível ocupa 1/4, em escala logarítmica
function megaPosicao(frac) {
  if (frac <= 0) return 0.875;
  const lim = [1, 0.2, 0.05, 0.005];
  const nivel = frac >= 0.2 ? 0 : frac >= 0.05 ? 1 : 2;
  const t = Math.min(1, Math.max(0, Math.log(lim[nivel] / Math.min(frac, 1)) / Math.log(lim[nivel] / lim[nivel + 1])));
  return 0.25 * nivel + 0.25 * t;
}

function megaMaxSeq(t) {
  let r = 1, m = 1;
  for (let i = 1; i < t.length; i++) { r = t[i] === t[i - 1] + 1 ? r + 1 : 1; if (r > m) m = r; }
  return m;
}
function megaSequencias(t) {
  const out = []; let atual = [t[0]];
  for (let i = 1; i < t.length; i++) {
    if (t[i] === t[i - 1] + 1) atual.push(t[i]);
    else { if (atual.length >= 2) out.push(atual); atual = [t[i]]; }
  }
  if (atual.length >= 2) out.push(atual);
  return out;
}

// traços usados no medidor: cada um vira a fração de concursos do período com
// traço igual ou mais raro que o do jogo
const MEGA_TRACOS = [
  { id: 'seq', nome: 'Dezenas seguidas', tipo: 'cauda', val: t => megaMaxSeq(t),
    desc: v => v === 1 ? 'nenhuma dezena seguida' : v + ' dezenas seguidas' },
  { id: 'par', nome: 'Pares e ímpares', tipo: 'cat', val: t => t.filter(n => n % 2 === 0).length,
    desc: v => `${v} pares e ${6 - v} ímpares` },
  { id: 'faixa', nome: 'Faixas (01-20 / 21-40 / 41-60)', tipo: 'cat',
    val: t => [t.filter(n => n <= 20).length, t.filter(n => n > 20 && n <= 40).length, t.filter(n => n > 40).length].join(' / '),
    desc: v => v },
  { id: 'soma', nome: 'Soma das dezenas', tipo: 'dev', val: t => t.reduce((a, b) => a + b, 0), desc: v => 'soma ' + v },
  { id: 'amp', nome: 'Amplitude (maior − menor)', tipo: 'dev', val: t => t[5] - t[0], desc: v => 'amplitude ' + v },
  { id: 'term', nome: 'Terminações repetidas', tipo: 'cat', val: t => 6 - new Set(t.map(n => n % 10)).size,
    desc: v => v === 0 ? 'todas terminam em dígitos diferentes' : v + ' dezena(s) repetem o último dígito' },
  { id: 'cal', nome: 'Dezenas até 31 (datas)', tipo: 'cat', val: t => t.filter(n => n <= 31).length,
    desc: v => v + ' dezena(s) até 31' },
];

function megaModelo(tipo, vals) {
  const N = vals.length;
  if (tipo === 'dev') {
    const mean = vals.reduce((a, b) => a + b, 0) / N;
    const devs = vals.map(v => Math.abs(v - mean)).sort((a, b) => a - b);
    const ge = d => { let lo = 0, hi = N; while (lo < hi) { const m = (lo + hi) >> 1; if (devs[m] < d - 1e-9) lo = m + 1; else hi = m; } return (N - lo) / N; };
    return { mean, frac: v => ge(Math.abs(v - mean)), abaixo: v => vals.filter(x => x <= v).length / N };
  }
  const cnt = new Map(); vals.forEach(v => cnt.set(v, (cnt.get(v) || 0) + 1));
  if (tipo === 'cauda') {
    const ge = new Map(); cnt.forEach((c, v) => ge.set(v, vals.filter(x => x >= v).length / N));
    return { frac: v => ge.has(v) ? ge.get(v) : vals.filter(x => x >= v).length / N, freq: v => (cnt.get(v) || 0) / N };
  }
  const fr = new Map();
  cnt.forEach((c, v) => { let s = 0; cnt.forEach(c2 => { if (c2 <= c) s += c2; }); fr.set(v, s / N); });
  return { frac: v => fr.get(v) || 0, freq: v => (cnt.get(v) || 0) / N };
}

function megaPeriodoLabel() {
  const b = document.getElementById('periodo-banner');
  if (b && b.style.display !== 'none' && b.textContent) return b.textContent.replace('⚡ Exibindo: ', '').split(' · ')[0];
  return 'Todos os dados';
}

function megaAnalisarJogo(numeros, bundle) {
  const rawF = DATA.sorteios_raw, metaF = DATA.sorteios_meta;
  const rawP = bundle.sorteios_raw || rawF, metaP = bundle.sorteios_meta || metaF;
  const NF = rawF.length, NP = rawP.length;
  const fonteP = i => `concurso ${metaP[i].concurso} (${metaP[i].data})`;
  const chave = numeros.join('-');
  const setJ = new Set(numeros);
  const A = { NF, NP, periodo: megaPeriodoLabel() };

  // já sorteado (histórico completo)
  const idxIgual = rawF.findIndex(t => t.join('-') === chave);
  A.sorteado = idxIgual >= 0 ? `concurso ${metaF[idxIgual].concurso} (${metaF[idxIgual].data})` : null;
  A.repeticoes = NF - new Set(rawF.map(t => t.join('-'))).size;

  // sorteio mais parecido + coincidências observadas x esperadas (período)
  let melhor = -1, lista = []; const coinc = [0, 0, 0, 0, 0, 0, 0];
  rawP.forEach((t, i) => {
    const o = t.filter(n => setJ.has(n)).length; coinc[o]++;
    if (o === 6) return;
    if (o > melhor) { melhor = o; lista = [i]; } else if (o === melhor) lista.push(i);
  });
  const C = (n, k) => { let r = 1; for (let i = 1; i <= k; i++) r = r * (n - k + i) / i; return r; };
  A.vizinho = { comuns: melhor, total: lista.length, fontes: lista.slice(-3).reverse().map(fonteP) };
  A.coinc = [3, 4, 5, 6].map(k => ({ k, obs: coinc[k], esp: NP * C(6, k) * C(54, 6 - k) / C(60, 6) }));

  // traços + medidor
  const modelos = MEGA_TRACOS.map(tr => megaModelo(tr.tipo, rawP.map(tr.val)));
  const ovs = []; for (let i = 1; i < NP; i++) ovs.push(rawP[i].filter(n => rawP[i - 1].includes(n)).length);
  const modRep = ovs.length ? megaModelo('cat', ovs) : null;
  const minDraw = rawP.map((t, i) => {
    let m = 1;
    MEGA_TRACOS.forEach((tr, k) => { m = Math.min(m, modelos[k].frac(tr.val(t))); });
    if (modRep && i > 0) m = Math.min(m, modRep.frac(ovs[i - 1]));
    return m;
  });
  A.tracos = MEGA_TRACOS.map((tr, k) => {
    const v = tr.val(numeros);
    return { nome: tr.nome, desc: tr.desc(v), frac: modelos[k].frac(v),
             freq: modelos[k].freq ? modelos[k].freq(v) : null,
             extra: tr.id === 'soma' ? `média do período ${megaNum(modelos[k].mean)}` : tr.id === 'amp' ? `média do período ${megaNum(modelos[k].mean)}` : '' };
  });
  const ult = rawF[NF - 1], ovJ = numeros.filter(n => ult.includes(n)).length;
  A.rep = { comuns: ovJ, fonte: `concurso ${metaF[NF - 1].concurso} (${metaF[NF - 1].data})` };
  if (modRep) A.tracos.push({ nome: 'Repetição do último concurso', desc: `${ovJ} dezena${ovJ === 1 ? '' : 's'} do último sorteio`,
                              frac: modRep.frac(ovJ), freq: modRep.freq(ovJ), extra: 'último: ' + A.rep.fonte });
  const pior = A.tracos.reduce((a, b) => (b.frac < a.frac ? b : a));
  const minJ = pior.frac;
  A.indice = minDraw.filter(m => m <= minJ + 1e-12).length / NP;
  A.nivel = A.sorteado ? 3 : megaNivel(A.indice);
  A.pior = pior;

  // consecutivos
  const seqJ = megaMaxSeq(numeros);
  const ultIdx = (() => { for (let i = NF - 1; i >= 0; i--) if (megaMaxSeq(rawF[i]) >= seqJ) return i; return -1; })();
  const maxHist = Math.max(...rawF.map(megaMaxSeq));
  A.seq = { jogo: seqJ, sequencias: megaSequencias(numeros), maxHist, qtdMax: rawF.filter(t => megaMaxSeq(t) === maxHist).length,
            ultima: ultIdx >= 0 ? `concurso ${metaF[ultIdx].concurso} (${metaF[ultIdx].data})` : null };

  // pares e trios (período)
  const mp = new Map(), mt = new Map();
  rawP.forEach(t => {
    for (let i = 0; i < 6; i++) for (let j = i + 1; j < 6; j++) {
      const kp = t[i] + '-' + t[j]; mp.set(kp, (mp.get(kp) || 0) + 1);
      for (let k = j + 1; k < 6; k++) { const kt = kp + '-' + t[k]; mt.set(kt, (mt.get(kt) || 0) + 1); }
    }
  });
  const prs = [], trs = [];
  for (let i = 0; i < 6; i++) for (let j = i + 1; j < 6; j++) {
    prs.push(mp.get(numeros[i] + '-' + numeros[j]) || 0);
    for (let k = j + 1; k < 6; k++) trs.push(mt.get(numeros[i] + '-' + numeros[j] + '-' + numeros[k]) || 0);
  }
  A.comb = { parMin: Math.min(...prs), parMax: Math.max(...prs), parEsp: NP * 30 / (60 * 59),
             trioJa: trs.filter(c => c > 0).length, trioNunca: trs.filter(c => c === 0).length,
             trioMax: Math.max(...trs), trioEsp: NP * 120 / (60 * 59 * 58) };

  // prêmio (sena) por perfil de datas — período
  const ate31 = numeros.filter(n => n <= 31).length;
  const mediaG = arr => arr.length ? arr.reduce((a, m) => a + (m.ganhadores || 0), 0) / arr.length : 0;
  const grupo = metaP.filter((m, i) => rawP[i].filter(n => n <= 31).length === ate31);
  A.premio = { ate31, n: grupo.length, media: mediaG(grupo), geral: mediaG(metaP) };

  // dezenas: frequência, z-score e atraso (período)
  const freq = bundle.frequencia || DATA.frequencia, atr = bundle.atraso || DATA.atraso;
  const esp = NP * 0.1, dp = Math.sqrt(NP * 0.1 * 0.9);
  A.dezenas = numeros.map(n => {
    const f = freq[n] || 0, a = atr[n] != null ? atr[n] : null;
    return { n, f, esp, z: (f - esp) / dp, atraso: a, chanceAtraso: a != null ? Math.pow(0.9, a) : null };
  });
  let chi = 0; for (let n = 1; n <= 60; n++) chi += Math.pow((freq[n] || 0) - esp, 2) / esp;
  A.chi = chi;
  return A;
}

function megaGaugeSvg(pos) {
  const cx = 100, cy = 100, r = 78;
  const pt = (p, rr) => { const a = Math.PI * (1 - p); return [cx + rr * Math.cos(a), cy - rr * Math.sin(a)]; };
  const arcs = MEGA_CORES.map((c, i) => {
    const [x0, y0] = pt(i * 0.25, r), [x1, y1] = pt((i + 1) * 0.25, r);
    return `<path d="M${x0.toFixed(1)} ${y0.toFixed(1)} A${r} ${r} 0 0 1 ${x1.toFixed(1)} ${y1.toFixed(1)}" stroke="${c}" stroke-width="16" fill="none"/>`;
  }).join('');
  const [nx, ny] = pt(pos, r - 24);
  return `<svg viewBox="0 0 200 112" class="gauge" aria-hidden="true">${arcs}
    <line x1="100" y1="100" x2="${nx.toFixed(1)}" y2="${ny.toFixed(1)}" stroke="var(--text)" stroke-width="3.5" stroke-linecap="round"/>
    <circle cx="100" cy="100" r="7" fill="var(--text)"/></svg>`;
}

function megaMiniTermo(frac) {
  const p = megaPosicao(frac);
  return `<span class="mini-termo"><span class="mt-marca" style="left:${(p * 100).toFixed(1)}%;background:${MEGA_CORES[megaNivel(frac)]}"></span></span>`;
}

function megaRenderAnalise(numeros, bundle, el) {
  if (!el) return;
  const A = megaAnalisarJogo(numeros, bundle);
  const dz = n => String(n).padStart(2, '0');
  const sec = (titulo, corpo) => `<details class="analise-sec" open><summary>${titulo}</summary><div class="analise-corpo">${corpo}</div></details>`;
  const fato = (t, fonte) => `<p>${t}${fonte ? `<span class="analise-fonte">Fonte: ${fonte}</span>` : ''}</p>`;
  const rep = A.repeticoes === 0 ? 'nenhuma combinação se repetiu' : `${A.repeticoes} combinação(ões) se repetiu`;

  const legenda = MEGA_NIVEIS.map((n, i) => `<span><i style="background:${MEGA_CORES[i]}"></i>${n}</span>`).join('');
  const motivo = A.sorteado ? 'Este jogo já foi sorteado.' :
    `Traço mais incomum: <b>${A.pior.desc}</b> (${megaPct(A.pior.frac)} dos concursos tiveram perfil igual ou mais raro).`;
  const topo = `
    <div class="analise-topo">
      <div class="gauge-box">${megaGaugeSvg(A.sorteado ? 0.875 : megaPosicao(A.indice))}
        <div class="gauge-nivel" style="color:${MEGA_CORES[A.nivel]}">${MEGA_NIVEIS[A.nivel]}</div></div>
      <div class="analise-resumo">
        <div class="indice-grande">${A.sorteado ? 'já sorteado' : megaPct(A.indice)}</div>
        <div class="indice-leg">${A.sorteado ? A.sorteado : (A.indice >= 0.5 ? `só ${megaPct(1 - A.indice)} dos concursos do período foram <b>mais comuns</b> que este jogo` : `dos concursos do período foram <b>tão ou mais incomuns</b> que este jogo`) + `, considerando ${A.tracos.length} traços`}</div>
        <div class="termo-motivo">${motivo}</div>
        <div class="termo-legenda">${legenda}</div>
      </div>
    </div>`;

  const linhas = A.tracos.map(t => `
    <div class="traco-linha">
      <div class="traco-txt"><b>${t.nome}</b><span>${t.desc}${t.extra ? ' · ' + t.extra : ''}</span></div>
      ${megaMiniTermo(t.frac)}
      <div class="traco-pct" style="color:${MEGA_CORES[megaNivel(t.frac)]}">${megaPct(t.frac)}</div>
    </div>`).join('') + `<p class="analise-nota">A porcentagem de cada traço é a fração de concursos do período com perfil <b>igual ou mais raro</b> que o do jogo. O medidor principal compara o traço mais incomum do jogo com o de cada concurso do histórico, para não exagerar a raridade só por olhar vários traços.</p>`;

  const sq = A.seq;
  const fatos =
    fato(A.sorteado ? `<b>Jogo já sorteado.</b> Essas 6 dezenas já saíram juntas. Em ${A.NF} concursos, ${rep}.` : `<b>Jogo inédito.</b> Essas 6 dezenas nunca saíram juntas. Em ${A.NF} concursos, ${rep}.`, A.sorteado || 'histórico completo') +
    fato(`<b>Sorteio mais parecido (${A.periodo}).</b> O mais próximo teve ${A.vizinho.comuns} dezenas em comum com o seu jogo (${A.vizinho.total} concurso${A.vizinho.total === 1 ? '' : 's'} nesse nível).`, A.vizinho.fontes.join('; ')) +
    fato(`<b>Dezenas seguidas.</b> ${sq.jogo === 1 ? 'Seu jogo não tem dezenas seguidas.' : `Seu jogo tem ${sq.sequencias.map(s => s.map(dz).join('-')).join(' e ')}.`} No histórico completo, o máximo já visto foi ${sq.maxHist} seguidas (${sq.qtdMax} concurso${sq.qtdMax === 1 ? '' : 's'}).`, sq.ultima && sq.jogo > 1 ? `última vez com ${sq.jogo}+ seguidas: ${sq.ultima}` : null);

  const coinc = `<table class="analise-tab"><tr><th>Dezenas em comum com um sorteio</th><th>Concursos (observado)</th><th>Esperado por acaso</th></tr>${A.coinc.map(c =>
    `<tr><td>${c.k}${c.k === 6 ? ' (jogo igual)' : ''}</td><td>${c.obs}</td><td>${megaNum(c.esp, c.esp < 1 ? 2 : 1)}</td></tr>`).join('')}</table>` +
    `<p class="analise-nota">Se o sorteio é aleatório, o observado fica perto do esperado. É um teste de sanidade do histórico, não uma pista sobre o próximo concurso.</p>`;

  const comb = fato(`<b>Pares.</b> Dos 15 pares do seu jogo, o menos frequente saiu junto ${A.comb.parMin}x e o mais frequente ${A.comb.parMax}x (esperado por acaso: ~${megaNum(A.comb.parEsp)}x por par).`) +
    fato(`<b>Trios.</b> Dos 20 trios, ${A.comb.trioJa} já saíram juntos e ${A.comb.trioNunca} nunca; o mais frequente saiu ${A.comb.trioMax}x (esperado: ~${megaNum(A.comb.trioEsp)}x por trio).`, `${A.NP} concursos do período`);

  const dezTab = `<table class="analise-tab"><tr><th>Dezena</th><th>Saiu</th><th>Esperado</th><th>Desvio (z)</th><th>Atraso</th><th>Chance de tanto atraso</th></tr>${A.dezenas.map(d =>
    `<tr><td><b>${dz(d.n)}</b></td><td>${d.f}x</td><td>${megaNum(d.esp)}x</td><td>${(d.z >= 0 ? '+' : '') + megaNum(d.z)}</td><td>${d.atraso != null ? d.atraso : '—'}</td><td>${d.chanceAtraso != null ? megaPct(d.chanceAtraso) : '—'}</td></tr>`).join('')}</table>` +
    `<p class="analise-nota">Desvio z: quantos desvios-padrão a frequência está do esperado (entre −2 e +2 é normal). "Chance de tanto atraso": probabilidade de uma dezena ficar esse número de concursos sem sair por puro acaso (0,9 elevado ao atraso).<br>Teste do histórico: χ² das 60 dezenas = ${megaNum(A.chi)} (se for aleatório, o esperado é ~59).</p>`;

  const p = A.premio;
  const premio = fato(p.n ? `<b>Perfil de datas.</b> Concursos com ${p.ate31} dezenas até 31 tiveram em média <b>${megaNum(p.media, 2)}</b> ganhadores na sena (${p.n} concursos), contra ${megaNum(p.geral, 2)} no geral do período.` : `<b>Perfil de datas.</b> Nenhum concurso do período teve ${p.ate31} dezenas até 31.`, 'ganhadores da sena do período') +
    `<p class="analise-nota">Quem aposta em datas concentra jogos em 1–31 e divide o prêmio com mais gente. Amostras pequenas e o volume de apostas mudou ao longo dos anos: indício, não regra.</p>`;

  el.innerHTML = `
    <div class="analise-card">
      <div class="analise-head"><span class="analise-titulo">🔎 Análise do histórico</span><span class="analise-periodo">Período: ${A.periodo} · ${A.NP} concursos</span></div>
      ${topo}
      ${sec('Onde o jogo foge do comum', linhas)}
      ${sec('Fatos do histórico', fatos)}
      ${sec('Coincidências com sorteios passados', coinc)}
      ${sec('Pares e trios', comb)}
      ${sec('Dezenas: frequência e atraso', dezTab)}
      ${sec('Perfil de prêmio', premio)}
      <p class="analise-rodape">Descritivo: mostra o que aconteceu nos sorteios, não prevê o próximo. A chance de acerto é igual para qualquer combinação.</p>
    </div>`;
}

// ── Simulador de Jogo (bolinhas) — mesma entrada de dados (universo 1-60,
// exatamente 6 números), reaproveita megasimSimularJogo/megasimRenderResultado
// do simulador por texto acima em vez de duplicar o cálculo. ────────────────
{
  const SIMBALL_MIN = 6;
  const grid = document.getElementById('simball-grid');
  const contadorEl = document.getElementById('simball-contador');
  const btnSimular = document.getElementById('simball-btn');
  const btnLimpar = document.getElementById('simball-limpar');
  const errBallEl = document.getElementById('simball-error');
  const step1El = document.getElementById('simball-step1');
  const step2El = document.getElementById('simball-step2');
  const step1LabelEl = document.getElementById('simball-step1-label');
  const step2LabelEl = document.getElementById('simball-step2-label');
  const btnNovo = document.getElementById('simball-novo');
  const selecionadas = new Set();

  function irParaPasso2() {
    step1El.style.display = 'none';
    step2El.style.display = '';
    step1LabelEl.classList.remove('active');
    step2LabelEl.classList.add('active');
    step2El.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
  function irParaPasso1() {
    step2El.style.display = 'none';
    step1El.style.display = '';
    step2LabelEl.classList.remove('active');
    step1LabelEl.classList.add('active');
  }
  btnNovo.addEventListener('click', () => {
    selecionadas.clear();
    grid.querySelectorAll('.simball-cell').forEach(cell => cell.classList.remove('selecionada'));
    atualizarContador();
    document.getElementById('simball-result').innerHTML = '';
    document.getElementById('simball-analise').innerHTML = '';
    irParaPasso1();
  });

  function atualizarContador() {
    contadorEl.textContent = `${selecionadas.size}/${SIMBALL_MIN} selecionados`;
    contadorEl.classList.toggle('completo', selecionadas.size === SIMBALL_MIN);
    btnSimular.disabled = selecionadas.size !== SIMBALL_MIN;
    grid.querySelectorAll('.simball-cell').forEach(cell => {
      const n = +cell.dataset.num;
      cell.classList.toggle('desabilitada', selecionadas.size >= SIMBALL_MIN && !selecionadas.has(n));
    });
  }

  for (let n = 1; n <= 60; n++) {
    const cell = document.createElement('div');
    cell.className = 'simball-cell';
    cell.dataset.num = String(n);
    cell.textContent = String(n).padStart(2, '0');
    cell.addEventListener('click', () => {
      if (selecionadas.has(n)) {
        selecionadas.delete(n);
        cell.classList.remove('selecionada');
      } else {
        if (selecionadas.size >= SIMBALL_MIN) return;
        selecionadas.add(n);
        cell.classList.add('selecionada');
      }
      atualizarContador();
    });
    grid.appendChild(cell);
  }
  atualizarContador();

  btnLimpar.addEventListener('click', () => {
    selecionadas.clear();
    grid.querySelectorAll('.simball-cell').forEach(cell => cell.classList.remove('selecionada'));
    atualizarContador();
    errBallEl.style.display = 'none';
    document.getElementById('simball-result').innerHTML = '';
  });

  btnSimular.addEventListener('click', () => {
    errBallEl.style.display = 'none';
    document.getElementById('simball-result').innerHTML = '';
    if (selecionadas.size !== SIMBALL_MIN) {
      errBallEl.textContent = `Selecione exatamente ${SIMBALL_MIN} dezenas.`;
      errBallEl.style.display = 'block';
      return;
    }
    const numeros = [...selecionadas].sort((a, b) => a - b);
    const bundle = bundleAtivo() || DATA;
    const sorteiosRaw = bundle.sorteios_raw || DATA.sorteios_raw;
    const sorteiosMeta = bundle.sorteios_meta || DATA.sorteios_meta || [];
    const resultado = megasimSimularJogo(numeros, sorteiosRaw, sorteiosMeta);
    megasimRenderResultado([resultado], 'simball-result');
    megaRenderAnalise(numeros, bundle, document.getElementById('simball-analise'));
    irParaPasso2();
  });
}


// ── organização das análises: essenciais, investigações e ferramentas ────────
{
  const raiz = document.getElementById('page-geral');
  const barra = document.getElementById('analise-filtros');
  if (raiz && barra) {
    const blocos = [...raiz.children].filter(el =>
      el !== barra && (el.classList.contains('grid') || el.classList.contains('kpis') || el.tagName === 'SECTION')
    );
    const essenciais = /frequência|atraso atual|pares vs|distribuição por faixa|distribuição por bloco|distribuição da soma|resumo financeiro|faixa surpresa|grade interativa/i;
    const ferramentas = /simulador de aposta|meus jogos|jogos sugeridos/i;
    blocos.forEach(el => {
      const conteudo = (el.innerText || el.textContent || '').toLowerCase();
      el.dataset.analiseGrupo = ferramentas.test(conteudo)
        ? 'ferramentas'
        : essenciais.test(conteudo) || el.classList.contains('kpis')
          ? 'essenciais'
          : 'avancadas';
    });
    barra.querySelectorAll('[data-analise-filtro]').forEach(botao => {
      botao.addEventListener('click', () => {
        const filtro = botao.dataset.analiseFiltro;
        barra.querySelectorAll('[data-analise-filtro]').forEach(outro => {
          const ativo = outro === botao;
          outro.classList.toggle('active', ativo);
          outro.setAttribute('aria-pressed', String(ativo));
          outro.style.background = ativo ? 'var(--accent)' : 'transparent';
          outro.style.color = ativo ? '#fff' : 'var(--text)';
          outro.style.borderColor = ativo ? 'var(--accent)' : 'var(--border)';
        });
        blocos.forEach(el => {
          el.style.display = filtro === 'todas' || el.dataset.analiseGrupo === filtro ? '' : 'none';
        });
      });
    });
  }
}

// ── abas de página: Visão Geral / Blocos / Histórico ─────────────────────────
{
  const paginas = [
    { tab: 'page-tab-simulador', pagina: 'page-simulador' },
    { tab: 'page-tab-geral', pagina: 'page-geral' },
    { tab: 'page-tab-blocos', pagina: 'page-blocos' },
    { tab: 'page-tab-historico', pagina: 'page-historico' },
  ];
  paginas.forEach(({ tab, pagina }, indice) => {
    const botao = document.getElementById(tab);
    botao.addEventListener('click', () => {
      paginas.forEach(({ tab: t2, pagina: p2 }) => {
        const ativa = t2 === tab;
        const elTab = document.getElementById(t2);
        elTab.classList.toggle('active', ativa);
        elTab.setAttribute('aria-selected', String(ativa));
        elTab.tabIndex = ativa ? 0 : -1;
        document.getElementById(p2).style.display = ativa ? '' : 'none';
      });
      if (tab === 'page-tab-historico') inicializarHistorico();
    });
    botao.addEventListener('keydown', (evento) => {
      if (evento.key !== 'ArrowRight' && evento.key !== 'ArrowLeft') return;
      evento.preventDefault();
      const direcao = evento.key === 'ArrowRight' ? 1 : -1;
      const proximo = (indice + direcao + paginas.length) % paginas.length;
      const proximoBotao = document.getElementById(paginas[proximo].tab);
      proximoBotao.focus();
      proximoBotao.click();
    });
  });
}

// ── Blocos por período (heatmap mensal — Melhoria 4: histórico completo só em
// "Todos"; condensado aos meses do período ativo quando há filtro de ano/
// semestre/trimestre/bimestre; oculto quando o filtro já é 1 mês só) ─────────
function anoDoPeriodo(periodoId) {
  if (periodoId === '__todos__') return null;
  return periodoId.split('-')[0];
}
function ehPeriodoMesUnico(periodoId) {
  return /-M\d{2}$/.test(periodoId);
}
function desenharTabelaBlocosMensal(dados) {
  const el = document.getElementById('blocos-heatmap-periodo');
  const nomes = ['A','B','C','D','E','F'];
  el.innerHTML = '';
  if (!dados.length) {
    el.innerHTML = '<p style="color:var(--muted)">Sem dados.</p>';
    return;
  }
  const todasMedias = dados.flatMap(d => d.medias);
  const ordenado = [...todasMedias].sort((a, b) => a - b);
  const percentilDaMedia = (v) => ordenado.length > 1 ? ordenado.indexOf(v) / (ordenado.length - 1) : 0;
  const table = document.createElement('table');
  table.innerHTML = `<thead><tr><th>Mês</th>${nomes.map(n => `<th>${n}</th>`).join('')}</tr></thead>`;
  const tbody = document.createElement('tbody');
  dados.forEach(d => {
    const tr = document.createElement('tr');
    let celulas = `<td style="color:var(--muted)">${d.periodo}</td>`;
    d.medias.forEach(v => {
      const p = percentilDaMedia(v);
      const { bg, fg } = stopFor(p);
      celulas += `<td style="background:${bg}; color:${fg}; font-family:var(--font-mono); text-align:center;">${v}</td>`;
    });
    tr.innerHTML = celulas;
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  el.appendChild(table);
}

function renderBlocosMensal(periodoId) {
  const wrap = document.getElementById('blocos-mensal-wrap');
  const tituloEl = document.getElementById('blocos-heatmap-titulo');

  if (ehPeriodoMesUnico(periodoId)) {
    wrap.style.display = 'none';
    return;
  }
  wrap.style.display = '';

  let dados = DATA.blocos_periodo || [];
  let titulo = '🗓️ Média por mês — histórico completo';
  if (periodoId !== '__todos__') {
    const ano = anoDoPeriodo(periodoId);
    dados = dados.filter(d => d.periodo.startsWith(ano + '-'));
    titulo = '🗓️ Blocos no período selecionado';
  }
  tituloEl.textContent = titulo;
  desenharTabelaBlocosMensal(dados);
}

function renderBlocosMensalMulti(anos) {
  const wrap = document.getElementById('blocos-mensal-wrap');
  const tituloEl = document.getElementById('blocos-heatmap-titulo');
  wrap.style.display = '';
  const anosSet = new Set(anos);
  const dados = (DATA.blocos_periodo || []).filter(d => anosSet.has(d.periodo.split('-')[0]));
  tituloEl.textContent = '🗓️ Blocos no período selecionado';
  desenharTabelaBlocosMensal(dados);
}

// ── Sorteios repetidos (curiosidade — sempre histórico completo) ─────────────
{
  const el = document.getElementById('repeticoes-conteudo');
  const reps = DATA.repeticoes || [];
  const prob = DATA.prob_repeticao_pct;
  const totalComb = DATA.total_combinacoes;
  const probTxt = totalComb
    ? `A probabilidade de pelo menos 1 repetição depois de ${DATA.meta.total} sorteios é de aproximadamente ${prob}% (1 em ${totalComb.toLocaleString('pt-BR')} combinações possíveis).`
    : '';
  if (!reps.length) {
    el.innerHTML = `
      <div class="repet-ok">
        <span class="icone">✅</span>
        <div>
          <p>Nenhum sorteio idêntico encontrado em ${DATA.meta.total} concursos analisados.</p>
          <p class="prob">${probTxt}</p>
        </div>
      </div>`;
  } else {
    let html = `<p style="color:var(--muted); font-size:12px; margin-bottom:14px;">${reps.length} ocorrência${reps.length === 1 ? '' : 's'} encontrada${reps.length === 1 ? '' : 's'}. ${probTxt}</p>`;
    reps.forEach((rep, i) => {
      const dezenasTxt = rep.numeros.map(n => String(n).padStart(2, '0')).join(' · ');
      const sorteiosHtml = rep.sorteios.map(s => `<div class="repet-sorteio">→ Concurso <b>${s.concurso}</b> (${s.data})</div>`).join('');
      html += `
        <div class="repet-item">
          <div class="repet-item-titulo">Ocorrência ${i + 1} — sorteado ${rep.vezes}x</div>
          <div class="repet-numeros">${dezenasTxt}</div>
          ${sorteiosHtml}
        </div>`;
    });
    el.innerHTML = html;
  }
}

// ── Histórico — árvore Ano → Mês → Sorteio ───────────────────────────────────

function expandirEl(el) {
  el.style.maxHeight = el.scrollHeight + 'px';
  const onEnd = (ev) => {
    if (ev.propertyName && ev.propertyName !== 'max-height') return;
    el.style.maxHeight = 'none';
    el.removeEventListener('transitionend', onEnd);
  };
  el.addEventListener('transitionend', onEnd);
}

function colapsarEl(el) {
  if (el.style.maxHeight === 'none' || el.style.maxHeight === '') {
    el.style.maxHeight = el.scrollHeight + 'px';
  }
  requestAnimationFrame(() => {
    requestAnimationFrame(() => { el.style.maxHeight = '0px'; });
  });
}

function abrirContainer(container) {
  if (container.style.maxHeight === 'none') return;
  const header = container.previousElementSibling;
  header.querySelector('.hist-arrow').classList.add('open');
  expandirEl(container);
}

function formatarMoedaHist(v) {
  return v == null ? '—' : v.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });
}

function formatarDataExtenso(iso) {
  const [ano, mes, dia] = iso.split('-');
  const MESES = ['janeiro','fevereiro','março','abril','maio','junho','julho','agosto','setembro','outubro','novembro','dezembro'];
  return `${dia} de ${MESES[+mes - 1]} de ${ano}`;
}

function construirDetalheSorteio(s) {
  const div = document.createElement('div');
  div.className = 'hist-detail-inner';
  const tags = s.dezenas.map(n => `<span class="hist-badge">${String(n).padStart(2,'0')}</span>`).join('');
  div.innerHTML = `
    <div class="hist-detail-titulo">Concurso ${s.concurso} — ${s.dia_semana}, ${formatarDataExtenso(s.data_iso)}</div>
    <div class="hist-badges">${tags}</div>
    <div class="hist-detail-meta">
      <div>Acumulado: <b>${s.acumulado ? 'Sim' : 'Não'}</b></div>
      <div>Ganhadores: <b>${s.ganhadores != null ? s.ganhadores : '—'}</b></div>
      <div>Prêmio: <b>${formatarMoedaHist(s.premio)}</b></div>
    </div>`;
  return div;
}

function construirLinhaSorteio(s) {
  const row = document.createElement('div');
  row.className = 'hist-sorteio-row';
  row.dataset.concurso = s.concurso;
  row.dataset.dezenas = s.dezenas.join(',');
  const arrow = document.createElement('span');
  arrow.className = 'hist-arrow';
  arrow.textContent = '▶';
  row.appendChild(arrow);

  const texto = document.createElement('span');
  texto.innerHTML = `${s.data_br} &nbsp;<span class="hist-concurso">Concurso ${s.concurso}</span>`;
  row.appendChild(texto);

  const detalhe = document.createElement('div');
  detalhe.className = 'hist-sorteio-detail';
  let construido = false;

  function abrir() {
    if (!construido) {
      detalhe.appendChild(construirDetalheSorteio(s));
      construido = true;
    }
    arrow.classList.add('open');
    expandirEl(detalhe);
  }
  function fechar() {
    arrow.classList.remove('open');
    colapsarEl(detalhe);
  }
  row.addEventListener('click', () => {
    arrow.classList.contains('open') ? fechar() : abrir();
  });
  row._abrirDetalheHist = abrir;

  return { row, detalhe };
}

function construirMes(anoKey, mesKey, mesNode, frag) {
  const mesDiv = document.createElement('div');
  mesDiv.className = 'hist-mes';
  mesDiv.dataset.ano = anoKey;
  mesDiv.dataset.mes = mesKey;

  const header = document.createElement('div');
  header.className = 'hist-mes-header';
  const arrow = document.createElement('span');
  arrow.className = 'hist-arrow';
  arrow.textContent = '▶';
  header.appendChild(arrow);
  const titulo = document.createElement('span');
  titulo.className = 'hist-titulo';
  titulo.textContent = mesNode.label;
  header.appendChild(titulo);
  const contador = document.createElement('span');
  contador.className = 'hist-contador';
  contador.textContent = `${mesNode.label} ${anoKey} — ${mesNode.total} sorteios`;
  header.appendChild(contador);
  mesDiv.appendChild(header);

  const sorteiosDiv = document.createElement('div');
  sorteiosDiv.className = 'hist-sorteios';
  const sorteiosFrag = document.createDocumentFragment();
  mesNode.sorteios.forEach(s => {
    const { row, detalhe } = construirLinhaSorteio(s);
    sorteiosFrag.appendChild(row);
    sorteiosFrag.appendChild(detalhe);
  });
  sorteiosDiv.appendChild(sorteiosFrag);
  mesDiv.appendChild(sorteiosDiv);

  header.addEventListener('click', () => {
    const aberto = arrow.classList.contains('open');
    arrow.classList.toggle('open', !aberto);
    aberto ? colapsarEl(sorteiosDiv) : expandirEl(sorteiosDiv);
  });

  frag.appendChild(mesDiv);
  return { arrow, sorteiosDiv };
}

function construirAno(anoKey, anoNode, raizFrag, expandidoPorPadrao) {
  const anoDiv = document.createElement('div');
  anoDiv.className = 'hist-ano';

  const header = document.createElement('div');
  header.className = 'hist-ano-header';
  const arrow = document.createElement('span');
  arrow.className = 'hist-arrow';
  arrow.textContent = '▶';
  header.appendChild(arrow);
  const titulo = document.createElement('span');
  titulo.className = 'hist-titulo';
  titulo.textContent = anoKey;
  header.appendChild(titulo);
  const contador = document.createElement('span');
  contador.className = 'hist-contador';
  contador.textContent = `${anoKey} — ${anoNode.total} sorteios`;
  header.appendChild(contador);
  anoDiv.appendChild(header);

  const mesesDiv = document.createElement('div');
  mesesDiv.className = 'hist-meses';
  const mesesFrag = document.createDocumentFragment();
  const mesesKeys = Object.keys(anoNode.meses).sort().reverse();
  const mesesInfo = mesesKeys.map(mesKey => construirMes(anoKey, mesKey, anoNode.meses[mesKey], mesesFrag));
  mesesDiv.appendChild(mesesFrag);
  anoDiv.appendChild(mesesDiv);

  header.addEventListener('click', () => {
    const aberto = arrow.classList.contains('open');
    arrow.classList.toggle('open', !aberto);
    aberto ? colapsarEl(mesesDiv) : expandirEl(mesesDiv);
  });

  raizFrag.appendChild(anoDiv);

  if (expandidoPorPadrao) {
    arrow.classList.add('open');
    mesesDiv.style.maxHeight = 'none';
    if (mesesInfo.length) {
      mesesInfo[0].arrow.classList.add('open');
      mesesInfo[0].sorteiosDiv.style.maxHeight = 'none';
    }
  }
}

// Meses sempre caem inteiros dentro (ou fora) de qualquer período do seletor,
// então dá pra filtrar a árvore comparando só ano+mês de cada .hist-mes.
function sorteioNoPeriodo(ano, mes, periodoId) {
  if (periodoId === '__todos__') return true;
  const m = periodoId.match(/^(\d{4})(?:-([A-Z])(\d+))?$/);
  if (!m) return false;
  const [, anoAlvo, tipo, numStr] = m;
  if (String(ano) !== anoAlvo) return false;
  if (!tipo) return true;
  const num = +numStr;
  if (tipo === 'S') return num === 1 ? mes <= 6 : mes >= 7;
  if (tipo === 'T') return Math.ceil(mes / 3) === num;
  if (tipo === 'B') return Math.ceil(mes / 2) === num;
  if (tipo === 'M') return mes === num;
  return false;
}

function aplicarFiltroPeriodoHistorico(periodoId) {
  if (!historicoInicializado) return;
  const raiz = document.getElementById('historico-arvore');
  raiz.querySelectorAll('.hist-mes').forEach(mesDiv => {
    const dentro = sorteioNoPeriodo(mesDiv.dataset.ano, +mesDiv.dataset.mes, periodoId);
    mesDiv.classList.toggle('hist-fora-periodo', !dentro);
  });
  raiz.querySelectorAll('.hist-ano').forEach(anoDiv => {
    const algumMesVisivel = [...anoDiv.querySelectorAll('.hist-mes')]
      .some(mesDiv => !mesDiv.classList.contains('hist-fora-periodo'));
    anoDiv.classList.toggle('hist-fora-periodo', !algumMesVisivel);
  });
}

function inicializarHistorico() {
  if (historicoInicializado) return;
  historicoInicializado = true;

  const h = DATA.historico;
  document.getElementById('hist-ultimo').textContent = `Concurso ${h.ultimo_concurso} — ${h.ultima_data}`;
  document.getElementById('hist-total').textContent = `${h.total} sorteios`;

  const raiz = document.getElementById('historico-arvore');
  const raizFrag = document.createDocumentFragment();
  const anosKeys = Object.keys(h.arvore).sort().reverse();
  anosKeys.forEach((anoKey, idx) => construirAno(anoKey, h.arvore[anoKey], raizFrag, idx === 0));
  raiz.appendChild(raizFrag);

  const btnExpandir = document.getElementById('hist-btn-expandir-tudo');
  btnExpandir.addEventListener('click', () => {
    const expandindo = btnExpandir.textContent === 'Expandir tudo';
    raiz.querySelectorAll('.hist-meses, .hist-sorteios').forEach(container => {
      const header = container.previousElementSibling;
      header.querySelector('.hist-arrow').classList.toggle('open', expandindo);
      container.style.maxHeight = expandindo ? 'none' : '0px';
    });
    btnExpandir.textContent = expandindo ? 'Colapsar tudo' : 'Expandir tudo';
  });

  function buscarConcurso(numero) {
    const erroEl = document.getElementById('hist-busca-erro');
    const row = raiz.querySelector(`.hist-sorteio-row[data-concurso="${numero}"]`);
    if (!row) {
      erroEl.textContent = `Concurso ${numero} não encontrado.`;
      erroEl.style.display = 'block';
      return;
    }
    erroEl.style.display = 'none';
    abrirContainer(row.closest('.hist-meses'));
    abrirContainer(row.closest('.hist-sorteios'));
    row._abrirDetalheHist();
    row.classList.add('hist-highlight');
    setTimeout(() => row.classList.remove('hist-highlight'), 1700);
    row.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  document.getElementById('hist-btn-buscar').addEventListener('click', () => {
    const v = document.getElementById('hist-busca-concurso').value.trim();
    const num = parseInt(v, 10);
    if (Number.isInteger(num)) buscarConcurso(num);
  });
  document.getElementById('hist-busca-concurso').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') document.getElementById('hist-btn-buscar').click();
  });

  function filtrarPorDezena(numero) {
    raiz.querySelectorAll('.hist-sorteio-row').forEach(row => {
      const bate = row.dataset.dezenas.split(',').map(Number).includes(numero);
      row.classList.toggle('hist-match', bate);
      row.classList.toggle('hist-filtrado-fora', !bate);
    });
    raiz.querySelectorAll('.hist-mes').forEach(mesDiv => {
      if (mesDiv.querySelector('.hist-sorteio-row.hist-match')) {
        abrirContainer(mesDiv.closest('.hist-meses'));
        abrirContainer(mesDiv.querySelector('.hist-sorteios'));
      }
    });
  }
  function limparFiltroDezena() {
    raiz.querySelectorAll('.hist-sorteio-row').forEach(row => {
      row.classList.remove('hist-match', 'hist-filtrado-fora');
    });
  }

  document.getElementById('hist-filtro-dezena').addEventListener('input', (ev) => {
    const v = ev.target.value.trim();
    if (v === '') { limparFiltroDezena(); return; }
    const num = parseInt(v, 10);
    if (Number.isInteger(num) && num >= 1 && num <= 60) filtrarPorDezena(num);
  });
  document.getElementById('hist-btn-limpar-filtro').addEventListener('click', () => {
    document.getElementById('hist-filtro-dezena').value = '';
    limparFiltroDezena();
  });

  aplicarFiltroPeriodoHistorico(periodoAtualId);
}

// ── Verificação leve de sorteios novos + botão "Atualizar dados" ────────────
// Só aparece quando o HTML foi gerado com --source supabase. O token do
// GitHub é o MESMO localStorage key do dashboard da Lotofácil (mesma origem,
// mesmo repositório) — configura uma vez, funciona nos dois dashboards.
const GH_TOKEN_KEY = 'gh_token';
function ghGetToken() { return localStorage.getItem(GH_TOKEN_KEY); }
function ghSetToken(t) { localStorage.setItem(GH_TOKEN_KEY, t); }
function ghRemoverToken() { localStorage.removeItem(GH_TOKEN_KEY); }

async function dispararWorkflow(token) {
  const repo = DATA.meta.github_repo;
  const workflow = DATA.meta.workflow_file;
  const res = await fetch(
    `https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`,
    {
      method: 'POST',
      headers: {
        'Authorization': `Bearer ${token}`,
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ ref: 'main' }),
    }
  );
  return res.status;
}

if (DATA.meta.supabase) {
  const wrap = document.getElementById('supabase-status');
  wrap.style.display = 'flex';

  const msgEl = document.createElement('span');
  msgEl.className = 'msg';
  const btnVerificar = document.createElement('button');
  btnVerificar.className = 'btn-secondary';
  btnVerificar.textContent = '🔍 Verificar novos sorteios';

  const repo = DATA.meta.github_repo;
  const dot = document.createElement('span');
  dot.className = 'gh-token-dot';
  const btnAtualizar = document.createElement('button');
  btnAtualizar.className = 'btn-primary';
  btnAtualizar.textContent = '🔄 Atualizar dados';
  btnAtualizar.title = repo
    ? 'Dispara o workflow do GitHub Actions'
    : 'Configure --github-repo ao gerar o dashboard para habilitar este botão';
  btnAtualizar.disabled = !repo;
  if (!repo) btnAtualizar.style.opacity = '0.5';

  const btnGear = document.createElement('button');
  btnGear.className = 'gh-gear-btn';
  btnGear.textContent = '⚙️';
  btnGear.title = 'Configurar token do GitHub';
  btnGear.disabled = !repo;

  const feedbackEl = document.getElementById('gh-feedback');
  const bannerEl = document.getElementById('update-banner');

  const overlay = document.getElementById('gh-modal-overlay');
  const inputToken = document.getElementById('gh-token-input');
  const btnToggleVisibility = document.getElementById('gh-token-toggle');
  const modalErro = document.getElementById('gh-modal-erro');
  const btnModalSalvar = document.getElementById('gh-modal-salvar');
  const btnModalCancelar = document.getElementById('gh-modal-cancelar');
  const btnModalRemover = document.getElementById('gh-modal-remover');

  function atualizarDot() {
    dot.classList.toggle('ativo', !!ghGetToken());
  }

  function mostrarFeedback(texto, tipo) {
    feedbackEl.textContent = texto;
    feedbackEl.className = 'gh-feedback ' + tipo;
    feedbackEl.style.display = 'block';
  }

  function abrirModal() {
    modalErro.style.display = 'none';
    inputToken.value = '';
    inputToken.type = 'password';
    btnModalRemover.style.display = ghGetToken() ? 'inline-block' : 'none';
    overlay.style.display = 'flex';
  }
  function fecharModal() {
    overlay.style.display = 'none';
  }

  btnToggleVisibility.addEventListener('click', () => {
    inputToken.type = inputToken.type === 'password' ? 'text' : 'password';
  });
  btnModalCancelar.addEventListener('click', fecharModal);
  btnModalRemover.addEventListener('click', () => {
    ghRemoverToken();
    atualizarDot();
    fecharModal();
  });
  btnModalSalvar.addEventListener('click', () => {
    const val = inputToken.value.trim();
    if (!val) {
      modalErro.textContent = 'Cole um token válido.';
      modalErro.style.display = 'block';
      return;
    }
    ghSetToken(val);
    atualizarDot();
    fecharModal();
    acionarAtualizacao();
  });
  btnGear.addEventListener('click', abrirModal);

  async function acionarAtualizacao() {
    if (!repo) return;
    const token = ghGetToken();
    if (!token) { abrirModal(); return; }

    feedbackEl.style.display = 'none';
    btnAtualizar.disabled = true;
    btnAtualizar.textContent = '⏳ Disparando...';
    try {
      const status = await dispararWorkflow(token);
      if (status === 204) {
        btnAtualizar.textContent = '✓ Atualização iniciada!';
        mostrarFeedback('O GitHub Actions está rodando. Aguarde ~2 minutos e recarregue a página para ver os dados novos.', 'ok');
      } else if (status === 401) {
        btnAtualizar.textContent = '❌ Token inválido';
        mostrarFeedback('Token inválido ou expirado. Clique em ⚙️ para configurar um novo.', 'erro');
      } else {
        btnAtualizar.textContent = '❌ Erro';
        mostrarFeedback(`Erro ao disparar o workflow (código ${status}).`, 'erro');
      }
    } catch (e) {
      btnAtualizar.textContent = '❌ Erro';
      mostrarFeedback('Erro de rede ao chamar a API do GitHub: ' + e.message, 'erro');
    } finally {
      btnAtualizar.disabled = false;
      setTimeout(() => { btnAtualizar.textContent = '🔄 Atualizar dados'; }, 5000);
    }
  }

  async function verificarNovosSorteios() {
    msgEl.textContent = 'Verificando…';
    msgEl.className = 'msg';
    const { url, anon_key } = DATA.meta.supabase;
    const tabela = DATA.meta.tabela;
    try {
      const res = await fetch(
        `${url}/rest/v1/${tabela}?select=concurso,data_br&order=concurso.desc&limit=1`,
        { headers: { apikey: anon_key, Authorization: `Bearer ${anon_key}` } }
      );
      const dados = await res.json();
      const agora = new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
      if (!res.ok || !dados || !dados.length) {
        msgEl.textContent = `Não foi possível consultar o Supabase (verificado às ${agora})`;
        bannerEl.style.display = 'none';
        return;
      }
      const ultimoRemoto = +dados[0].concurso;
      const ultimoAtual = +DATA.meta.concurso_fim;
      if (ultimoRemoto > ultimoAtual) {
        msgEl.textContent = `Novo concurso disponível: ${ultimoRemoto} (${dados[0].data_br})`;
        msgEl.className = 'msg novo';

        bannerEl.innerHTML = '';
        const texto = document.createElement('span');
        texto.textContent = `⚠️ Existe um sorteio mais recente disponível (concurso ${ultimoRemoto}, ${dados[0].data_br}). Clique em Atualizar para buscar.`;
        const btnBanner = document.createElement('button');
        btnBanner.textContent = '🔄 Atualizar agora';
        btnBanner.disabled = !repo;
        btnBanner.addEventListener('click', acionarAtualizacao);
        bannerEl.appendChild(texto);
        bannerEl.appendChild(btnBanner);
        bannerEl.style.display = 'flex';
      } else {
        msgEl.textContent = `Atualizado em ${agora} — nenhum concurso novo`;
        msgEl.className = 'msg atualizado';
        bannerEl.style.display = 'none';
      }
    } catch (e) {
      msgEl.textContent = 'Erro ao verificar: ' + e.message;
      bannerEl.style.display = 'none';
    }
  }

  btnVerificar.addEventListener('click', verificarNovosSorteios);
  btnAtualizar.addEventListener('click', acionarAtualizacao);
  atualizarDot();
  wrap.appendChild(msgEl);
  wrap.appendChild(btnVerificar);
  wrap.appendChild(dot);
  wrap.appendChild(btnAtualizar);
  wrap.appendChild(btnGear);
  verificarNovosSorteios();
}

/* Auditoria estatística específica da Mega-Sena. Usa o histórico completo
   carregado pelo gerador, sem alterar filtros nem módulos das outras modalidades. */
(function renderAuditoriaMega() {
  const draws = Array.isArray(DATA.sorteios_raw) ? DATA.sorteios_raw : [];
  const n = draws.length;
  if (!n) return;
  const el = id => document.getElementById(id);
  const fmt = (v, d=1) => Number(v).toLocaleString('pt-BR',{minimumFractionDigits:d,maximumFractionDigits:d});
  const choose = (a,b) => {
    if (b<0 || b>a) return 0;
    let r=1; for(let i=1;i<=b;i++) r=r*(a-i+1)/i; return r;
  };
  const totalComb=choose(60,6);
  const expectedPerNumber=n*0.1;
  const freq=Array(61).fill(0);
  const pairs=new Map();
  const repeatDist=Array(7).fill(0);
  const parity=Array(7).fill(0);
  const runDist={2:0,3:0,4:0,5:0,6:0};
  let sumTotal=0, sumSq=0, drawsWithRun={2:0,3:0,4:0};
  draws.forEach((raw,idx)=>{
    const a=raw.map(Number).sort((x,y)=>x-y);
    a.forEach(x=>freq[x]++);
    const evens=a.filter(x=>x%2===0).length; parity[evens]++;
    const sm=a.reduce((x,y)=>x+y,0); sumTotal+=sm; sumSq+=sm*sm;
    let run=1, has={2:false,3:false,4:false};
    for(let i=1;i<a.length;i++){
      if(a[i]===a[i-1]+1) run++;
      else { if(run>=2) {runDist[run]=(runDist[run]||0)+1; for(let k=2;k<=4;k++) if(run>=k)has[k]=true;} run=1; }
    }
    if(run>=2){runDist[run]=(runDist[run]||0)+1;for(let k=2;k<=4;k++)if(run>=k)has[k]=true;}
    for(let k=2;k<=4;k++) if(has[k]) drawsWithRun[k]++;
    for(let i=0;i<a.length;i++)for(let j=i+1;j<a.length;j++){
      const key=a[i]+'-'+a[j];pairs.set(key,(pairs.get(key)||0)+1);
    }
    if(idx>0){
      const prev=new Set(draws[idx-1].map(Number));
      repeatDist[a.filter(x=>prev.has(x)).length]++;
    }
  });
  // Há n-1 transições entre n concursos; a expectativa usa esse denominador.
  const expRep=Array(7).fill(0);
  for(let k=0;k<=6;k++) expRep[k]=choose(6,k)*choose(54,6-k)/totalComb*Math.max(0,n-1);
  el('audit-repeat').innerHTML='<p><b>'+(n-1)+'</b> transições consecutivas</p><table><tbody>'+repeatDist.map((v,k)=>'<tr><td>'+k+' repetida(s)</td><td>'+v+'</td><td>'+fmt((n>1?v/(n-1)*100:0),2)+'%</td><td style="color:var(--muted)">esp. '+fmt(expRep[k],1)+'</td></tr>').join('')+'</tbody></table>';
  const parityRows=[];
  for(let k=0;k<=6;k++){
    const expected=choose(30,k)*choose(30,6-k)/totalComb*n;
    parityRows.push('<tr><td>'+k+' pares / '+(6-k)+' ímpares</td><td>'+parity[k]+'</td><td style="color:var(--muted)">esp. '+fmt(expected,1)+'</td></tr>');
  }
  el('audit-parity').innerHTML='<table><tbody>'+parityRows.join('')+'</tbody></table>';
  const mean=sumTotal/n, variance=Math.max(0,sumSq/n-mean*mean), sd=Math.sqrt(variance);
  const sortedSums=draws.map(a=>a.reduce((x,y)=>x+Number(y),0)).sort((a,b)=>a-b); const median=n%2?sortedSums[Math.floor(n/2)]:(sortedSums[n/2-1]+sortedSums[n/2])/2;
  el('audit-sum').innerHTML='<p>Média: <b>'+fmt(mean,2)+'</b></p><p>Mediana: <b>'+fmt(median,1)+'</b></p><p>Desvio-padrão: <b>'+fmt(sd,2)+'</b></p><p>Menor / maior: <b>'+Math.min(...draws.map(a=>a.reduce((x,y)=>x+Number(y),0)))+' / '+Math.max(...draws.map(a=>a.reduce((x,y)=>x+Number(y),0)))+'</b></p>';
  const freqRows=Array.from({length:60},(_,i)=>({d:i+1,c:freq[i+1]})).sort((a,b)=>b.c-a.c);
  const freqTable='<table><thead><tr><th>Dezena</th><th>Ocorr.</th><th>Esperado</th><th>Dif.</th></tr></thead><tbody>'+freqRows.map(x=>'<tr><td>'+String(x.d).padStart(2,'0')+'</td><td>'+x.c+'</td><td>'+fmt(expectedPerNumber,1)+'</td><td>'+((x.c-expectedPerNumber)>=0?'+':'')+fmt(x.c-expectedPerNumber,1)+'</td></tr>').join('')+'</tbody></table>';
  el('audit-frequency').innerHTML=freqTable;
  const expectedPair=n*15/1770;
  const pairRows=[...pairs.entries()].map(([key,c])=>({key,c,lift:c/expectedPair})).sort((a,b)=>b.lift-a.lift);
  el('audit-pairs').innerHTML='<table><thead><tr><th>Par</th><th>Ocorr.</th><th>Esperado</th><th>Razão</th></tr></thead><tbody>'+pairRows.slice(0,15).map(x=>'<tr><td>'+x.key+'</td><td>'+x.c+'</td><td>'+fmt(expectedPair,1)+'</td><td>'+fmt(x.lift,2)+'×</td></tr>').join('')+'</tbody></table><p style="font-size:11px;color:var(--muted);margin-top:8px;">Exibe os 15 pares mais recorrentes. A razão compara o observado com '+fmt(expectedPair,1)+' ocorrências esperadas por par.</p>';
  el('audit-runs').innerHTML='<p>Concursos com pelo menos um par consecutivo: <b>'+drawsWithRun[2]+'</b> ('+fmt(drawsWithRun[2]/n*100,2)+'%)</p><p>Com trinca consecutiva: <b>'+drawsWithRun[3]+'</b> ('+fmt(drawsWithRun[3]/n*100,2)+'%)</p><p>Com sequência de quatro ou mais: <b>'+drawsWithRun[4]+'</b> ('+fmt(drawsWithRun[4]/n*100,2)+'%)</p><p style="color:var(--muted);font-size:12px;">Total de sequências encontradas: '+Object.keys(runDist).map(k=>k+' dezenas: '+(runDist[k]||0)).join(' · ')+'</p>';
})();

</script>
</body>
</html>
"""


def gerar_html(rows: list[dict], output: str, fonte_supabase: dict | None = None, github_repo: str | None = None):
    sorteios = [dezenas(r) for r in rows]
    n = len(sorteios)

    freq = calc_frequencia(sorteios)
    atraso = calc_atraso(sorteios)
    pi = calc_pares_impares(sorteios)
    faixas = calc_faixas(sorteios)
    somas = calc_soma(sorteios)
    cooc = calc_coocorrencia(sorteios, top_n=20)
    dist_tam, top_por_tam = calc_sequencias_consecutivas(sorteios)
    tendencia = calc_tendencia(sorteios, janela=30)
    repeticao_anterior = calc_repeticao_anterior(sorteios)
    ciclo_medio = calc_ciclo_medio(sorteios)
    cooc_completo = calc_coocorrencia_completa(sorteios)
    anticorrelacao = calc_anticorrelacao(cooc_completo, bottom_n=15)

    blocos = calc_blocos_bundle(rows, sorteios)
    blocos_periodo = calc_blocos_periodo(rows, sorteios)
    periodos, periodos_disponiveis = gerar_periodos(rows, sorteios)
    historico = calc_historico(rows, sorteios)
    financeiro = calc_financeiro(rows)
    meus_jogos = calc_jogos_financeiro_mega(JOGOS_MEGA, rows, sorteios) if JOGOS_MEGA else None
    repeticoes = detectar_repeticoes(rows)
    prob_repeticao_pct = prob_repeticao(n, TOTAL_COMBINACOES)

    data = {
        "meta": {
            "total": n,
            "inicio": rows[0]["data"],
            "fim": rows[-1]["data"],
            "concurso_ini": rows[0]["concurso"],
            "concurso_fim": rows[-1]["concurso"],
            "supabase": fonte_supabase,
            "github_repo": github_repo,
            "tabela": "megasena_sorteios",
            "workflow_file": "megasena_atualizar.yml",
        },
        "frequencia": {d: c for d, c in freq.items()},
        "atraso": atraso,
        "pares_impares": pi,
        "faixas": faixas,
        "somas": somas,
        "coocorrencia": [[[a, b], c] for (a, b), c in cooc],
        "seq_dist_tamanho": {str(k): v for k, v in sorted(dist_tam.items())},
        "seq_top_por_tamanho": {str(k): v for k, v in top_por_tam.items()},
        "tendencia": tendencia,
        "repeticao_anterior": repeticao_anterior,
        "ciclo_medio": ciclo_medio,
        "anticorrelacao": [[[a, b], c] for (a, b), c in anticorrelacao],
        "sorteios_raw": sorteios,
        "sorteios_meta": [_meta_sorteio(r) for r in rows],
        "blocos": blocos,
        "blocos_periodo": blocos_periodo,
        "periodos": periodos,
        "periodos_disponiveis": periodos_disponiveis,
        "historico": historico,
        "financeiro": financeiro,
        "meus_jogos": meus_jogos,
        "repeticoes": repeticoes,
        "prob_repeticao_pct": prob_repeticao_pct,
        "total_combinacoes": TOTAL_COMBINACOES,
        # dict de jogos cru (não por período) — usado pelo JS pra recalcular o
        # card financeiro de "Meus jogos" quando 2+ anos são selecionados no
        # filtro multi-ano (Melhoria 2)
        "jogos_config": JOGOS_MEGA or {},
    }

    from datetime import datetime
    titulo = f"{n} sorteios — concursos {rows[0]['concurso']} a {rows[-1]['concurso']}"
    subtitulo = f"Concurso {rows[-1]['concurso']} · {rows[-1]['data']} · {n} sorteios analisados"
    gerado_em = f"Gerado em {datetime.now().strftime('%d/%m/%Y %H:%M')}"

    html = (HTML_TEMPLATE
            .replace("{titulo}", titulo)
            .replace("{subtitulo}", subtitulo)
            .replace("{gerado_em}", gerado_em)
            .replace("{data_json}", json.dumps(data, ensure_ascii=False)))

    with open(output, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"✓ Dashboard salvo em '{output}'  ({n} sorteios)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Gera BI HTML dos sorteios da Mega-Sena")
    parser.add_argument("--db", default=None, help="Caminho do banco SQLite (megasena.db)")
    parser.add_argument("--source", choices=["supabase"], default=None,
                         help="Ler direto do Supabase em vez do SQLite local")
    parser.add_argument("--supabase-url", default=None)
    parser.add_argument("--supabase-key", default=None, help="SUPABASE_ANON_KEY (leitura pública)")
    parser.add_argument("--periodo", default=None, help="Filtra por ano (ex: 2025) ou prefixo ISO (ex: 2025-06)")
    parser.add_argument("--output", default="megasena.html", help="Arquivo HTML de saída")
    parser.add_argument("--github-repo", default="andrevisc-1209/lotofacil-bi",
                         help="dono/repositorio — usado só pelo botão 'Atualizar dados'")
    args = parser.parse_args()

    fonte_supabase = None

    if args.source == "supabase":
        import megasena_db
        url = args.supabase_url
        key = args.supabase_key
        if not (url and key):
            env_url, env_key = megasena_db.carregar_credenciais_supabase()
            url = url or env_url
            key = key or env_key
        if not (url and key):
            print("SUPABASE_URL e SUPABASE_ANON_KEY precisam estar configurados "
                  "(--supabase-url/--supabase-key, variável de ambiente ou .env).")
            exit(1)
        db = megasena_db.Database.supabase(url, key)
        rows = carregar_de_database(db)
        db.fechar()
        print(f"Carregados {len(rows)} sorteios do Supabase.")
        fonte_supabase = {"url": url, "anon_key": key}
    elif args.db:
        if not Path(args.db).exists():
            print(f"Banco '{args.db}' não encontrado. Rode primeiro: python megasena_atualizar.py --init-all")
            exit(1)
        import megasena_db
        db = megasena_db.Database.sqlite(args.db)
        rows = carregar_de_database(db)
        db.fechar()
        print(f"Carregados {len(rows)} sorteios de '{args.db}'.")
    else:
        print("Especifique --db <arquivo.db> ou --source supabase.")
        exit(1)

    if not rows:
        print("Nenhum sorteio encontrado na fonte de dados. Rode megasena_atualizar.py primeiro.")
        exit(1)

    if args.periodo:
        rows = filtrar_por_periodo(rows, args.periodo)
        print(f"Filtrado para o período '{args.periodo}': {len(rows)} sorteios.")
        if not rows:
            print("Nenhum sorteio encontrado para esse período.")
            exit(1)

    gerar_html(rows, args.output, fonte_supabase=fonte_supabase, github_repo=args.github_repo)
