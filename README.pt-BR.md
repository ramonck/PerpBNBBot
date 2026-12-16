# PerpBNBBot

🌐 [English](README.md) · **Português** · [Español](README.es.md)

Bot em Python para o perpétuo **BNB/USD na KiloEx**, na **BNB Chain** (chain ID 56). A tendência EMA define o lado e a onda do UT Bot de 30 min define o timing: a posição só é mantida enquanto os dois concordam, então repiques contra a tendência saem para flat e reentram quando a onda realinha. Uma EMA oposta confirmada em velas fechadas de 15 min fecha a posição e só depois abre o lado oposto. O projeto não usa LLM, navegador nem serviço de carteiras de terceiros.

> O modo real assina transações e pode perder a margem. Stop nativo não garante preço de execução nem evita toda liquidação. Comece com a checagem sem assinatura; ela não é um backtest.

## Como funciona

1. **Sinal:** o bot lê 1500 candles fechados de BNBUSDT de 15 min na Aster. A tendência usa os últimos 500: conversão Heikin-Ashi e bandas EMA de 21 períodos sobre máximas e mínimas, com filtro de inclinação, confirmadas por 2 velas fechadas consecutivas. A confirmação de alta de 1h ajuda a filtrar a troca do viés de baixa para alta; um sinal de reversão recente no sentido oposto pode adiar a entrada. O timing vem do UT Bot 2026 em velas de 30 min agregadas do mesmo histórico (motor duplo: compra Key 2 / ATR 300, venda Key 2 / ATR 1). O estado desejado é o lado da EMA só enquanto o UT concorda com ele, e flat caso contrário (`--no-ut-timing` mantém só pela tendência EMA).
2. **Execução:** lê a posição e as ordens na KiloEx. Não abre nova entrada se houver posição, solicitação de mercado pendente identificada ou ordem no livro da carteira. A entrada já solicita o stop nativo. Depois de uma saída por stop (ou fechamento manual) o mesmo lado fica bloqueado até o estado desejado passar por flat (ou o lado da EMA mudar, após fechamento manual); uma saída por repique pode reentrar no mesmo lado assim que o UT realinhar. O primeiro ciclo ao iniciar é só de observação; depois, o loop tenta verificar o estado a cada 5 segundos e atualiza o sinal com o candle fechado.
3. **Proteção:** o stop fica na KiloEx, a 1% do preço de referência na entrada (`--stop-bps`). Quando a operação está 1% no lucro (`--breakeven-bps 100`; `0` desliga), o bot cria primeiro um novo stop nativo no preço de entrada e só depois cancela o antigo, então a posição nunca fica sem proteção enquanto a troca liquida; se a troca falhar, o stop original permanece e não há nova tentativa naquela operação. No piso atual de gas da BNB Chain, 0,05 gwei, trocar o stop custa cerca de US$ 0,02 de gas, e cancelar o stop antigo devolve a taxa de execução do keeper. Se o bot não conseguir verificar o stop registrado, pode enviar um fechamento de proteção. Preserve o estado privado entre reinícios: começar com estado vazio enquanto já existe uma posição **não** é um procedimento seguro de migração. Rode só uma instância por carteira e não use a mesma carteira em outro bot.
4. **Relatório:** lê o estado local e separa P&L em aberto (estimado) do último fechamento registrado. O P&L aberto não inclui todos os custos; o resultado de fechamento em USDT exclui o gas em BNB. A cópia pública não contém a URL nem o servidor do relatório privado.

| Arquivo | Responsabilidade |
|---|---|
| `kilo_signals.py` | Regras de entrada e filtros de tendência/reversão |
| `kilo_chain.py` / `bsc_rpc.py` | Chamadas aos contratos, leituras e transporte RPC |
| `kilo_bot.py` | Coordenação, checagem de ordens, assinatura local, stops e reconciliação |
| `kilo_report.py` | Relatório de texto em horário de São Paulo |
| `kilo_daily.py` / `report_web/` | Dados e página diária (PT, EN, ES) |
| `report_refresh.py` | Endpoint local dos botões "Atualizar agora" e abrir/fechar manual |

## Instalar e checar sem risco de ordem

Requer Python 3.10+.

```bash
git clone https://github.com/ramonck/PerpBNBBot.git
cd PerpBNBBot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v

umask 077
mkdir -p state credentials
export STATE_DIRECTORY="$PWD/state"
export PERPBNB_WALLET_ADDRESS='SEU_ENDERECO_PUBLICO_0x'
python kilo_bot.py --check
```

Substitua o endereço pelo da sua carteira BNB Chain. `--check` consulta a rede, o sinal e a posição, mas não lê a chave nem assina ordens. `PERPBNB_RPC_URL` é opcional; quando definido, use um endpoint HTTPS confiável. Antes do modo real, confira os endereços dos contratos e o produto BNB/USD em fontes oficiais da KiloEx.

## Configurar a carteira para modo real

Use **uma carteira dedicada**, com USDT na BNB Chain para margem mais taxas e BNB separado para gas e taxas de execução. O bot precisa assinar localmente: ele lê um **keystore Ethereum V3 criptografado** e a senha correspondente, que devem ser provisionados separadamente em `CREDENTIALS_DIRECTORY`:

- `wallet-keyfile`: arquivo JSON do keystore da carteira. Crie ou exporte em um dispositivo confiável.
- `wallet-password`: senha desse keystore, em arquivo privado ou entregue pelo gestor de credenciais do serviço.

Os nomes dos arquivos são exatos. Restrinja a pasta ao usuário do bot (permissão `700`) e cada arquivo a `600`. Em produção, guarde-os fora do checkout e prefira um gestor de segredos ou credenciais do systemd. Com acesso a **ambos** os arquivos, é possível assinar pela carteira; eles não protegem contra comprometimento do host. Nunca envie seed, chave privada, senha ou keystore ao GitHub, chat ou logs. O bot confere se o endereço derivado da chave corresponde a `PERPBNB_WALLET_ADDRESS`.

Exemplo de inicialização **real**, só depois de verificar a carteira, a rede, o estado e os limites. Os valores ilustram a sintaxe, não são recomendações:

```bash
export CREDENTIALS_DIRECTORY='/caminho/privado/das/credenciais'
python kilo_bot.py --live --margin-usdt 30 --margin-pct 60 --leverage 10 --stop-bps 100 --breakeven-bps 100 --reserve-bnb 0.005
```

`--stop-bps 100` define 1% de distância nominal do preço de referência no momento da solicitação. Os valores acima são os padrões e podem ser omitidos; veja Margem abaixo para o porquê dos padrões de dimensionamento (mínimo de 30 USDT e 60% do USDT livre). Sem `--auto-fund-bnb`, o bot não troca BNB por USDT; essa opção é separada e autoriza uma troca inicial se faltar USDT. Sem `--check` ou `--live`, o programa não inicia.

### Recarga automática de gas (`--auto-gas`)

Com `--auto-gas`, quando a carteira está **sem posição** e sem ordem pendente e o
saldo de BNB cai abaixo de `--gas-threshold-bnb` (padrão 0,007), o bot troca USDT
por BNB na PancakeSwap até `--gas-target-bnb` (padrão 0,015; máximo 0,05). Aprova
só o valor exato, recusa cotação mais de 3% pior que o oráculo, não usa o USDT
necessário para a próxima entrada, faz no máximo uma recarga por hora e revoga a
aprovação restante depois. Nunca roda com posição aberta, então não atrasa um
fechamento. Requer `reserva < limite < alvo`.

### Página diária (`kilo_daily.py` + `report_web/`)

A página em `report_web/` é estática (HTML, CSS e JS, sem dependências externas) e lê
`summary.json` e `day/AAAA-MM-DD.json`. O `kilo_daily.py` grava esses arquivos; rode-o
junto com o relatório de texto (por exemplo a cada 30 min):

```bash
python kilo_daily.py --status "$STATE_DIRECTORY/kilo-status.json" \
    --state "$STATE_DIRECTORY/kilo-state.json" --archive daily-archive --out report_web
```

Por dia (horário de São Paulo) ela mostra operações, sinais EMA, top-ups de gas e
resultado realizado, com navegação entre os dias. Os sinais são recalculados das velas
fechadas de 15 min com a mesma regra do bot (EMA com confirmação de 2 velas em janela de
500 velas mais o timing UT Bot de 30 min, buscando até ~2600 velas para o aquecimento do
UT) e guardados no arquivo de `--archive`, incluindo o lado do UT e o estado desejado
por vela; a primeira execução preenche 7 dias, as seguintes só calculam as velas
novas. Só os arquivos de hoje e de ontem são regravados (todos, uma vez, quando
`DAY_FORMAT` muda).

Custos ficam visíveis: o P&L não realizado da posição aberta (pelo preço do oráculo, menos
as taxas de abertura e de fechamento estimadas), a taxa de abertura de cada entrada e o
custo de rede em BNB (gas mais a taxa de execução da KiloEx), por dia e numa tabela semanal
com o resultado após rede. O bot grava o custo de cada transação que envia em
`kilo-state.json` (`costs`); aberturas e top-ups mais antigos são consultados uma vez na
rede (com o RPC oficial da BNB Chain como alternativa) e guardados em `costs.json` no
`--archive`. Dias sem esse registro completo aparecem como "custos parciais".

A página tem seletor de idioma (português, inglês e espanhol; a escolha fica salva no
navegador) e o botão **Atualizar agora**. O botão faz `POST refresh`, que o nginx
encaminha para `report_refresh.py`: um processo sem segredos, que só escuta em loopback,
aceita um pedido por minuto e recusa pedidos vindos de outro site. Ele só grava um arquivo
de pedido; uma unidade `.path` do systemd vê o arquivo e roda o mesmo job do timer.

```bash
python report_refresh.py --port 8791 --request-file /run/predbot-refresh/request
```

#### Abrir/fechar manual e a senha de controle

A página também tem a seção **Operação manual**, com dois botões: **Abrir** (na direção
atual da EMA, só quando não há posição) e **Fechar posição** (só quando há posição aberta).
Eles mexem em dinheiro real, então o endereço secreto da página não basta: cada comando
também exige uma **senha de controle**, que só o servidor conhece.

Como o comando passa: a página envia `POST control` com a senha no cabeçalho
`X-Control-Key`; o `report_refresh.py` confere a senha (comparação em tempo constante) e
grava um pequeno arquivo de comando; o bot lê esse arquivo no ciclo seguinte (a cada 5
segundos) e aplica as checagens de sempre. A abertura manual usa a regra de margem normal e
já abre com o stop nativo de 1%. Uma posição aberta manualmente atravessa os repiques do
UT sem sair (sem saída por repique); a reversão por virada da EMA e a troca do stop para
breakeven continuam valendo para ela. Depois de um fechamento manual o bot **não** inverte
a posição; ele espera a próxima virada da EMA, então o lucro realizado fica realizado.

Limites de segurança:

- 5 senhas erradas bloqueiam os botões por 15 minutos;
- no máximo um comando a cada 15 segundos;
- comando com mais de 2 minutos é ignorado, e cada comando roda uma vez só;
- pedidos vindos de outro site são recusados;
- o navegador pede confirmação e nunca guarda a senha.

**Criar a senha** (uma vez, no servidor, como root):

```bash
umask 077
python3 -c "import secrets; print(secrets.token_urlsafe(18))" > /etc/predbot/control-key
```

**Consultar a senha** quando precisar (guarde-a num gerenciador de senhas):

```bash
ssh root@<seu-servidor> cat /etc/predbot/control-key
```

**Ativar.** O endpoint recebe a senha como credencial do systemd, e o bot lê os comandos do
mesmo arquivo que o endpoint grava:

```ini
# /etc/systemd/system/predbot-refresh.service  (seção [Service])
LoadCredential=control-key:/etc/predbot/control-key
ExecStart=/usr/bin/python3 /opt/predbot/report_refresh.py --port 8791 \
  --request-file /run/predbot-refresh/request \
  --control-file /run/predbot-refresh/control.json \
  --control-key-file ${CREDENTIALS_DIRECTORY}/control-key
```

Acrescente `--manual-command-file /run/predbot-refresh/control.json` ao `ExecStart` do bot e
crie no nginx um bloco `location = /report/<token>/control` copiado do bloco `refresh` (só
POST, `proxy_pass http://127.0.0.1:8791/control`, repassando o `Sec-Fetch-Site`). Depois rode
`systemctl daemon-reload`, reinicie `predbot-refresh` e `predbot` e recarregue o nginx.

**Trocar a senha:** grave um valor novo em `/etc/predbot/control-key` e rode
`systemctl restart predbot-refresh`. **Desligar os botões:** remova as duas opções
`--control-*` (ou o `--manual-command-file` do bot) e reinicie; o endpoint passa a responder
404 e os comandos do painel não fazem nada.

Para gerar o relatório privado local:

```bash
mkdir -p reports
python kilo_report.py "$STATE_DIRECTORY/kilo-status.json" reports/status.txt
```

### Histórico KiloEx e reversão da EMA

O relatório separa posição aberta, carteira sem posição e fechamento confirmado.
O histórico do bot registra TX, horário, motivo do fechamento, crédito em USDT
e P&L realizado quando o débito de abertura e o crédito estão verificados.
O crédito de saída inclui o colateral devolvido e não é lucro. O P&L em USDT
não desconta o gas pago separadamente em BNB. O histórico é dos trades que o
bot acompanhou, não uma importação de todos os trades da carteira.

O bot reconhece os eventos de saída de stop nativo legados e V3. O modo
`--history-check` lê o recibo de um stop ainda não conciliado sem carregar
a chave, editar o estado ou enviar transações.

Cada trade aparece como **OPEN**, **CLOSED** ou **CLOSE UNVERIFIED**. Só é
CLOSED quando há recibo de liquidação com um único crédito em USDT e o débito
de abertura conhecido; então o relatório mostra horário, motivo, hash da TX,
colateral devolvido (inclui o resultado) e P&L realizado antes do gas em BNB.
Sem recibo ou crédito verificável, fica CLOSE UNVERIFIED e nenhum P&L é exibido
(nunca zero).

### Reversão da EMA

Com posição aberta, se o sinal EMA da última vela **fechada** de 15 min for o
lado oposto, o bot grava a intenção de reversão no estado e pede o fechamento.
A entrada oposta só sai depois de: recibo de liquidação confirmado com crédito
único, carteira sem posição BNB, nenhuma solicitação pendente na KiloEx,
nenhuma ordem no livro (stop nativo antigo cancelado), nova checagem do sinal e
alinhamento do UT Bot com a nova tendência. Se o sinal EMA voltar, a reversão é
cancelada e aquele lado espera uma nova mudança de tendência; esperar o alinhamento
do UT não cancela a reversão. Se a entrada estiver adiada pelo filtro de reversão,
ela espera. Cada vela fechada só pode gerar uma entrada, e o pedido gravado antes
do envio impede entrada dupla após reinício.

Se, em vez disso, a tendência EMA estiver intacta mas a onda do UT Bot de 30 min
virar contra ela, o bot fecha como saída por repique e fica flat até o UT realinhar,
depois reentra no mesmo lado. Implantar esta regra sobre uma posição aberta pela regra
antiga (só EMA) vai fechá-la por repique no primeiro ciclo se o UT discordar, então
implante sem posição se possível e sempre preserve o diretório de estado.

### Margem

Cada **nova** entrada usa **60% do USDT livre** na carteira no momento da entrada
(`--margin-pct 60`), arredondado para baixo em centavos, mas nunca menos de **30 USDT**
(`--margin-usdt 30`): com 40 USDT livres a margem é 30; com 50 USDT, 30; com 100 USDT,
60; com 200 USDT, 120. Posições, ordens, stops e alavancagem existentes não são
alterados (o fechamento usa a margem da própria posição), e o top-up de gas só reserva
o USDT da margem mínima.

Por que esses padrões: com a alavancagem padrão de 10x o nocional mínimo é US$ 300,
então os custos fixos de keeper/gas (cerca de US$ 0,11 por ciclo de entrada/saída) mais
a comissão de 0,05% + 0,05% da KiloEx ficam em torno de 0,14% do nocional, em vez de
~0,21% num nocional de US$ 100 — as saídas por repique do timing UT fazem esse custo
fixo pesar. O mínimo de 30 USDT também passa do mínimo de abertura documentado pela
KiloEx, de 20 USDT, então nenhuma flag de exceção é necessária (abaixo de 20 USDT o bot
continua pausando novas entradas em vez de aumentar a margem, salvo com
`--allow-below-documented-min-margin` depois de você confirmar o mínimo por conta própria).

Risco: margem de 60% a 10x significa que o stop de 1% é 10% da margem, ou seja, cerca
de 6% da carteira por operação stopada, e stops consecutivos compõem sobre um saldo
menor. Os outros 40% ficam livres para taxas e reentrada. Abaixo de 50 USDT livres o
mínimo de 30 USDT é mais que 60% (com 35 USDT são 86%), e o bot simplesmente não abre
se não conseguir financiar margem mais comissão — mantenha a carteira com 50 USDT ou
mais para a regra funcionar como previsto.
