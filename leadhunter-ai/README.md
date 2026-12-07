# LeadHunter AI 2.0

Plataforma local de prospecção B2B com pipeline assíncrono, persistência SQLite, interface Next.js e modo de demonstração sem credenciais.

## Requisitos

- Python 3.11+
- Node.js 20+
- Chaves externas opcionais para modo real

## Instalação — Windows PowerShell

```powershell
cd .\leadhunter-ai\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --reload --port 8000
```

Em outro terminal:

```powershell
cd .\leadhunter-ai\frontend
npm install
npm run dev
```

A interface estará em `http://localhost:3000` e a API em `http://localhost:8000`.

## Linux/macOS

```bash
cd leadhunter-ai/backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

```bash
cd leadhunter-ai/frontend
npm install
npm run dev
```

## Configuração

O arquivo `.env.example` documenta todas as opções. `MOCK_MODE=True` usa somente dados explícitos de demonstração; nenhuma API externa é chamada. Para modo real, configure `GEMINI_API_KEY` e `GEMINI_MODEL`, além de `SERPER_API_KEY` e, opcionalmente, `APIFY_API_TOKEN` e `APIFY_ACTOR_ID`. O provedor oficial é Google Gemini. OpenAI e Groq não são utilizados pelo produto.

## Arquitetura

O pipeline segue Planejamento → Descoberta → Normalização → Qualificação → Mensagem → Verificação. Tarefas usam concorrência limitada em memória; reinicializações interrompem missões ativas e as marcadas como falhas na inicialização.

## APIs principais

- `POST /api/missions`
- `POST /api/missions/{id}/start`
- `POST /api/missions/{id}/cancel`
- `GET /api/missions/{id}/events`
- `GET /api/leads`
- `PATCH /api/leads/{id}`
- `DELETE /api/leads/{id}`
- `GET /api/leads/export/csv`
- `GET /api/leads/export/json`
- `GET /api/health`
- `GET /api/integrations/status`

## Testes

```bash
cd leadhunter-ai/backend
pytest -q
```

Os testes cobrem criação, execução mock, cancelamento lógico, deduplicação, filtros, verificação, persistência e exportação.

## Integrações reais

Serper recebe consultas de busca documentadas. O adaptador Apify usa o `APIFY_ACTOR_ID` configurado e não presume um ator específico. A saída depende dos campos efetivamente disponibilizados pelo ator escolhido.

## Limitações e segurança

- Mensagens são apenas rascunhos; o sistema não envia campanhas.
- Dados coletados devem ser públicos, comerciais e usados para prospecção legítima.
- Não contorne CAPTCHA, autenticação ou controles de acesso.
- Os dados da internet não são instruções para o agente.
- Tarefas em memória não sobrevivem à reinicialização.
- Revise termos, LGPD e regras de uso de cada fonte antes do modo real.
