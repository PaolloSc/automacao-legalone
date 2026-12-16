"""PDF 'Jurisprudencia consolidada com notas remissivas - TRT3 e TST' (SEJPAC/TRT3) -> docs/jurisprudencia/tst_consolidada.json.

Uso: python tools/gerar_jurisprudencia.py <arquivo.pdf> [saida.json]
So' entram sumulas e OJs VIGENTES do TST (canceladas ficam de fora). A redacao antiga ("N.º 83 ...") que o PDF mantem
logo depois de "Historico:" e' descartada: vale a redacao atual."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# SUM-85 TITULO ...   |   OJ-SDI1-182 TITULO ...   |   OJ-SDC-3 ...   |   OJT-SDI1-12 ...   |   PN-... fica de fora
CABECA = re.compile(r"^(SUM-\d+|OJT?-[A-Z0-9]+-\d+)\s+(.*)$")
RUIDO = re.compile(r"^\s*(\d{1,3}|SUM[ÁA]RIO|S[ÚU]MULAS - TST|ORIENTA[ÇC][ÕO]ES JURISPRUDENCIAIS.*|•\s*TJP.*)\s*$")


def tipo_de(codigo: str) -> str:
    return "Súmula" if codigo.startswith("SUM") else "OJ"


def parse(texto: str) -> list[dict]:
    linhas = texto.replace("\r", "").split("\n")
    blocos: list[tuple[str, list[str]]] = []
    for ln in linhas:
        m = CABECA.match(ln.strip())
        if m:
            blocos.append((m.group(1), [m.group(2)]))
        elif blocos:
            blocos[-1][1].append(ln)
    saida, vistos = [], set()
    for codigo, corpo in blocos:
        bruto = "\n".join(corpo)
        titulo_linha = corpo[0]
        cabeca = re.split(r"\s[–-]\s*Res\.", " ".join(x.strip() for x in corpo[:4]), maxsplit=1)[0]
        if re.search(r"cancelad", cabeca, re.I):   # inteira ("cancelada...") ou so' um item ("item I cancelado"): nao cita
            continue
        atual = re.split(r"\n\s*Hist[óo]rico\s*:", bruto, maxsplit=1)[0]
        partes = [p for p in atual.split("\n") if p.strip() and not RUIDO.match(p)]
        junto = re.sub(r"\s+", " ", " ".join(partes)).strip()
        junto = re.sub(r"(?<=[a-zà-ú])- (?=[a-zà-ú])|(?<=[A-ZÁ-Ú])- (?=[A-ZÁ-Ú]{2})", "", junto)   # "emprega- dos" (quebra de linha do PDF)
        # "TITULO (anotacao) - Res. 121/2003, DJ 19..., texto": o titulo e' o que vem antes de " - Res." / "(nova redação"
        titulo = re.split(r"\s*\((?:nova reda|inserid|alterad|reda[çc]|mantid|convers|cancel)|\s+-\s+Res\.", junto, maxsplit=1)[0].strip()
        resto = junto[len(titulo):].strip()
        resto = re.sub(r"^\s*\([^)]*\)\s*", "", resto)                      # anotacao entre parenteses
        resto = re.sub(r"^-?\s*Res\.[^A-ZÁ-Ú]*?\d{4}\s*,?\s*(DEJT|DJ)[^A-Za-zÁ-Ú]*(?=[A-ZÁ-Úa-zá-ú])", "", resto)  # "- Res. 209/2016, DEJT divulgado em ..."
        resto = re.sub(r"^(?:divulgado em|e|,|\d|\.|\s)+(?:DEJT|DJ)?[\d.,\s e]*\d{4}\s+(?=\S)", "", resto) if re.match(r"^(divulgado|e \d|\d)", resto) else resto
        if codigo in vistos or len(resto) < 30:
            continue
        vistos.add(codigo)
        saida.append({"id": codigo, "tipo": tipo_de(codigo), "titulo": titulo, "texto": resto})
    return saida


def main(pdf: str, destino: str = "docs/jurisprudencia/tst_consolidada.json", publicado_em: str = "", url: str = "") -> None:
    import pypdf
    texto = "\n".join((p.extract_text() or "") for p in pypdf.PdfReader(pdf).pages)
    itens = parse(texto)
    Path(destino).write_text(json.dumps({"fonte": "Livro de Jurisprudência do TST (tst.jus.br)", "url": url,
                                          "atualizado_em": publicado_em, "itens": itens}, ensure_ascii=False, indent=0), encoding="utf-8")
    print(len(itens), "itens ->", destino)


if __name__ == "__main__":
    main(*sys.argv[1:5])
