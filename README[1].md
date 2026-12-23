# PHB IA — primeira versão para Render

Painel web inicial para organizar marketing de afiliados.

## O que funciona nesta versão
- Painel com totais cadastrados.
- Cadastro de produtos e links.
- Criação de rascunhos promocionais com cinco abordagens.
- Aprovação manual de conteúdo.
- Registro manual de cliques, vendas e comissões.
- Cadastro e triagem inicial de comunidades.

## O que ainda NÃO está conectado
- Não publica automaticamente em redes sociais ou grupos.
- Não lê dados reais da Cakto.
- Não acompanha cliques ou vendas automaticamente.
- Não usa um modelo de IA externo; os textos são gerados por modelos simples de texto.
- A triagem de comunidades é manual: o campo de risco é informado pelo operador.

## Como colocar no Render
1. Baixe e extraia este ZIP.
2. Crie uma conta no GitHub e um repositório novo chamado `phb-ia`.
3. Envie todos os arquivos e a pasta `templates` para esse repositório, mantendo a estrutura.
4. No Render, escolha **New +** > **Web Service**.
5. Conecte o GitHub e selecione o repositório `phb-ia`.
6. O Render pode detectar o `render.yaml`. Se pedir configuração manual:
   - Runtime: Python
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `gunicorn app:app`
7. Clique em Deploy.

## Importante sobre armazenamento
Esta versão usa SQLite no disco local. No plano gratuito do Render, arquivos locais podem ser perdidos em reinicializações/redeploys. Use apenas para testar. Antes de guardar dados importantes, migre para PostgreSQL persistente.

## Segurança
- Nunca coloque senha, token ou chave de API diretamente no código.
- Não faça spam, não envie mensagens em massa e não publique onde publicidade é proibida.
- Respeite regras das comunidades e políticas das plataformas.
- Revise os textos antes de publicar e informe claramente quando houver link de afiliado.

## Execução local opcional
```bash
pip install -r requirements.txt
python app.py
```
Abra `http://localhost:10000`.
