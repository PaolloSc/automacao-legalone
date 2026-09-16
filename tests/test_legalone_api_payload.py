from legalone_api_payload import (
    build_claims,
    build_lawsuit_payload,
    build_participants,
    parse_valor_brl,
)


class FakeResolver:
    def resolve_natureza(self, name):
        return {"Trabalhista": 10}.get(name)

    def resolve_area(self, name):
        return {"Trabalhista": 3}.get(name)

    def resolve_tipo_acao(self, name):
        return {"Reclamacao Trabalhista": 7}.get(name)

    def resolve_posicao(self, name):
        return {"Réu": 2, "Autor": 1, "Responsável": 6}.get(name)

    def resolve_contact_id(self, doc):
        return {"12345678000199": 100, "11122233344": 200}.get(
            "".join(ch for ch in str(doc) if ch.isdigit())
        )

    def resolve_contact_by_name(self, name):
        return {
            "ACME LTDA": 100,
            "Fulano": 200,
            "Dra. Fulana": 300,
        }.get(str(name).strip())

    def resolve_status(self, name):
        return {"Ativo": 1}.get(name)


def test_parse_valor_brl():
    assert parse_valor_brl("R$ 1.234,56") == 1234.56
    assert parse_valor_brl("50.000,00") == 50000.0
    assert parse_valor_brl("") is None


def test_build_claims_maps_probability_and_amount():
    claims = build_claims([
        {"pedido": "Horas Extras", "tipo": "Exito", "grau": "Provavel", "valor": "10.000,00"},
        {"pedido": "Danos", "tipo": "Perda", "grau": "Remota", "valor": "1.000,00"},
    ])
    assert claims[0]["probabilityType"] == "Success"
    assert claims[0]["contingency"] == "Active"
    assert claims[0]["claimAmount"]["value"] == 10000.0
    assert claims[1]["probabilityType"] == "Loss"
    assert claims[1]["contingency"] == "Passive"


def test_build_participants_omits_missing_contact():
    dados = {
        "cliente": "ACME LTDA",
        "cnpj_cliente": "12.345.678/0001-99",
        "posicao": "Reclamado",
        "contrario": "Ninguem Cadastrado",
        "cpf_contrario": "000.000.000-00",
    }
    parts = build_participants(dados, FakeResolver())
    assert len(parts) == 1
    assert parts[0]["contactId"] == 100
    assert parts[0]["positionId"] == 2


def test_build_participants_falls_back_to_name_without_document():
    """Forms raramente traz CPF/CNPJ — precisa resolver cliente/contrario por nome."""
    dados = {"cliente": "ACME LTDA", "contrario": "Fulano"}
    parts = build_participants(dados, FakeResolver())
    assert len(parts) == 2
    assert parts[0] == {
        "contactId": 100, "isMainParticipant": True, "type": "Customer", "positionId": 2,
    }
    assert parts[1] == {
        "contactId": 200, "isMainParticipant": False, "type": "OtherParty", "positionId": 1,
    }


def test_build_participants_person_in_charge_uses_contact_id_not_user_id():
    """A API rejeita 'userId' (nao existe em LitigationParticipantModel,
    confirmado ao vivo) — advogado responsavel tem que ir como contactId,
    igual todo outro participante, com a posicao fixa 'Responsável'."""
    dados = {"advogado": "Dra. Fulana"}
    parts = build_participants(dados, FakeResolver())
    assert parts == [{
        "contactId": 300,
        "isMainParticipant": True,
        "type": "PersonInCharge",
        "positionId": 6,
    }]


def test_build_lawsuit_payload_folder_defaults_to_cnj():
    dados = {"cnj": "0010307-23.2026.5.03.0089"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["folder"] == "0010307-23.2026.5.03.0089"


def test_build_lawsuit_payload_folder_uses_explicit_value_when_present():
    dados = {"cnj": "0010307-23.2026.5.03.0089", "folder": "Proc - 0007344"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["folder"] == "Proc - 0007344"


def test_build_lawsuit_payload_status_defaults_to_ativo_when_unset():
    dados = {"cnj": "0010307-23.2026.5.03.0089"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["statusId"] == 1


def test_build_lawsuit_payload_office_ids_from_default():
    dados = {"cnj": "0010307-23.2026.5.03.0089"}
    payload = build_lawsuit_payload(dados, FakeResolver(), default_office_id=1)
    assert payload["responsibleOfficeId"] == 1
    assert payload["originOfficeId"] == 1


def test_build_participants_customer_position_defaults_to_reu_when_missing():
    """Sem 'posicao' explicita e sem pista no funcao_rcte, cliente vira Réu
    por padrao — mesma regra ja usada no bot de navegador para trabalhista
    (o escritorio normalmente defende o empregador)."""
    dados = {"cliente": "ACME LTDA", "cnpj_cliente": "12.345.678/0001-99"}
    parts = build_participants(dados, FakeResolver())
    assert parts[0]["positionId"] == 2


def test_build_participants_customer_position_infers_autor_from_funcao_rcte():
    """Se o texto do 'Funcao exercida pelo RCTE' indicar que o cliente e o
    reclamante (autor), nao usa o default de reu."""
    dados = {
        "cliente": "ACME LTDA",
        "cnpj_cliente": "12.345.678/0001-99",
        "funcao_rcte": "Reclamante - autor da acao",
    }
    parts = build_participants(dados, FakeResolver())
    assert parts[0]["positionId"] == 1


def test_build_participants_other_party_gets_opposite_position():
    """Contrario fica com a posicao oposta a do cliente — se o cliente e Réu
    (default), o contrario e Autor."""
    dados = {"cliente": "ACME LTDA", "cnpj_cliente": "12.345.678/0001-99", "contrario": "Fulano"}
    parts = build_participants(dados, FakeResolver())
    otherparty = next(p for p in parts if p["type"] == "OtherParty")
    assert otherparty["positionId"] == 1


def test_build_lawsuit_payload_full():
    dados = {
        "cnj": "0010307-23.2026.5.03.0089",
        "titulo": "ACME x Fulano",
        "natureza": "Trabalhista",
        "responsavel": "Trabalhista",
        "tipo_acao": "Reclamacao Trabalhista",
        "valor_causa": "50.000,00",
        "cliente": "ACME LTDA",
        "cnpj_cliente": "12.345.678/0001-99",
        "posicao": "Reclamado",
        "contrario": "Fulano",
        "cpf_contrario": "111.222.333-44",
    }
    pedidos = [{"pedido": "Horas Extras", "tipo": "Exito", "grau": "Provavel", "valor": "10.000,00"}]
    payload = build_lawsuit_payload(dados, FakeResolver(), pedidos=pedidos, default_status_id=1)
    assert payload["identifierNumber"] == "0010307-23.2026.5.03.0089"
    assert payload["type"] == "Judicial"
    assert payload["natureId"] == 10
    assert payload["responsibleAreaId"] == 3
    assert payload["originAreaId"] == 3
    assert payload["actionTypeId"] == 7
    assert payload["statusId"] == 1
    assert payload["monetaryAmount"]["value"] == 50000.0
    assert payload["MonetaryAmountType"] == "Determined"
    assert len(payload["participants"]) == 2
    assert len(payload["claims"]) == 1
