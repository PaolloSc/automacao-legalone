# Aviso em 'Processos Validados' logo depois do cadastro (mudanca preparada, NAO aplicada)

O robo (`_avisar_canal_cadastro`) faz um POST em `TEAMS_AVISO_FLOW_URL` assim que cadastra e cria as tarefas.
Sem a variavel, nao faz nada. Quem posta no canal e' um fluxo do Power Automate (o canal tem moderacao:
so o Flow bot posta). Nao altera o fluxo "Validacao Teams" nem o fluxo do Extrator.

## Fluxo novo "Aviso Processo Cadastrado"
1. Gatilho: "Quando uma solicitacao HTTP for recebida", quem pode acionar = `Anyone` (a seguranca e' o `sig=` da URL, como no fluxo de validacao). Esquema do corpo:
   `{"cnj","pasta","cliente","contrario","advogado_nome","link"}` (todos texto; `link` vem vazio se `LEGALONE_PROCESSO_URL` nao estiver definido).
2. Acao: Microsoft Teams, "Publicar mensagem em um chat ou canal" - Publicar como: Flow bot - Publicar em: Canal -
   Time "Carvalho & Furtado Advogados - geral", canal "Processos Validados". Mensagem:
   `✅ Processo cadastrado: **@{triggerBody()?['cnj']}** · @{triggerBody()?['cliente']} × @{triggerBody()?['contrario']}`
   `Pasta @{triggerBody()?['pasta']} · Advogado: @{triggerBody()?['advogado_nome']} · 2 tarefas criadas (Revisar / Ciencia)`
   `[Abrir no Legal One](@{triggerBody()?['link']})`
3. Copiar a URL (so sai com `sig=` depois de salvar) para `TEAMS_AVISO_FLOW_URL` no `.env` do robo. `LEGALONE_PROCESSO_URL` =
   modelo com `{id}`, ex. `https://<escritorio>.novajus.com.br/processos/processos/details/{id}` (confirmar abrindo um processo real).
4. Teste so em chat/canal do proprio usuario: trocar o destino no passo 2 ate validar; depois apontar para o canal.

## Licenca
O gatilho "HTTP" e a acao "HTTP" sao conectores **Premium**; a acao do Teams e' Standard. Para fluxo instantaneo (gatilho HTTP),
o dono precisa de licenca Power Automate Premium (ou o fluxo licenciado como Process). O tenant ja roda dois fluxos assim
("Validacao Teams - Cadastro LegalOne" e "Http -> Send an email" do Kangal), entao a licenca atual do dono serve; um terceiro fluxo
com o mesmo gatilho e' coberto pela mesma licenca. Nao usa Copilot Credits (so "Run a prompt"/IA usa).
Fontes: https://learn.microsoft.com/power-platform/admin/power-automate-licensing/faqs

## Estado em 02/12/2026
Flow criado: **Aviso Processo Cadastrado (LegalOne)** (gatilho HTTP "Anyone" + "Publicar mensagem em um chat ou canal", Flow bot). Hoje o destino e' o **chat do proprio usuario com o Flow bot** (teste). Para ir ao canal real, depois do OK do usuario: editar a acao, trocar "Post in" de "Conversar com o bot do Flow" para "Canal", escolher o time "Carvalho & Furtado Advogados - geral" e o canal "Processos Validados". A URL fica so em `TEAMS_AVISO_FLOW_URL` (.env do robo); nao muda.

## Alerta de pedido parado (VM)
`extrator_fila/alerta.py` posta `{"para","assunto","corpo_html"}` em `ALERTA_URL` (env da VM, nunca no repo). Reaproveita o flow "Http -> Send an email (V2)" do Kangal sem alteracao. Sem `ALERTA_URL` so escreve no log (`journalctl -u extrator-alerta`).
