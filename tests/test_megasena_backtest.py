import csv
import tempfile
import unittest
from pathlib import Path

import megasena_backtest as bt


class BacktestMegaTests(unittest.TestCase):
    def make_csv(self, rows):
        tmp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", suffix=".csv", delete=False)
        self.addCleanup(lambda: Path(tmp.name).unlink(missing_ok=True))
        fields = ["concurso", "data", *bt.COLUNAS]
        writer = csv.DictWriter(tmp, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
        tmp.close()
        return Path(tmp.name)

    def row(self, concurso, dezenas):
        return {
            "concurso": concurso,
            "data": f"2020-01-{(concurso - 1) % 28 + 1:02d}",
            **{f"d{i:02d}": n for i, n in enumerate(dezenas, 1)},
        }

    def test_rejeita_dezena_duplicada(self):
        path = self.make_csv([self.row(1, [1, 2, 3, 4, 5, 5])])
        with self.assertRaisesRegex(ValueError, "distintas"):
            bt.carregar(path)

    def test_rejeita_concurso_duplicado(self):
        path = self.make_csv([self.row(1, [1, 2, 3, 4, 5, 6]), self.row(1, [7, 8, 9, 10, 11, 12])])
        with self.assertRaisesRegex(ValueError, "duplicados"):
            bt.carregar(path)

    def test_backtest_usa_apenas_janela_anterior(self):
        rows = [
            {"concurso": i, "data": f"2020-01-{i:02d}", "dezenas": [1, 2, 3, 4, 5, 6]}
            for i in range(1, 5)
        ]
        result = bt.backtest(rows, 2)
        self.assertEqual(result["concursos_teste"], 2)
        self.assertEqual(result["primeiro_concurso_teste"], 3)
        self.assertEqual(result["ultimo_concurso_teste"], 4)
        self.assertEqual(result["media_acertos"], 6.0)

    def test_media_esperada_aleatoria(self):
        rows = [
            {"concurso": i, "data": f"2020-01-{i:02d}", "dezenas": [1, 2, 3, 4, 5, 6]}
            for i in range(1, 5)
        ]
        self.assertEqual(bt.backtest(rows, 2)["media_aleatoria_esperada"], 0.6)


if __name__ == "__main__":
    unittest.main()
