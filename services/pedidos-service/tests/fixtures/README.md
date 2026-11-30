# Contratos de entrada de Produtos e Fornecimentos — QA #43

`produtores/*.schema.json` são cópias exatas do contrato do produtor. A revisão,
URL de cada fonte e SHA-256 dos bytes originais estão em `produtores/proveniencia.json`.

`contratos/pedidos/*.exemplo.json` são as mensagens completas publicadas em
`docs/pedidos/contratos/`, com os identificadores da massa de Pedidos. Os schemas
em `contratos/{pedidos,mercado}/` espelham os arquivos homônimos de
`docs/{pedidos,mercado}/contratos/`. Esses snapshots permitem validar contratos e
runtime no serviço isolado, sem rede e sem clones de parceiros.

Com checkout disponível, `tests/test_contratos_produtores.py` compara explicitamente
os exemplos e schemas versionados com os documentos reais, confere os payloads
do Anexo A da ESP e executa o gerador em diretório temporário. CI deve definir
`PEDIDOS_RAIZ_REPO` para o checkout montado e falha se o caminho estiver incorreto.
Sem essa variável e sem a árvore `docs/pedidos`, somente os quatro testes de
sincronismo com documentos reais são pulados; a matriz de contratos sempre roda.

Atualize snapshots dos consumidores junto com os arquivos públicos. Para atualizar
os schemas do produtor, revise a nova fonte e registre sua revisão e checksums.
