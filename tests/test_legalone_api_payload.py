from legalone_api_payload import (
    build_appeal_payload,
    build_archive_payload,
    build_decision_payload,
    build_task_payload,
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

    def resolve_claim_type(self, name, nature_id):
        return {("Horas Extras", 10): 42, ("Danos", 10): 43}.get((name, nature_id))

    def resolve_claim_probability(self, name, probability_type=None):
        table = {
            ("Provavel", "Success"): 2,
            ("Remota", "Success"): 1,
            ("Provavel", "Loss"): 6,
            ("Remota", "Loss"): 7,
        }
        return table.get((name, probability_type or "Success"))

    def resolve_tribunal(self, name):
        return {"TRT da 8ª Região": 299}.get(name)

    def resolve_comarca(self, name):
        return {"Abaetetuba": 4491}.get(name)

    def resolve_risk(self, name):
        return {"Alto": 1}.get(name)

    def resolve_result(self, name):
        return {"Procedente": 7}.get(name)


def test_parse_valor_brl():
    assert parse_valor_brl("R$ 1.234,56") == 1234.56
    assert parse_valor_brl("50.000,00") == 50000.0
    assert parse_valor_brl("") is None


def test_build_claims_resolves_claim_id_by_name_and_nature():
    """'pedido' nao e texto livre — a API exige claim.id de um catalogo
    restrito por natureza (GET /litigationclaimtypename filtrado por
    natureId), confirmado ao vivo: 'Nome de pedido selecionado nao pode
    ser utilizado com a natureza selecionada.'"""
    claims = build_claims(
        [{"pedido": "Horas Extras", "tipo": "Exito", "grau": "Provavel", "valor": "10.000,00"}],
        FakeResolver(),
        nature_id=10,
        default_rating_id=99,
    )
    assert claims[0]["claim"] == {"id": 42}
    assert claims[0]["natureId"] == 10


def test_build_claims_maps_probability_and_amount():
    claims = build_claims(
        [
            {"pedido": "Horas Extras", "tipo": "Exito", "grau": "Provavel", "valor": "10.000,00"},
            {"pedido": "Danos", "tipo": "Perda", "grau": "Remota", "valor": "1.000,00"},
        ],
        FakeResolver(),
        nature_id=10,
        default_rating_id=99,
    )
    rating0 = claims[0]["claimRatings"][0]
    assert rating0["ProbabilityType"] == "Success"
    assert claims[0]["contingency"] == "Active"
    assert rating0["ClaimAmount"]["Value"] == 10000.0
    assert rating0["Probability"] == {"id": 2}
    assert rating0["Rating"] == {"id": 99}
    rating1 = claims[1]["claimRatings"][0]
    assert rating1["ProbabilityType"] == "Loss"
    assert claims[1]["contingency"] == "Passive"
    assert rating1["Probability"] == {"id": 7}


def test_build_claims_probability_lookup_uses_success_or_loss_range():
    """/litigationclaimratingprobability tem duas faixas paralelas de id
    (confirmado ao vivo via PATCH: id da faixa errada dá 400 "Probabilidade
    selecionada nao foi encontrada") — 'Provavel' de Exito e 'Provavel' de
    Perda sao ids diferentes, e o pedido ja sabe seu proprio tipo."""
    claims = build_claims(
        [{"pedido": "Danos", "tipo": "Perda", "grau": "Provavel", "valor": "1.000,00"}],
        FakeResolver(),
        nature_id=10,
        default_rating_id=99,
    )
    assert claims[0]["claimRatings"][0]["Probability"] == {"id": 6}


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
        "contactId": 200, "isMainParticipant": True, "type": "OtherParty", "positionId": 1,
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


def test_build_lawsuit_payload_contingency_and_probability_type():
    """contingency/probabilityType sao enums diretos do processo (nao do
    pedido) — 'Passiva'/'Perda' do Forms viram 'Passive'/'Loss'."""
    dados = {"cnj": "0001", "contingencia": "Passiva", "probabilidade": "Perda"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["contingency"] == "Passive"
    assert payload["probabilityType"] == "Loss"


def test_build_lawsuit_payload_contingency_ativa_exito():
    dados = {"cnj": "0001", "contingencia": "Ativa", "probabilidade": "Êxito"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["contingency"] == "Active"
    assert payload["probabilityType"] == "Success"


def test_build_lawsuit_payload_probability():
    """probability do processo (SimplifiedEntityModel) reusa a mesma
    tabela do pedido (/litigationclaimratingprobability) — confirmado ao
    vivo via PATCH."""
    dados = {"cnj": "0001", "grau_probabilidade": "Provavel"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["probability"] == {"id": 2}


def test_build_lawsuit_payload_probability_uses_loss_range_when_perda():
    dados = {"cnj": "0001", "probabilidade": "Perda", "grau_probabilidade": "Provavel"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["probability"] == {"id": 6}


def test_build_lawsuit_payload_distribution_date_converts_br_date():
    dados = {"cnj": "0001", "data_distribuicao": "26/08/2026"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["distributionDate"] == "2026-08-26T00:00:00Z"


def test_build_lawsuit_payload_old_number_passthrough():
    dados = {"cnj": "0001", "numero_antigo": "12345"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["oldNumber"] == "12345"


def test_build_lawsuit_payload_result():
    dados = {"cnj": "0001", "resultado": "Procedente"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["result"] == {"id": 7}


def test_build_lawsuit_payload_result_date_converts_br_date():
    """resultDate e string ISO 8601 direta — sem lookup, sem tabela. Forms
    manda 'Data do julgamento' em DD/MM/AAAA (data da publicacao da
    Sentenca/Acordao = data do resultado)."""
    dados = {"cnj": "0001", "data_julgamento": "16/09/2026"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["resultDate"] == "2026-09-16T00:00:00Z"


def test_build_lawsuit_payload_risk():
    dados = {"cnj": "0001", "risco": "Alto"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["risk"] == {"id": 1}


def test_build_lawsuit_payload_court():
    """jurisdictionId (comarca) fica de fora por enquanto: a API exige
    stateId + justiceId junto com ele (confirmado ao vivo) e não há dado
    do Forms pra resolver os dois com confiança ainda."""
    dados = {"cnj": "0001", "tribunal": "TRT da 8ª Região", "comarca": "Abaetetuba"}
    payload = build_lawsuit_payload(dados, FakeResolver())
    assert payload["courtId"] == 299
    assert "jurisdictionId" not in payload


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
    assert "responsibleAreaId" not in payload
    assert "originAreaId" not in payload
    assert payload["actionTypeId"] == 7
    assert payload["statusId"] == 1
    assert payload["monetaryAmount"]["value"] == 50000.0
    assert payload["MonetaryAmountType"] == "Determined"
    assert len(payload["participants"]) == 2
    assert len(payload["claims"]) == 1


def test_build_task_payload_resolves_participant_by_name():
    """Tarefa segue o mesmo vocabulario do bot de navegador:
    descricao/envolvido_nome/inicio/conclusao."""
    from datetime import datetime
    tarefa = {
        "descricao": "Revisar cadastro do processo 0001",
        "envolvido_nome": "Dra. Fulana",
        "inicio": datetime(2026, 9, 20, 9, 0, 0),
        "conclusao": datetime(2026, 9, 22, 9, 0, 0),
    }
    payload = build_task_payload(tarefa, FakeResolver(), default_office_id=1)
    assert payload["description"] == "Revisar cadastro do processo 0001"
    assert payload["responsibleOfficeId"] == 1
    assert payload["startDateTime"] == "2026-09-20T09:00:00Z"
    assert payload["endDateTime"] == "2026-09-22T09:00:00Z"
    assert payload["status"] == {"id": 0}
    assert payload["participants"] == [{
        "contact": {"id": 300},
        "isResponsible": True,
        "isExecuter": True,
        "isRequester": True,
    }]


def test_build_decision_payload_sets_result_and_dates():
    """PATCH minimo pra registrar decisao: result.id (mesmo catalogo do
    cadastro), resultDate e decisionDate ('Data da sentenca' — campo
    distinto de resultDate, confirmado no schema oficial)."""
    dados = {
        "resultado": "Procedente",
        "data_julgamento": "17/09/2026",
        "data_sentenca": "16/09/2026",
    }
    payload = build_decision_payload(dados, FakeResolver())
    assert payload == {
        "result": {"id": 7},
        "resultDate": "2026-09-17T00:00:00Z",
        "decisionDate": "2026-09-16T00:00:00Z",
    }


def test_build_decision_payload_omits_result_when_not_found():
    payload = build_decision_payload({"resultado": "Inexistente"}, FakeResolver())
    assert "result" not in payload


def test_build_archive_payload_sets_status_and_closing_fields():
    """'closed' fica de fora do payload de proposito: a API rejeita esse
    campo em PATCH (confirmado ao vivo, 400 'nao deve ser informada para
    uma acao de alteracao') e ele nao muda sozinho por causa do statusId."""
    dados = {
        "status": "Ativo",
        "data_encerramento": "17/09/2026",
        "motivo_encerramento": "Acordo cumprido",
    }
    payload = build_archive_payload(dados, FakeResolver())
    assert payload == {
        "statusId": 1,
        "closingDate": "2026-09-17T00:00:00Z",
        "closingReason": "Acordo cumprido",
    }
    assert "closed" not in payload


def test_build_archive_payload_omits_status_when_not_found():
    payload = build_archive_payload({"status": "Inexistente"}, FakeResolver())
    assert "statusId" not in payload
    assert "closed" not in payload


def test_build_decision_payload_chaves_reais_copilot_e_outros_dados():
    from legalone_api_payload import cobertura_api_decisao

    dados = {
        "cnj": "0010307-23.2026.5.03.0089",
        "outros_dados": {
            "resultado": "Procedente",
            "data_resultado": "20/11/2026",
            "data_sentenca": "18/11/2026",
            "valor_acordo_condenacao": "R$ 15.000,50",
            "valor_honorarios": "R$ 1.500,00",
            "valor_custas": "R$ 300,00",
        },
    }
    cobre, motivos, payload = cobertura_api_decisao(dados, FakeResolver())
    assert cobre is True and motivos == []
    assert payload == {
        "result": {"id": 7},
        "resultDate": "2026-11-20T00:00:00Z",
        "decisionDate": "2026-11-18T00:00:00Z",
        "amountOfSettlementOrJudgment": {"value": 15000.5},
        "amountOfLawyersFee": {"value": 1500.0},
        "costs": {"value": 300.0},
    }


def test_cobertura_api_decisao_rejeita_campo_nao_coberto_ou_payload_vazio():
    from legalone_api_payload import cobertura_api_decisao

    cobre, motivos, _ = cobertura_api_decisao(
        {"resultado": "Procedente", "motivo_resultado": "Prescricao bienal"}, FakeResolver()
    )
    assert cobre is False and any("motivo_resultado" in m for m in motivos)

    cobre_vazio, motivos_vazio, payload_vazio = cobertura_api_decisao({"cnj": "X"}, FakeResolver())
    assert cobre_vazio is False and payload_vazio == {} and any("vazio" in m for m in motivos_vazio)


def test_build_archive_payload_chaves_reais_copilot():
    class ResolverComArquivado(FakeResolver):
        def resolve_status(self, nome):
            return 9 if nome == "Arquivado" else super().resolve_status(nome)

    dados = {
        "outros_dados": {
            "data_arquivamento": "25/11/2026",
            "motivo_resultado": "Transito em julgado",
            "resultado": "Procedente",
            "data_resultado": "10/11/2026",
        }
    }
    payload = build_archive_payload(dados, ResolverComArquivado())
    assert payload["statusId"] == 9
    assert payload["closingDate"] == "2026-11-25T00:00:00Z"
    assert payload["closingReason"] == "Transito em julgado"
    assert payload["result"] == {"id": 7}
    assert payload["resultDate"] == "2026-11-10T00:00:00Z"
    assert "closed" not in payload


def test_build_appeal_payload_links_to_related_lawsuit():
    """Appeal reusa quase todo o payload do Lawsuit, mas NAO tem
    originOfficeId (confirmado ao vivo: 'The property originOfficeId
    does not exist on type LegalOne.AppealModel') e precisa do vinculo
    ao processo de origem via relatedLitigationType/relatedLitigationId."""
    dados = {
        "cnj": "0010307-23.2026.5.03.0089",
        "natureza": "Trabalhista",
        "cliente": "ACME LTDA",
        "cnpj_cliente": "12.345.678/0001-99",
        "posicao": "Reclamado",
    }
    payload = build_appeal_payload(
        dados, FakeResolver(), related_lawsuit_id=408, default_status_id=1, default_office_id=1,
    )
    assert payload["relatedLitigationType"] == "Lawsuit"
    assert payload["relatedLitigationId"] == 408
    assert payload["responsibleOfficeId"] == 1
    assert "originOfficeId" not in payload
    assert "natureId" not in payload
    assert "phaseId" not in payload


def test_posicao_contrario_pares_alem_de_reu_autor():
    from legalone_api_payload import _posicao_contrario
    assert _posicao_contrario({"posicao": "Executado"}) == "Exequente"
    assert _posicao_contrario({"posicao": "Exequente"}) == "Executado"
    assert _posicao_contrario({"posicao": "Reclamado"}) == "Autor"
    assert _posicao_contrario({"posicao": "Réu"}) == "Autor"


def test_appeal_payload_sem_monetary_amount_type():
    """AppealModel nao tem MonetaryAmountType (tenant real, 21/10/2026)."""
    from legalone_api_payload import build_appeal_payload
    p = build_appeal_payload({"cnj": "1", "valor_causa": "R$ 10,00"}, FakeResolver(), related_lawsuit_id=1)
    assert "MonetaryAmountType" not in p and "monetaryAmountType" not in p
    assert "monetaryAmount" not in p


def test_parse_valor_brl_aceita_zero_e_inteiro_mas_nao_numero_solto_em_texto():
    from legalone_api_payload import parse_valor_brl as p
    assert p("0") == 0.0 and p("5000") == 5000.0 and p("R$ 1.500") == 1500.0
    assert p("R$ 80.000,00") == 80000.0
    assert p("parcela 3") is None and p("") is None and p(None) is None


def test_static_map_motivo_resultado_resolve_opcoes_do_forms():
    from legalone_api_cadastro import STATIC_MAP
    from legalone_field_resolver import FieldResolver
    r = FieldResolver(None, STATIC_MAP)
    assert r.resolve_result_reason("Provas produzidas pelo RCTE") == 5
    assert r.resolve_result_reason("Precedentes jurisprudenciais") == 41
    assert r.resolve_result_reason("Ausência de provas") == 14
    assert len(STATIC_MAP["result_reason"]) >= 71


def test_decisao_grava_sempre_fase_decisoria():
    from legalone_api_payload import build_decision_payload

    class R:
        def resolve_fase(self, n):
            return {"Decisória": 22, "Recursal": 6}.get(n)

    assert build_decision_payload({"fase": "Recursal"}, R())["phaseId"] == 22


def test_pedidos_em_texto_aceitam_nome_pipe_valor_e_alimentam_o_valor_do_pedido():
    from legalone_api_payload import _pedidos, build_claims
    r = _pedidos("Horas extras e reflexos | R$ 10.000,00; Justiça gratuita; Trabalhista: Danos Morais | R$ 5.000,00")
    assert r == [{"pedido": "Horas extras e reflexos", "valor": "R$ 10.000,00"}, {"pedido": "Justiça gratuita"},
                 {"pedido": "Danos Morais", "valor": "R$ 5.000,00"}]

    class Res:
        def resolve_claim_type(self, nome, nat=None): return {"Horas extras e reflexos": 73, "Justiça gratuita": 180}.get(nome)
    claims = build_claims(_pedidos("Horas extras e reflexos | R$ 10.000,00; Justiça gratuita"), Res(), nature_id=6)
    assert claims[0]["claimRatings"][0]["ClaimAmount"] == {"Value": 10000.0}
    assert "ClaimAmount" not in claims[1]["claimRatings"][0]


def test_pedidos_so_com_nome_continuam_iguais():
    from legalone_api_payload import _pedidos
    assert _pedidos("Danos Morais; Horas Extras") == [{"pedido": "Danos Morais"}, {"pedido": "Horas Extras"}]
