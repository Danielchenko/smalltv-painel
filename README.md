# Painel SmallTV

Painel para o **GeekMagic SmallTV** (modelo Ultra, ESP8266, tela 240×240) que mostra informações do seu PC Windows na telinha, alternando entre telas que você escolhe numa janela simples. Não precisa gravar firmware: tudo roda no computador, que gera a imagem e a envia ao aparelho pela rede.

![Janela do painel](docs/painel.png)

> **Código aberto (licença MIT).** Qualquer pessoa pode baixar, usar, modificar e compartilhar este projeto, inclusive para fins comerciais, mantendo o aviso de copyright. Contribuições são bem-vindas: veja [Contribuindo](#contribuindo).

## Telas

| Tela | O que mostra |
|---|---|
| PC | CPU, RAM, disco, rede (download/upload), temperatura e bateria |
| Tocando agora | Música ou vídeo em reprodução (Spotify, YouTube no Chrome/Edge...): capa, título, artista, tempo |
| GPU NVIDIA | Uso, VRAM e temperatura (via `nvidia-smi`; pulada se não houver) |
| Cotações | Dólar, dólar neozelandês, euro e bitcoin em reais |
| Relógio e data | Hora, dia da semana, data e progresso do dia |
| Internet e ping | Latência até o Google e até o seu roteador, histórico e falhas. **Se a conexão cair, vira alerta** e fica na tela até voltar |
| Tempo de uso | Há quanto tempo o PC está ligado, tempo ligado hoje, tempo *ativo* hoje (sem ficar 5 min parado) e os últimos 7 dias |
| Pomodoro | Foco (25 min) e pausas (5 / 15 min a cada 4 focos), com cor que muda perto do fim. Controlado por botões na janela |
| Fotos | Suas próprias imagens (JPG, PNG, BMP, GIF, WEBP). O painel converte para 240×240 sozinho: *preencher* (corta as bordas) ou *mostrar inteira* (barras pretas). Aba **Fotos** na janela: adicionar, remover e abrir a pasta. **GIF e WEBP animados continuam animados**: são convertidos para GIF 240×240 (reduzindo quadros e cores se passar de ~200 KB). Ainda não validado no aparelho real |

![Telas](docs/telas.png)

Telas sem dados no momento (nada tocando, sem GPU NVIDIA, sem internet) são puladas automaticamente.

**Pomodoro:** com o timer rodando, a tela aparece entre uma tela e outra (para a contagem andar) e os botões da janela a atualizam na hora. As durações são configuráveis.

**Tempo de uso:** o tempo ativo só é contado enquanto o painel estiver aberto, e fica salvo em `%APPDATA%\SmallTV\usage.json`. O "ativo" considera a última vez que você mexeu no teclado ou mouse (Windows).

**Internet e ping:** usa conexões TCP curtas (8.8.8.8:53 e o gateway do roteador), sem precisar de permissão de administrador.

## Como usar (Windows)

1. Baixe esta pasta e deixe os arquivos juntos.
2. Dê dois cliques em `Abrir_Painel.bat`. Na primeira vez ele instala o Python (via `winget`, se faltar) e as dependências.
3. Informe o IP do SmallTV (aparece no roteador), adicione/remova/reordene as telas e clique em **Iniciar**.

Para ter um **atalho com o ícone** na Área de Trabalho, dê dois cliques em `Criar_Atalho.bat`.

### Deixar rodando na bandeja (como o Discord)

O painel coloca um ícone perto do relógio (bandeja do sistema; no Windows 11 pode ficar sob a seta ^, e dá para arrastá-lo para fora). Clique nele para abrir a janela, ou use o botão direito: *Abrir painel*, *Iniciar/Parar envio*, *Pomodoro: iniciar/pausar* e *Sair*. A bolinha verde no ícone indica que está enviando.

No menu **⚙ Opções** da janela:

- **Fechar (X) manda para a bandeja** (ligado por padrão): o painel continua rodando; para sair de verdade use *Sair* no menu da bandeja ou em Opções. Sem a biblioteca `pystray`, o X apenas minimiza para a barra de tarefas enquanto estiver enviando;
- **Já iniciar o envio ao abrir o painel**;
- **Abrir com o Windows (minimizado)**: cria `PainelSmallTV.vbs` na pasta Inicializar; desmarcar remove.

Também dá para abrir direto na bandeja e enviando com `SmallTV_Painel.pyw --minimizado`. O painel só abre uma cópia por vez.

Telas, tempo por tela e brilho podem ser alterados com o painel rodando. As preferências ficam em `%APPDATA%\SmallTV\config.json`.

### Linha de comando (opcional)

```
pip install -r requirements.txt
python smalltv_monitor.py --ip 192.168.0.50 --screens pc,relogio --interval 20
python smalltv_monitor.py --preview     # gera preview_<tela>.png sem o aparelho
```

## Ícone

O ícone (`painel.ico` / `painel.png`) é gerado por `tools/make_icon.py` (Pillow): um SmallTV amarelo com um medidor na tela.

![Ícone](docs/icone.png)

## Como funciona

O firmware original do SmallTV Ultra expõe uma API HTTP local. O programa:

1. troca o aparelho para o modo álbum de fotos (`/set?theme=3`);
2. envia um JPEG 240×240 (`POST /doUpload?dir=/image/`);
3. manda exibir a imagem (`/set?img=/image//monitor.jpg`).

## Avisos

- **Desgaste da memória:** cada atualização grava na flash do aparelho. Por isso o tempo mínimo por tela é 8 s; valores maiores (30–60 s) são mais seguros para uso contínuo.
- **Segurança de rede:** a API do aparelho usa HTTP sem autenticação. Use só em rede local confiável e nunca exponha o aparelho à internet. O que aparece na tela (ex.: nome da música) trafega sem criptografia na rede local.
- **Modelo:** pensado para o SmallTV **Ultra**. O SmallTV Pro (ESP32) tem comandos de tela diferentes e não foi considerado.
- **Cotações:** vêm da AwesomeAPI (cache de ~1 min); o dólar neozelandês tem plano B no open.er-api.com, sem variação diária.
- **Textos em japonês/coreano/chinês** dependem de fontes do Windows.

## Contribuindo

Ajustes e ideias de qualquer pessoa são bem-vindos:

1. Baixe o código (**Code → Download ZIP**) ou faça um **fork** do repositório.
2. Altere o que quiser: uma tela nova é só uma função em `smalltv_monitor.py` registrada em `RENDERERS`, mais uma linha em `LABELS` no painel. O `--preview` mostra o resultado sem precisar do aparelho.
3. Abra um **Pull Request** ou uma **Issue** contando o que mudou ou o que não funcionou (diga o modelo do aparelho e a versão do Windows).

Quem testar com um aparelho real, principalmente o SmallTV Pro (ESP32) e as telas *Tocando agora* e *GPU*, ajuda muito.

## Licença

[MIT](LICENSE). Este é um projeto independente e **não é afiliado nem endossado pela GeekMagic**; os nomes pertencem aos seus donos. As bibliotecas usadas (`psutil`, `Pillow`, `requests`, `pystray`, `winrt`) são instaladas à parte e mantêm as próprias licenças.

## Status dos testes

Testado com um aparelho **simulado** (envio, rotação, pular telas, mudar brilho/telas ao vivo, alerta de queda de internet, prioridade do Pomodoro) e a interface em ambiente Linux. A lógica do Pomodoro e do contador de uso tem testes com relógio falso. **Ainda não validado** no Windows com um SmallTV real, nem as telas *Tocando agora* e *GPU* com dados reais. Relatos e correções são bem-vindos.
