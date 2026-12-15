# PerpBNBBot

🌐 [English](README.md) · [Português](README.pt-BR.md) · **Español**

Bot en Python para el perpetuo **BNB/USD en KiloEx**, en **BNB Chain** (chain ID 56). La estrategia define el lado de la entrada; con una posición abierta, una EMA opuesta confirmada en una vela cerrada de 15 min cierra la posición y solo después abre el lado opuesto. El proyecto no usa LLM, navegador ni servicios de billetera de terceros.

> El modo real firma transacciones y puede perder el margen. Un stop nativo no garantiza el precio de ejecución ni evita toda liquidación. Empieza con la comprobación sin firma; no es un backtest.

## Cómo funciona

1. **Señal:** el bot lee 500 velas cerradas de BNBUSDT de 15 min en Aster. Las convierte a Heikin-Ashi y usa bandas EMA de 21 periodos sobre máximos y mínimos, con filtro de pendiente. La confirmación alcista de 1h ayuda a filtrar el cambio de sesgo bajista a alcista; una señal de reversión reciente en sentido opuesto puede aplazar la entrada.
2. **Ejecución:** lee la posición y las órdenes en KiloEx. No abre una nueva entrada si hay posición, una solicitud de mercado pendiente identificada u órdenes en el libro de la billetera. La entrada ya solicita el stop nativo. El primer ciclo al iniciar solo observa; después, el bucle intenta verificar el estado cada 5 segundos y actualiza la señal con cada vela cerrada.
3. **Protección:** el stop queda en KiloEx. Si el bot no puede verificar el stop registrado, puede enviar un cierre de protección. Conserva el estado privado entre reinicios: empezar con el estado vacío cuando ya existe una posición **no** es un procedimiento seguro de migración. Ejecuta solo una instancia por billetera y no uses la misma billetera en otro bot.
4. **Informe:** lee el estado local y separa el P&L abierto (estimado) del último cierre registrado. El P&L abierto no incluye todos los costos; el resultado de cierre en USDT excluye el gas pagado en BNB. La copia pública no contiene la URL ni el servidor del informe privado.

| Archivo | Responsabilidad |
|---|---|
| `kilo_signals.py` | Reglas de entrada y filtros de tendencia/reversión |
| `kilo_chain.py` / `bsc_rpc.py` | Llamadas a los contratos, lecturas y transporte RPC |
| `kilo_bot.py` | Coordinación, comprobación de órdenes, firma local, stops y conciliación |
| `kilo_report.py` | Informe de texto en hora de São Paulo |
| `kilo_daily.py` / `report_web/` | Datos y página diaria (ES, EN, PT) |
| `report_refresh.py` | Endpoint local de los botones "Actualizar ahora" y abrir/cerrar manual |

## Instalar y comprobar sin riesgo de órdenes

Requiere Python 3.10+.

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
export PERPBNB_WALLET_ADDRESS='TU_DIRECCION_PUBLICA_0x'
python kilo_bot.py --check
```

Sustituye la dirección por la de tu billetera de BNB Chain. `--check` consulta la red, la señal y la posición, pero no lee la clave ni firma órdenes. `PERPBNB_RPC_URL` es opcional; si lo defines, usa un endpoint HTTPS de confianza. Antes del modo real, verifica las direcciones de los contratos y el producto BNB/USD en fuentes oficiales de KiloEx.

## Configurar la billetera para el modo real

Usa **una billetera dedicada**, con USDT en BNB Chain para el margen más comisiones y BNB aparte para el gas y las comisiones de ejecución. El bot firma localmente: lee un **keystore Ethereum V3 cifrado** y su contraseña, que deben entregarse por separado en `CREDENTIALS_DIRECTORY`:

- `wallet-keyfile`: archivo JSON del keystore de la billetera. Créalo o expórtalo en un dispositivo de confianza.
- `wallet-password`: contraseña de ese keystore, en un archivo privado o entregada por el gestor de credenciales del servicio.

Los nombres de archivo son exactos. Restringe la carpeta al usuario del bot (permiso `700`) y cada archivo a `600`. En producción guárdalos fuera del checkout y prefiere un gestor de secretos o las credenciales de systemd. Con acceso a **ambos** archivos se puede firmar por la billetera; no protegen frente a un host comprometido. Nunca envíes semilla, clave privada, contraseña ni keystore a GitHub, chats o logs. El bot verifica que la dirección derivada de la clave coincida con `PERPBNB_WALLET_ADDRESS`.

Ejemplo de inicio **real**, solo después de verificar la billetera, la red, el estado y los límites. Los valores muestran la sintaxis, no son recomendaciones:

```bash
export CREDENTIALS_DIRECTORY='/ruta/privada/de/credenciales'
python kilo_bot.py --live --margin-usdt 10 --leverage 2 --stop-bps 100 --reserve-bnb 0.005
```

`--stop-bps 100` define una distancia nominal del 1% respecto del precio de referencia en el momento de la solicitud. Sin `--auto-fund-bnb` el bot nunca cambia BNB por USDT; esa opción aparte autoriza un cambio inicial si falta USDT. Sin `--check` o `--live` el programa no arranca.

### Recarga automática de gas (`--auto-gas`)

Con `--auto-gas`, cuando la billetera está **sin posición** y sin orden pendiente y el
saldo de BNB cae por debajo de `--gas-threshold-bnb` (por defecto 0,007), el bot cambia
USDT por BNB en PancakeSwap hasta `--gas-target-bnb` (por defecto 0,015; máximo 0,05).
Aprueba solo el importe exacto, rechaza una cotización más de un 3% peor que el oráculo,
no usa el USDT necesario para la próxima entrada, recarga como máximo una vez por hora y
revoca después la aprobación sobrante. Nunca se ejecuta con una posición abierta, así que
no retrasa un cierre. Requiere `reserva < umbral < objetivo`.

### Página diaria (`kilo_daily.py` + `report_web/`)

La página de `report_web/` es estática (HTML, CSS y JS, sin dependencias externas) y lee
`summary.json` y `day/AAAA-MM-DD.json`. `kilo_daily.py` escribe esos archivos; ejecútalo
junto con el informe de texto (por ejemplo cada 30 min):

```bash
python kilo_daily.py --status "$STATE_DIRECTORY/kilo-status.json" \
    --state "$STATE_DIRECTORY/kilo-state.json" --archive daily-archive --out report_web
```

Para cada día (hora de São Paulo) muestra operaciones, señales EMA, recargas de gas y el
resultado realizado, con navegación entre días. Las señales se recalculan con las velas
cerradas de 15 min usando la misma regla del bot (ventana de 500 velas) y se guardan en el
archivo de `--archive`; la primera ejecución rellena 7 días y las siguientes solo calculan
las velas nuevas. Solo se reescriben los archivos de hoy y de ayer (todos, una vez, cuando
cambia `DAY_FORMAT`).

Los costos quedan a la vista: el P&L no realizado de la posición abierta (por el precio del
oráculo, menos las comisiones estimadas de apertura y cierre), la comisión de apertura de
cada entrada y el costo de red en BNB (gas más la comisión de ejecución de KiloEx), por día
y en una tabla semanal con el resultado tras los costos de red. El bot registra el costo de
cada transacción que envía en `kilo-state.json` (`costs`); las aperturas y recargas más
antiguas se consultan una vez en la red (con el RPC oficial de BNB Chain como alternativa)
y se guardan en `costs.json` dentro de `--archive`. Los días sin ese registro completo
aparecen como "costos parciales".

La página tiene selector de idioma (español, inglés y portugués; la elección queda guardada
en el navegador) y el botón **Actualizar ahora**. El botón envía `POST refresh`, que nginx
reenvía a `report_refresh.py`: un proceso sin secretos que solo escucha en loopback, acepta
una solicitud por minuto y rechaza solicitudes iniciadas desde otro sitio. Solo escribe un
archivo de solicitud; una unidad `.path` de systemd detecta el archivo y ejecuta el mismo
trabajo que el temporizador.

```bash
python report_refresh.py --port 8791 --request-file /run/predbot-refresh/request
```

#### Abrir/cerrar manual y la contraseña de control

La página también tiene la sección **Operación manual**, con dos botones: **Abrir** (en la
dirección actual de la EMA, solo sin posición) y **Cerrar posición** (solo con una posición
abierta). Operan con dinero real, así que la dirección secreta de la página no basta: cada
comando también exige una **contraseña de control**, que solo conoce el servidor.

Cómo pasa un comando: la página envía `POST control` con la contraseña en la cabecera
`X-Control-Key`; `report_refresh.py` la comprueba (comparación en tiempo constante) y
escribe un pequeño archivo de comando; el bot lee ese archivo en su siguiente ciclo (cada 5
segundos) y aplica sus comprobaciones habituales. La apertura manual usa la regla de margen
normal y abre con el stop nativo del 1%. Tras un cierre manual el bot **no** invierte la
posición; espera el próximo giro de la EMA, así que la ganancia realizada queda realizada.

Límites de seguridad:

- 5 contraseñas incorrectas bloquean los botones durante 15 minutos;
- como máximo un comando cada 15 segundos;
- un comando con más de 2 minutos se ignora, y cada comando se ejecuta una sola vez;
- se rechazan solicitudes iniciadas desde otro sitio;
- el navegador pide confirmación y nunca guarda la contraseña.

**Crear la contraseña** (una vez, en el servidor, como root):

```bash
umask 077
python3 -c "import secrets; print(secrets.token_urlsafe(18))" > /etc/predbot/control-key
```

**Consultarla** cuando la necesites (guárdala en un gestor de contraseñas):

```bash
ssh root@<tu-servidor> cat /etc/predbot/control-key
```

**Activar.** El endpoint recibe la contraseña como credencial de systemd, y el bot lee los
comandos del mismo archivo que escribe el endpoint:

```ini
# /etc/systemd/system/predbot-refresh.service  (sección [Service])
LoadCredential=control-key:/etc/predbot/control-key
ExecStart=/usr/bin/python3 /opt/predbot/report_refresh.py --port 8791 \
  --request-file /run/predbot-refresh/request \
  --control-file /run/predbot-refresh/control.json \
  --control-key-file ${CREDENTIALS_DIRECTORY}/control-key
```

Añade `--manual-command-file /run/predbot-refresh/control.json` al `ExecStart` del bot y
crea en nginx un bloque `location = /report/<token>/control` copiado del bloque `refresh`
(solo POST, `proxy_pass http://127.0.0.1:8791/control`, reenviando `Sec-Fetch-Site`).
Luego ejecuta `systemctl daemon-reload`, reinicia `predbot-refresh` y `predbot` y recarga
nginx.

**Cambiar la contraseña:** escribe un valor nuevo en `/etc/predbot/control-key` y ejecuta
`systemctl restart predbot-refresh`. **Apagar los botones:** quita las dos opciones
`--control-*` (o `--manual-command-file` del bot) y reinicia; el endpoint pasa a responder
404 y los comandos del panel no hacen nada.

Para generar el informe privado local:

```bash
mkdir -p reports
python kilo_report.py "$STATE_DIRECTORY/kilo-status.json" reports/status.txt
```

### Historial de KiloEx y reversión de la EMA

El informe separa posición abierta, billetera sin posición y cierre confirmado. El
historial del bot registra la TX, la hora, el motivo del cierre, el crédito en USDT y el
P&L realizado cuando el débito de apertura y el crédito están verificados. El crédito de
salida incluye el colateral devuelto y no es ganancia. El P&L en USDT no descuenta el gas
pagado aparte en BNB. El historial cubre las operaciones que el bot siguió, no una
importación de todas las operaciones de la billetera.

El bot reconoce los eventos de salida de stop nativo antiguos y V3. El modo
`--history-check` lee el recibo de un stop aún no conciliado sin cargar la clave, editar
el estado ni enviar transacciones.

Cada operación aparece como **OPEN**, **CLOSED** o **CLOSE UNVERIFIED**. Solo es CLOSED
cuando hay un recibo de liquidación con un único crédito en USDT y se conoce el débito de
apertura; entonces el informe muestra la hora, el motivo, el hash de la TX, el colateral
devuelto (incluye el resultado) y el P&L realizado antes del gas en BNB. Sin recibo o
crédito verificable queda como CLOSE UNVERIFIED y no se muestra P&L (nunca cero).

### Reversión de la EMA

Con una posición abierta, si la señal EMA de la última vela **cerrada** de 15 min es el
lado opuesto, el bot guarda la intención de reversión en el estado y solicita el cierre.
La entrada opuesta solo se envía después de: recibo de liquidación confirmado con crédito
único, billetera sin posición de BNB, ninguna solicitud pendiente en KiloEx, ninguna orden
en el libro (stop nativo antiguo cancelado) y una nueva comprobación de la señal. Si la
señal vuelve, la reversión se cancela; si la entrada está aplazada por el filtro de
reversión, espera. Cada vela cerrada solo puede generar una entrada, y la solicitud
guardada antes del envío impide una entrada doble tras un reinicio.

### Margen

El margen por defecto para posiciones **nuevas** es 10 USDT; las posiciones, órdenes,
stops y apalancamiento existentes no cambian (el cierre usa el margen de la propia
posición). La documentación de KiloEx indica un margen mínimo de apertura de 20 USDT, que
varía con el apalancamiento, y no se conoce una lectura on-chain de ese mínimo. Por eso,
por debajo de 20 USDT el bot **no** aumenta el margen: pausa las nuevas entradas (y
mantiene la posición en lugar de hacer media reversión) y muestra el motivo en el informe.
Para intentarlo de todos modos, tras confirmar el mínimo por tu cuenta, usa
`--allow-below-documented-min-margin`.

Con `--margin-pct N` (0 a 90; por defecto 0, desactivado) cada entrada **nueva** usa el N%
del USDT libre en la billetera en el momento de la entrada, redondeado hacia abajo a
céntimos y nunca por debajo de `--margin-usdt`. Ejemplo con `--margin-usdt 10
--margin-pct 40`: con 16,40 USDT libres el margen es 10; con 50 USDT, 20. El
apalancamiento no cambia; lo que crece o se reduce con el saldo es el tamaño de la
posición. La posición abierta nunca se modifica, y la recarga de gas solo reserva el USDT
del margen mínimo.
