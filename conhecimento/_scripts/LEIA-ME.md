# Scripts de medicao da base de conhecimento (rodar na ordem 1 -> 7)

- `1_coletar.py` — Lista completa de processos (3 ambientes) e de pessoas (so as 2 origens). Somente leitura.
- `2_correlacionar.py` — Pareia origem -> rrodrigues: referencia escrita + CNJ + conteudo. Offline.
- `3_transformacoes.py` — Mede campo a campo o que mudou nos pares. Offline.
- `4_perfis.py` — Perfil quantitativo das origens e das contrapartes. Offline.
- `5_lexico.py` — Lexico e padroes de redacao das observacoes. Offline.
- `6_detalhe_pares.py` — Itens, anexos, fichas e pessoas dos pares. Somente leitura.
- `7_analise_detalhe.py` — Agrega o detalhe dos pares (uso: python 7_analise_detalhe.py seeaconce|sintracondce).

Os resultados brutos ficam em `data/kb_cache/` (ignorado pelo git: tem dado de cliente). A base em si (`conhecimento/*.md`) so leva agregados.
