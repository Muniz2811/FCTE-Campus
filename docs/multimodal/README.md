# Issue 17 — avaliação baseada no comprovante SIGAA 2025.1

Amostras reconstruídas a partir das cinco turmas e horários do documento fornecido, sem nome, matrícula, número de documento ou código de verificação. O PNG adicional contém exclusivamente o recorte das tabelas originais, para diagnóstico local. Não publicar o comprovante original.

Execute `python docs/multimodal/avaliar.py --executar` com a API local ativa. O CSV registra campos, pendências e presença estrutural de fontes; a correção factual de prédio/andar e das citações exige conferência manual com o inventário. Não interpretar HTTP 200 como sucesso de extração. O print incompleto omite a grade semanal; horários ausentes são avaliados como pendências e não como campos extraídos. O comprovante não contém local A definir; esse caso exige amostra fictícia suplementar se necessário.

Demonstração: enviar a mesma pergunta nos quatro arquivos e no chat sem anexo; registrar telas de prévia, resposta, fontes e pendências. Quarta: FGA0083 08:00–09:50; FGA0244 14:00–15:50; FGA0242 16:00–17:50. Não associar S10/MOCAP a um encontro específico. Documentar limitações, falhas e mitigação; reunir CSV, JSON e capturas anonimizadas para o Teams Grupo 09.

Nenhum teste real da API foi executado nesta revisão.
