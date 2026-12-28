"""Re-ingere no Supabase os concursos cujo valor de prêmio ficou null — útil
depois de corrigir uma falha de parsing na coleta. Idempotente (upsert)."""
from __future__ import annotations
import json, os, sys
from urllib.request import Request, urlopen

from lotogestao_coletor import fetch_concurso
import lotofacil_db, megasena_db, lotomania_db, duplasena_db

JOGOS = [
    # (slug_coletor, modulo_db, tabela_supabase, coluna_pra_detectar_null)
    ("lotofacil", lotofacil_db, "sorteios",            "valor_premio"),
    ("megasena",  megasena_db,  "megasena_sorteios",   "valor_premio"),
    ("lotomania", lotomania_db, "lotomania_sorteios",  "valor_premio"),
    ("duplasena", duplasena_db, "duplasena_sorteios",  "valor_sena1"),
]


def _concursos_sem_premio(db, tabela: str, coluna: str, chave: str, url: str) -> list[int]:
    req = Request(
        f"{url}/rest/v1/{tabela}?select=concurso&{coluna}=is.null&order=concurso.asc",
        headers={"apikey": chave, "Authorization": f"Bearer {chave}"},
    )
    with urlopen(req, timeout=30) as r:
        return [row["concurso"] for row in json.loads(r.read())]


def main():
    url, _ = lotofacil_db.carregar_credenciais_supabase(".")
    chave = lotofacil_db.carregar_credencial_service_key(".")
    if not url or not chave:
        print("SUPABASE_URL/SUPABASE_SERVICE_KEY não configurados.", file=sys.stderr)
        sys.exit(1)

    total_atualizado = 0
    for slug, mod, tabela, coluna in JOGOS:
        numeros = _concursos_sem_premio(None, tabela, coluna, chave, url)
        if not numeros:
            print(f"[{slug}] nenhum concurso sem prêmio.")
            continue
        print(f"[{slug}] reprocessando {len(numeros)} concurso(s): {numeros[0]}..{numeros[-1]}")
        registros, falhados = [], []
        for n in numeros:
            data = fetch_concurso(slug, n)
            if not data or not data.get("listaRateioPremio"):
                falhados.append(n)
                continue
            registros.append(mod.montar_linha(data))
        if registros:
            db = mod.Database.supabase(url, chave)
            inseridos = db.inserir_sorteios(registros)
            db.fechar()
            total_atualizado += inseridos
            print(f"[{slug}] upsert: {inseridos} linha(s) atualizada(s).")
        if falhados:
            print(f"[{slug}] [aviso] sem rateio em nenhuma fonte: {falhados}")

    print(f"\nFim. Total: {total_atualizado} linha(s) atualizada(s).")


if __name__ == "__main__":
    main()
