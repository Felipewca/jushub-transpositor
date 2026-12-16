"""Cliente da API NEXTT (v2-api.nexttjuridico.com.br).

Contrato reverse-engineered dos HARs (ver README / SPEC). Duas faces:
  - LEITURA  (tenant-origem): Datatable, Processo/Item, ProcessoAnexoNew, Select2.
  - IMPORT    (tenant-destino): Anexo (upload), Validar*Excel, Dados*Excel.

Auth = Bearer JWT no header Authorization. O token e injetado por tenant
(ver config.token). O slug do tenant e segmento de path em quase todo endpoint.

Nada aqui faz commit automatico: o commit (Dados*Excel) so e chamado quando
o caller pede explicitamente (gate humano, CLAUDE.md 0.1/0.6).
"""
from __future__ import annotations

import time
from typing import Any, Iterator

import requests

import celula
import config
import fichas


class NexttError(RuntimeError):
    pass


_TOKEN_CACHE: dict = {}  # tenant_key -> token obtido por login (evita relogin por request)


def _com_status(status: int, erro):
    """O codigo HTTP junto do erro: quem grava precisa distinguir 'recusou' (4xx) de 'nao sei se gravou' (5xx)."""
    erro.status = status
    return erro


class NexttClient:
    def __init__(self, tenant_key: str, token: str | None = None, timeout: int = 60,
                 ajustes: dict | None = None):
        """ajustes (opcional): slug/api_base/spa_origin/usuario/senha digitados na tela de
        Configuracoes ainda NAO gravados. Com ele o cliente fica ISOLADO: nao le nem
        escreve o cache de token, para um teste nao contaminar o ambiente real."""
        self.tenant_key = tenant_key
        self._aj = ajustes
        if ajustes:
            self.slug = ajustes["slug"]
            self.token = token
            self.base = ajustes["api_base"]
            self.origin = ajustes["spa_origin"]
        else:
            self.slug = config.slug(tenant_key)
            self.token = token or config.token(tenant_key)
            self.base = config.api_base(tenant_key)       # host por tenant (v2-api vs api)
            self.origin = config.spa_origin(tenant_key)
        self.timeout = timeout
        self.s = requests.Session()
        self.s.headers.update({
            "Origin": self.origin,
            "Referer": self.origin + "/",
            "Accept": "application/json, text/plain, */*",
        })
        if not self.token and not ajustes:
            self.token = _TOKEN_CACHE.get(tenant_key)  # reusa token de login anterior
        if self.token:
            self.s.headers["Authorization"] = f"Bearer {self.token}"
        self._fichas_campos_cache: dict = {}  # idForm -> [campos] (catalogo, reaproveitado)
        self.motivo_login: str | None = None  # por que o ultimo login falhou (resposta do servidor)

    # ---- infra ----------------------------------------------------------
    def _url(self, path: str) -> str:
        return f"{self.base}{path}"

    def _req(self, method: str, path: str, **kw) -> Any:
        kw.setdefault("timeout", self.timeout)
        r = self.s.request(method, self._url(path), **kw)
        if r.status_code in (401, 403):
            raise _com_status(r.status_code, NexttError(
                f"{r.status_code} em {path} - token do tenant '{self.tenant_key}' "
                f"ausente/expirado. Renove NEXTT_TOKEN_{self.tenant_key.upper()}."
            ))
        try:
            data = r.json()
        except ValueError:
            raise _com_status(r.status_code, NexttError(f"{method} {path} -> {r.status_code}, resposta nao-JSON"))
        if r.status_code >= 400:
            # 400/404/422/500 com corpo JSON NAO sao sucesso (ex.: commit
            # 'No database selected'). Levanta para nao virar falso-positivo.
            msg = data.get("message") if isinstance(data, dict) else None
            raise _com_status(r.status_code, NexttError(f"{method} {path} -> {r.status_code}: {msg or data}"))
        return data

    # ---- AUTH -----------------------------------------------------------
    def _set_token(self, tok: str) -> None:
        self.token = tok
        self.s.headers["Authorization"] = f"Bearer {tok}"

    def ensure_auth(self) -> str | None:
        """Garante um token: usa o existente, senao tenta login por usuario/senha."""
        if not self.token:
            self.login()
        return self.token

    def login(self, force: bool = False) -> str | None:
        """Obtem token via usuario+senha (config.LOGIN + .env).

        PENDENTE DE HAR da tela de login: enquanto login.habilitado=false (ou endpoint
        REPLACE), e NO-OP e o sistema usa NEXTT_TOKEN_* direto. UNICO ponto de plug em
        config/tenants.json (bloco 'login'). Credenciais vem do .env (NEXTT_USER_*/PASS_*).
        """
        cfg = config.LOGIN
        if not cfg.get("habilitado") or "REPLACE" in str(cfg.get("endpoint", "REPLACE")):
            return None
        if not force and self.token:
            return self.token
        cached = None if self._aj else _TOKEN_CACHE.get(self.tenant_key)
        if not force and cached:
            self._set_token(cached)
            return cached
        if self._aj:
            usuario, senha = self._aj.get("usuario"), self._aj.get("senha")
        else:
            usuario, senha = config.user(self.tenant_key), config.password(self.tenant_key)
        if not (usuario and senha):
            return None
        campos = cfg.get("campos") or {"usuario": "email", "senha": "password"}
        body = {campos.get("usuario", "email"): usuario, campos.get("senha", "password"): senha}
        # campos extras estaticos (escritorio/basePath/url), templated com o tenant
        ctx = {"slug": self.slug, "spa_origin": self.origin, "api_base": self.base}
        for k, v in (cfg.get("body_extra") or {}).items():
            body[k] = v.format(**ctx) if isinstance(v, str) else v
        url = self.base + cfg["endpoint"].format(tenant=self.slug)
        try:
            r = self.s.post(url, json=body, timeout=self.timeout)
        except requests.RequestException as e:
            self.motivo_login = f"sem conexao com {self.base} ({type(e).__name__})"
            return None
        if r.status_code >= 400:
            # Guarda o que o servidor disse (ex.: "Ambiente inativo!"): e' diferente de
            # senha errada e a tela precisa distinguir, senao o usuario caca o problema errado.
            # text/plain sem charset: o requests chuta ISO-8859-1 e "Usuário" vira "Usu�rio"
            corpo = r.content.decode("utf-8", errors="replace").strip().strip('"')[:200]
            self.motivo_login = f"{r.status_code}: {corpo}" if corpo else f"{r.status_code}"
            return None
        self.motivo_login = None
        tok = self._extrair_token(r, cfg.get("token_em", ""))
        if tok:
            if not self._aj:
                _TOKEN_CACHE[self.tenant_key] = tok
            self._set_token(tok)
        return tok

    @staticmethod
    def _extrair_token(r, token_em: str):
        """token_em vazio = corpo text/plain inteiro e o token (JWT cru). Senao navega no JSON."""
        if not token_em:
            return (r.text or "").strip().strip('"') or None
        try:
            data = r.json()
        except ValueError:
            return (r.text or "").strip().strip('"') or None
        tok = data
        for p in str(token_em).split("."):
            tok = tok.get(p) if isinstance(tok, dict) else None
        return tok

    def valida_login(self) -> bool:
        """GET /api/Auth/ValidaLogin/{tenant} -> bool. Ping de sessao (auto-login se preciso)."""
        self.ensure_auth()
        try:
            return self._req("GET", f"/api/Auth/ValidaLogin/{self.slug}") is True
        except NexttError:
            return False

    def dados_login(self) -> dict:
        """GET /api/Auth/GetDadosLogin/{tenant} (publico) - sanity check do tenant."""
        return self._req("GET", f"/api/Auth/GetDadosLogin/{self.slug}")

    # ---- LEITURA (origem) ----------------------------------------------
    def listar_processos(self, start: int = 0, length: int = 100,
                         order_desc: bool = True, finalizados: bool = False,
                         extra_filtros: dict | None = None) -> dict:
        """POST /api/Processo/{tenant}/Datatable - lista paginada (DataTables).

        Retorna {recordsTotal, recordsFiltered, data:[...]}. Ordena por id (coluna 0).
        """
        cols = ["id", "numero", "unidade", "descricaoUltimoAndamento", "tipoAcao",
                "localFisico", "situacao", "colaborador", "etapaAtual",
                "dataPrazoEntrega", "cliente", "advogado", "parteAdversa"]
        body: dict = {
            "draw": 1, "start": start, "length": length,
            "order": [{"column": 0, "dir": "desc" if order_desc else "asc"}],
            "search": {"value": "", "regex": False},
            "columns": [{"data": c, "name": "", "orderable": True, "searchable": True,
                         "search": {"value": "", "regex": False}} for c in cols],
            # filtros custom NEXTT (vazio = sem filtro)
            "idEtapaProcessual": [], "idUsuarioEtapa": [], "statusEtapa": "filtro-todas",
            "dataAberturaInicio": None, "dataAberturaFim": None,
            "dataEncerramentoInicio": None, "dataEncerramentoFim": None,
            "dataPrescricaoInicio": None, "dataPrescricaoFim": None,
            "id": [], "idAdvogado": [], "idAdvogadoParteAdversa": [], "idCliente": [],
            "idColaborador": [], "idComarca": [], "idEquipe": [], "idEtiqueta": [],
            "idGrupoPessoa": [], "idLocalFisico": [], "idParteAdversa": [],
            "idProcessoStatusJulgamento": [], "idProcessoTipoAcaoCategoria": [],
            "idSistemaJudicialEletronico": [], "idSituacao": [], "idTipoAcao": [],
            "idTribunal": [], "idUnidade": [], "idVara": [],
            "processoFinalizado": finalizados, "crm": False, "sigiloso": "TODOS",
            "statusAndamento": "todos", "statusFinanceiro": "TODOS",
        }
        if extra_filtros:
            body.update(extra_filtros)
        return self._req("POST", f"/api/Processo/{self.slug}/Datatable", json=body)

    def iter_processos(self, limite: int | None = None, page: int = 200,
                       finalizados: bool = False) -> Iterator[dict]:
        """Itera os processos do acervo (id desc). limite=None varre tudo."""
        start = 0
        emitidos = 0
        while True:
            resp = self.listar_processos(start=start, length=page, finalizados=finalizados)
            data = resp.get("data", [])
            n = len(data)
            if n == 0:
                break
            for row in data:
                yield row
                emitidos += 1
                if limite and emitidos >= limite:
                    return
            # avanca pelo REALMENTE lido (servidor pode capar 'length' < page)
            start += n
            total = resp.get("recordsFiltered") or resp.get("recordsTotal") or 0
            if total and start >= total:
                break
            time.sleep(0.15)  # cortesia (rate-limit)

    # idTipoPessoa: 1=Cliente, 2=Parte Adversa, 4=Advogado (descoberto nos HARs)
    TIPO_PESSOA = {"clientes": 1, "partes_adversas": 2, "advogados": 4}

    def listar_pessoas(self, id_tipo_pessoa: int, start: int = 0, length: int = 100) -> dict:
        """POST /api/Pessoa/Datatable (tenant em 'escritorio', NAO no path).

        idTipoPessoa filtra: 1=clientes, 2=partes adversas. Retorna {recordsTotal,
        recordsFiltered, data:[{id, razaoSocial, documento, ...}]}.
        """
        cols = ["id", "razaoSocial", "descricaoUnidade", "nomeCidade", "documento",
                "tipoPessoa", "cargoColaborador", "dataNascimento", "dataCadastro", "id"]
        body = {
            "draw": 1, "order": [{"column": 0, "dir": "desc"}], "start": start,
            "length": str(length), "search": {"value": "", "regex": False},
            "escritorio": self.slug, "idUnidade": 0, "idSetor": 0, "idUf": 0, "idCidade": 0,
            "tipoPessoa": "TODOS", "sexo": "TODOS", "estadoCivil": "TODOS",
            "vinculoProcesso": "TODOS", "idAdvogado": "0", "idColaborador": "0",
            "idTipoPessoa": id_tipo_pessoa, "idCargoColaborador": None,
            "dataCadastroInicio": None, "dataCadastroFim": None,
            "resultadosPorPagina": str(length), "pesquisa": "", "idEtiqueta": 0,
            "idadeInicio": None, "idadeFim": None,
            "columns": [{"data": c, "name": "", "searchable": True, "orderable": True,
                         "search": {"value": "", "regex": False}} for c in cols],
        }
        return self._req("POST", "/api/Pessoa/Datatable", json=body)

    def iter_pessoas(self, id_tipo_pessoa: int, limite: int | None = None,
                     page: int = 200) -> Iterator[dict]:
        """Itera as pessoas de um tipo (id desc). limite=None varre tudo."""
        start, emit = 0, 0
        while True:
            resp = self.listar_pessoas(id_tipo_pessoa, start=start, length=page)
            data = resp.get("data", [])
            n = len(data)
            if n == 0:
                break
            for row in data:
                yield row
                emit += 1
                if limite and emit >= limite:
                    return
            start += n
            total = resp.get("recordsFiltered") or resp.get("recordsTotal") or 0
            if total and start >= total:
                break
            time.sleep(0.15)

    def processo_item(self, proc_id: int) -> dict:
        """GET /api/Processo/Item/{tenant}/{id} -> object (detalhe completo)."""
        resp = self._req("GET", f"/api/Processo/Item/{self.slug}/{proc_id}")
        return resp.get("object", resp)

    def processo_anexos(self, proc_id: int) -> list[dict]:
        """GET /api/ProcessoAnexoNew/{tenant}/{id} -> [{anexo:{...}}]. Achata para [anexo]."""
        resp = self._req("GET", f"/api/ProcessoAnexoNew/{self.slug}/{proc_id}")
        out = []
        for w in resp if isinstance(resp, list) else []:
            a = w.get("anexo") if isinstance(w, dict) else None
            if a and not a.get("deletado"):
                out.append(a)
        return out

    def pessoa_item(self, id_pessoa: int) -> dict | None:
        """GET /api/Pessoa/Item/{tenant}/{idPessoa} -> modelo Pessoa completo.

        INFERIDO por simetria (nao capturado no HAR): o detalhe do processo so traz
        a projecao fina do cliente; os dados completos (cpf, endereco, etc.) vem daqui.
        Se o endpoint divergir, ajustar aqui (ponto de plugar).
        """
        try:
            resp = self._req("GET", f"/api/Pessoa/Item/{self.slug}/{id_pessoa}")
            return resp.get("object", resp)
        except NexttError:
            return None

    # -- Formulario Personalizado (fichas): catalogo --
    def formularios_catalogo(self) -> list[dict]:
        """GET FormularioPersonalizado/{t}/select2 -> [{id,text}] (exclui 'Selecione')."""
        resp = self._req("GET", f"/api/FormularioPersonalizado/{self.slug}/select2")
        return [r for r in resp.get("results", []) if r.get("id")]

    def campos_cached(self, id_form: int) -> list[dict]:
        """Definicoes de campo de um formulario (memoizado por tenant). Tolerante a falha."""
        if id_form in self._fichas_campos_cache:
            return self._fichas_campos_cache[id_form]
        try:
            resp = self._req(
                "GET", f"/api/FormularioPersonalizadoCampos/PorFormularioPersonalizado/{self.slug}/{id_form}")
            campos = resp.get("object", []) or []
        except NexttError:
            campos = []
        self._fichas_campos_cache[id_form] = campos
        return campos

    # -- Formulario Personalizado (fichas): por processo --
    def formularios_do_processo(self, proc_id: int) -> list[dict]:
        """GET ItensObrigatorioProcesso/{t}/{proc}/0 -> formularios aplicaveis [{id,descricao}]."""
        resp = self._req(
            "GET", f"/api/FormularioPersonalizado/ItensObrigatorioProcesso/{self.slug}/{proc_id}/0")
        return resp.get("object", []) or []

    def valores_ficha_processo(self, proc_id: int, ids_forms: list[int]):
        """POST ProcessoFormularioPersonalizado/ListaFichaPorProcesso/{t}/{proc} -> valores."""
        resp = self._req(
            "POST", f"/api/ProcessoFormularioPersonalizado/ListaFichaPorProcesso/{self.slug}/{proc_id}",
            json={"idsFichasPersonalizadas": ids_forms})
        return resp

    def fichas_cruas(self, proc_id: int) -> list[dict]:
        """Fichas preenchidas do processo, no formato do NEXTT (cada uma com 'valores' = JSON de campos)."""
        raw = self.valores_ficha_processo(proc_id, [])
        if isinstance(raw, dict):
            raw = raw.get("object") or raw.get("data") or raw.get("results") or []
        return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []

    def criar_ficha_processo(self, corpo: dict) -> dict:
        """POST ProcessoFormularioPersonalizado/{tenant} - o que a tela do NEXTT faz ao salvar uma ficha.
        ESCRITA no ambiente. corpo = {idProcesso, idFormularioPersonalizado, valores:'<json dos campos>'}."""
        celula.exigir_gravacao("gravar ficha no NEXTT")
        return self._req("POST", f"/api/ProcessoFormularioPersonalizado/{self.slug}", json=corpo)

    def fichas_personalizadas(self, proc_id: int) -> list[dict]:
        """Campos personalizados preenchidos do processo -> [{grupo,rotulo,valor,tipoCampo,ordem}].

        Modelo NEXTT FormularioPersonalizado (2 camadas): descobre os formularios
        aplicaveis ao processo, busca os valores e junta com as definicoes do catalogo
        (rotulos). Degraded ([]) se desligado ou em erro. Ver fichas.py.
        """
        if not fichas.habilitado():
            return []
        # ItensObrigatorioProcesso lista PENDENCIAS obrigatorias (vem [] quando nao ha)
        # -> NAO serve de porta de entrada. As fichas PREENCHIDAS vem do
        # ListaFichaPorProcesso com idsFichasPersonalizadas=[] (vazio = todas), igual ao SPA.
        try:
            forms = self.formularios_do_processo(proc_id)  # so p/ rotulos do catalogo (opcional)
        except NexttError:
            forms = []
        try:
            raw = self.valores_ficha_processo(proc_id, [])  # [] = todas as fichas preenchidas
        except NexttError:
            return []
        return fichas.montar(raw, forms, self, proc_id)

    # ---- IMPORT (destino) ----------------------------------------------
    def upload_anexo(self, caminho_xlsx: str, nome: str | None = None) -> int:
        """POST /api/Anexo/{tenant}/ (multipart, campo 'File') -> idAnexo (object.id)."""
        celula.exigir_gravacao("enviar planilha de importacao ao NEXTT")
        nome = nome or caminho_xlsx.split("/")[-1].split("\\")[-1]
        ctype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        with open(caminho_xlsx, "rb") as fh:
            resp = self._req("POST", f"/api/Anexo/{self.slug}/",
                             files={"File": (nome, fh, ctype)})
        if not resp.get("success"):
            raise NexttError(f"upload_anexo falhou: {resp.get('message')}")
        return resp["object"]["id"]

    def validar_cliente_excel(self, id_anexo: int) -> dict:
        """POST /api/ImportacaoDados/ValidarClienteExcel/{tenant} {idAnexo} -> data."""
        resp = self._req("POST", f"/api/ImportacaoDados/ValidarClienteExcel/{self.slug}",
                         json={"idAnexo": id_anexo})
        return resp.get("data", resp)

    def validar_processo_excel(self, id_anexo: int) -> dict:
        """POST /api/ImportacaoDados/ValidarProcessoExcel/{tenant} {idAnexo} -> data."""
        resp = self._req("POST", f"/api/ImportacaoDados/ValidarProcessoExcel/{self.slug}",
                         json={"idAnexo": id_anexo})
        return resp.get("data", resp)

    ID_TIPO_PESSOA = {"clientes": 1, "partes_adversas": 2}      # o mesmo idTipoPessoa das listagens

    def commit_cliente_excel(self, id_anexo: int, tipo: str = "clientes") -> dict:
        """POST /api/ImportacaoDados/DadosClienteExcel/{tenant} {idAnexo, idTipoPessoa}. ESCRITA.

        O corpo precisa de `idTipoPessoa` (1 = cliente, 2 = parte adversa): sem ele o NEXTT
        responde 400 "Tipo de pessoa e' obrigatorio" - e NAO e' o Fisica/Juridica da planilha.
        Descoberto em 2026-11-12, na primeira gravacao real (apresentacao): a versao anterior
        mandava so {idAnexo}, inferida por simetria com o endpoint de processos. Gate humano.
        """
        celula.exigir_gravacao("importar pessoas no NEXTT")
        if tipo not in self.ID_TIPO_PESSOA:
            raise NexttError(f"tipo de pessoa desconhecido: {tipo!r}")
        return self._req("POST", f"/api/ImportacaoDados/DadosClienteExcel/{self.slug}",
                         json={"idAnexo": id_anexo, "idTipoPessoa": self.ID_TIPO_PESSOA[tipo]})

    def commit_processo_excel(self, id_anexo: int) -> dict:
        """POST /api/ImportacaoDados/DadosProcessoExcel/{tenant} {idAnexo}. ESCRITA EM PRODUCAO.

        No HAR original retornou 400 'No database selected' (erro de infra no teste).
        Schema de sucesso ainda nao observado - confirmar em rodada limpa. Gate humano.
        """
        celula.exigir_gravacao("importar processos no NEXTT")
        return self._req("POST", f"/api/ImportacaoDados/DadosProcessoExcel/{self.slug}",
                         json={"idAnexo": id_anexo})
