# Roteiro de Demonstração Multimodal — Grupo 09

## 1. Objetivo

Demonstrar o funcionamento da leitura multimodal de comprovantes de matrícula do SIGAA, evidenciando a extração de disciplinas, horários, locais, fontes e pendências.

## 2. Preparação do ambiente

Iniciar o backend:

```bash
npm run dev:rag
```

Iniciar o frontend:

```bash
npm run dev
```

Acessar http://localhost:5173.

## 3. Apresentação da solução

Apresentar brevemente a integração entre OCR, modelo generativo, estruturação dos dados e consulta à base de conhecimento do campus.

Explicar que as amostras foram anonimizadas e elaboradas a partir da estrutura de um comprovante do SIGAA.

## 4. Cenário 01 — Consulta textual

Acessar o chat sem anexar documentos.

Realizar uma pergunta textual sobre a localização de uma sala do campus.

Verificar o funcionamento da resposta e das fontes.

Em uma nova conversa, perguntar quais aulas existem na quarta-feira sem fornecer um comprovante. Verificar se o sistema evita presumir uma grade inexistente.

## 5. Cenário 02 — PDF textual

Anexar o arquivo grade_texto.pdf.

Perguntar:

“Quais aulas tenho na quarta e onde ficam as salas?”

Apresentar as disciplinas extraídas, os horários, os locais e suas respectivas fontes.

## 6. Cenário 03 — PDF visual

Anexar o arquivo grade_visual_compactado.pdf.

Repetir a mesma pergunta.

Demonstrar que um PDF sem texto selecionável pode ser interpretado pelo processamento visual.

Apresentar a evidência da compactação e explicar o limite de 8 MB estabelecido pelo servidor.

## 7. Cenário 04 — Print completo

Anexar o arquivo print_completo.png.

Repetir a pergunta utilizada nos cenários anteriores.

Comparar os resultados com o gabarito e demonstrar a identificação das cinco disciplinas.

## 8. Cenário 05 — Print incompleto

Anexar o arquivo print_incompleto.png.

Repetir a pergunta.

Demonstrar que a aplicação identifica as disciplinas e seus locais, mas não inventa horários quando a grade semanal está ausente.

## 9. Apresentação das métricas

- Campos corretos: 119 de 139.
- Taxa de acerto: 85,61%.
- Locais identificados com fontes: 24 de 24.
- Critérios de pendências atendidos: 29 de 29.

Explicar que os resultados são específicos das amostras avaliadas.

## 10. Limitações e melhorias

Apresentar o truncamento da situação da matrícula durante o recorte OCR.

Explicar a ausência de confirmação do andar do MOCAP e a impossibilidade de vincular automaticamente dois locais aos horários de um componente curricular.

Apresentar as propostas de mitigação registradas no relatório técnico.

## 11. Encerramento

Destacar a capacidade de processamento multimodal, a rastreabilidade das fontes e o tratamento de informações ausentes.

## 12. Links do projeto

- Repositório: https://github.com/Muniz2811/FCTE-Campus
- Issue: https://github.com/Muniz2811/FCTE-Campus/issues/17
- Branch prevista: feat/issue-17-avaliacao-multimodal
- Pull Request: inserir após publicação.
- Evidências da demonstração: evidencias/interface/

## 13. Entrega no Teams

Organizar o relatório, o roteiro, as métricas, as evidências visuais e os links do GitHub na pasta do Grupo 09, em Segundo Desafio.