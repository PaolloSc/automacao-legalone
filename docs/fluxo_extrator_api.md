# Fluxo do Extrator → API (desenho, nada construído)

Data: 02/12/2026. Só leitura e desenho: nenhum endpoint, flow ou webhook foi criado e nada foi postado no Teams.
Itens marcados com **(conferir)** são conhecimento geral da plataforma que não testei aqui.

## 1. O fluxo de hoje e onde ele quebra

```
Advogado ──chat──> Extrator (Copilot Studio) ──flow "Enviar Dados da Peticao"──> e-mail
  "LegalOne - Dados Extraidos de Peticao" (JSON no corpo)
        │
        ▼
Robo no PC do usuario (tarefa "LegalOne Automacao", abre no logon; "Watchdog" reabre a cada 15 min)
  outlook_monitor_graph.py: le a caixa pelo Graph a cada 300 s, acha o assunto (COPILOT_ASSUNTO),
  marca como lido, devolve dados_diretos
        │
        ▼
automacao_legalone_completa.py (eh_copilot=True): cadastra o processo no Legal One
  (API oficial, flag LEGALONE_CADASTRO_HTTP) → cria 2 tarefas (API, LEGALONE_TAREFA_API=1)
  → chama o flow "Validacao Teams" (POST HTTP) → card ao advogado → card a Maria → canal "Processos Validados"
```

Onde quebra (fatos observados):

| # | Ponto | Evidência |
|---|---|---|
| 1 | **Ninguém usou o Extrator desde 30/07**: nenhum e-mail "Dados Extraidos de Peticao" na caixa do robô depois disso (a entrada foi o Forms até 17/11). Quem não tem licença Microsoft 365 recebe "o agente atingiu o limite de uso"; 29 contas ativas têm M365 Business Basic. | Graph (só leitura) |
| 2 | **O PC do usuário é ponto único de falha.** Desligado/sem logon = robô parado. | tarefa abre só no logon; parou 29/10 e ficou assim |
| 3 | **E-mail como transporte é frágil:** o robô marca como lido *antes* de processar (outlook_monitor_graph.py, depois do `append`); se o cadastro falhar depois, o e-mail some da fila e o estado `emails_processados` impede reprocessar. Não há reenvio nem alerta. | código lido |
| 4 | Dedup por `internetMessageId`, não por CNJ: o mesmo processo enviado duas vezes por e-mail cadastra duas vezes (o Legal One barra pelo CNJ, mas só o erro avisa). | código lido |
| 5 | Sem confirmação de volta ao Extrator: o advogado não sabe se cadastrou. | desenho |
| 6 | Forms: a sessão caía (29/10, 63 pedidos). Hoje o Forms não é mais usado; e-mail de Forms antigo (≥ 5 não lidos até 17/11) fica na caixa. | Graph, só leitura |
| 7 | Nenhum e-mail do Copilot na caixa desde 30/07/2026 (só Forms depois). Ou seja, o caminho Copilot→e-mail quase não foi usado em produção. | Graph, só leitura |

## 2. O fluxo novo

```
Advogado → Extrator → Power Automate: POST HTTPS (JSON + chave) → ENDPOINT
   ENDPOINT: autentica, valida, grava na FILA (dedup por CNJ), responde 202 {id_pedido}
Robo (PC): puxa da fila (GET /proximo, saida apenas), cadastra pela API do Legal One,
   cria as 2 tarefas pela API, marca a fila como "feito" com o id do processo
   e dispara o aviso para 'Processos Validados'
```

O robô passa a **puxar** o pedido (conexão de saída). O PC nunca recebe chamada de fora. O trecho Legal One→tarefas não muda; muda só a entrada (e-mail → fila) e a saída (aviso).

**Aviso em "Processos Validados"** (texto curto, uma mensagem por processo, sem botão):

> ✅ Processo cadastrado: **{CNJ}** · {cliente} × {contrário}
> Pasta {pasta} · Advogado: {nome} · Revisão: Maria Karolyne
> Abrir no Legal One: {link} · 2 tarefas criadas (Revisar / Ciência)

Link do processo: `https://carvalhofurtadoadv.novajus.com.br/processos/processos/details/{id}` **(conferir)**: o padrão `/processos/processos/details/` aparece no `legalone_cadastro.py`; falta abrir um processo real para confirmar o formato com o id da API. O `id` vem do `lawsuit_id` que o robô já tem.

**Atenção ao desenho atual:** o canal hoje só recebe a mensagem *depois* que advogado e Maria validam (fluxo "Validacao Teams"). O novo pedido é avisar no fim do cadastro. Duas leituras, o usuário escolhe (ver §6): (a) manter os cards e o canal como estão; (b) postar no canal logo após cadastrar, e os cards de validação seguem separados.

## 3. Onde o endpoint mora

O robô roda no PC do usuário (sem IP público, atrás de NAT). Opções:

| Opção | Prós | Contras |
|---|---|---|
| **A. VM Oracle, com Caddy como o Kangal** | Já existe, 24 h, HTTPS (sslip.io), padrão que o usuário já opera (systemd, backup). Fila em SQLite, igual ao Kangal. Custa o que já se paga. | Mais um serviço para cuidar; guarda a chave do endpoint e dados de processo (LGPD: ok, é o mesmo tipo de dado do Kangal). |
| B. Fila no Power Platform (lista do SharePoint/Dataverse ou Azure Storage Queue), sem servidor | Sem VM; o flow já grava lá com conector padrão. | Sem endpoint "HTTP" próprio, validação fraca; Dataverse/Azure podem pedir licença/custo; o robô precisa de permissão Graph/SharePoint nova. |
| C. Túnel do PC (Cloudflare Tunnel / ngrok) | Sem VM. | Volta o problema do PC desligado perder o pedido; superfície exposta no PC do usuário. Não recomendo. |
| D. Continuar com e-mail | Funciona hoje, sem código. | Os problemas 3 a 5 do §1. |

**Recomendação: A.** Endpoint pequeno (FastAPI, como o Kangal) em `/opt/extrator`, atrás do Caddy já instalado (`/extrator/v1/...`), fila SQLite.

**PC desligado:** o pedido fica na fila da VM (status `pendente`). Quando o PC ligar e o robô abrir, ele puxa tudo em ordem. Duas proteções: (1) o endpoint responde 202 na hora, então o Extrator não trava; (2) um alarme na VM: pedido `pendente` há mais de N min (sugestão 30) manda aviso ao usuário (ver §4) para ele ligar o PC. A VM pode, no futuro, fazer o cadastro sozinha (a API do Legal One é HTTP), mas isso exige tirar o robô do PC e a sessão do navegador do Legal One; fica fora desta primeira etapa.

## 4. Autenticação, duplicidade, erro, e-mail

**Autenticação.** Chave longa aleatória no cabeçalho `X-Api-Key` (mesmo padrão do Kangal e do DocuSeal); guardada em variável de ambiente na VM e no flow (como valor seguro do Power Automate), nunca no chat. HTTPS obrigatório (Caddy). Limite de tamanho do corpo e de pedidos por minuto. O robô usa uma **segunda chave**, só de leitura/baixa da fila, para poder revogar uma sem a outra. O flow do Power Automate com gatilho "HTTP" de saída (cliente) usa a ação "HTTP" (Premium) **(conferir licença; o Kangal já usa o gatilho HTTP, então o plano atual do tenant aceitou)**.

**Duplicidade.** Chave natural = **CNJ normalizado** (só dígitos) + tipo de cadastro. `POST` com CNJ já `pendente`/`feito` não cria outra linha: responde 200 com o `id_pedido` existente e o status. Segunda barreira que já existe: o robô consulta o Legal One pelo CNJ antes de cadastrar e as tarefas só são criadas se ainda não houver uma com a mesma descrição (JA_EXISTE). Reenvio *intencional* (correção) usa o campo `revisao: n`. **Reenvio depois de erro** (mesmo CNJ+tipo+revisão, pedido em `erro`): reabre o pedido com o corpo novo, `tentativas=0`, `pendente`, e responde 202 (`reaberto: true`); pendente/processando/feito segue 200 duplicado.

**Erro.** A fila guarda `status` (`pendente`, `processando`, `feito`, `erro`), `tentativas`, `erro_texto`. O robô só marca `feito` depois de cadastrar e criar as tarefas; falha vira `erro` com o motivo (e volta a `pendente` até 3 tentativas, para erro de rede). Quem é avisado, em ordem:
1. o **advogado que mandou** (campo `advogado_email` do JSON), por Teams/e-mail, com o motivo em uma frase;
2. o **usuário/administrador** (Paollo) quando o erro não é do dado (API fora, chave, PC desligado há mais de 30 min).
Resposta ao Extrator: `GET /extrator/v1/pedidos/{id}` devolve o status; o flow pode devolver isso ao advogado no chat.

**E-mail.** Vira **reserva**: fica ligado só para o assunto de correção ("LegalOne - Correcao Necessaria", usado pelo fluxo de validação) e para o caso de o endpoint estar fora (o flow tenta o POST; se falhar, manda o e-mail antigo). E-mail de Forms antigo continua sendo ignorado sem marcar como lido. Quando o endpoint estiver estável por algumas semanas, desligar a leitura do assunto do Copilot.

## 5. Como postar no Teams ('Processos Validados')

Quem posta hoje é o flow "Validacao Teams" (ação nativa "Postar cartão"; **o canal tem moderação: só o Flow bot posta**).

| Opção | Permissão | Crédito |
|---|---|---|
| **1. Power Automate (recomendado):** o robô (ou a VM) faz POST no mesmo flow "Validacao Teams" (ou num flow novo só de aviso) que posta no canal com a ação "Publicar mensagem em canal" como Flow bot. | O dono do flow precisa estar no time (já está). Sem permissão nova. | **Não usa Copilot Credits.** Conectores padrão do Teams rodam como qualquer flow; só ação de IA ("Run a prompt", AI Builder) cobra crédito, e este flow não usa. O gatilho HTTP é o que o usuário já tem. **(conferir no PPAC)** |
| 2. Webhook do canal | Os webhooks antigos de "Conector do Office 365" foram descontinuados; o substituto é o app **Workflows** (ele cria um flow do Power Automate com URL). **(conferir)** | Mesmo da opção 1; não ganha nada. |
| 3. Microsoft Graph (`POST /teams/{id}/channels/{id}/messages`) | Postar em canal exige permissão **delegada** `ChannelMessage.Send` (usuário logado); com a app (sem usuário) o Graph só aceita no modo migração. O robô hoje usa app-only. Teria de guardar token de usuário (renovar, 2FA). **(conferir)** | Sem crédito de Copilot, mas é a opção mais trabalhosa e mais frágil. E o canal só aceita o Flow bot (moderação). |

**Recomendação: opção 1.** É o que já funciona e foi testado ao vivo em 11/09 e 02/12. O flow de aviso usa só conectores Teams (Standard) e o gatilho HTTP; não tem ação de IA e não consome Copilot Credits.

## 6. Recomendação e decisões do usuário

**Recomendo:** endpoint na VM Oracle (A) + fila SQLite + robô que puxa + aviso pelo Power Automate (opção 1). E-mail fica só como reserva.

**Etapas sugeridas** (cada uma pequena e testável): (1) endpoint + fila + chave + dedup, com teste; (2) robô passa a puxar e dar baixa; (3) aviso no canal; (4) flow do Extrator troca "enviar e-mail" por "HTTP"; (5) desligar a leitura do assunto do Copilot.

**O usuário precisa decidir:**
1. **Licença M365 de quem usa o agente.** Quem não tem Microsoft 365 recebe "o agente atingiu o limite de uso". Conferir quem da equipe vai usar o Extrator e licenciar quem faltar.
2. **VM:** pode usar a VM Oracle para mais este serviço? (Ela já hospeda o Kangal.)
3. **Aviso no canal:** ao terminar o cadastro, ou só depois da validação do advogado e da Maria (como hoje)?
4. **Alerta de PC desligado:** quem recebe e em quantos minutos (sugestão: o usuário, 30 min)?
5. **Link do processo:** confirmar o formato da URL do Legal One abrindo um processo real.

**O usuário precisa fazer:** dar a chave do endpoint ao flow (valor seguro, ele mesmo digita); abrir o Extrator para a troca da ação "enviar e-mail" por "HTTP" (editar o flow "Enviar Dados da Peticao"); confirmar que o dono do flow continua no time "Carvalho & Furtado Advogados - geral".

## 7. Como ficou construído (02/12/2026)

- **Fila na VM:** serviço `extrator-api` atrás do Caddy em `/extrator/v1`; chaves separadas (produtor e robô) no ambiente da VM. Deploy em `extrator_fila/deploy/LEIA.md`.
- **Robô:** puxa a fila no mesmo ciclo do monitor de e-mail e dá baixa depois de processar. Pedido sem baixa conta como erro; erro volta à fila (até 3 tentativas, 10 min entre elas); pedido esquecido em "processando" vira erro após 30 min. Baixa tardia de pedido já decidido recebe 409.
- **Erro e advogado:** o e-mail de erro ao advogado só sai na última tentativa (ou em erro de dado, que não repete).
- **Limitações conhecidas:** (a) se algo falhar *depois* de cadastrar o processo (ex.: ao gravar o log), a nova tentativa cai em "já cadastrado" e não cria as 2 tarefas nem o aviso do canal; olhar o log do robô. (b) No caminho do navegador (sem API) o `processo_id` da baixa fica vazio; é esperado. (c) Pedido em erro definitivo reenviado sem `revisao` maior volta como "duplicado" e não reprocessa: o flow do Power Automate deve mandar `revisao: n+1` num reenvio. (d) Sem limite de taxa na API; a chave é longa e aleatória e o Caddy deve limitar o corpo.
- **Alerta de parado (>30 min):** timer na VM a cada 5 min, 1 aviso por pedido, pelo flow "Http -> Send an email (V2)" já existente (aceita `para`, `assunto`, `corpo_html`; anexo é opcional). Destino e URL só no ambiente da VM.
- **Aviso no canal:** flow "Aviso Processo Cadastrado (LegalOne)", hoje apontando para um chat de teste. A troca para o canal "Processos Validados" está em `docs/FLUXO_AVISO_CANAL.md`.
- **Link do processo:** `https://<escritório>.novajus.com.br/processos/processos/details/{id}`; o `id` é o `id` do `/Lawsuits` da API (conferido com um processo existente, só leitura).
