"""Reconciliacao de vocabulario ORIGEM -> DESTINO.

Os campos por NOME (Situacao, Tipo_Acao, Unidade, Comarca, Vara, Tribunal,
Local_Fisico, Etapa, Qualificacao, Colaborador, Categoria) entram no import por
texto. Se o nome nao casar com o cadastro do tenant-destino, o NEXTT CRIA um termo
novo (visto nos 'avisos' do ValidarProcessoExcel: "Os seguintes dados serao
adicionados: ..."). Aqui traduzimos termo-origem -> termo-canonico-destino e
acumulamos os termos que cairiam como NOVOS, para revisao humana antes do commit.
"""
from __future__ import annotations

import json
from pathlib import Path

import config
import decisoes

_MAP_PATH = Path(__file__).resolve().parent.parent / "config" / "vocabulario_map.json"


def _norm(s: str | None) -> str:
    return (s or "").strip().upper()


def _coerce(v) -> str | None:
    """Coage um termo a string. NEXTT as vezes manda {id, descricao} em vez de texto;
    sem isso, reconciliar(.strip()) num dict lancaria AttributeError e abortaria o
    processo inteiro (degraded > failure, ETD P3)."""
    if v is None or isinstance(v, str):
        return v
    if isinstance(v, dict):
        return v.get("descricao") or v.get("text") or v.get("nome") or v.get("razaoSocial") or ""
    return str(v)


class Vocabulario:
    def __init__(self, path: Path = _MAP_PATH, destino: str | None = None):
        self.path = path
        self.destino = destino or config.DESTINO
        # O VOCABULARIO PADRAO e' o do rrodrigues, para TODOS os ambientes (decisao do Felipe,
        # 2026-11-12). Duas camadas:
        #   1) origem -> PADRAO: mapa curado + decisoes do ledger padrao + atalhos do mapper.
        #      Vale para qualquer destino: leva qualquer origem ao vocabulario padrao.
        #   2) padrao -> termo PROPRIO do destino: so quando o destino nao e' o padrao e a pessoa
        #      decidiu usar, ali, um termo que ele ja tem (ledger decisoes_vocabulario__<destino>).
        # 'nativo' = o destino E' o padrao (nao tem camada 2).
        self.nativo = config.destino_nativo(destino)
        self._carregar()

    def _carregar(self) -> None:
        with open(self.path, encoding="utf-8") as f:
            self._map = json.load(f)
        # decisoes humanas (ledger padrao) sobrepoem a base curada
        self._decisoes = decisoes.como_mapa()  # {dimensao: {termo: destino|''}}
        # camada 2: chave = o termo JA no vocabulario padrao (o que a linha mostra)
        self._decisoes_destino = {} if self.nativo else decisoes.como_mapa(self.destino)

    def reconciliar(self, dimensao: str, termo_origem: str | None) -> str | None:
        """Traduz um termo da origem para o vocabulario PADRAO e, se o destino tiver regra
        propria para ele, para o termo que o destino usa (camada 2)."""
        t = self._para_padrao(dimensao, termo_origem)
        if self.nativo or not t:
            return t
        alvo = _norm(t)
        for k, v in self._decisoes_destino.get(dimensao, {}).items():
            if _norm(k) == alvo:
                return v
        return t

    def _para_padrao(self, dimensao: str, termo_origem: str | None) -> str | None:
        """Camada 1. Ordem: (1) DECISAO humana (ledger), (2) base curada (vocabulario_map.json),
        (3) sem match -> devolve o termo da origem inalterado (sera auto-cadastrado
        no destino; e o que os 'avisos' sinalizam). Match case-insensitive.
        """
        termo_origem = _coerce(termo_origem)
        if not termo_origem:
            return termo_origem
        alvo = _norm(termo_origem)
        # 1) decisao humana vence
        for k, v in self._decisoes.get(dimensao, {}).items():
            if _norm(k) == alvo:
                return v
        # 2) base curada
        for k, v in self._map.get(dimensao, {}).items():
            if k.startswith("_"):
                continue
            if _norm(k) == alvo:
                return v
        return termo_origem

    def reload(self) -> None:
        self._carregar()


def avisos_para_novos_termos(avisos: list[dict]) -> list[dict]:
    """Extrai dos 'avisos' do ValidarProcessoExcel os termos que serao CRIADOS.

    Cada aviso tem {linha, coluna, aviso:"Os seguintes dados serao adicionados: X, Y"}.
    Retorna [{coluna, termos:[...]}] para exibir/confirmar antes do commit.
    """
    out = []
    marcador = "adicionados:"
    for a in avisos or []:
        texto = a.get("aviso", "")
        idx = texto.lower().find(marcador)
        if idx >= 0:
            valores = texto[idx + len(marcador):].strip()
            # split por virgula e ambiguo (Vara/Comarca tem virgula no nome);
            # guardamos tambem a frase crua para revisao humana fiel.
            termos = [t.strip() for t in valores.split(",") if t.strip()]
            out.append({"coluna": a.get("coluna"), "termos": termos, "texto": valores})
    return out
