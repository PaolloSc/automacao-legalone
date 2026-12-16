"""Atualiza docs/jurisprudencia/tst_consolidada.json a partir do 'Livro de Jurisprudencia' OFICIAL do TST.

O TST nao tem API publica de sumulas; publica o Livro em PDF (livrointernet-<N>-pdf, N sobe a cada edicao). Aqui:
acha a edicao mais nova, compara o Last-Modified com o que ja esta na base e so' troca se for mais nova E passar
na conferencia (tamanho e sumulas-ancora). Pensado para rodar por timer (semanal). Sai 0 se atualizou ou ja estava em dia."""
from __future__ import annotations

import email.utils
import json
import sys
import tempfile
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools import gerar_jurisprudencia as gen  # noqa: E402

URL = "https://www.tst.jus.br/documents/d/guest/livrointernet-{n}-pdf"
DESTINO = Path(__file__).resolve().parent.parent / "docs" / "jurisprudencia" / "tst_consolidada.json"
ANCORAS = {"SUM-85", "SUM-338", "SUM-291"}   # vigentes ha anos: se sumirem, o PDF novo foi mal lido
MIN_ITENS = 450
HDR = {"User-Agent": "Mozilla/5.0"}


def descobrir(sessao=requests, ate: int = 40, desde: int = 12) -> tuple[str, str] | None:
    """-> (url, data AAAA-MM-DD do Last-Modified) da edicao mais nova que responde como PDF."""
    for n in range(ate, desde - 1, -1):
        url = URL.format(n=n)
        try:
            r = sessao.head(url, headers=HDR, timeout=30, allow_redirects=True)
        except requests.RequestException:
            continue
        if r.status_code == 200 and "pdf" in r.headers.get("Content-Type", "").lower():
            lm = email.utils.parsedate_to_datetime(r.headers["Last-Modified"]).date().isoformat() if r.headers.get("Last-Modified") else ""
            return url, lm
    return None


def conferir(itens: list[dict]) -> str | None:
    """None = ok; senao o motivo de nao trocar a base."""
    ids = {i["id"] for i in itens}
    if len(itens) < MIN_ITENS:
        return f"so' {len(itens)} itens (minimo {MIN_ITENS})"
    if not ANCORAS <= ids:
        return f"faltam sumulas-ancora: {sorted(ANCORAS - ids)}"
    return None


def atualizar(sessao=requests, destino: Path = DESTINO) -> str:
    achou = descobrir(sessao)
    if not achou:
        return "ERRO: nao achei o Livro de Jurisprudencia no site do TST"
    url, data = achou
    atual = json.loads(destino.read_text(encoding="utf-8")) if destino.exists() else {}
    if atual.get("url") == url and atual.get("atualizado_em") == data:
        return f"em dia ({data})"
    if atual.get("atualizado_em", "") > data:
        return f"ERRO: a edicao do site ({data}) e' mais antiga que a da base ({atual['atualizado_em']}); nada trocado"
    with tempfile.TemporaryDirectory() as tmp:
        pdf = Path(tmp) / "livro.pdf"
        pdf.write_bytes(sessao.get(url, headers=HDR, timeout=180).content)
        novo = Path(tmp) / "novo.json"
        gen.main(str(pdf), str(novo), data, url)
        dados = json.loads(novo.read_text(encoding="utf-8"))
        motivo = conferir(dados["itens"])
        if motivo:
            return f"ERRO: PDF novo reprovado na conferencia ({motivo}); base mantida"
        novo.replace(destino)
    return f"atualizado para {data} ({len(dados['itens'])} itens) <- {url}"


if __name__ == "__main__":
    msg = atualizar()
    print(msg)
    sys.exit(1 if msg.startswith("ERRO") else 0)
