"""Garante que fetch_concurso(numero=None) consulta todas as fontes e devolve a
mais recente — senão o atualizador ignora concursos novos quando a fonte
primária está defasada."""
import unittest
from unittest.mock import patch

import lotogestao_coletor


def _resp(numero):
    return {
        "numero": numero,
        "dataApuracao": "01/01/2026",
        "acumulado": False,
        "listaDezenas": [str(i) for i in range(1, 7)],
        "dezenasSorteadasOrdemSorteio": [str(i) for i in range(1, 7)],
        "listaDezenasSegundoSorteio": [],
        "listaRateioPremio": [],
    }


class FetchUltimoConsultaTodasFontesTest(unittest.TestCase):
    def test_ultimo_usa_fonte_com_maior_numero(self):
        # Simula o bug real: LotoGestão respondendo com sucesso mas defasada.
        with patch.object(lotogestao_coletor, "_fetch_lotogestao", return_value=_resp(3091)), \
             patch.object(lotogestao_coletor, "_fetch_lotoquant", return_value=_resp(3093)), \
             patch.object(lotogestao_coletor, "_fetch_guidi", return_value=_resp(3091)):
            obj = lotogestao_coletor.fetch_concurso("megasena", None)
        self.assertEqual(obj["numero"], 3093)

    def test_ultimo_ignora_fontes_que_falham(self):
        with patch.object(lotogestao_coletor, "_fetch_lotogestao", side_effect=RuntimeError("500")), \
             patch.object(lotogestao_coletor, "_fetch_lotoquant", return_value=_resp(3093)), \
             patch.object(lotogestao_coletor, "_fetch_guidi", side_effect=RuntimeError("timeout")):
            obj = lotogestao_coletor.fetch_concurso("megasena", None)
        self.assertEqual(obj["numero"], 3093)

    def test_ultimo_retorna_none_quando_todas_falham(self):
        with patch.object(lotogestao_coletor, "_fetch_lotogestao", side_effect=RuntimeError("a")), \
             patch.object(lotogestao_coletor, "_fetch_lotoquant", side_effect=RuntimeError("b")), \
             patch.object(lotogestao_coletor, "_fetch_guidi", side_effect=RuntimeError("c")):
            self.assertIsNone(lotogestao_coletor.fetch_concurso("megasena", None))

    def test_concurso_especifico_mantem_fallback_sequencial(self):
        # Se a primária falha, cai pra secundária; não consulta todas em paralelo.
        chamadas = []

        def primaria(jogo, numero):
            chamadas.append("primaria")
            raise RuntimeError("404")

        def secundaria(jogo, numero):
            chamadas.append("secundaria")
            return _resp(numero)

        def terciaria(jogo, numero):
            chamadas.append("terciaria")
            return _resp(numero)

        with patch.object(lotogestao_coletor, "_fetch_lotogestao", side_effect=primaria), \
             patch.object(lotogestao_coletor, "_fetch_lotoquant", side_effect=secundaria), \
             patch.object(lotogestao_coletor, "_fetch_guidi", side_effect=terciaria):
            obj = lotogestao_coletor.fetch_concurso("megasena", 3093)
        self.assertEqual(obj["numero"], 3093)
        self.assertEqual(chamadas, ["primaria", "secundaria"])


if __name__ == "__main__":
    unittest.main()
