"""Conferencia da peticao trabalhista (passo 1): so dados ficticios; o modelo e' simulado."""
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from docx import Document
from fastapi.testclient import TestClient

import conferencia_peticao as cf


def _cnj(n7="0099010", ano="2026", tr="03", orig="0001"):
    dd = 98 - (int(f"{n7}{ano}5{tr}{orig}00") % 97)
    return f"{n7}-{dd:02d}.{ano}.5.{tr}.{orig}"


CNJ = _cnj()
TEXTO = ["RECLAMACAO TRABALHISTA de Fulano de Tal contra Empresa Ficticia Ltda."] + ["preenchimento ficticio " * 6] * 20


def _docx(paragrafos=TEXTO):
    d = Document()
    for p in paragrafos:
        d.add_paragraph(p)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


class Brain:
    resposta = ('{"cnj": "NAO LOCALIZADO", "cliente": "Empresa Ficticia Ltda", "contrario": "Fulano de Tal", '
                '"posicao": "Reclamante", "contingencia": "Ativa", "risco": "Alto", "probabilidade": "Exito", '
                '"grau_probabilidade": "Provavel", "valor_causa": "R$ 10.000,00", "procedimento": "NAO LOCALIZADO"}')

    risco = '{"assuntos": [{"codigo": 13770, "valor": null}]}'  # Horas in Itinere = Alto no TRT3

    evidencias = '{"itens": []}'   # passo de evidencia (evidencia_campos): por padrao nao sustenta nada
    evid_erro = None
    catalogo = '{"pedidos": []}'   # por padrao o modelo nao escolhe nenhum pedido do catalogo
    natureza = '{"natureza": "Cível"}'   # so' e' consultado quando o CNJ nao diz que e' trabalhista
    tipo = '{"tipo": "inicial"}'   # so' e' consultado quando a tela nao escolhe o tipo
    juris = '{"pedidos": []}'      # por padrao nenhum precedente aplicavel: vale o padrao do escritorio

    def __init__(self):
        self.catalogo_prompts = []
        self.visto = None
        self.chamadas = []
        self.evid_prompts = []

    def ask(self, prompt, system=None, **kw):
        if system and "CLASSIFIQUE A NATUREZA" in system:   # detecta Trabalhista/Civel/Empresarial
            self.natureza_prompts = getattr(self, "natureza_prompts", []) + [prompt]
            return self.natureza
        if system and "CLASSIFIQUE O TIPO DA PECA" in system:   # inicial / recurso / decisao / outra
            return self.tipo
        if "CANDIDATOS:" in prompt:   # passo de jurisprudencia (jurisprudencia.py)
            self.juris_prompts = getattr(self, "juris_prompts", []) + [prompt]
            return self.juris
        if "CATALOGO DE PEDIDOS" in prompt:   # passo do catalogo de pedidos: nao conta como leitura
            self.catalogo_prompts.append(prompt)
            return self.catalogo
        if "LITERALMENTE" in prompt:   # passo de evidencia: nao conta como leitura nem como risco
            self.evid_prompts.append(prompt)
            if self.evid_erro:
                raise self.evid_erro
            return self.evidencias
        self.chamadas.append(prompt)
        if "TABELA DE ASSUNTOS" in prompt:
            return self.risco
        self.visto = (prompt, system)
        return self.resposta


@pytest.fixture
def c(monkeypatch):
    b = Brain()
    monkeypatch.setattr(cf, "cerebro", b)
    monkeypatch.setattr(cf, "LEITURAS", 1)   # os testes antigos contam chamadas: a votacao tem testes proprios (abaixo)
    cf.app.dependency_overrides[cf.lg.exigir_usuario] = lambda: {"email": "teste@escritorio", "nome": "Teste"}  # login: test_conferencia_login
    class _R:  # fila: test_conferencia_fila.py usa a fila real
        status_code = 202
        def json(self): return {"id": 1, "status": "pendente"}
    monkeypatch.setattr(cf, "_fila", lambda *a, **k: _R())
    cli = TestClient(cf.app)
    cli.brain = b
    yield cli
    cf.app.dependency_overrides.clear()


def _extrair(c, corpo=None, nome="inicial.docx", **q):
    q = {"cnj": CNJ, "polo": "Reclamado", "advogado": "Marcello Silva Nunes Leite", "contrato": "Hon - 0000001/001", **q}
    q = {k: v for k, v in q.items() if v is not None}
    return c.post("/extrair", params=q, content=_docx() if corpo is None else corpo, headers={"X-Nome-Arquivo": nome})


def test_o_que_o_advogado_informa_prevalece_sobre_o_que_a_ia_leu(c):
    r = _extrair(c)
    assert r.status_code == 200, r.text
    campos = r.json()["campos"]
    assert campos["cnj"] == CNJ                       # digitado, nao o NAO LOCALIZADO do modelo
    assert campos["posicao"] == "Reclamado"           # polo escolhido, nao o chute do modelo
    assert campos["advogado"] == "Marcello Silva Nunes Leite" and campos["contrato_honorarios"] == "Hon - 0000001/001"
    assert campos["tipo_cadastro"] == "CADASTRO INICIAL"
    assert campos["cliente"] == "Empresa Ficticia Ltda" and campos["valor_causa"] == "R$ 10.000,00"


def test_a_ia_recebe_o_polo_como_regra_e_o_texto_da_peticao(c):
    _extrair(c, polo="Reclamante")
    prompt = c.brain.visto[0]
    assert "o escritorio representa o Reclamante" in prompt and "preenchimento ficticio" in prompt


@pytest.mark.parametrize("polo,prob", [("Reclamado", "Perda"), ("Reclamante", "Êxito")])
def test_probabilidade_e_grau_vem_preenchidos_pelo_padrao_do_escritorio_e_com_dica(c, polo, prob):
    # padrao trabalhista do escritorio (docs/COPILOT_AGENTE.md): Possivel; Perda se o cliente e' reclamado, Exito se reclamante.
    # O chute do modelo (Exito/Provavel no stub) e' descartado: nao houve pesquisa de jurisprudencia.
    r = _extrair(c, polo=polo).json()
    assert r["campos"]["probabilidade"] == prob and r["campos"]["grau_probabilidade"] == "Possível"
    assert not {"probabilidade", "grau_probabilidade"} & set(r["pendentes"])
    assert "precedente do TST" in r["dicas"]["grau_probabilidade"] and "probabilidade" in r["dicas"]


def test_procedimento_nao_localizado_continua_pendente(c):
    r = _extrair(c).json()
    assert "procedimento" in r["pendentes"] and "valor_causa" not in r["pendentes"]  # NAO LOCALIZADO tambem


@pytest.mark.parametrize("polo,esperado", [("Reclamado", "Passiva"), ("Reclamante", "Ativa")])
def test_contingencia_vem_do_polo_e_nao_do_chute_do_modelo(c, polo, esperado):
    r = _extrair(c, polo=polo).json()
    assert r["campos"]["contingencia"] == esperado and "contingencia" not in r["pendentes"]


def test_risco_vem_da_tabela_de_jurimetria_pelo_codigo_do_assunto(c):
    r = _extrair(c).json()
    assert r["campos"]["risco"] == "Alto" and "risco" not in r["pendentes"]
    assert "13770" in r["campos"]["justificativa_risco"] and "Horas in Itinere" in r["campos"]["justificativa_risco"]
    assert "TABELA DE ASSUNTOS" in c.brain.chamadas[1] and "13770|Horas in Itinere" in c.brain.chamadas[1]


def test_varios_assuntos_sem_valor_deixam_o_risco_pendente_mas_mostram_os_candidatos(c):
    c.brain.risco = '{"assuntos": [{"codigo": 13770, "valor": null}, {"codigo": 13769, "valor": null}]}'
    r = _extrair(c).json()
    assert r["campos"]["risco"] == "" and "risco" in r["pendentes"]
    assert "13770" in r["campos"]["justificativa_risco"] and "13769" in r["campos"]["justificativa_risco"]


def test_risco_sem_base_fica_vazio_e_pendente_sem_derrubar_a_leitura(c):
    for ruim in ('{"assuntos": [{"codigo": 99999999, "valor": null}]}',   # codigo inventado
                 "nao sei", '{"assuntos": "x"}', '{"assuntos": []}'):
        c.brain.risco = ruim
        r = _extrair(c)
        assert r.status_code == 200 and r.json()["campos"]["risco"] == "" and "risco" in r.json()["pendentes"], ruim


def test_tribunal_sem_tabela_nao_chama_o_modelo_do_risco(c, monkeypatch):
    import jurimetria_risco as jr
    monkeypatch.setattr(jr, "tabela", lambda alias: {})
    r = _extrair(c).json()
    assert r["campos"]["risco"] == "" and "risco" in r["pendentes"] and len(c.brain.chamadas) == 1


def _tab(monkeypatch):
    import jurimetria_risco as jr
    L = lambda n, risco: {"assunto": n, "decididos": 1, "taxa": 10.0, "risco": risco}
    monkeypatch.setattr(jr, "tabela", lambda a: {1: L("A", "Alto"), 2: L("B", "Baixo"), 3: L("C", "Medio"), 4: L("D", "Alto")})
    return jr


def test_risco_do_processo_e_o_do_pedido_de_maior_valor(monkeypatch):
    jr = _tab(monkeypatch)
    assert jr.risco_dos_pedidos("trt3", [{"codigo": 1, "valor": 100}, {"codigo": 2, "valor": 9000}])[0] == "Baixo"


def test_empate_de_valor_fica_com_o_pior(monkeypatch):
    jr = _tab(monkeypatch)
    assert jr.risco_dos_pedidos("trt3", [{"codigo": 2, "valor": 500}, {"codigo": 1, "valor": 500}, {"codigo": 3, "valor": 500}])[0] == "Alto"


def test_varios_assuntos_sem_valores_nao_chuta_o_primeiro(monkeypatch):
    jr = _tab(monkeypatch)
    risco, detalhe = jr.risco_dos_pedidos("trt3", [{"codigo": 2, "valor": None}, {"codigo": 1, "valor": None}])
    assert risco is None                                                    # o advogado decide
    assert "1 A: Alto" in detalhe and "2 B: Baixo" in detalhe and "decida" in detalhe  # mas ve os candidatos


def test_valores_so_em_parte_dos_pedidos_tambem_nao_basta(monkeypatch):
    jr = _tab(monkeypatch)   # o pedido sem valor poderia ser o maior
    assert jr.risco_dos_pedidos("trt3", [{"codigo": 2, "valor": 100}, {"codigo": 1, "valor": None}])[0] is None


def test_um_unico_assunto_vale_mesmo_sem_valor(monkeypatch):
    jr = _tab(monkeypatch)
    assert jr.risco_dos_pedidos("trt3", [{"codigo": 2, "valor": None}])[0] == "Baixo"


def test_codigos_fora_da_tabela_sao_ignorados_e_sem_nenhum_nao_ha_risco(monkeypatch):
    jr = _tab(monkeypatch)
    assert jr.risco_dos_pedidos("trt3", [{"codigo": 99, "valor": 1}, {"codigo": "x"}, None, {"codigo": 3, "valor": None}])[0] == "Medio"
    assert jr.risco_dos_pedidos("trt3", [{"codigo": 99}]) == (None, "")
    assert jr.risco_dos_pedidos("trt3", []) == (None, "")


def test_valor_aceita_texto_em_reais(monkeypatch):
    jr = _tab(monkeypatch)
    assert jr.risco_dos_pedidos("trt3", [{"codigo": 1, "valor": "R$ 1.000,00"}, {"codigo": 2, "valor": "R$ 12.500,50"}])[0] == "Baixo"


def test_contrato_vazio_e_provisorio_e_fica_pendente(c):
    r = _extrair(c, contrato="").json()
    assert r["campos"]["contrato_honorarios"] == "" and "contrato_honorarios" in r["pendentes"]


def test_a_resposta_nao_devolve_o_arquivo(c):
    assert "conteudo" not in _extrair(c).text and "arquivo" not in _extrair(c).json()["campos"]


@pytest.mark.parametrize("q", [
    {"cnj": "123"}, {"cnj": CNJ[:-1] + ("0" if CNJ[-1] != "0" else "1")},   # digitado curto / digito verificador errado
    {"polo": None}, {"polo": "Terceiro"}, {"advogado": "Marcelo"},             # advogado digitado fora da equipe
])
def test_entrada_invalida_e_recusada_antes_de_chamar_a_ia(c, q):
    assert _extrair(c, **q).status_code == 422
    assert c.brain.visto is None


def test_cnj_aceita_so_digitos(c):
    assert _extrair(c, cnj=CNJ.replace("-", "").replace(".", "")).json()["campos"]["cnj"] == CNJ


def test_formato_nao_suportado_arquivo_vazio_e_grande_demais(c, monkeypatch):
    assert _extrair(c, corpo=b"x", nome="a.txt").status_code == 422
    assert _extrair(c, corpo=b"").status_code == 400
    monkeypatch.setattr(cf, "MAX_ARQUIVO", 100)
    assert _extrair(c).status_code == 413


def test_resposta_do_modelo_sem_json_vira_erro_claro(c):
    c.brain.resposta = "desculpe, nao consigo"
    r = _extrair(c)
    assert r.status_code == 422 and "JSON" in r.json()["detail"]


def test_confirmar_aceita_campos_corrigidos_e_monta_o_pedido(c):
    campos = _extrair(c).json()["campos"]
    campos["procedimento"] = "Rito Ordinario"          # o advogado corrigiu
    r = c.post("/confirmar", json={"campos": campos})
    assert r.status_code == 200
    p = r.json()["pedido"]
    assert p["procedimento"] == "Rito Ordinario" and p["conferido"] is True and p["cnj"] == CNJ


@pytest.mark.parametrize("mexe", [
    lambda k: k.update(cnj="123"),
    lambda k: k.update(cliente="NAO LOCALIZADO"),
    lambda k: k.update(contrario=""),
    lambda k: k.update(posicao="Autor"),
    lambda k: k.update(tipo_cadastro="RECURSO"),
])
def test_confirmar_recusa_campo_essencial_ruim(c, mexe):
    campos = _extrair(c).json()["campos"]
    mexe(campos)
    r = c.post("/confirmar", json={"campos": campos})
    assert r.status_code == 422 and r.json()["detail"]


def test_pagina_tem_o_formulario_e_chama_urls_relativas(c):
    h = c.get("/").text
    for k in ("cnj", "polo", "advogado", "contrato", "fetch('extrair?", "fetch('confirmar'"):
        assert k in h
    assert "fetch('/" not in h   # relativas: funcionam tambem atras de um prefixo do Caddy (/conferencia)



def test_o_servico_le_o_env_sozinho_antes_de_criar_o_modelo(monkeypatch, tmp_path):
    """Ao vivo (16/12): subir com uvicorn nao carrega o .env; sem a chave o modelo caia no login OAuth e a
    requisicao ficava pendurada."""
    import os
    import claude_brain
    env = tmp_path / ".env"
    env.write_text("CONFERENCIA_CHAVE_TESTE=presente\n", encoding="utf-8")
    monkeypatch.delenv("CONFERENCIA_CHAVE_TESTE", raising=False)
    monkeypatch.setattr(cf, "ENV", env)
    monkeypatch.setattr(cf, "cerebro", None)
    visto = {}
    monkeypatch.setattr(claude_brain, "get_brain", lambda **k: visto.setdefault("chave", os.getenv("CONFERENCIA_CHAVE_TESTE")))
    cf._brain()
    assert visto["chave"] == "presente"


EXTRAS = {"custas": "NAO LOCALIZADO", "data_sentenca": "NAO LOCALIZADO", "cobranca_honorarios_sucumbenciais": "NAO LOCALIZADO",
          "houve_interposicao_recurso": "Nao", "tipo_resultado": "NAO LOCALIZADO", "resultado": "NAO LOCALIZADO"}


def _com_extras(c, **mais):
    import json
    c.brain.resposta = json.dumps({**json.loads(Brain.resposta), **EXTRAS, **mais})


def test_campos_que_nao_sao_do_cadastro_inicial_nao_aparecem(c):
    _com_extras(c)
    r = _extrair(c).json()
    for k in EXTRAS:
        assert k not in r["campos"] and k not in r["pendentes"], k
    assert {"cliente", "contrario", "valor_causa", "risco", "justificativa_risco"} <= set(r["campos"])


def test_resultado_so_aparece_quando_ja_ha_decisao_ou_acordo(c):
    _com_extras(c, resultado="Acordo homologado", data_resultado="01/12/2026")
    campos = _extrair(c).json()["campos"]
    assert campos["resultado"] == "Acordo homologado" and campos["data_resultado"] == "01/12/2026"
    assert "tipo_resultado" not in campos                      # esse continua sem valor


def test_confirmar_tambem_descarta_o_que_nao_e_do_cadastro_inicial(c):
    campos = _extrair(c).json()["campos"]
    campos.update(custas="x", lixo="y")
    p = c.post("/confirmar", json={"campos": campos}).json()["pedido"]
    assert "custas" not in p and "lixo" not in p and p["cliente"] == campos["cliente"]


# ---- CNJ e advogado opcionais: a IA os extrai da peticao quando o advogado nao informa (decisao de 16/12)
CNJ_DA_PETICAO = _cnj("0044004", "2026", "03", "0009")


def _modelo(c, **campos):
    import json
    c.brain.resposta = json.dumps({**json.loads(Brain.resposta), **campos})


def test_cnj_vazio_e_extraido_da_peticao_e_marcado_para_conferir(c):
    _modelo(c, cnj=CNJ_DA_PETICAO.replace("-", "").replace(".", ""))
    r = _extrair(c, cnj=None).json()
    assert r["campos"]["cnj"] == CNJ_DA_PETICAO and "cnj" in r["extraidos"] and "cnj" not in r["pendentes"]


CNJ_DIGITO_ERRADO = CNJ_DA_PETICAO[:8] + ("00" if CNJ_DA_PETICAO[8:10] != "00" else "01") + CNJ_DA_PETICAO[10:]


@pytest.mark.parametrize("do_modelo", ["NAO LOCALIZADO", "", "0000000-00.0000.0.00.0000", CNJ_DIGITO_ERRADO])
def test_cnj_extraido_invalido_ou_ausente_fica_pendente_e_nao_chuta(c, do_modelo):
    _modelo(c, cnj=do_modelo)
    r = _extrair(c, cnj=None)
    assert r.status_code == 200 and r.json()["campos"]["cnj"] == "" and "cnj" in r.json()["pendentes"]
    assert "cnj" not in r.json()["extraidos"]
    assert r.json()["campos"]["risco"] == "" and len(c.brain.chamadas) == 1   # sem CNJ nao ha tribunal: nao chama a tabela


def test_cnj_digitado_vale_mais_que_o_extraido(c):
    _modelo(c, cnj=CNJ_DA_PETICAO)
    r = _extrair(c).json()
    assert r["campos"]["cnj"] == CNJ and "cnj" not in r["extraidos"]


@pytest.mark.parametrize("assinado,esperado", [
    ("Marco Tulio Fonseca Furtado", "Marco Tulio Fonseca Furtado"),
    ("Gabriela Azevedo", "Gabriela Peixoto Mello de Azevedo"),         # como o advogado assina, nao como esta cadastrado
])
def test_advogado_vazio_vem_da_assinatura_e_casa_com_a_equipe(c, assinado, esperado):
    _modelo(c, advogado=assinado)
    r = _extrair(c, advogado=None, corpo=_docx(TEXTO + [f"Pede deferimento. {assinado}, OAB/MG 1"])).json()
    assert r["campos"]["advogado"] == esperado and "advogado" in r["extraidos"]


@pytest.mark.parametrize("assinado", ["Pinheiro", "Fulano de Tal", "NAO LOCALIZADO", ""])   # ambiguo / de fora / ausente
def test_advogado_ambiguo_ou_de_fora_fica_pendente_para_escolher(c, assinado):
    _modelo(c, advogado=assinado)
    r = _extrair(c, advogado=None).json()
    assert r["campos"]["advogado"] == "" and "advogado" in r["pendentes"] and "advogado" not in r["extraidos"]


def test_advogado_escolhido_vale_mais_que_a_assinatura(c):
    _modelo(c, advogado="Marco Tulio Fonseca Furtado")
    assert _extrair(c).json()["campos"]["advogado"] == "Marcello Silva Nunes Leite"


def test_a_ia_so_e_orientada_a_ler_a_assinatura_quando_o_advogado_nao_foi_escolhido(c):
    _extrair(c, advogado=None)
    assert "ASSINA a peca" in c.brain.visto[0]
    # a regra do prompt compartilhado (responsavel por area, nunca o que assina) NAO vale aqui: era ela que fazia a IA
    # devolver nomes da tabela que nao estao na peca (medido 16/12: 2 em 8 chamadas)
    assert "tabela de areas" in c.brain.visto[0] and "nao vale" in c.brain.visto[0]
    _extrair(c)
    assert "ASSINA a peca" not in c.brain.visto[0]


def test_pagina_aceita_cnj_e_advogado_em_branco(c):
    h = c.get("/").text
    assert 'id=cnj required' not in h and "pegar da assinatura" in h


# ---- risco sem CNJ: inicial nova nao tem numero; o tribunal vem da comarca (16/12, petição trabalhista de teste)
@pytest.mark.parametrize("comarca,alias", [
    ("Contagem/MG", "trt3"), ("Belo Horizonte - MG", "trt3"), ("Rio de Janeiro/RJ", "trt1"), ("Curitiba/PR", "trt9"),
    ("Brasilia/DF", "trt10"), ("Palmas/TO", "trt10"), ("Belem/PA", "trt8"), ("Manaus/AM", "trt11"),
])
def test_uf_da_comarca_define_o_trt(comarca, alias):
    assert cf._alias_pela_comarca(comarca) == alias


@pytest.mark.parametrize("comarca", ["Sao Paulo/SP", "Campinas/SP", "NAO LOCALIZADO", "", "Contagem", "Lisboa/PT"])
def test_comarca_ambigua_ou_sem_uf_nao_escolhe_tribunal(comarca):   # SP tem TRT-2 e TRT-15: nunca chutar
    assert cf._alias_pela_comarca(comarca) is None


def test_sem_cnj_o_risco_usa_a_tabela_do_trt_da_comarca(c):
    _modelo(c, cidade_comarca="Contagem/MG")
    r = _extrair(c, cnj=None).json()
    assert r["campos"]["cnj"] == "" and r["campos"]["risco"] == "Alto" and "risco" not in r["pendentes"]
    assert "13770|Horas in Itinere" in c.brain.chamadas[1]


def test_sem_cnj_e_comarca_ambigua_o_risco_fica_pendente_sem_chamar_o_modelo_do_risco(c):
    _modelo(c, cidade_comarca="Sao Paulo/SP")
    r = _extrair(c, cnj=None).json()
    assert r["campos"]["risco"] == "" and "risco" in r["pendentes"] and len(c.brain.chamadas) == 1


def test_cnj_vale_mais_que_a_comarca_para_escolher_o_tribunal(c):
    _modelo(c, cidade_comarca="Rio de Janeiro/RJ")   # CNJ e' do TRT3
    r = _extrair(c).json()
    assert r["campos"]["risco"] == "Alto" and "13770|Horas in Itinere" in c.brain.chamadas[1]


def test_o_modelo_do_risco_le_a_peticao_com_os_valores_e_nao_so_o_resumo(c):
    corpo = _docx(TEXTO + ["6. danos morais no importe de R$ 15.000,00;", "7. multa do art. 477 no importe estimado de R$ 8.613,18;"])
    _extrair(c, corpo=corpo)
    assert "R$ 15.000,00" in c.brain.chamadas[1] and "R$ 8.613,18" in c.brain.chamadas[1]


def test_o_prompt_do_risco_exclui_pedidos_que_nao_sao_de_pagamento():   # grupo economico, justica gratuita...
    assert "declaratorio" in cf.PROMPT_RISCO and "nao envolv" in cf.PROMPT_RISCO


def test_advogado_que_o_modelo_inventou_e_nao_esta_na_peticao_fica_pendente(c):
    # medido em 16/12: 1 em ~6 chamadas devolvia "Marcelo Pinheiro Chagas" numa peticao assinada por outros
    _modelo(c, advogado="Marcelo Pinheiro Chagas")
    r = _extrair(c, advogado=None, corpo=_docx(TEXTO + ["Marco Tulio Fonseca Furtado OAB/MG 36.959"])).json()
    assert r["campos"]["advogado"] == "" and "advogado" in r["pendentes"] and "advogado" not in r["extraidos"]


# ---- responsabilidade: a IA oscilava entre "Solidaria", longa e "NAO LOCALIZADO" (medido 16/12)
@pytest.mark.parametrize("trecho,esperado", [
    ("Requer a condenação solidária das Reclamadas ao pagamento.", "Solidária"),
    ("reconhecida a RESPONSABILIDADE SOLIDÁRIA - grupo econômico", "Solidária"),
    ("Requer a responsabilidade subsidiária da tomadora.", "Subsidiária"),
    ("Requer condenação solidária e, sucessivamente, subsidiária.", ""),   # os dois: o advogado decide
    ("Nenhum pedido de responsabilizacao de terceiros.", ""),
])
def test_responsabilidade_vem_do_texto_quando_a_ia_deixa_vazio(c, trecho, esperado):
    _modelo(c, responsabilidade="NAO LOCALIZADO")
    r = _extrair(c, corpo=_docx(TEXTO + [trecho])).json()
    assert r["campos"]["responsabilidade"] == esperado
    assert ("responsabilidade" in r["pendentes"]) == (esperado == "")


def test_responsabilidade_que_a_ia_achou_nao_e_trocada(c):
    _modelo(c, responsabilidade="Subsidiária")
    r = _extrair(c, corpo=_docx(TEXTO + ["condenação solidária"])).json()
    assert r["campos"]["responsabilidade"] == "Subsidiária"


def test_o_prompt_do_risco_tambem_exclui_responsabilidade_solidaria_e_reflexos():
    for termo in ("solidaria", "subsidiaria", "reflexo"):
        assert termo in cf.PROMPT_RISCO


# opcoes reais do campo 3764 no LegalOne (GET ao vivo, 16/12): Direta=100, Subsidiaria=101, Solidaria=102
@pytest.mark.parametrize("da_ia,esperado", [
    ("Solidária entre as Reclamadas (grupo econômico)", "Solidária"), ("solidaria", "Solidária"),
    ("Responsabilidade subsidiária da tomadora", "Subsidiária"), ("Direta", "Direta"), ("direta da empregadora", "Direta"),
])
def test_responsabilidade_da_ia_e_forcada_a_uma_opcao_real_do_legalone(c, da_ia, esperado):
    _modelo(c, responsabilidade=da_ia)
    assert _extrair(c).json()["campos"]["responsabilidade"] == esperado


@pytest.mark.parametrize("da_ia", ["Solidária e subsidiária", "Direta e solidária", "outra coisa"])
def test_responsabilidade_ambigua_da_ia_cai_no_texto_e_sem_texto_fica_pendente(c, da_ia):
    _modelo(c, responsabilidade=da_ia)
    r = _extrair(c).json()
    assert r["campos"]["responsabilidade"] == "" and "responsabilidade" in r["pendentes"]


@pytest.mark.parametrize("trecho", ["A multa foi paga diretamente à Autora.", "Ação direta de inconstitucionalidade.",
                                    "Requer a condenação solidária. O valor foi pago diretamente à Autora."])
def test_direta_nunca_vem_do_texto_so_do_que_a_ia_disse(c, trecho):   # "diretamente"/"ação direta" nao e' tipo de responsabilidade
    _modelo(c, responsabilidade="NAO LOCALIZADO")
    r = _extrair(c, corpo=_docx(TEXTO + [trecho])).json()
    assert r["campos"]["responsabilidade"] in ("", "Solidária")


# ---- Q1: a UF so' escolhe tabela de TRT quando a peticao e' trabalhista
def test_sem_cnj_e_peticao_nao_trabalhista_o_risco_nao_usa_tabela_de_trt(c):
    _modelo(c, cidade_comarca="Betim/MG")
    civel = _docx(["ACAO ORDINARIA contra o Municipio de Betim.", "Pede a nulidade dos atos do Municipio e a restituicao dos valores. " * 5] * 8)
    r = _extrair(c, cnj=None, corpo=civel).json()
    assert r["campos"]["risco"] == "" and "risco" in r["pendentes"] and len(c.brain.chamadas) == 1


def test_cnj_trabalhista_nao_depende_da_palavra_trabalhista_no_texto(c):
    civel_com_cnj = _docx(["Peticao inicial sem a palavra do ramo. " * 6] * 10)
    assert _extrair(c, corpo=civel_com_cnj).json()["campos"]["risco"] == "Alto"   # CNJ do TRT3 digitado manda


# ---- Q3: uma unica repeticao quando a IA devolve "NAO LOCALIZADO" nos pedidos
class BrainQueFalhaUmaVez(Brain):
    def __init__(self, respostas):
        super().__init__(); self.fila_de_respostas = list(respostas)

    def ask(self, prompt, system=None, **kw):
        if "TABELA DE ASSUNTOS" not in prompt and "LITERALMENTE" not in prompt and "CATALOGO DE PEDIDOS" not in prompt and self.fila_de_respostas \
                and not (system and "CLASSIFIQUE" in system):
            self.chamadas.append(prompt); return self.fila_de_respostas.pop(0)
        return super().ask(prompt, system, **kw)


def _com_fila(monkeypatch, *respostas):
    import json
    base = json.loads(Brain.resposta)
    b = BrainQueFalhaUmaVez([json.dumps({**base, **r}) for r in respostas])
    monkeypatch.setattr(cf, "cerebro", b)
    return b


def test_pedidos_nao_localizados_sao_relidos_uma_vez_e_o_que_veio_preenchido_e_mantido(c, monkeypatch):
    b = _com_fila(monkeypatch, {"descricao_pedidos": "NAO LOCALIZADO", "objetos": "NAO LOCALIZADO", "pedidos": "p1", "cliente": "Primeira"},
                  {"descricao_pedidos": "pedidos lidos", "objetos": "objetos lidos", "pedidos": "p2", "cliente": "Segunda"})
    campos = _extrair(c).json()["campos"]
    assert campos["descricao_pedidos"] == "pedidos lidos" and campos["objetos"] == "objetos lidos"
    assert campos["pedidos"] == "p1" and campos["cliente"] == "Primeira"   # o que ja' veio nao e' trocado
    assert len([x for x in b.chamadas if "TABELA" not in x]) == 2


def test_se_a_releitura_tambem_falha_nao_ha_terceira_chamada(c, monkeypatch):
    b = _com_fila(monkeypatch, {"descricao_pedidos": "NAO LOCALIZADO"}, {"descricao_pedidos": "NAO LOCALIZADO"})
    r = _extrair(c).json()
    assert r["campos"]["descricao_pedidos"] == "NAO LOCALIZADO" and "descricao_pedidos" in r["pendentes"]
    assert len([x for x in b.chamadas if "TABELA" not in x]) == 2


def test_sem_falha_nos_pedidos_nao_ha_releitura(c, monkeypatch):
    b = _com_fila(monkeypatch, {"descricao_pedidos": "ok", "objetos": "ok", "pedidos": "ok"})
    _extrair(c)
    assert len([x for x in b.chamadas if "TABELA" not in x]) == 1


# ---- Q2: dica de rito sumarissimo (so' dica; nunca troca o valor). SM 2026 = R$ 1.621 (Decreto 12.797/2025) -> 40 SM = 64.840
@pytest.mark.parametrize("valor,procedimento,dica", [
    ("R$ 54.669,06", "Rito ordinário", True), ("54669.06", "Rito ordinário", True), ("R$ 64.840,00", "Rito ordinário", True),
    ("R$ 64.840,01", "Rito ordinário", False), ("R$ 1.538.313,83", "Rito ordinário", False),
    ("R$ 54.669,06", "Rito sumaríssimo", False), ("NAO LOCALIZADO", "Rito ordinário", False),
])
def test_dica_de_rito_sumarissimo_quando_valor_ate_40_salarios_e_rito_ordinario(c, valor, procedimento, dica):
    _modelo(c, valor_causa=valor, procedimento=procedimento)
    r = _extrair(c).json()
    assert r["campos"]["procedimento"] == procedimento                      # nunca troca o que a IA leu
    assert ("procedimento" in r["dicas"]) == dica
    if dica:
        assert "64.840" in r["dicas"]["procedimento"] and "sumar" in r["dicas"]["procedimento"].lower()


def test_pagina_mostra_as_dicas(c):
    assert "DICA" in c.get("/").text and "j.dicas" in c.get("/").text


# ---- evidencia por campo (evidencia_campos): de onde veio cada dado; sem trecho no texto = conferir
TEXTO_EV = ["RECLAMACAO TRABALHISTA de Fulano de Tal contra Empresa Ficticia Ltda, CNPJ 00.000.000/0001-00."] + ["preenchimento ficticio " * 6] * 20


def _evid(c, **trechos):
    import json
    c.brain.evidencias = json.dumps({"itens": [{"campo": k, "trecho": v} for k, v in trechos.items()]})


def test_evidencia_aparece_para_o_campo_sustentado_e_o_resto_vai_para_conferir(c):
    _evid(c, cliente="Fulano de Tal contra Empresa Ficticia Ltda")   # trecho real do documento, sustenta "Empresa Ficticia Ltda"
    r = _extrair(c, corpo=_docx(TEXTO_EV)).json()
    assert "Empresa Ficticia" in r["evidencias"]["cliente"]
    assert "cliente" not in r["sem_evidencia"] and "contrario" in r["sem_evidencia"]   # o modelo nao citou trecho do contrario


def test_campos_digitados_pelo_advogado_nao_pedem_evidencia(c):
    _extrair(c)   # cnj e advogado digitados
    pedido = c.brain.evid_prompts[0]
    assert "cliente" in pedido and '"cnj"' not in pedido and '"advogado"' not in pedido


def test_cnj_e_advogado_extraidos_pedem_evidencia(c):
    _modelo(c, cnj=CNJ_DA_PETICAO, advogado="Marco Tulio Fonseca Furtado")
    _extrair(c, cnj=None, advogado=None, corpo=_docx(TEXTO_EV + [f"Processo {CNJ_DA_PETICAO}", "Marco Tulio Fonseca Furtado OAB/MG 36.959"]))
    assert '"cnj"' in c.brain.evid_prompts[0] and '"advogado"' in c.brain.evid_prompts[0]


def test_se_o_passo_de_evidencia_falha_nada_e_marcado_nem_a_leitura_cai(c):
    c.brain.evid_erro = RuntimeError("fora do ar")
    r = _extrair(c)
    assert r.status_code == 200 and r.json()["evidencias"] == {} and r.json()["sem_evidencia"] == []
    assert r.json()["campos"]["cliente"] == "Empresa Ficticia Ltda"


def test_pagina_mostra_evidencia_e_aviso_de_sem_evidencia(c):
    h = c.get("/").text
    assert "j.evidencias" in h and "j.sem_evidencia" in h


# ---- normalizacao: a IA oscila no FORMATO (medido 16/12), nao no conteudo; o codigo padroniza
@pytest.mark.parametrize("entrada,esperado", [
    ("R$ 54.669,06", "R$ 54.669,06"), ("54.669,06", "R$ 54.669,06"), ("54669.06", "R$ 54.669,06"),
    ("R$1.538.313,83", "R$ 1.538.313,83"), ("1.538.313,83", "R$ 1.538.313,83"), ("R$ 10.000,00", "R$ 10.000,00"),
    ("NAO LOCALIZADO", "NAO LOCALIZADO"), ("", ""), ("sem valor", "sem valor"),
])
def test_valor_da_causa_sai_sempre_no_mesmo_formato(entrada, esperado):
    assert cf._normalizar({"valor_causa": entrada}, "")["valor_causa"] == esperado


@pytest.mark.parametrize("entrada,esperado", [
    ("MUNICÍPIO DE BETIM", "Município de Betim"),
    ("RESIDENCIAL BARCELONA INCORPORAÇÕES SPE LTDA", "Residencial Barcelona Incorporações SPE Ltda"),
    ("METALÚRGICA IMAGINÁRIA S/A", "Metalúrgica Imaginária S/A"),
    ("MARIA EXEMPLO DA SILVA SANTOS", "Maria Exemplo da Silva Santos"),
    ("Maria Exemplo da Silva Santos", "Maria Exemplo da Silva Santos"),   # ja' no padrao: intacto
    ("Franquia Exemplo Livros e Idiomas Ltda.", "Franquia Exemplo Livros e Idiomas Ltda."),
    ("iFood.com Agência de Restaurantes", "iFood.com Agência de Restaurantes"),            # marca com caixa propria: intacta
    ("NAO LOCALIZADO", "NAO LOCALIZADO"),
])
@pytest.mark.parametrize("campo", ["cliente", "contrario", "outros_envolvidos"])
def test_nomes_em_maiusculas_viram_nome_proprio(campo, entrada, esperado):
    assert cf._normalizar({campo: entrada}, "")[campo] == esperado


@pytest.mark.parametrize("comarca,texto,esperado", [
    ("Betim", "VARA EMPRESARIAL DE REGISTROS PUBLICOS DA COMARCA DE BETIM/MG", "Betim/MG"),
    ("Betim", "Comarca de Betim - MG, 10 de dezembro", "Betim/MG"),
    ("Contagem/MG", "VARA DO TRABALHO DE CONTAGEM/MG", "Contagem/MG"),                      # ja' tem UF
    ("Betim", "texto sem estado nenhum", "Betim"),                                          # nao inventa UF
    ("Belo Horizonte", "VARA DE BELO HORIZONTE/MG e tambem de BETIM/MG", "Belo Horizonte/MG"),
    ("NAO LOCALIZADO", "VARA DE BETIM/MG", "NAO LOCALIZADO"),
])
def test_comarca_ganha_a_uf_so_quando_o_texto_a_traz(comarca, texto, esperado):
    assert cf._normalizar({"cidade_comarca": comarca}, texto)["cidade_comarca"] == esperado


@pytest.mark.parametrize("entrada,esperado", [("NAO LOCALIZADO", "Nao"), ("", "Nao"), (None, "Nao"), ("Nao", "Nao"), ("Sim", "Sim")])
def test_redirecionamento_que_a_peticao_nao_menciona_e_nao(entrada, esperado):
    assert cf._normalizar({"redirecionamento": entrada}, "")["redirecionamento"] == esperado


def test_so_redirecionamento_e_criado_quando_ausente_e_o_resto_nao_muda():
    r = cf._normalizar({"cliente": "ANA SOUZA", "procedimento": "Procedimento Comum", "advogado": "NAO LOCALIZADO"}, "")
    assert r == {"cliente": "Ana Souza", "procedimento": "Procedimento Comum", "advogado": "NAO LOCALIZADO", "redirecionamento": "Nao"}


def test_a_pagina_devolve_os_campos_normalizados(c):
    _modelo(c, cliente="EMPRESA FICTICIA LTDA", valor_causa="54669.06", cidade_comarca="Contagem",
            redirecionamento="NAO LOCALIZADO")
    r = _extrair(c, corpo=_docx(TEXTO + ["VARA DO TRABALHO DE CONTAGEM/MG"])).json()["campos"]
    assert (r["cliente"], r["valor_causa"], r["cidade_comarca"], r["redirecionamento"]) == \
           ("Empresa Ficticia Ltda", "R$ 54.669,06", "Contagem/MG", "Nao")


# ---- votacao: 3 leituras independentes; vale o valor que a maioria devolveu (medido 16/12: a leitura oscila)
def test_em_producao_sao_tres_leituras():
    assert cf.LEITURAS == 3


def _l(**k):
    return {"cliente": "Ana", "valor_causa": "R$ 10.000,00", **k}


def test_votar_pega_o_valor_da_maioria():
    r, div = cf._votar([_l(cliente="Ana"), _l(cliente="Beto"), _l(cliente="Ana")], "")
    assert r["cliente"] == "Ana" and div == ["cliente"]


def test_votar_ignora_caixa_e_acento_e_formato_ao_contar():
    r, div = cf._votar([_l(valor_causa="54669.06"), _l(valor_causa="R$ 54.669,06"), _l(valor_causa="54.669,06")], "")
    assert r["valor_causa"] == "R$ 54.669,06" and div == []   # tres formatos = um so' valor depois de normalizar
    r, div = cf._votar([_l(cliente="MUNICIPIO DE BETIM"), _l(cliente="Município de Betim"), _l(cliente="Município de Betim")], "")
    assert r["cliente"] == "Município de Betim" and div == []


def test_votar_empate_prefere_o_preenchido_e_depois_a_primeira_leitura():
    r, div = cf._votar([_l(redirecionamento="Sim"), _l(redirecionamento="NAO LOCALIZADO")], "")
    assert r["redirecionamento"] == "Sim" and div == ["redirecionamento"]
    r, _ = cf._votar([_l(cliente="Ana"), _l(cliente="Beto")], "")
    assert r["cliente"] == "Ana"


def test_votar_um_vazio_contra_dois_preenchidos_nao_ganha_e_o_contrario_tambem_nao():
    r, _ = cf._votar([_l(procedimento="Rito ordinario"), _l(procedimento="NAO LOCALIZADO"), _l(procedimento="Rito ordinario")], "")
    assert r["procedimento"] == "Rito ordinario"
    r, _ = cf._votar([_l(procedimento="NAO LOCALIZADO"), _l(procedimento="NAO LOCALIZADO"), _l(procedimento="Rito ordinario")], "")
    assert r["procedimento"] == "NAO LOCALIZADO"


def test_votar_texto_livre_fica_com_a_primeira_leitura_preenchida_e_nao_conta_divergencia():
    r, div = cf._votar([_l(pedidos="NAO LOCALIZADO"), _l(pedidos="a) horas extras"), _l(pedidos="b) multa")], "")
    assert r["pedidos"] == "a) horas extras" and "pedidos" not in div


def test_votar_campo_que_so_uma_leitura_trouxe_vale():
    r, _ = cf._votar([_l(), _l(), _l(data_citacao="10/01/2026")], "")
    assert r["data_citacao"] == "10/01/2026"


def test_votar_com_uma_unica_leitura_devolve_ela_normalizada_sem_divergencia():
    r, div = cf._votar([_l(cliente="ANA SOUZA")], "")
    assert r["cliente"] == "Ana Souza" and div == []


def _tres(monkeypatch, *respostas):
    monkeypatch.setattr(cf, "LEITURAS", 3)
    return _com_fila(monkeypatch, *respostas)


def test_a_pagina_faz_tres_leituras_e_devolve_o_voto_da_maioria(c, monkeypatch):
    b = _tres(monkeypatch, {"cliente": "Correta Ltda"}, {"cliente": "Errada SA"}, {"cliente": "Correta Ltda"})
    r = _extrair(c).json()
    assert len([x for x in b.chamadas if "TABELA" not in x]) == 3
    assert r["campos"]["cliente"] == "Correta Ltda" and "cliente" in r["divergentes"]


def test_uma_leitura_que_falha_nao_derruba_as_outras_duas(c, monkeypatch):
    b = _tres(monkeypatch, {"cliente": "Correta Ltda"}, {"cliente": "Correta Ltda"})   # a 3a leitura cai na resposta padrao
    class Quebra(type(b)):
        n = 0
        def ask(self, prompt, system=None, **kw):
            if "TABELA" not in prompt and "LITERALMENTE" not in prompt:
                Quebra.n += 1
                if Quebra.n == 3:
                    raise RuntimeError("API fora do ar")
            return super().ask(prompt, system, **kw)
    b.__class__ = Quebra
    r = _extrair(c)
    assert r.status_code == 200 and r.json()["campos"]["cliente"] == "Correta Ltda"


def test_se_todas_as_leituras_falham_o_erro_e_claro_e_nao_500(c, monkeypatch):
    monkeypatch.setattr(cf, "LEITURAS", 3)
    def ask(prompt, system=None, **kw): raise RuntimeError("API fora do ar")
    monkeypatch.setattr(c.brain, "ask", ask)
    r = _extrair(c)
    assert r.status_code == 502 and "leitura" in r.json()["detail"].lower()


def test_pagina_marca_campo_em_que_as_leituras_divergiram(c):
    assert "j.divergentes" in c.get("/").text


# ---- pedidos: a peticao diz "a) horas extras ... (R$ 10.000,00)"; o Legal One so' aceita o nome do catalogo
def test_pedidos_viram_nomes_do_catalogo_e_o_texto_original_fica_na_descricao(c):
    import json
    c.brain.catalogo = json.dumps({"pedidos": [{"nome": "Horas extras e reflexos", "valor": "R$ 10.000,00"}, {"nome": "Danos Morais", "valor": ""}, "Inventado"]})
    _modelo(c, pedidos="a) horas extras (R$ 10.000,00); b) danos morais", descricao_pedidos="texto longo dos pedidos")
    r = _extrair(c, corpo=_docx(TEXTO + ["horas extras e reflexos no valor de R$ 10.000,00"])).json()["campos"]
    assert r["pedidos"] == "Horas extras e reflexos | R$ 10.000,00; Danos Morais" and r["descricao_pedidos"] == "texto longo dos pedidos"
    assert "CATALOGO DE PEDIDOS" in c.brain.catalogo_prompts[0]


def test_se_o_modelo_nao_acha_pedido_no_catalogo_fica_o_que_foi_extraido(c):
    _modelo(c, pedidos="a) algo raro")
    assert _extrair(c).json()["campos"]["pedidos"] == "a) algo raro"


def test_se_o_passo_do_catalogo_falha_fica_o_que_foi_extraido_e_a_leitura_segue(c):
    c.brain.catalogo = "nao e json"
    _modelo(c, pedidos="a) horas extras")
    r = _extrair(c)
    assert r.status_code == 200 and r.json()["campos"]["pedidos"] == "a) horas extras"


def test_o_prompt_do_risco_manda_repetir_o_valor_que_cobre_mais_de_um_assunto():
    # medido 16/12: "FGTS com multa de 40%: R$ 3.000,00" ia so' num dos dois assuntos e o risco do processo ficava vazio
    assert "mesmo valor" in cf.PROMPT_RISCO and "repita" in cf.PROMPT_RISCO.lower()


def test_jurisprudencia_verificada_substitui_o_padrao_e_mostra_a_fonte(c, monkeypatch):
    base = [{"id": "SUM-437", "tipo": "Súmula", "titulo": "INTERVALO INTRAJORNADA PARA REPOUSO E ALIMENTAÇÃO",
             "texto": "A não concessão ou a concessão parcial do intervalo intrajornada mínimo implica o pagamento total do período correspondente."}]
    monkeypatch.setattr(cf.jp, "BASE", base)
    c.brain.catalogo = json.dumps({"pedidos": [{"nome": "Intervalo intrajornada", "valor": ""}]})
    monkeypatch.setattr(cf.pcat, "_POR_CHAVE", {**cf.pcat._POR_CHAVE, cf.pcat._chave("Intervalo intrajornada"): "Intervalo intrajornada"})
    c.brain.juris = json.dumps({"pedidos": [{"pedido": "Intervalo intrajornada", "precedente": "SUM-437", "favorece": "reclamante",
                                             "trecho": "a não concessão ou a concessão parcial do intervalo intrajornada mínimo implica o pagamento total"}]})
    r = _extrair(c, polo="Reclamante").json()
    assert r["campos"]["probabilidade"] == "Êxito" and r["campos"]["grau_probabilidade"] == "Provável"
    assert r["jurisprudencia"]["fontes"][0]["id"] == "SUM-437" and cf.jp.ATUALIZADO_EM in r["jurisprudencia"]["base"]
    assert "SUM-437" in r["dicas"]["grau_probabilidade"] and cf.jp.ATUALIZADO_EM in r["dicas"]["grau_probabilidade"]


def test_sem_precedente_aplicavel_continua_o_padrao_do_escritorio(c):
    r = _extrair(c, polo="Reclamado").json()
    assert r["jurisprudencia"] is None
    assert r["campos"]["probabilidade"] == "Perda" and r["campos"]["grau_probabilidade"] == "Possível"


# --- natureza: a mesma tela atende Trabalhista, Civel e Empresarial; o robo precisa saber qual
def test_natureza_padrao_e_trabalhista_e_vai_no_pedido(c):
    assert _extrair(c).json()["campos"]["natureza"] == "Trabalhista"


@pytest.mark.parametrize("natureza,polo,cont,prob", [("Cível", "Autor", "Ativa", "Êxito"), ("Cível", "Réu", "Passiva", "Perda"),
                                                    ("Empresarial", "Exequente", "Ativa", "Êxito"), ("Cível", "Executado", "Passiva", "Perda")])
def test_civel_e_empresarial_usam_autor_reu_e_o_padrao_de_previsao(c, natureza, polo, cont, prob):
    r = _extrair(c, natureza=natureza, polo=polo).json()["campos"]
    assert r["natureza"] == natureza and r["posicao"] == polo and r["contingencia"] == cont
    assert r["probabilidade"] == prob and r["grau_probabilidade"] == "Possível"


def test_polo_tem_que_ser_da_natureza(c):
    assert _extrair(c, natureza="Cível", polo="Reclamante").status_code == 422
    assert _extrair(c, natureza="Trabalhista", polo="Autor").status_code == 422
    assert _extrair(c, natureza="Tributário", polo="Autor").status_code == 422   # natureza sem suporte: nao chuta


def test_civel_usa_o_catalogo_civel_e_nao_o_trabalhista(c):
    c.brain.catalogo = json.dumps({"pedidos": [{"nome": "Agravo de Instrumento", "valor": ""}]})
    r = _extrair(c, natureza="Cível", polo="Autor").json()["campos"]
    assert r["pedidos"] == "Agravo de Instrumento" and "Agravo de Instrumento" in c.brain.catalogo_prompts[0]
    assert "Horas extras e reflexos" not in c.brain.catalogo_prompts[0]


def test_civel_nao_mostra_campos_trabalhistas_e_nao_usa_jurisprudencia_do_tst(c, monkeypatch):
    monkeypatch.setattr(cf.jstj, "KEY", "")   # sem Kangal: nenhum candidato do STJ
    j = _extrair(c, natureza="Cível", polo="Autor").json()
    assert not {"vinculo", "tipo_vinculo", "responsabilidade", "redirecionamento", "funcao_rcte", "vinculo_trabalhista"} & set(j["campos"])
    assert j["jurisprudencia"] is None and getattr(c.brain, "juris_prompts", []) == []   # nada de TST para o civel
    assert "STJ" in j["dicas"]["grau_probabilidade"]


def test_civel_usa_o_stj_e_mostra_a_fonte(c, monkeypatch):
    monkeypatch.setattr(cf.jstj, "buscar", lambda pedido, k=8: [{"id": "STJ-SUM-385", "titulo": "Súmula 385/STJ",
        "texto": "Da anotação irregular em cadastro de proteção ao crédito, não cabe indenização por dano moral, quando preexistente legítima inscrição."}])
    c.brain.catalogo = json.dumps({"pedidos": [{"nome": "Danos Morais", "valor": "R$ 8.000,00"}]})
    c.brain.juris = json.dumps({"pedidos": [{"pedido": "Danos Morais", "precedente": "STJ-SUM-385", "favorece": "autor",
                                             "trecho": "não cabe indenização por dano moral, quando preexistente legítima inscrição"}]})
    r = _extrair(c, natureza="Cível", polo="Autor").json()
    assert r["jurisprudencia"]["fontes"][0]["id"] == "STJ-SUM-385" and "STJ" in r["jurisprudencia"]["base"]
    assert r["campos"]["probabilidade"] == "Êxito" and r["campos"]["grau_probabilidade"] == "Provável"
    assert "STJ" in r["dicas"]["grau_probabilidade"] and "TST" not in r["dicas"]["grau_probabilidade"]



def test_confirmar_aceita_civel_e_manda_a_natureza_para_a_fila(c, monkeypatch):
    enviados = []
    class _R:
        status_code = 202
        def json(self): return {"id": 7, "status": "pendente"}
    monkeypatch.setattr(cf, "_fila", lambda m, p, **k: enviados.append(k["json"]) or _R())
    campos = {"tipo_cadastro": "CADASTRO INICIAL", "cnj": CNJ, "cliente": "Fulano", "contrario": "Beltrano", "posicao": "Autor",
              "natureza": "Cível", "advogado": "Marcello Silva Nunes Leite"}
    assert c.post("/confirmar", json={"campos": campos}).status_code == 200
    assert enviados[0]["natureza"] == "Cível" and enviados[0]["posicao"] == "Autor"
    assert c.post("/confirmar", json={"campos": {**campos, "posicao": "Reclamante"}}).status_code == 422   # polo de outra natureza


def test_a_tela_oferece_a_escolha_da_natureza(c):
    h = c.get("/").text
    assert "id=natureza" in h and "Cível" in h and "Empresarial" in h


# --- natureza detectada pela peticao (o advogado nao precisa dizer)


def _cnj_j(j, n="0099111"):
    dd = 98 - (int(f"{n}2026{j}130024" + "00") % 97)
    return f"{n}-{dd:02d}.2026.{j}.13.0024"


def test_cnj_da_justica_do_trabalho_define_trabalhista_sem_perguntar_ao_modelo(c):
    r = _extrair(c, polo="ativo", natureza="").json()["campos"]
    assert r["natureza"] == "Trabalhista" and r["posicao"] == "Reclamante" and r["contingencia"] == "Ativa"
    assert getattr(c.brain, "natureza_prompts", []) == []


def test_sem_cnj_trabalhista_o_modelo_classifica_e_o_polo_vira_o_da_natureza(c):
    c.brain.natureza = '{"natureza": "Cível"}'
    j = _extrair(c, cnj=_cnj_j(8), polo="passivo", natureza="").json()
    assert j["campos"]["natureza"] == "Cível" and j["campos"]["posicao"] == "Réu" and j["campos"]["contingencia"] == "Passiva"
    assert "natureza" in j["extraidos"] and len(c.brain.natureza_prompts) == 1
    c.brain.natureza = '{"natureza": "Empresarial"}'
    assert _extrair(c, cnj=_cnj_j(8), polo="ativo", natureza="").json()["campos"]["natureza"] == "Empresarial"


def test_a_leitura_ja_recebe_a_regra_de_polo_da_natureza_detectada(c):
    c.brain.natureza = '{"natureza": "Cível"}'
    _extrair(c, cnj=_cnj_j(8), polo="ativo", natureza="")
    assert "representa o Autor" in c.brain.visto[0]


def test_natureza_que_o_escritorio_nao_atende_pede_escolha_manual(c):
    for resposta in ('{"natureza": "Tributária"}', "isto nao e json", '{"natureza": "Outra"}'):
        c.brain.natureza = resposta
        r = _extrair(c, cnj=_cnj_j(8), polo="ativo", natureza="")
        assert r.status_code == 422 and "natureza" in r.text.lower()


def test_natureza_escolhida_na_tela_vale_sobre_a_deteccao(c):
    r = _extrair(c, cnj=_cnj_j(8), polo="Autor", natureza="Empresarial").json()["campos"]
    assert r["natureza"] == "Empresarial" and getattr(c.brain, "natureza_prompts", []) == []


def test_polo_invalido_continua_recusado(c):
    assert _extrair(c, polo="Terceiro", natureza="").status_code == 422


# --- natureza nao se corrige na conferencia: pedidos, risco e jurisprudencia dependem dela
def test_confirmar_recusa_natureza_alterada_depois_da_leitura(c, monkeypatch):
    enviados = []
    class _R:
        status_code = 202
        def json(self): return {"id": 7, "status": "pendente"}
    monkeypatch.setattr(cf, "_fila", lambda m, p, **k: enviados.append(k["json"]) or _R())
    campos = {"tipo_cadastro": "CADASTRO INICIAL", "cnj": CNJ, "cliente": "Fulano", "contrario": "Beltrano", "posicao": "Autor",
              "natureza": "Empresarial", "advogado": "Marcello Silva Nunes Leite"}
    r = c.post("/confirmar", json={"campos": campos, "natureza_lida": "Cível"})
    assert r.status_code == 422 and "natureza" in r.text.lower() and "envie" in r.text.lower() and enviados == []
    assert c.post("/confirmar", json={"campos": campos, "natureza_lida": "Empresarial"}).status_code == 200


def test_a_tela_trava_o_campo_natureza_e_manda_a_natureza_lida(c):
    h = c.get("/").text
    assert "natureza_lida" in h and "readOnly" in h


def test_nao_avisa_divergencia_de_campo_que_o_codigo_decide(c, monkeypatch):
    # as leituras divergem em campos que o codigo sobrescreve (risco, grau, probabilidade...): aviso falso, o valor nao veio do voto
    _tres(monkeypatch, {"cliente": "A Ltda", "risco": "Alto", "grau_probabilidade": "Remota", "probabilidade": "Perda", "contingencia": "Ativa"},
          {"cliente": "B SA", "risco": "Baixo", "grau_probabilidade": "Provável", "probabilidade": "Êxito", "contingencia": "Passiva"},
          {"cliente": "A Ltda", "risco": "Médio", "grau_probabilidade": "Possível", "probabilidade": "Perda", "contingencia": "Ativa"})
    r = _extrair(c).json()
    assert r["divergentes"] == ["cliente"]


def test_nao_avisa_divergencia_do_que_o_advogado_digitou(c, monkeypatch):
    _tres(monkeypatch, {"cnj": "1"}, {"cnj": "2"}, {"cnj": "3"})
    assert "cnj" not in _extrair(c).json()["divergentes"]   # o CNJ digitado vale; a leitura nem entra


def test_advogado_com_grafias_diferentes_da_mesma_pessoa_nao_diverge(c, monkeypatch):
    _tres(monkeypatch, {"advogado": "Marcello Leite"}, {"advogado": "Marcello Silva Nunes Leite"}, {"advogado": "Dr. Marcello S. N. Leite"})
    r = _extrair(c, advogado=None).json()
    assert "advogado" not in r["divergentes"]


# ---- recurso: mesma tela, outro tipo de peca (campos do RECURSO, sem pedidos/risco/jurisprudencia)
RECURSO_JSON = ('{"cnj": "NAO LOCALIZADO", "cliente": "Empresa Ficticia Ltda", "contrario": "Fulano de Tal", '
                '"tipo_classe_recurso": "Recurso Ordinario", "orgao": "TRT3", "uf": "MG", "numero_turma": "2a Turma", '
                '"objetos_recurso": "reforma da sentenca", "data_distribuicao": "NAO LOCALIZADO", '
                '"pedidos": "Horas Extras", "risco": "Alto"}')


def test_recurso_extrai_so_os_campos_do_recurso(c):
    c.brain.resposta = RECURSO_JSON
    j = _extrair(c, tipo="recurso").json()
    k = j["campos"]
    assert k["tipo_cadastro"] == "RECURSO" and k["tipo_classe_recurso"] == "Recurso Ordinario" and k["orgao"] == "TRT3"
    assert k["vinculo"] == CNJ and k["cnj"] == CNJ            # sem outro numero na peca: origem = o proprio CNJ
    assert "pedidos" not in k and "risco" not in k and "probabilidade" not in k   # isso e' da inicial
    assert not c.brain.catalogo_prompts and not getattr(c.brain, "juris_prompts", None)
    assert "RECURSO" in c.brain.visto[1] and j["dicas"] == {}   # prompt proprio do recurso, nao o da inicial
    assert "tipo_cadastro" not in j["extraidos"]               # o advogado escolheu o tipo na tela


def test_tipo_vazio_a_ia_identifica_e_avisa(c):
    c.brain.tipo = '{"tipo": "recurso"}'
    c.brain.resposta = RECURSO_JSON
    j = _extrair(c).json()
    assert j["campos"]["tipo_cadastro"] == "RECURSO" and "tipo_cadastro" in j["extraidos"]


def test_tipo_invalido_e_recusado(c):
    r = _extrair(c, tipo="sentenca")
    assert r.status_code == 422 and "tipo deve ser" in r.json()["detail"]


def test_recurso_sem_cnj_e_recusado(c):
    c.brain.resposta = RECURSO_JSON
    r = _extrair(c, tipo="recurso", cnj="")
    assert r.status_code == 422 and "CNJ" in r.json()["detail"]


def _recurso_confirmado(**mudar):
    c = {"tipo_cadastro": "RECURSO", "natureza": "Trabalhista", "cnj": CNJ, "vinculo": CNJ, "cliente": "Empresa Ficticia Ltda",
         "posicao": "Reclamado", "advogado": "Marcello Silva Nunes Leite", "tipo_classe_recurso": "Recurso Ordinario",
         "orgao": "TRT3", "pedidos": "nao deve ir", "risco": "Alto"}
    return {"campos": {**c, **mudar}}


def test_confirmar_recurso_vai_para_a_fila_so_com_os_campos_do_recurso(c, monkeypatch):
    enviado = {}
    class _R:
        status_code = 202
        def json(self): return {"id": 7, "status": "pendente"}
    monkeypatch.setattr(cf, "_fila", lambda m, path, json=None: enviado.update(corpo=json) or _R())
    r = c.post("/confirmar", json=_recurso_confirmado())
    assert r.status_code == 200, r.text
    p = enviado["corpo"]
    assert p["tipo_cadastro"] == "RECURSO" and p["vinculo"] == CNJ and p["tipo_classe_recurso"] == "Recurso Ordinario"
    assert "pedidos" not in p and "risco" not in p and p["conferido"] is True


@pytest.mark.parametrize("mudar,trecho", [({"tipo_classe_recurso": ""}, "tipo_classe_recurso"),
                                          ({"vinculo": "123"}, "vinculo"), ({"cliente": ""}, "cliente")])
def test_confirmar_recurso_exige_o_essencial(c, mudar, trecho):
    r = c.post("/confirmar", json=_recurso_confirmado(**mudar))
    assert r.status_code == 422 and trecho in r.json()["detail"]


# ---- decisao: so' os campos que o cadastro HTTP grava; tipo/resultado/motivo so' valem se forem opcoes do LegalOne
DECISAO_JSON = ('{"cnj": "NAO LOCALIZADO", "cliente": "Empresa Ficticia Ltda", "contrario": "Fulano de Tal", '
                '"tipo_resultado": "sentenca", "resultado": "Exito total", "motivo_resultado": "motivo inventado pelo modelo", '
                '"data_sentenca": "10/12/2026", "data_resultado": "NAO LOCALIZADO", "valor_acordo_condenacao": "R$ 8.000,00", '
                '"pedidos": "Horas Extras", "risco": "Alto"}')


def test_decisao_extrai_so_os_campos_da_decisao_e_so_opcoes_reais(c):
    c.brain.resposta = DECISAO_JSON
    j = _extrair(c, tipo="decisao").json()
    k = j["campos"]
    assert k["tipo_cadastro"] == "DECISOES" and k["fase"] == "Decisória"
    assert k["tipo_resultado"] == "Sentença" and k["resultado"] == "Êxito total"   # grafia do LegalOne, nao a do modelo
    assert k["motivo_resultado"] == "NAO LOCALIZADO"                                 # motivo fora da lista nao passa
    assert k["data_resultado"] == "10/12/2026"                                       # sem outra data: a da sentenca
    assert "pedidos" not in k and "risco" not in k and "probabilidade" not in k
    assert not c.brain.catalogo_prompts and j["dicas"] == {}
    assert "Êxito total" in c.brain.visto[1] and "Sentença" in c.brain.visto[1]     # as opcoes reais vao no prompt


def test_decisao_sem_cnj_e_recusada(c):
    c.brain.resposta = DECISAO_JSON
    r = _extrair(c, tipo="decisao", cnj="")
    assert r.status_code == 422 and "CNJ" in r.json()["detail"]


def test_tipo_da_peca_outra_e_recusado(c):
    c.brain.tipo = '{"tipo": "outra"}'
    r = _extrair(c)
    assert r.status_code == 422 and "nao parece" in r.json()["detail"]


def _decisao_confirmada(**mudar):
    d = {"tipo_cadastro": "DECISOES", "natureza": "Trabalhista", "cnj": CNJ, "cliente": "Empresa Ficticia Ltda",
         "posicao": "Reclamado", "advogado": "Marcello Silva Nunes Leite", "tipo_resultado": "sentenca", "resultado": "exito total",
         "motivo_resultado": "Revelia", "data_sentenca": "10/12/2026", "data_resultado": "10/12/2026",
         "valor_acordo_condenacao": "R$ 8.000,00", "pedidos": "nao deve ir", "risco": "Alto"}
    return {"campos": {**d, **mudar}}


def test_confirmar_decisao_vai_para_a_fila_com_opcoes_canonicas(c, monkeypatch):
    enviado = {}
    class _R:
        status_code = 202
        def json(self): return {"id": 8, "status": "pendente"}
    monkeypatch.setattr(cf, "_fila", lambda m, path, json=None: enviado.update(corpo=json) or _R())
    r = c.post("/confirmar", json=_decisao_confirmada())
    assert r.status_code == 200, r.text
    p = enviado["corpo"]
    assert p["tipo_cadastro"] == "DECISOES" and p["tipo_resultado"] == "Sentença" and p["resultado"] == "Êxito total"
    assert p["fase"] == "Decisória" and p["valor_acordo_condenacao"] == "R$ 8.000,00"
    assert "pedidos" not in p and "risco" not in p


@pytest.mark.parametrize("mudar,trecho", [({"resultado": "ganhou"}, "resultado"), ({"tipo_resultado": ""}, "tipo_resultado"),
                                          ({"data_sentenca": "", "data_resultado": ""}, "data_")])
def test_confirmar_decisao_exige_o_essencial(c, mudar, trecho):
    r = c.post("/confirmar", json=_decisao_confirmada(**mudar))
    assert r.status_code == 422 and trecho in r.json()["detail"]


def test_confirmar_decisao_com_motivo_fora_da_lista_segue_sem_o_motivo(c, monkeypatch):
    enviado = {}
    class _R:
        status_code = 202
        def json(self): return {"id": 9, "status": "pendente"}
    monkeypatch.setattr(cf, "_fila", lambda m, path, json=None: enviado.update(corpo=json) or _R())
    assert c.post("/confirmar", json=_decisao_confirmada(motivo_resultado="inventado")).status_code == 200
    assert enviado["corpo"]["motivo_resultado"] == ""


def test_pagina_oferece_os_tres_tipos_e_so_as_opcoes_reais_da_decisao(c):
    h = c.get("/", follow_redirects=True).text
    assert "Decisão (sentença/acórdão)" in h and "Ler a peça" in h
    assert '"Êxito total"' in h and '"Sentença"' in h   # listas do Legal One no seletor da tela
    assert "lcontrato" in h                             # contrato de honorarios so' vale na inicial
