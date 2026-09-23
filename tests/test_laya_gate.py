"""Portao Laya: so decide quando esta confiante, e nunca ve campos que vazam a resposta."""
import claude_brain


class _RouterFake:
    """Router falso — registra o que recebeu, pra provar o contrato de chamada."""

    def __init__(self, choice="RECURSO", confidence=0.9):
        self.choice, self.confidence = choice, confidence
        self.state = self.questions = self.model = None

    def predict(self, state, questions, model=None):
        self.state, self.questions, self.model = state, questions, model
        return {"answers": {"tipo": {"choice": self.choice, "confidence": self.confidence,
                                     "probabilities": {}}}}


DADOS = {
    "fase": "Recursal",
    "instancia": "2a instancia",
    "pedidos": "Adicional de insalubridade",
    # ruido que precisa ficar de fora do estado:
    "tipo_cadastro": "RECURSO",
    "perguntas_forms": [{"pergunta": "Tipo de cadastro", "resposta": "Recurso"}],
    "cnj": "0010155-82.2025.5.03.0097",
}


def test_confiante_decide(monkeypatch):
    fake = _RouterFake("RECURSO", 0.9)
    monkeypatch.setattr(claude_brain, "_laya_router", fake)
    r = claude_brain._classificar_com_laya(DADOS)
    assert r["tipo_tarefa"] == "RECURSO"
    assert r["confianca"] == 0.9


def test_abaixo_do_limite_cai_no_claude(monkeypatch):
    monkeypatch.setattr(claude_brain, "_laya_router", _RouterFake("RECURSO", 0.59))
    assert claude_brain._classificar_com_laya(DADOS) is None


def test_estado_nao_vaza_a_resposta(monkeypatch):
    """perguntas_forms traz a resposta literal do Forms e estoura o contexto:
    foi o bug que invalidou a primeira avaliacao. Tem que ficar fora."""
    fake = _RouterFake()
    monkeypatch.setattr(claude_brain, "_laya_router", fake)
    claude_brain._classificar_com_laya(DADOS)
    assert "perguntas_forms" not in fake.state
    assert "tipo_cadastro" not in fake.state
    assert fake.state["fase"] == "Recursal"  # campo de sinal preservado


def test_fixa_o_checkpoint_multilingue(monkeypatch):
    """Sem fixar, o Router manda PT sem acento pro checkpoint ingles."""
    fake = _RouterFake()
    monkeypatch.setattr(claude_brain, "_laya_router", fake)
    claude_brain._classificar_com_laya(DADOS)
    assert fake.model == "multilingual"


def test_rotulo_desconhecido_nao_passa(monkeypatch):
    """Se o modelo devolver algo fora do vocabulario do pipeline, ignora."""
    monkeypatch.setattr(claude_brain, "_laya_router", _RouterFake("BANANA", 0.99))
    assert claude_brain._classificar_com_laya(DADOS) is None


def test_indisponivel_cai_no_claude(monkeypatch):
    monkeypatch.setattr(claude_brain, "_laya_router", False)
    assert claude_brain._classificar_com_laya(DADOS) is None


def test_erro_na_predicao_cai_no_claude(monkeypatch):
    class _Explode:
        def predict(self, *a, **k):
            raise RuntimeError("modelo travou")

    monkeypatch.setattr(claude_brain, "_laya_router", _Explode())
    assert claude_brain._classificar_com_laya(DADOS) is None


def test_sem_campos_de_sinal_cai_no_claude(monkeypatch):
    monkeypatch.setattr(claude_brain, "_laya_router", _RouterFake())
    assert claude_brain._classificar_com_laya({"cnj": "x"}) is None


def test_resposta_com_formato_inesperado_cai_no_claude(monkeypatch):
    """Se o laya mudar o formato, degrada em vez de estourar KeyError."""
    class _Formato:
        def predict(self, *a, **k):
            return {"answers": {"tipo": {}}}

    monkeypatch.setattr(claude_brain, "_laya_router", _Formato())
    assert claude_brain._classificar_com_laya(DADOS) is None


def test_preaquecer_carrega_fora_do_laco(monkeypatch):
    """Evita os ~57 s de carga do modelo no primeiro processo do dia."""
    monkeypatch.setattr(claude_brain, "_laya_router", _RouterFake())
    assert claude_brain.preaquecer_laya() is True


def test_preaquecer_sem_laya_instalado(monkeypatch):
    monkeypatch.setattr(claude_brain, "_laya_router", False)
    assert claude_brain.preaquecer_laya() is False
