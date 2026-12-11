# Relatório de Avaliação Multimodal — FCTE Campus

**Grupo:** 09  
**Issue:** #17 — Avaliar os três formatos de entrada e preparar a demonstração  
**Data da avaliação:** 29/11/2026

## 1. Objetivo

Avaliar a capacidade do FCTE Campus de interpretar comprovantes de matrícula do SIGAA em diferentes formatos, extrair informações acadêmicas, identificar ambientes do campus e produzir respostas fundamentadas em evidências documentais e fontes da base de conhecimento.

## 2. Metodologia

A avaliação foi realizada a partir de amostras anonimizadas, elaboradas com base na estrutura de um comprovante de matrícula do SIGAA referente ao semestre 2025.1.

Foram considerados quatro cenários:

- PDF com texto selecionável;
- PDF visual sem texto selecionável;
- Imagem completa do comprovante;
- Imagem incompleta, sem a grade semanal.

Foi utilizada a mesma pergunta em todos os cenários:

“Quais aulas tenho na quarta e onde ficam as salas?”

As requisições foram realizadas pelo endpoint POST /api/v1/grade/consultar, utilizando um script Python de avaliação automatizada e um gabarito estruturado em JSON.

Os resultados foram registrados em arquivos CSV e JSON, complementados por evidências visuais da interface.

## 3. Ambiente de execução

- Backend: Python e FastAPI.
- Frontend: aplicação web do FCTE Campus.
- Modelo generativo: Gemini 3.5 Flash-Lite.
- OCR: Tesseract integrado ao PyMuPDF.
- Banco vetorial: Chroma.
- Perfil de recuperação: Full.
- Estratégia de recuperação: busca híbrida com RRF.
- Reranker: habilitado.
- Base de conhecimento: 41 fontes e 214 chunks.

## 4. Resultados obtidos

| Cenário | Campos corretos | Taxa de acerto | Locais com fontes | Pendências esperadas |
|---|---:|---:|---:|---:|
| PDF textual | 31/36 | 86,11% | 6/6 | 6/6 |
| PDF visual compactado | 31/36 | 86,11% | 6/6 | 6/6 |
| Print completo | 31/36 | 86,11% | 6/6 | 6/6 |
| Print incompleto | 26/31 | 83,87% | 6/6 | 11/11 |
| Total | 119/139 | 85,61% | 24/24 | 29/29 |

Os resultados do PDF visual compactado foram conferidos manualmente a partir do JSON retornado pela API. Os demais resultados foram obtidos pelo script automatizado.

As métricas representam os cenários válidos avaliados e não constituem uma estimativa de desempenho generalizável para todos os documentos do SIGAA.

A contagem de pendências corresponde aos critérios definidos pelo gabarito, não necessariamente à quantidade de objetos de pendência retornados pela API.

## 5. Validação das fontes

O sistema identificou quatro ambientes distintos, distribuídos em seis ocorrências por documento:

| Ambiente | Prédio | Andar | Fonte |
|---|---|---|---|
| I2 | UAC | Térreo | MAP-UAC-0 |
| S2 | UAC | Superior | MAP-UAC-1 |
| S10 | UAC | Superior | MAP-UAC-1 |
| MOCAP | UED | Não confirmado | DOC-006 |

As informações de horários e disciplinas foram vinculadas ao comprovante, enquanto as informações de localização foram vinculadas às fontes da base do Grupo 09.

A localização do MOCAP foi limitada ao prédio, pois a fonte disponível não confirma seu andar.

## 6. Tratamento de incertezas

No cenário de imagem incompleta, o sistema identificou as cinco disciplinas e seus locais, mas não apresentou horários inexistentes no documento.

A resposta foi classificada como insuficiente, demonstrando comportamento adequado diante da ausência de evidências.

Também foi identificada a existência de dois locais associados ao componente FGA0244, sem atribuir automaticamente um ambiente específico a cada encontro.

## 7. Falhas observadas e propostas de mitigação

| Falha ou limitação | Mitigação proposta |
|---|---|
| Falha inicial no reconhecimento das tabelas | Utilizar amostras compatíveis com a estrutura do SIGAA. |
| Truncamento de AGUARDANDO PROCESSAMENTO | Preservar linhas de continuação durante o recorte OCR. |
| Rejeição de PDF superior a 8 MB | Compactar os documentos antes do envio. |
| PDF textual processado pelo leitor visual | Avaliar o roteamento por modalidade de entrada. |
| Ausência de horários em documentos incompletos | Sinalizar insuficiência de evidências. |
| Andar do MOCAP não confirmado | Ampliar o inventário com fontes verificadas. |
| Pendências pouco explícitas na resposta textual | Destacar as incertezas na resposta gerada. |

O truncamento da situação da matrícula foi identificado visualmente no recorte encaminhado ao modelo generativo. A palavra PROCESSAMENTO foi parcialmente ou totalmente eliminada durante o pré-processamento.

O PDF visual inicialmente ultrapassava o limite de tamanho da API, resultando em HTTP 413. Após compactação para aproximadamente 0,30 MB, duas requisições retornaram HTTP 200, com tempos aproximados de 13 e 28 segundos.

A primeira resposta bem-sucedida do reteste foi sobrescrita pela segunda. Portanto, apenas a segunda resposta JSON foi utilizada na conferência detalhada.

## 8. Evidências

Os artefatos da avaliação encontram-se na pasta evidencias/, incluindo:

- Resultados das execuções iniciais e revisadas;
- Respostas estruturadas em JSON;
- Métricas em CSV;
- Registro da rejeição de arquivo acima do limite;
- Resultado do PDF visual compactado;
- Demonstração da interface com PDF visual.

As demonstrações restantes e o teste de texto sem anexo deverão ser complementados conforme o roteiro de apresentação.

## 9. Limitações da avaliação

A avaliação utiliza um conjunto reduzido de amostras derivadas de um mesmo comprovante. Não foram realizados testes estatísticos com diferentes cursos, semestres ou modelos de documentos.

As fontes de localização correspondem ao inventário disponível na base do projeto e não representam uma confirmação presencial da ocupação atual dos ambientes.

A geração automática do PDF compactado deverá ser aperfeiçoada futuramente. A amostra compactada existente permite reproduzir o teste.

## 10. Conclusão

Os resultados demonstram a capacidade do FCTE Campus de processar documentos em PDF e imagem, estruturar informações acadêmicas e integrar os dados extraídos às fontes da base de conhecimento.

Nos cenários avaliados, foram obtidos 85,61% de acertos nos campos, com fontes associadas a todas as 24 ocorrências de localização esperadas.

A avaliação permitiu identificar limitações relacionadas ao pré-processamento OCR, ao tamanho dos arquivos e à apresentação de incertezas.

A implementação contribui para a validação da entrega multimodal do Grupo 09, preservando a arquitetura existente e fornecendo evidências reproduzíveis para futuras evoluções do sistema.