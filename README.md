# TTS Fala 🔊

Aplicativo web que transforma **texto em fala** com voz natural — **grátis**, **100% offline**, **sem API de terceiros** e **sem limite de caracteres**.

- **Motor:** [Kokoro TTS](https://github.com/hexgrad/kokoro) — rede neural de 82M parâmetros, qualidade muito acima do Piper, rodando 100% local.
- **Vozes PT-BR do Kokoro (oficiais):** `Dora` (feminina), `Alex` e `Santa` (masculinas) — as mais naturais.
- **Vozes PT-BR do Piper:** `faber`, `cadu`, `jeff`, `miro`, `dii`, `edresson`.
- **Fallback:** se os motores não estiverem instalados, usa as vozes do Windows (SAPI5) via `pyttsx3`.
- **Privacidade:** nada sai do seu computador — nenhum texto é enviado para a nuvem.

## Como usar

```bash
# 1. Instalar dependências Python
pip install -r requirements.txt

# 2. Baixar os motores + vozes PT-BR (só na primeira vez, ~500 MB)
python setup_piper.py

# 3. Rodar o app
python app.py
```

Abra **http://127.0.0.1:5000** no navegador, cole seu texto, escolha a voz e a velocidade, e clique em **Gerar áudio**. Dá para ouvir na hora e baixar o `.wav`.

## Estrutura

```text
ttsfala/
├── app.py             # servidor Flask + síntese de voz (Kokoro > Piper > pyttsx3)
├── setup_piper.py     # baixa os motores e as vozes PT-BR
├── requirements.txt
├── templates/
│   └── index.html     # interface web
├── piper/             # binário do Piper (criado pelo setup)
├── kokoro/            # modelo Kokoro v1.0 + vozes (criado pelo setup)
└── voices/            # modelos de voz Piper .onnx (criado pelo setup)
```

## Por que não tem limite de caracteres?

Porque a síntese acontece localmente, sem cotas de API. Você pode colar um livro inteiro — o Piper processa frase por frase. No teste, 4.300 caracteres geraram ~4 minutos de áudio em poucos segundos.

## Adicionar mais vozes (Piper)

Veja o catálogo em https://huggingface.co/rhasspy/piper-voices e coloque os arquivos `.onnx` e `.onnx.json` na pasta `voices/`. Eles aparecem automaticamente no seletor de vozes.
