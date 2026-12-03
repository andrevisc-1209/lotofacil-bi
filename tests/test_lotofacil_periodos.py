import unittest
from unittest.mock import patch

import lotofacil_bi


class GerarPeriodosIndicesTest(unittest.TestCase):
    def test_indices_preservam_alinhamento_com_historico_raiz(self):
        rows = [
            {"data_iso": "2025-01-10", "concurso": 1},
            {"data_iso": "2025-02-10", "concurso": 2},
            {"data_iso": "2025-07-10", "concurso": 3},
            {"data_iso": "2026-01-10", "concurso": 4},
        ]
        sorteios = [[1], [2], [3], [4]]

        with patch.object(
            lotofacil_bi,
            "calcular_bundle_periodo",
            side_effect=lambda rows_p, sorteios_p: {
                "concursos": [row["concurso"] for row in rows_p],
                "dezenas": sorteios_p,
            },
        ):
            periodos, disponiveis = lotofacil_bi.gerar_periodos(rows, sorteios)

        self.assertEqual(periodos["2025"]["sorteios_indices"], [0, 1, 2])
        self.assertEqual(periodos["2025"]["concursos"], [1, 2, 3])
        self.assertEqual(periodos["2025-M01"]["sorteios_indices"], [0])
        self.assertEqual(periodos["2025-M02"]["sorteios_indices"], [1])
        self.assertEqual(periodos["2025-M07"]["sorteios_indices"], [2])
        self.assertEqual(periodos["2026"]["sorteios_indices"], [3])
        self.assertEqual(len(disponiveis), len(periodos))

    def test_periodos_nao_duplicam_arrays_de_sorteios(self):
        rows = [{"data_iso": "2025-01-10", "concurso": 1}]
        sorteios = [[1]]
        with patch.object(
            lotofacil_bi,
            "calcular_bundle_periodo",
            return_value={"meta": {"total": 1}},
        ):
            periodos, _ = lotofacil_bi.gerar_periodos(rows, sorteios)

        bundle = periodos["2025"]
        self.assertNotIn("sorteios_raw", bundle)
        self.assertNotIn("sorteios_meta", bundle)
        self.assertEqual(bundle["sorteios_indices"], [0])


if __name__ == "__main__":
    unittest.main()
