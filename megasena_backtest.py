#!/usr/bin/env python3
"""
Backtest temporal da Mega-Sena, sem vazamento de dados.

Para cada concurso de teste, escolhe as 6 dezenas mais frequentes apenas nos
últimos N concursos anteriores e mede os acertos no concurso seguinte.
A referência aleatória é a distribuição hipergeométrica exata:
P(K=k)=C(6,k) C(54,6-k) / C(60,6), com E[K]=0,6.

Uso:
    python megasena_backtest.py historico.csv --windows 30 100 300
    python megasena_backtest.py historico.csv --output backtest.csv

O resultado é diagnóstico retrospectivo, não recomendação de aposta.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter
from pathlib import Path

COLUNAS = [f"d{i:02d}" for i in range(1, 7)]


def carregar(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        faltantes = [c for c in ["concurso", "data", *COLUNAS] if c not in (reader.fieldnames or [])]
        if faltantes:
            raise ValueError("Colunas ausentes no CSV: " + ", ".join(faltantes))
        rows = list(reader)

    rows.sort(key=lambda r: int(r["concurso"]))
    concursos = [int(r["concurso"]) for r in rows]
    if len(set(concursos)) != len(concursos):
        raise ValueError("Há concursos duplicados no arquivo.")
    if any(b <= a for a, b in zip(concursos, concursos[1:])):
        raise ValueError("A ordem dos concursos é inválida.")

    resultado = []
    for row in rows:
        nums = [int(row[c]) for c in COLUNAS]
        if len(set(nums)) != 6 or any(n < 1 or n > 60 for n in nums):
            raise ValueError(f"Concurso {row['concurso']}: esperado 6 dezenas distintas entre 1 e 60.")
        resultado.append({"concurso": int(row["concurso"]), "data": row["data"], "dezenas": sorted(nums)})
    return resultado


def p_normal_bilateral(z: float) -> float:
    return math.erfc(abs(z) / math.sqrt(2))


def backtest(rows: list[dict], janela: int) -> dict:
    if janela < 1 or janela >= len(rows):
        raise ValueError(f"Janela {janela} inválida para {len(rows)} concursos.")

    hits = []
    for i in range(janela, len(rows)):
        historico = rows[i - janela:i]
        freq = Counter(n for r in historico for n in r["dezenas"])
        # Desempate estável: menor dezena primeiro.
        escolhidas = sorted(range(1, 61), key=lambda n: (-freq[n], n))[:6]
        resultado = set(rows[i]["dezenas"])
        hits.append(len(set(escolhidas) & resultado))

    n = len(hits)
    media = sum(hits) / n
    # Variância exata da hipergeométrica (N=60, K=6, amostra=6).
    variancia = 6 * (6 / 60) * (1 - 6 / 60) * ((60 - 6) / (60 - 1))
    erro_padrao = math.sqrt(variancia / n)
    z = (media - 0.6) / erro_padrao
    return {
        "janela": janela,
        "concursos_teste": n,
        "primeiro_concurso_teste": rows[janela]["concurso"],
        "ultimo_concurso_teste": rows[-1]["concurso"],
        "media_acertos": round(media, 5),
        "media_aleatoria_esperada": 0.6,
        "diferenca": round(media - 0.6, 5),
        "distribuicao_acertos": {str(k): hits.count(k) for k in range(7)},
        "percentual_zero_acertos": round(hits.count(0) / n * 100, 2),
        "percentual_dois_ou_mais": round(sum(h >= 2 for h in hits) / n * 100, 2),
        "z_aproximado": round(z, 4),
        "p_bilateral_aproximado": round(p_normal_bilateral(z), 6),
        "observacao": "p-valor exploratório; não prova vantagem preditiva",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Backtest temporal de frequência da Mega-Sena.")
    parser.add_argument("csv", type=Path, help="CSV exportado do histórico da Mega-Sena")
    parser.add_argument("--windows", nargs="+", type=int, default=[30, 100, 300])
    parser.add_argument("--output", type=Path, help="CSV opcional com resultados resumidos")
    args = parser.parse_args()

    try:
        rows = carregar(args.csv)
        if len(rows) < 2:
            raise ValueError("O arquivo precisa ter ao menos dois concursos.")
        resultados = [backtest(rows, w) for w in args.windows]
        # Correção de Bonferroni para as janelas testadas simultaneamente.
        m = len(resultados)
        for r in resultados:
            r["p_bonferroni"] = round(min(1.0, r["p_bilateral_aproximado"] * m), 6)
    except (OSError, ValueError, KeyError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 2

    print(json.dumps({
        "historico": {
            "total_concursos": len(rows),
            "primeiro": rows[0]["concurso"],
            "ultimo": rows[-1]["concurso"],
            "data_inicial": rows[0]["data"],
            "data_final": rows[-1]["data"],
        },
        "estrategia": "top 6 dezenas mais frequentes na janela imediatamente anterior",
        "baseline": "0,6 acerto médio por jogo simples de 6 dezenas, sob sorteio uniforme",
        "resultados": resultados,
    }, ensure_ascii=False, indent=2))

    if args.output:
        campos = [
            "janela", "concursos_teste", "primeiro_concurso_teste", "ultimo_concurso_teste",
            "media_acertos", "media_aleatoria_esperada", "diferenca",
            "percentual_zero_acertos", "percentual_dois_ou_mais",
            "z_aproximado", "p_bilateral_aproximado", "p_bonferroni",
        ]
        with args.output.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=campos)
            writer.writeheader()
            writer.writerows({k: r[k] for k in campos} for r in resultados)
        print(f"\nCSV salvo em: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
