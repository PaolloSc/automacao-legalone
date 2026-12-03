"""Etapa editar contatos (legalone_api_contato): completa sem apagar, cria se nao existe."""
import copy

import legalone_api_contato as c

CONTATO = {
    "id": 20, "name": "Fulana de Tal", "identificationNumber": "111.444.777-35",
    "birthDate": None, "gender": "Female", "personStateIdentificationNumber": None,
    "notes": "obs antiga", "countryId": 31,
    "phones": [{"id": 1, "number": "(31) 99999-1234"}],
    "emails": [{"id": 1, "email": "fulana@x.com"}],
    "addresses": [],
}
DADOS = {"tipo_entidade": "PESSOA FISICA", "cpf": "111.444.777-35", "nome": "Fulana de Tal",
         "data_nascimento": "29/10/1988", "sexo": "Masculino", "rg": "MG-123",
         "telefone": "(31) 99999-1234 / (31) 3333-4444", "email": "FULANA@x.com; nova@y.com",
         "endereco_alternativo": "Rua A, 10, apto 2, Centro, Belo Horizonte/MG, CEP 30112-010"}
PARTES = {"logradouro": "Rua A", "numero": "10", "complemento": "apto 2", "bairro": "Centro",
          "cidade": "Belo Horizonte", "uf": "MG"}


class Client:
    def __init__(self, contato=None, patch_apaga=None):
        self.contato = copy.deepcopy(contato)
        self.posts, self.patches, self.patch_apaga = [], [], patch_apaga

    def get_json(self, path, params=None):
        if path == "states":
            return {"value": [{"id": 11}]}
        if path == "cities":
            return {"value": [{"id": 1411, "name": "Belo Horizonte"}, {"id": 9, "name": "Belo Oriente"}]}
        if path in ("Individuals", "Companies"):
            return {"value": [{"id": self.contato["id"]}] if self.contato else []}
        if path.startswith("customfieldsdefinitions/"):
            return {"value": [{"id": 16, "value": "Indicação"}, {"id": 18, "value": "Site"}]}
        if path == "Contacts":
            return {"value": [{"id": 501, "name": "Beltrana Exemplo"}, {"id": 7, "name": "Beltrana Exemplo Filha"}]}
        return copy.deepcopy(self.contato)

    def post_json(self, path, body):
        self.posts.append((path, body))
        if path == "Individuals":
            self.contato = {"id": 99, **body, "phones": [], "emails": [], "addresses": []}
            return 201, {"id": 99}
        return 201, {"id": 1}

    def patch_json(self, path, body):
        self.patches.append(body)
        if "/customFields/" in path:
            linha = next(f for f in self.contato["customFields"] if str(f["id"]) == path.rsplit("/", 1)[1])
            linha.update(body)
            return 204, None
        self.contato.update(body)
        if self.patch_apaga and len(self.patches) == 1:
            self.contato[self.patch_apaga] = None  # o bug da despesa 5250
        return 204, None


def test_completa_sem_apagar_e_avisa_divergencia():
    cli = Client(CONTATO)
    r = c.atualizar_contato(cli, DADOS, lambda t: PARTES)
    assert r["sucesso"] and not r["criado"]
    # PATCH so com o que estava vazio, nunca com as listas
    assert cli.patches == [{"birthDate": "1988-10-29T00:00:00Z", "personStateIdentificationNumber": "MG-123"}]
    assert any("gender" in a and "Female" in a for a in r["avisos"])  # nao sobrescreveu
    caminhos = [p for p, _ in cli.posts]
    assert caminhos == ["Individuals/20/phones", "Individuals/20/emails", "Individuals/20/addresses"]
    fone, email, end = (b for _, b in cli.posts)
    assert fone == {"number": "(31) 3333-4444", "typeId": c.FONE_RESIDENCIAL, "isMainPhone": False}
    assert email["email"] == "nova@y.com" and email["isMainEmail"] is False
    assert end["cityId"] == 1411 and end["areaCode"] == "30112-010" and end["isMainAddress"] is True


def test_cria_quando_cpf_nao_existe():
    cli = Client(None)
    r = c.atualizar_contato(cli, {**DADOS, "endereco_alternativo": ""})
    assert r["sucesso"] and r["criado"] and r["id"] == 99
    path, corpo = cli.posts[0]
    assert path == "Individuals" and corpo["identificationNumber"] == "111.444.777-35"
    assert corpo["gender"] == "Male" and corpo["name"] == "Fulana de Tal"
    assert [p for p, _ in cli.posts[1:]] == ["Individuals/99/phones", "Individuals/99/phones",
                                              "Individuals/99/emails", "Individuals/99/emails"]
    assert cli.posts[1][1]["isMainPhone"] is True and cli.posts[2][1]["isMainPhone"] is False
    primeiro, segundo = cli.posts[3][1], cli.posts[4][1]
    assert primeiro["isMainEmail"] and primeiro["isBillingEmail"] and primeiro["isInvoicingEmail"]
    assert not (segundo["isMainEmail"] or segundo["isBillingEmail"] or segundo["isInvoicingEmail"])


def test_patch_que_apaga_campo_nao_pedido_e_desfeito():
    cli = Client(CONTATO, patch_apaga="notes")
    r = c.atualizar_contato(cli, {**DADOS, "telefone": "", "email": "", "endereco_alternativo": ""})
    assert cli.patches[1] == {"notes": "obs antiga"}  # restaurado
    assert any("nao pedidos" in a and "restaurados" in a for a in r["avisos"])


def test_endereco_sem_cidade_reconhecida_nao_grava():
    cli = Client(CONTATO)
    r = c.atualizar_contato(cli, {**DADOS, "telefone": "", "email": ""}, lambda t: {**PARTES, "cidade": "Belo"})
    assert not any(p.endswith("addresses") for p, _ in cli.posts)
    assert any("Endereco nao gravado" in a for a in r["avisos"])


def test_documento_invalido_nao_chama_api():
    cli = Client(CONTATO)
    r = c.atualizar_contato(cli, {**DADOS, "cpf": "123"})
    assert not r["sucesso"] and not cli.posts and not cli.patches


def _linha(i, fid, **valor):
    return {"id": i, "customFieldId": fid, "textValue": None, "listItemIdValue": None,
            "contactIdValue": None, "dateValue": None, **valor}


def test_campos_personalizados_so_preenche_vazio():
    contato = {**CONTATO, "customFields": [
        _linha(1, 3707), _linha(2, 3710), _linha(3, 3798, listItemIdValue=18),
        _linha(4, 3733, textValue=""), _linha(5, 3736, textValue="@antigo"), _linha(6, 3738, textValue="pix-123")]}
    cli = Client(contato)
    dados = {"tipo_entidade": "PESSOA FISICA", "cpf": DADOS["cpf"], "data_admissao": "01/08/2011",
             "responsavel_prospeccao": "Beltrana Exemplo", "origem_prospeccao": "Indicacao",
             "categoria_cliente": "Roxo", "rede_social": "linkedin.com/in/fulana @nova"}
    r = c.atualizar_contato(cli, dados)
    linhas = {f["customFieldId"]: f for f in cli.contato["customFields"]}
    assert linhas[3707]["dateValue"] == "2011-08-01T00:00:00Z"
    assert linhas[3710]["contactIdValue"] == 501  # nome exato, nao a "Filha"
    assert linhas[3733]["textValue"] == "linkedin.com/in/fulana"
    assert linhas[3798]["listItemIdValue"] == 18 and linhas[3736]["textValue"] == "@antigo"  # nao sobrescreve
    assert linhas[3738]["textValue"] == "pix-123"
    assert any("origem_prospeccao" in a for a in r["avisos"]) and any("Instagram" in a for a in r["avisos"])
    assert any("categoria_cliente" in a and "opcao inexistente" in a for a in r["avisos"])
    assert not any("ATENCAO" in a for a in r["avisos"])


def test_campos_personalizados_pj_usam_ids_da_empresa():
    alvo, _ = c.valores_custom(Client(CONTATO), "PESSOA JURIDICA",
                               {"data_fundacao": "02/03/1999", "origem_prospeccao": "Site", "rede_social": "@empresa"})
    assert alvo == {3712: ("dateValue", "1999-03-02T00:00:00Z", "data_fundacao"),
                    3799: ("listItemIdValue", 18, "origem_prospeccao"),
                    3735: ("textValue", "@empresa", "Instagram")}


def test_telefones_do_texto():
    assert c.telefones("(31) 99999-1234 / 3333-4444; +55 31 98888 7777") == [
        "31999991234", "33334444", "31988887777"]
    assert c.tipo_fone("31999991234", "PESSOA FISICA") == c.FONE_CELULAR


def test_patch_que_falha_nao_entra_em_gravados():
    class ClientPatchFalha(Client):
        def patch_json(self, path, body):
            self.patches.append(body)
            return 400, {"error": "bad request"}

    cli = ClientPatchFalha(CONTATO)
    r = c.atualizar_contato(cli, {**DADOS, "telefone": "", "email": "", "endereco_alternativo": ""})
    assert r["sucesso"]
    assert not any("campos preenchidos" in g for g in r["gravados"])
    assert any("PATCH" in a and "falhou" in a for a in r["avisos"])


def test_campos_so_tela_geram_aviso_explicito():
    cli = Client(CONTATO)
    dados = {
        "tipo_entidade": "PESSOA FISICA", "cpf": DADOS["cpf"],
        "grupos": "Cliente", "classificacoes": "Ativo",
        "profissao": "Engenheira", "identidade_profissional": "CREA 123",
    }
    r = c.atualizar_contato(cli, dados)
    assert r["sucesso"]
    for campo in ("grupos", "classificacoes", "profissao", "identidade_profissional"):
        assert any(campo in a and "API oficial" in a for a in r["avisos"]), f"Faltou aviso para {campo}"


def test_endereco_sem_cep_nao_e_confundido_com_outro_endereco_sem_cep():
    contato = {**CONTATO, "addresses": [{"id": 1, "areaCode": None, "addressLine1": "Rua Velha", "addressNumber": None}]}
    cli = Client(contato)
    partes = {**PARTES, "logradouro": "Rua Nova", "numero": None}
    r = c.atualizar_contato(cli, {**DADOS, "telefone": "", "email": "", "endereco_alternativo": "Rua Nova, BH/MG"},
                            lambda t: partes)
    assert any(p == "Individuals/20/addresses" for p, _ in cli.posts)
    assert not any("mesmo CEP" in a for a in r["avisos"])


def test_divergencia_texto_longo_apos_10_chars_gera_aviso():
    contato = {**CONTATO, "name": "Maria Clara Oliveira", "customFields": [
        _linha(5, 3736, textValue="https://instagram.com/antigo")]}
    cli = Client(contato)
    dados = {
        "tipo_entidade": "PESSOA FISICA", "cpf": DADOS["cpf"],
        "nome": "Maria Clara Souza",
        "rede_social": "https://instagram.com/novo",
    }
    r = c.atualizar_contato(cli, dados)
    assert any("name" in a for a in r["avisos"])
    assert any("Instagram" in a for a in r["avisos"])
