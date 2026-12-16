import json

import jurisprudencia as jp
from tools import gerar_jurisprudencia as gen

BASE = [
    {"id": "SUM-437", "tipo": "Súmula", "titulo": "INTERVALO INTRAJORNADA PARA REPOUSO E ALIMENTAÇÃO",
     "texto": "I - Após a edição da Lei nº 8.923/94, a não concessão ou a concessão parcial do intervalo intrajornada mínimo implica o pagamento total do período correspondente, com acréscimo de, no mínimo, 50%."},
    {"id": "SUM-338", "tipo": "Súmula", "titulo": "JORNADA DE TRABALHO. REGISTRO. ÔNUS DA PROVA",
     "texto": "I - É ônus do empregador que conta com mais de 10 empregados o registro da jornada de trabalho na forma do art. 74, § 2º, da CLT."},
    {"id": "SUM-370", "tipo": "Súmula", "titulo": "MÉDICO E ENGENHEIRO. JORNADA DE TRABALHO. LEIS NºS 3.999/1961 E 4.950/1966",
     "texto": "Tendo em vista que as Leis nºs 3.999/1961 e 4.950/1966 não estipulam a jornada reduzida, mas apenas o salário mínimo da categoria, é válida a contratação de médico e engenheiro para jornada superior a 4 e 6 horas."},
]


class Brain:
    def __init__(self, resposta):
        self.resposta, self.prompts = resposta, []

    def ask(self, prompt, system=None, **k):
        self.prompts.append(prompt)
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return self.resposta if isinstance(self.resposta, str) else json.dumps(self.resposta)


def pedido(nome, valor=""):
    return {"pedido": nome, "valor": valor}


# --- gerador: PDF -> itens vigentes
def test_gerador_le_sumula_vigente_e_ignora_cancelada_e_historico():
    texto = (
        "SUM-84 ADICIONAL REGIONAL (nova redação) - Res. 121/2003, DJ 19, 20 e 21.11.2003\n"
        "O adicional regional, instituído pela Petrobrás, não contraria o art. 7º, XXXII, da CF/1988.\n"
        "Histórico:\nRedação original - RA 69/1978\nNº 84 O adicional regional, instituído pela Petrobrás, não contraria o art. 165.\n"
        "SUM-85 COMPENSAÇÃO DE JORNADA (inserido o item VI) - Res. 209/2016, DEJT divulgado em 01, 02 e 03.06.2016\n"
        "I. A compensação de jornada de trabalho deve ser ajustada por acordo individual escrito, acordo coletivo ou convenção coletiva.\n"
        "SUM-99 ALGO ANTIGO (cancelada) - Res. 1/1990, DJ 10.01.1991\nTexto antigo que nao vale mais para ninguem aqui.\n")
    r = {i["id"]: i for i in gen.parse(texto)}
    assert set(r) == {"SUM-84", "SUM-85"}
    assert r["SUM-84"]["titulo"] == "ADICIONAL REGIONAL" and "art. 165" not in r["SUM-84"]["texto"]
    assert r["SUM-85"]["texto"].startswith("I. A compensação") and r["SUM-85"]["tipo"] == "Súmula"


def test_a_base_do_repositorio_tem_o_que_o_codigo_espera():
    ids = {i["id"] for i in jp.BASE}
    assert {"SUM-85", "SUM-338", "SUM-291"} <= ids and len(ids) > 450
    assert "SUM-437" not in ids and "SUM-90" not in ids   # canceladas pela Lei 13.467/2017: a edicao do TST de 2025 as marca
    assert len(jp.ATUALIZADO_EM) == 10 and jp.ATUALIZADO_EM[2] == "/"


# --- busca de candidatos
def test_busca_acha_pelo_titulo_e_pelo_texto(monkeypatch):
    monkeypatch.setattr(jp, "BASE", BASE)
    assert jp.buscar("intervalo intrajornada e reflexos", k=2)[0]["id"] == "SUM-437"
    assert jp.buscar("ônus da prova do registro de jornada", k=1)[0]["id"] == "SUM-338"
    assert jp.buscar("danos morais", k=3) == []   # sem palavra em comum: nada de candidato inventado


# --- analise: o modelo escolhe, o codigo confere
def _ok(*itens):
    return {"pedidos": list(itens)}


def test_precedente_verificado_a_favor_do_reclamante_vira_exito_e_provavel(monkeypatch):
    monkeypatch.setattr(jp, "BASE", BASE)
    trecho = "a não concessão ou a concessão parcial do intervalo intrajornada mínimo implica o pagamento total do período"
    b = Brain(_ok({"pedido": "Intervalo intrajornada", "precedente": "SUM-437", "favorece": "reclamante", "trecho": trecho}))
    r = jp.analisar([pedido("Intervalo intrajornada", "R$ 4.000,00")], "Reclamante", b)
    assert r["probabilidade"] == "Êxito" and r["grau_probabilidade"] == "Provável"
    assert r["fontes"][0]["id"] == "SUM-437" and r["fontes"][0]["trecho"] == trecho


def test_precedente_contra_o_cliente_vira_perda_e_remota(monkeypatch):
    monkeypatch.setattr(jp, "BASE", BASE)
    trecho = "é válida a contratação de médico e engenheiro para jornada superior a 4 e 6 horas"
    b = Brain(_ok({"pedido": "Jornada reduzida médico", "precedente": "SUM-370", "favorece": "reclamado", "trecho": trecho}))
    r = jp.analisar([pedido("Jornada reduzida médico", "R$ 9.000,00")], "Reclamante", b)
    assert r["probabilidade"] == "Perda" and r["grau_probabilidade"] == "Remota"


def test_trecho_que_nao_esta_no_precedente_descarta_a_citacao(monkeypatch):
    monkeypatch.setattr(jp, "BASE", BASE)
    b = Brain(_ok({"pedido": "Intervalo intrajornada", "precedente": "SUM-437", "favorece": "reclamante",
                   "trecho": "o intervalo intrajornada nunca gera qualquer pagamento ao empregado"}))
    assert jp.analisar([pedido("Intervalo intrajornada")], "Reclamante", b) is None


def test_precedente_que_nao_estava_entre_os_candidatos_do_pedido_e_descartado(monkeypatch):
    monkeypatch.setattr(jp, "BASE", BASE)
    b = Brain(_ok({"pedido": "Intervalo intrajornada", "precedente": "SUM-338", "favorece": "reclamante",
                   "trecho": "É ônus do empregador que conta com mais de 10 empregados o registro da jornada"}))
    # SUM-338 existe na base, mas nao foi oferecido como candidato de "Intervalo intrajornada"
    assert jp.analisar([pedido("Intervalo intrajornada")], "Reclamante", b) is None


def test_precedente_inexistente_ou_posicao_invalida_descartam(monkeypatch):
    monkeypatch.setattr(jp, "BASE", BASE)
    for item in ({"precedente": "SUM-9999", "favorece": "reclamante", "trecho": "x" * 30},
                 {"precedente": "SUM-437", "favorece": "talvez", "trecho": "o pagamento total do período correspondente"}):
        b = Brain(_ok({"pedido": "Intervalo intrajornada", **item}))
        assert jp.analisar([pedido("Intervalo intrajornada")], "Reclamante", b) is None


def test_o_pedido_de_maior_valor_decide_o_grau_e_os_valores_pesam_na_probabilidade(monkeypatch):
    monkeypatch.setattr(jp, "BASE", BASE)
    t437 = "a não concessão ou a concessão parcial do intervalo intrajornada mínimo implica o pagamento total"
    t370 = "é válida a contratação de médico e engenheiro para jornada superior a 4 e 6 horas"
    b = Brain(_ok({"pedido": "Intervalo intrajornada", "precedente": "SUM-437", "favorece": "reclamante", "trecho": t437},
                  {"pedido": "Jornada reduzida médico", "precedente": "SUM-370", "favorece": "reclamado", "trecho": t370}))
    r = jp.analisar([pedido("Intervalo intrajornada", "R$ 2.000,00"), pedido("Jornada reduzida médico", "R$ 8.000,00")], "Reclamante", b)
    assert r["probabilidade"] == "Perda" and r["grau_probabilidade"] == "Remota"   # R$ 8 mil contra x R$ 2 mil a favor


def test_falha_do_modelo_ou_resposta_ruim_devolve_none_sem_quebrar(monkeypatch):
    monkeypatch.setattr(jp, "BASE", BASE)
    assert jp.analisar([pedido("Intervalo intrajornada")], "Reclamante", Brain(RuntimeError("fora"))) is None
    assert jp.analisar([pedido("Intervalo intrajornada")], "Reclamante", Brain("isto nao e json")) is None
    assert jp.analisar([], "Reclamante", Brain(_ok())) is None


def test_o_prompt_leva_a_peticao_e_so_oferece_candidatos_da_busca(monkeypatch):
    monkeypatch.setattr(jp, "BASE", BASE)
    b = Brain(_ok())
    jp.analisar([pedido("Intervalo intrajornada")], "Reclamado", b, "trecho da peticao daqui")
    p = b.prompts[0]
    assert "trecho da peticao daqui" in p and "SUM-437" in p and "SUM-370" not in p


# --- atualizador ao vivo (site do TST)
class _Resp:
    def __init__(self, status=200, tipo="application/pdf", lm="Fri, 26 Sep 2025 14:23:13 GMT", conteudo=b""):
        self.status_code, self.content = status, conteudo
        self.headers = {"Content-Type": tipo, "Last-Modified": lm}


class _Site:
    def __init__(self, existentes):
        self.existentes, self.pedidos = existentes, []

    def head(self, url, **k):
        self.pedidos.append(url)
        n = int(url.split("livrointernet-")[1].split("-pdf")[0])
        return _Resp(200) if n in self.existentes else _Resp(404, "text/html")


def test_atualizador_acha_a_edicao_mais_nova_do_livro():
    from tools import atualizar_jurisprudencia as at
    assert at.descobrir(_Site({12, 13})) == ("https://www.tst.jus.br/documents/d/guest/livrointernet-13-pdf", "2025-09-26")
    assert at.descobrir(_Site(set())) is None


def test_atualizador_nao_troca_a_base_se_o_pdf_novo_for_mal_lido():
    from tools import atualizar_jurisprudencia as at
    assert at.conferir([{"id": "SUM-85"}]) is not None                                            # poucos itens
    assert at.conferir([{"id": f"SUM-{n}"} for n in range(1, 600) if n not in (85, 338, 291)]) is not None   # sem ancoras
    assert at.conferir([{"id": f"SUM-{n}"} for n in range(1, 600)]) is None


def test_atualizador_nao_volta_para_edicao_mais_antiga(tmp_path):
    from tools import atualizar_jurisprudencia as at
    dest = tmp_path / "b.json"
    dest.write_text(json.dumps({"url": "x", "atualizado_em": "2030-01-01", "itens": []}), encoding="utf-8")
    assert at.atualizar(_Site({12}), dest).startswith("ERRO") and json.loads(dest.read_text(encoding="utf-8"))["atualizado_em"] == "2030-01-01"


def test_modulo_relê_a_base_quando_o_atualizador_troca_o_arquivo(tmp_path, monkeypatch):
    import os
    arq = tmp_path / "b.json"
    arq.write_text(json.dumps({"atualizado_em": "2025-09-26", "itens": BASE}), encoding="utf-8")
    monkeypatch.setattr(jp, "ARQUIVO", arq); monkeypatch.setattr(jp, "_mtime", 0.0)
    jp._recarregar_se_mudou()
    assert jp.ATUALIZADO_EM == "26/09/2025" and len(jp.BASE) == 3
    arq.write_text(json.dumps({"atualizado_em": "2026-01-10", "itens": BASE[:1]}), encoding="utf-8")
    os.utime(arq, (jp._mtime + 5, jp._mtime + 5))
    jp._recarregar_se_mudou()
    assert jp.ATUALIZADO_EM == "10/01/2026" and len(jp.BASE) == 1


def test_o_lado_favorecido_e_traduzido_pelo_polo_do_cliente(monkeypatch):
    monkeypatch.setattr(jp, "BASE", BASE)
    trecho = "a não concessão ou a concessão parcial do intervalo intrajornada mínimo implica o pagamento total"
    resp = _ok({"pedido": "Intervalo intrajornada", "precedente": "SUM-437", "favorece": "reclamante", "trecho": trecho})
    reclamado = jp.analisar([pedido("Intervalo intrajornada", "R$ 4.000,00")], "Reclamado", Brain(resp))
    assert reclamado["probabilidade"] == "Perda" and reclamado["grau_probabilidade"] == "Remota"   # o direito e' do reclamante
    reclamante = jp.analisar([pedido("Intervalo intrajornada", "R$ 4.000,00")], "Reclamante", Brain(resp))
    assert reclamante["probabilidade"] == "Êxito" and reclamante["grau_probabilidade"] == "Provável"


def test_pedido_sem_valor_nao_decide_o_veredito_quando_ha_pedido_com_valor(monkeypatch):
    base = BASE + [{"id": "SUM-463", "tipo": "Súmula", "titulo": "ASSISTÊNCIA JUDICIÁRIA GRATUITA. COMPROVAÇÃO",
                    "texto": "A partir de 26.06.2017, para a concessão da assistência judiciária gratuita à pessoa natural, basta a declaração de hipossuficiência econômica."}]
    monkeypatch.setattr(jp, "BASE", base)
    t437 = "a não concessão ou a concessão parcial do intervalo intrajornada mínimo implica o pagamento total"
    t463 = "para a concessão da assistência judiciária gratuita à pessoa natural, basta a declaração de hipossuficiência"
    b = Brain(_ok({"pedido": "Intervalo intrajornada", "precedente": "SUM-437", "favorece": "reclamado", "trecho": t437},
                  {"pedido": "Assistência judiciária gratuita", "precedente": "SUM-463", "favorece": "reclamante", "trecho": t463}))
    r = jp.analisar([pedido("Intervalo intrajornada", "R$ 4.000,00"), pedido("Assistência judiciária gratuita")], "Reclamante", b)
    assert r["probabilidade"] == "Perda" and r["grau_probabilidade"] == "Remota" and len(r["fontes"]) == 2   # a gratuidade aparece, mas nao pesa


def test_so_pedido_sem_valor_citando_precedente_nao_decide_nada(monkeypatch):
    base = [{"id": "SUM-463", "tipo": "Súmula", "titulo": "ASSISTÊNCIA JUDICIÁRIA GRATUITA. COMPROVAÇÃO",
             "texto": "A partir de 26.06.2017, para a concessão da assistência judiciária gratuita à pessoa natural, basta a declaração de hipossuficiência econômica."}]
    monkeypatch.setattr(jp, "BASE", base)
    t = "para a concessão da assistência judiciária gratuita à pessoa natural, basta a declaração de hipossuficiência"
    b = Brain(_ok({"pedido": "Assistência judiciária gratuita", "precedente": "SUM-463", "favorece": "reclamante", "trecho": t}))
    assert jp.analisar([pedido("Assistência judiciária gratuita"), pedido("Horas extras", "R$ 5.000,00")], "Reclamante", b) is None


def test_nome_do_pedido_devolvido_com_o_valor_entre_parenteses_ainda_casa(monkeypatch):
    monkeypatch.setattr(jp, "BASE", BASE)
    t = "a não concessão ou a concessão parcial do intervalo intrajornada mínimo implica o pagamento total"
    b = Brain(_ok({"pedido": "Intervalo intrajornada (R$ 4.000,00)", "precedente": "SUM-437", "favorece": "reclamante", "trecho": t}))
    assert jp.analisar([pedido("Intervalo intrajornada", "R$ 4.000,00")], "Reclamante", b)["probabilidade"] == "Êxito"
