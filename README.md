# PerpBNBBot

Bot em Python para o perpétuo **BNB/USD na KiloEx**, na **BNB Chain** (chain ID 56). A estratégia define o lado da próxima entrada; se já houver posição, uma mudança da EMA por si só não fecha nem inverte a operação. O projeto não usa LLM, navegador nem serviço de carteiras de terceiros.

> O modo real assina transações e pode perder a margem. Stop nativo não garante preço de execução nem evita toda liquidação. Comece com a checagem sem assinatura; ela não é um backtest.

## Como funciona

1. **Sinal:** o bot lê 500 candles fechados de BNBUSDT de 15 min na Aster. Converte para Heikin-Ashi e usa bandas EMA de 21 períodos sobre máximas e mínimas, com filtro de inclinação. A confirmação de alta de 1h ajuda a filtrar a troca do viés de baixa para alta; um sinal de reversão recente no sentido oposto pode adiar a entrada.
2. **Execução:** lê a posição e as ordens na KiloEx. Não abre nova entrada se houver posição, solicitação de mercado pendente identificada ou ordem no livro da carteira. A entrada já solicita o stop nativo. O primeiro ciclo ao iniciar é só de observação; depois, o loop tenta verificar o estado a cada 5 segundos e atualiza o sinal com o candle fechado.
3. **Proteção:** o stop fica na KiloEx. Se o bot não conseguir verificar o stop registrado, pode enviar um fechamento de proteção. Preserve o estado privado entre reinícios: começar com estado vazio enquanto já existe uma posição **não** é um procedimento seguro de migração. Rode só uma instância por carteira e não use a mesma carteira em outro bot.
4. **Relatório:** lê o estado local e separa P&L em aberto (estimado) do último fechamento registrado. O P&L aberto não inclui todos os custos; o resultado de fechamento em USDT exclui o gas em BNB. A cópia pública não contém a URL nem o servidor do relatório privado.

| Arquivo | Responsabilidade |
|---|---|
| `kilo_signals.py` | Regras de entrada e filtros de tendência/reversão |
| `kilo_chain.py` / `bsc_rpc.py` | Chamadas aos contratos, leituras e transporte RPC |
| `kilo_bot.py` | Coordenação, checagem de ordens, assinatura local, stops e reconciliação |
| `kilo_report.py` | Relatório de texto em horário de São Paulo |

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
python kilo_bot.py --live --margin-usdt 10 --leverage 2 --stop-bps 100 --reserve-bnb 0.005
```

`--stop-bps 100` define 1% de distância nominal do preço de referência no momento da solicitação. Sem `--auto-fund-bnb`, o bot não troca BNB por USDT; essa opção é separada e autoriza uma troca inicial se faltar USDT. Sem `--check` ou `--live`, o programa não inicia.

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
a chave, editar o estado ou enviar transações. A margem padrão neste código
é 10 USDT; um valor explícito no serviço sobrescreve o padrão. A confirmação
de EMA oposta usa vela fechada de 15 minutos e aparece no relatório como
sinal de teste, não como ordem automática nem garantia de lucro.
