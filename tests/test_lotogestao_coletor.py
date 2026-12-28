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

    def test_concurso_especifico_prefere_fonte_com_rateio(self):
        # LotoQuant devolve o resultado mas sem rateio; Guidi tem. Deve usar Guidi.
        resposta_sem_rateio = {**_resp(3093), "listaRateioPremio": []}
        resposta_com_rateio = {**_resp(3093), "listaRateioPremio": [
            {"faixa": 1, "numeroDeGanhadores": 1, "valorPremio": 15317036.35},
        ]}
        with patch.object(lotogestao_coletor, "_fetch_lotogestao", side_effect=RuntimeError("404")), \
             patch.object(lotogestao_coletor, "_fetch_lotoquant", return_value=resposta_sem_rateio), \
             patch.object(lotogestao_coletor, "_fetch_guidi", return_value=resposta_com_rateio):
            obj = lotogestao_coletor.fetch_concurso("megasena", 3093)
        self.assertEqual(obj["listaRateioPremio"][0]["valorPremio"], 15317036.35)

    def test_concurso_especifico_aceita_sem_rateio_se_nenhum_tem(self):
        # Todos respondem sem rateio: aceita a primeira que vier, pra não travar
        # concursos antigos que não têm detalhamento de prêmio em nenhuma fonte.
        resp = {**_resp(1234), "listaRateioPremio": []}
        with patch.object(lotogestao_coletor, "_fetch_lotogestao", return_value=resp), \
             patch.object(lotogestao_coletor, "_fetch_lotoquant", return_value=resp), \
             patch.object(lotogestao_coletor, "_fetch_guidi", return_value=resp):
            obj = lotogestao_coletor.fetch_concurso("megasena", 1234)
        self.assertEqual(obj["numero"], 1234)
        self.assertEqual(obj["listaRateioPremio"], [])


if __name__ == "__main__":
    unittest.main()
