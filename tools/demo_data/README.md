# Dados de demonstracao

Ferramenta de desenvolvimento independente de `app/`. Nao integra o pacote
distribuido pelo `pyproject.toml`, nao e importada pela API e nao modifica os
contratos de leitura nem os validadores do MongoDB.

## Executar pelo fluxo local

Na pasta `server`, em Bash (Git Bash no Windows):

```bash
bash setup_and_start.sh --reuse-snapshot --publish-imported --demo-data
```

O wrapper reutiliza a coleta completa salva. Sem `--reuse-snapshot`, faz nova
coleta, como antes. `--demo-data` seleciona **spacos_demo antes de qualquer
inicializacao/importacao** e mantem esse banco na API. A URI continua sendo a
configurada no ambiente ou `.env`; a ferramenta nao copia o banco `spacos`.
MongoDB e snapshot continuam sendo requisitos do fluxo existente.

```bash
bash setup_and_start.sh --reuse-snapshot --publish-imported \
  --demo-data --demo-seed 42 --demo-fill-percent 60
```

Sem `--demo-data`, nada e complementado e o banco configurado permanece inalterado.
`--check` executa inclusive a complementacao e encerra sem subir a API.
`--demo-seed` e `--demo-fill-percent` exigem `--demo-data`.

Para iniciar novamente um banco demo ja preenchido, sem importar:

```bash
bash start.sh --demo-data
```

O backend executa seus testes antes da importacao. No modo demo, executa tambem
os testes isolados desta ferramenta. A publicacao continua sendo responsabilidade
de `--publish-imported`; o gerador nao publica, oculta nem cria locais.

## Executar independentemente

Com o Python do backend e a pasta `server` como diretorio atual:

```bash
python -m tools.demo_data --seed 42 --fill-percent 60 --dry-run
python -m tools.demo_data --seed 42 --fill-percent 60
python -m pytest tools/demo_data/tests --no-cov -q
```

O CLI escreve exclusivamente em `spacos_demo`, ignorando o nome do banco normal.
Uma chamada direta de `complement_database` a outro banco e rejeitada. Um banco
vazio ou um local sem `source_keys` validas e rejeitado antes das gravacoes.
`--dry-run` calcula o resumo sem criar curadorias, metadados ou documentos.

## Modulos

- `generator.py`: configuracao, identidade, SHA-256 e regras puras de geracao.
- `storage.py`: leitura, planos e atualizacoes condicionais no MongoDB.
- `__main__.py`: argumentos, conexao independente, mensagens e resumo.
- `launch.py`: seleciona o banco dentro do Python antes dos comandos de
  inicializacao, importacao e API, inclusive ao iniciar pelo Bash no Windows.
- `tests/`: determinismo, lacunas, preservacao, concorrencia e contratos existentes.

## Regras da versao 1

Cada decisao usa o SHA-256 da serializacao JSON de
`[versao, seed, identidade, campo, finalidade]`. A identidade e a menor chave
lexicografica de `source_keys`, nao o nome ou `_id` do MongoDB. Pessoas com as
mesmas chaves de origem e configuracao obtem os mesmos complementos,
independentemente da ordem dos registros. Adicionar outro campo nao desloca
as decisoes existentes. Alterar o conjunto de chaves de origem pode alterar
a identidade canonica; por isso compare sempre a mesma coleta.

O percentual e uma probabilidade deterministica por campo/grupo, nao uma quota
exata. Com 60, aproximadamente 40% dos candidatos ficam desconhecidos. Percentual
0 nao escreve; 100 preenche todos os candidatos elegiveis. Uma amostra pequena
nao tem garantia de conter todas as combinacoes.

| Grupo | Comportamento |
| --- | --- |
| Entrada | Se flag, valores e texto estao ausentes/null, gera um grupo coerente: gratis ou R$ 10/20/40/60/80/150/300. O zero tem peso 2 e os demais, peso 1. Preserva moeda BRL; nao gera precos em outra moeda. |
| Acessibilidade | Sorteia `wheelchair` e `adapted_restroom` independentemente; nao afirma certificacao. Nao complementa quando a fonte declarou `declared=false`. |
| Curadoria | Sorteia `pet_friendly`, `family_friendly`, `lgbtqia_inclusion` e `hidden_gem`; entre valores preenchidos, verdadeiro e falso tem o mesmo peso. |

So campos ausentes ou `null` sao elegiveis. `false`, zero e texto vazio sao
preservados. Uma entrada parcialmente conhecida nao e completada com outro
preco: evita contradizer texto, gratuidade ou valores existentes. Objetos-pai
malformados/null nao sao reparados. O gerador nao altera nomes, coordenadas,
zona, fontes, status de publicacao, horarios ou dados verificados.

Cada grupo e escrito com uma condicao de que seus campos continuam ausentes/null.
Se outro processo preencheu um deles, o grupo e ignorado. Os valores e seus
metadados `_demo_data` sao gravados juntos no documento. Os metadados registram
seed, versao, percentual, chave da fonte e cada campo/valor sintetico, sem
substituir evidencias de curadoria. As respostas atuais da API os ignoram.

Precos em texto recebem `(demonstracao)`. **Os booleanos de inclusao e
acessibilidade sao ficticios, inclusive quando associados a um local real**;
o banco e o aviso no terminal identificam o ambiente de demonstracao. A API
e o frontend nao receberam tratamento especial para dados sinteticos.

Reexecutar com os mesmos dados/configuracao nao muda documentos nem duplica
metadados. A garantia entre computadores pressupoe os mesmos dados originais.
Novas importacoes podem repor valores desconhecidos, que serao complementados
de novo deterministicamente. Trocar a seed nao sobrescreve valores ja
preenchidos; para comparar outra geracao, prepare um banco demo novo a partir
da coleta original. Nao ha limpeza/reset automatico.

## Limites atuais

As regras atendem os campos consumidos pela aplicacao atual. Regras detalhadas
de porte/area para pets, infraestrutura infantil e criterios de inclusao
precisam ser adicionadas quando esses contratos forem implementados. O gerador
nao transforma esses requisitos em funcionalidades prontas.

O resumo informa locais lidos, grupos/campos planejados, grupos aplicados e
grupos ignorados por concorrencia. Uma falha durante a escrita pode deixar
grupos ja aplicados; a proxima execucao retoma sem substituir valores existentes.
