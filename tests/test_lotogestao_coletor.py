"""Garante que fetch_concurso consulta todas as fontes certo — pra "último"
devolve o mais recente, e pra concurso específico prefere a fonte com rateio."""
import unittest
from contextlib import ExitStack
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


FONTES = ["_fetch_caixa", "_fetch_lotogestao", "_fetch_lotoquant", "_fetch_guidi"]


def _mock_fontes(stack, **respostas):
    """Mock cada fonte em FONTES; respostas é um dict {nome: return_value ou side_effect}."""
    for nome in FONTES:
        valor = respostas.get(nome)
        if isinstance(valor, Exception) or (isinstance(valor, type) and issubclass(valor, BaseException)):
            stack.enter_context(patch.object(lotogestao_coletor, nome, side_effect=valor))
        else:
            stack.enter_context(patch.object(lotogestao_coletor, nome, return_value=valor))


class FetchUltimoConsultaTodasFontesTest(unittest.TestCase):
    def test_ultimo_usa_fonte_com_maior_numero(self):
        # Simula o bug real: todas respondem, mas uma está à frente.
        with ExitStack() as stack:
            _mock_fontes(stack,
                _fetch_caixa=_resp(3091),
                _fetch_lotogestao=_resp(3091),
                _fetch_lotoquant=_resp(3093),
                _fetch_guidi=_resp(3091),
            )
            obj = lotogestao_coletor.fetch_concurso("megasena", None)
        self.assertEqual(obj["numero"], 3093)

    def test_ultimo_ignora_fontes_que_falham(self):
        with ExitStack() as stack:
            _mock_fontes(stack,
                _fetch_caixa=RuntimeError("timeout"),
                _fetch_lotogestao=RuntimeError("500"),
                _fetch_lotoquant=_resp(3093),
                _fetch_guidi=RuntimeError("geo"),
            )
            obj = lotogestao_coletor.fetch_concurso("megasena", None)
        self.assertEqual(obj["numero"], 3093)

    def test_ultimo_retorna_none_quando_todas_falham(self):
        with ExitStack() as stack:
            _mock_fontes(stack,
                _fetch_caixa=RuntimeError("a"),
                _fetch_lotogestao=RuntimeError("b"),
                _fetch_lotoquant=RuntimeError("c"),
                _fetch_guidi=RuntimeError("d"),
            )
            self.assertIsNone(lotogestao_coletor.fetch_concurso("megasena", None))

    def test_concurso_especifico_prefere_fonte_com_rateio(self):
        # LotoQuant devolve o resultado mas sem rateio; Caixa tem. Deve usar Caixa.
        resposta_sem = {**_resp(3093), "listaRateioPremio": []}
        resposta_com = {**_resp(3093), "listaRateioPremio": [
            {"faixa": 1, "numeroDeGanhadores": 1, "valorPremio": 15317036.35},
        ]}
        with ExitStack() as stack:
            _mock_fontes(stack,
                _fetch_caixa=resposta_com,
                _fetch_lotogestao=RuntimeError("404"),
                _fetch_lotoquant=resposta_sem,
                _fetch_guidi=RuntimeError("geo"),
            )
            obj = lotogestao_coletor.fetch_concurso("megasena", 3093)
        self.assertEqual(obj["listaRateioPremio"][0]["valorPremio"], 15317036.35)

    def test_concurso_especifico_aceita_sem_rateio_se_nenhum_tem(self):
        resp = {**_resp(1234), "listaRateioPremio": []}
        with ExitStack() as stack:
            _mock_fontes(stack,
                _fetch_caixa=resp,
                _fetch_lotogestao=resp,
                _fetch_lotoquant=resp,
                _fetch_guidi=resp,
            )
            obj = lotogestao_coletor.fetch_concurso("megasena", 1234)
        self.assertEqual(obj["numero"], 1234)
        self.assertEqual(obj["listaRateioPremio"], [])


if __name__ == "__main__":
    unittest.main()
