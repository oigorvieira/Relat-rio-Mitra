#!/usr/bin/env python3
"""Atualiza os dados do relatório da Academia Mitra direto da API da Meta.

Uso:
  python3 scripts/atualizar.py teste    -> só compara e mostra um relatório (não grava)
  python3 scripts/atualizar.py gravar   -> valida e grava dados/*.json

O token vem da variável de ambiente indicada em scripts/config.json (META_TOKEN_MITRA).
Nunca imprime o token.
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = json.load(open(os.path.join(RAIZ, "scripts", "config.json"), encoding="utf-8"))
TOKEN = os.environ.get(CFG["token_env"], "").strip()
API = "https://graph.facebook.com/" + CFG["versao_api"]
BRT = timezone(timedelta(hours=-3))
MODO = sys.argv[1] if len(sys.argv) > 1 else "teste"
AVISOS = []


def log(*a):
    print(*a, flush=True)


def limpa(txt):
    return str(txt).replace(TOKEN, "***") if TOKEN else str(txt)


def get(caminho, params=None, max_paginas=20):
    """GET na Graph API com paginação limitada. Devolve a lista de 'data' (ou o objeto)."""
    p = dict(params or {})
    p["access_token"] = TOKEN
    url = API + "/" + caminho.lstrip("/") + "?" + urllib.parse.urlencode(p)
    saida, vistos = [], set()
    paginas = 0
    while url and paginas < max_paginas and url not in vistos:
        vistos.add(url)
        paginas += 1
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                j = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            corpo = e.read().decode("utf-8", "replace")
            raise RuntimeError("HTTP %s em %s: %s" % (e.code, caminho, limpa(corpo)[:600]))
        except (urllib.error.URLError, TimeoutError) as e:
            raise RuntimeError("Falha de rede em %s: %s" % (caminho, limpa(e)))
        if "data" not in j:
            return j
        saida.extend(j["data"])
        url = j.get("paging", {}).get("next")
    log("  [%s] %d páginas, %d itens" % (caminho.split("?")[0][-40:], paginas, len(saida)))
    return saida


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def acao(lista, tipos):
    """Soma o valor das ações cujo action_type está em 'tipos' (usa o primeiro tipo que existir)."""
    por_tipo = {a["action_type"]: num(a.get("value")) for a in (lista or [])}
    for t in tipos:
        if t in por_tipo:
            return por_tipo[t]
    return 0.0


def resultados_api(linha):
    """Lê o campo 'results' da API, quando existe. Devolve None se não vier."""
    r = linha.get("results")
    if not r:
        return None
    try:
        return num(r[0]["values"][0]["value"])
    except (KeyError, IndexError, TypeError):
        return None


def eh_posts(nome):
    n = nome or ""
    return n.startswith("Post do Instagram") or "[ENG]" in n or n.startswith("Post impulsionado")


def eh_eng(nome):
    return "[ENG]" in (nome or "")


def nome_post(nome):
    for chave, bonito in CFG["nomes_posts_impulsionados"].items():
        if chave.lower() in (nome or "").lower():
            return bonito
    t = (nome or "").split(":", 1)[-1].strip()
    return "Post impulsionado: " + t[:40].strip()


def campos_insights(com_results):
    base = ["campaign_name", "ad_name", "objective", "spend", "impressions", "reach",
            "clicks", "inline_link_clicks", "actions"]
    if com_results:
        base.append("results")
    return ",".join(base)


def insights(conta, nivel, desde, ate, diario):
    params = {"level": nivel, "time_range": json.dumps({"since": desde, "until": ate}),
              "limit": 500, "filtering": json.dumps(
                  [{"field": "spend", "operator": "GREATER_THAN", "value": 0}])}
    if diario:
        params["time_increment"] = 1
    try:
        params["fields"] = campos_insights(True)
        return get("act_%s/insights" % conta, params)
    except RuntimeError as e:
        if "results" in str(e):
            params["fields"] = campos_insights(False)
            return get("act_%s/insights" % conta, params)
        raise


def montar_linha_diaria(u, r):
    camp = r.get("campaign_name", "")
    posts = eh_posts(camp)
    res = 0.0
    if not eh_eng(camp):
        v = resultados_api(r)
        res = v if v is not None else acao(r.get("actions"), CFG["acoes_visitas"])
    nome = nome_post(camp) if camp.startswith("Post do Instagram") else camp
    return {
        "data": r["date_start"], "unidade": u, "grupo": "posts" if posts else "principal",
        "campanha": nome, "gasto": round(num(r.get("spend")), 2),
        "impressoes": int(num(r.get("impressions"))),
        "cliques_link": int(num(r.get("inline_link_clicks"))),
        "cliques": int(num(r.get("clicks"))),
        "resultados": int(res),
        "mensagens": int(acao(r.get("actions"), [CFG["acao_mensagens"]])),
    }


def montar_linha_anuncio(u, janela, r):
    camp = r.get("campaign_name", "")
    ad = r.get("ad_name", "")
    for pref in ("AD - ", "AD "):
        if ad.startswith(pref):
            ad = ad[len(pref):]
            break
    eng = eh_eng(camp)
    posts = eh_posts(camp)
    if camp.startswith("Post do Instagram"):
        ad = nome_post(camp)
        camp_saida = "Posts impulsionados"
    else:
        camp_saida = camp
    if eng:
        ad = ad + " (engajamento)"
        v = resultados_api(r)
        res = v if v is not None else acao(r.get("actions"), CFG["acoes_interacoes"])
    else:
        v = resultados_api(r)
        res = v if v is not None else acao(r.get("actions"), CFG["acoes_visitas"])
    return {
        "unidade": u, "janela": janela, "grupo": "posts" if posts else "principal",
        "campanha": camp_saida, "anuncio": ad, "gasto": round(num(r.get("spend")), 2),
        "impressoes": int(num(r.get("impressions"))), "alcance": int(num(r.get("reach"))),
        "cliques_link": int(num(r.get("inline_link_clicks"))), "resultados": int(res),
        "mensagens": int(acao(r.get("actions"), [CFG["acao_mensagens"]])),
        "tipo": "interacoes" if eng else "visitas",
    }


def ler(nome, padrao):
    try:
        return json.load(open(os.path.join(RAIZ, "dados", nome), encoding="utf-8"))
    except FileNotFoundError:
        return padrao


def gravar(nome, obj):
    caminho = os.path.join(RAIZ, "dados", nome)
    with open(caminho, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")


def chave_ord(x):
    return (x["data"], x["unidade"], x["campanha"])


# ---------------------------------------------------------------- Meta Ads
def coletar_anuncios(hoje):
    ontem = hoje - timedelta(days=1)
    padrao = ontem - timedelta(days=3 if MODO == "gravar" else 20)
    # recupera dias perdidos: começa 3 dias antes do último dia já gravado (a Meta ajusta números)
    try:
        ultima_gravada = date.fromisoformat(ler("atualizacao.json", [{}])[0].get("ultima_data", ""))
        inicio = min(padrao, ultima_gravada - timedelta(days=3))
    except (ValueError, IndexError, TypeError):
        inicio = padrao
    inicio = max(inicio, ontem - timedelta(days=60))
    desde_diario = inicio.isoformat()
    novas_diarias, novas_anuncios, janelas = [], [], set()
    meses, m = [], inicio.replace(day=1)
    while m <= ontem.replace(day=1):
        meses.append(m)
        m = (m + timedelta(days=32)).replace(day=1)
    tipos_vistos = defaultdict(float)
    primeira = None
    for u in CFG["unidades"]:
        for r in insights(u["conta_anuncio"], "campaign", desde_diario, ontem.isoformat(), True):
            primeira = primeira or r
            for a in r.get("actions") or []:
                tipos_vistos[a["action_type"]] += num(a.get("value"))
            linha = montar_linha_diaria(u["unidade"], r)
            if linha["gasto"] > 0 or linha["mensagens"] > 0:
                novas_diarias.append(linha)
        for m in meses:
            ini = m.isoformat()
            fim = ontem.isoformat() if m.month == ontem.month else \
                ((m.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).isoformat()
            janela = m.strftime("%Y-%m")
            janelas.add((u["unidade"], janela))
            for r in insights(u["conta_anuncio"], "ad", ini, fim, False):
                novas_anuncios.append(montar_linha_anuncio(u["unidade"], janela, r))
    return novas_diarias, novas_anuncios, janelas, desde_diario, ontem, tipos_vistos, primeira


def validar(diario, anuncios, janelas, ultima):
    erros = []
    for (u, janela) in sorted(janelas):
        dd = [x for x in diario if x["unidade"] == u and x["data"][:7] == janela and x["data"] <= ultima]
        aa = [x for x in anuncios if x["unidade"] == u and x["janela"] == janela]
        g1, g2 = sum(x["gasto"] for x in dd), sum(x["gasto"] for x in aa)
        if abs(g1 - g2) > 0.10:
            erros.append("%s %s: gasto diário %.2f x anúncios %.2f" % (u, janela, g1, g2))
        r1 = sum(x["resultados"] for x in dd if x["grupo"] == "principal")
        r2 = sum(x["resultados"] for x in aa if x["grupo"] == "principal" and x["tipo"] == "visitas")
        if r1 != r2:
            erros.append("%s %s: visitas diário %d x anúncios %d" % (u, janela, r1, r2))
    return erros


def comparar_existente(novas, antigo):
    """Modo teste: compara linhas novas com as que já estão no repositório."""
    ant = {(x["data"], x["unidade"], x["campanha"]): x for x in antigo}
    iguais = difer = faltam = 0
    exemplos = []
    for n in novas:
        k = (n["data"], n["unidade"], n["campanha"])
        o = ant.get(k)
        if not o:
            faltam += 1
            continue
        campos = ["gasto", "impressoes", "cliques_link", "cliques", "resultados", "mensagens"]
        dif = {c: (o[c], n[c]) for c in campos if abs(num(o[c]) - num(n[c])) > (0.05 if c == "gasto" else 0)}
        if dif:
            difer += 1
            if len(exemplos) < 12:
                exemplos.append((k, dif))
        else:
            iguais += 1
    return iguais, difer, faltam, exemplos


# --------------------------------------------------------------- Instagram
def coletar_instagram(agora):
    antigo = ler("instagram.json", {})
    saida = {"atualizado_em": agora.strftime("%Y-%m-%d %H:%M"), "perfis": {}}
    for u in CFG["unidades"]:
        ig = u["instagram_id"]
        velho = antigo.get("perfis", {}).get(u["unidade"], {})
        reg = {"perfil": u["perfil"], "unidade": u["unidade"]}
        try:
            conta = get(ig, {"fields": "username,followers_count,follows_count,media_count"})
            reg["seguidores"] = conta.get("followers_count")
            reg["seguindo"] = conta.get("follows_count")
            reg["publicacoes_total"] = conta.get("media_count")
        except RuntimeError as e:
            AVISOS.append("Instagram %s (conta): %s" % (u["unidade"], limpa(e)[:300]))
            reg.update({k: velho.get(k) for k in ("seguidores", "seguindo", "publicacoes_total")})
        hist = list(velho.get("historico_seguidores", []))
        hoje_s = agora.strftime("%Y-%m-%d")
        if reg.get("seguidores") is not None:
            hist = [h for h in hist if h["data"] != hoje_s]
            hist.append({"data": hoje_s, "seguidores": reg["seguidores"]})
        reg["historico_seguidores"] = sorted(hist, key=lambda h: h["data"])[-400:]
        demo = coletar_demografia(ig, u["unidade"])
        reg["demografia"] = demo if demo else velho.get("demografia")
        # publicações
        posts_antigos = {p["id"]: p for p in velho.get("posts", [])}
        try:
            midias = get(ig + "/media", {"limit": 50, "fields":
                         "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count"},
                         max_paginas=1)
        except RuntimeError as e:
            AVISOS.append("Instagram %s (publicações): %s" % (u["unidade"], limpa(e)[:300]))
            midias = []
        posts = []
        for m in midias[:50]:
            p = {"id": m["id"], "data": (m.get("timestamp") or "")[:10],
                 "formato": {"IMAGE": "foto", "VIDEO": "vídeo", "CAROUSEL_ALBUM": "carrossel"}.get(
                     m.get("media_type"), m.get("media_type")),
                 "origem": m.get("media_product_type"),
                 "curtidas": m.get("like_count", 0), "comentarios": m.get("comments_count", 0),
                 "legenda": (m.get("caption") or "")[:500], "link": m.get("permalink")}
            try:
                ins = get(m["id"] + "/insights", {"metric": "reach,saved,shares,views"})
                for i in ins:
                    p[{"reach": "alcance", "saved": "salvamentos", "shares": "compartilhamentos",
                       "views": "visualizacoes"}[i["name"]]] = i["values"][0]["value"]
            except RuntimeError:
                old = posts_antigos.get(m["id"], {})
                for k in ("alcance", "salvamentos", "compartilhamentos", "visualizacoes"):
                    if k in old:
                        p[k] = old[k]
            posts.append(p)
        if not posts:
            posts = velho.get("posts", [])
        reg["posts"] = posts
        saida["perfis"][u["unidade"]] = reg
    return saida


def coletar_demografia(ig, unidade):
    """Idade e gênero dos seguidores (Instagram exige 100+ seguidores). Devolve dict ou None."""
    try:
        r = get(ig + "/insights", {"metric": "follower_demographics", "period": "lifetime",
                                    "metric_type": "total_value", "breakdown": "age,gender"})
        res = r[0]["total_value"]["breakdowns"][0]["results"]
    except (RuntimeError, KeyError, IndexError, TypeError) as e:
        AVISOS.append("Instagram %s (idade e gênero): %s" % (unidade, limpa(e)[:300]))
        return None
    faixas = {}
    for x in res:
        dv = x.get("dimension_values", [])
        if len(dv) != 2:
            continue
        idade, gen = dv
        f = faixas.setdefault(idade, {"faixa": idade, "F": 0, "M": 0, "U": 0})
        f[gen if gen in ("F", "M") else "U"] += x.get("value", 0)
    lista = sorted(faixas.values(), key=lambda f: int("".join(c for c in f["faixa"].split("-")[0] if c.isdigit()) or 0))
    return {"faixas": lista} if lista else None


# -------------------------------------------------------------------- main
def main():
    if not TOKEN:
        log("ERRO: variável %s vazia. Confira o segredo no GitHub." % CFG["token_env"])
        sys.exit(1)
    agora = datetime.now(BRT)
    hoje = agora.date()
    log("Modo: %s | data (Brasília): %s" % (MODO, hoje))

    log("Buscando anúncios...")
    nd, na, janelas, desde, ontem, tipos, primeira = coletar_anuncios(hoje)
    log("Linhas diárias novas: %d | linhas por anúncio: %d" % (len(nd), len(na)))

    diario = ler("diario.json", [])
    if MODO == "teste":
        i, d, f, ex = comparar_existente(nd, diario)
        log("\nComparação com o que já está no repositório (%s a %s):" % (desde, ontem))
        log("  iguais: %d | diferentes: %d | só na API: %d" % (i, d, f))
        for k, dif in ex:
            log("  DIF", k, dif)
        log("\nTipos de ação vistos (somados no período) — usado para calibrar:")
        for t, v in sorted(tipos.items(), key=lambda x: -x[1])[:25]:
            log("  %-55s %10.0f" % (t, v))
        if primeira:
            log("\nExemplo de linha bruta (sem dados sensíveis):")
            log(" ", json.dumps({k: primeira.get(k) for k in
                                 ("campaign_name", "objective", "spend", "results")}, ensure_ascii=False))
    # junta
    datas_novas = {(date.fromisoformat(desde) + timedelta(days=i)).isoformat()
                   for i in range((ontem - date.fromisoformat(desde)).days + 1)}
    diario2 = [x for x in diario if x["data"] not in datas_novas] + nd
    diario2.sort(key=chave_ord)
    anuncios = ler("anuncios.json", [])
    anuncios2 = [x for x in anuncios if (x["unidade"], x["janela"]) not in janelas] + na
    ultima = ontem.isoformat()
    erros = validar(diario2, anuncios2, janelas, ultima)
    if erros:
        log("\nVALIDAÇÃO FALHOU:")
        for e in erros:
            log("  -", e)
    else:
        log("\nValidação: gasto e visitas batem entre diario.json e anuncios.json.")

    log("Buscando Instagram...")
    ig = coletar_instagram(agora)
    for u, p in ig["perfis"].items():
        log("Instagram %s: seguidores=%s publicações lidas=%d | idade/gênero: %s" % (
            u, p.get("seguidores"), len(p["posts"]), "ok" if p.get("demografia") else "indisponível"))
    for a in AVISOS:
        log("AVISO:", a)

    if MODO != "gravar":
        log("\nModo teste: nada foi gravado.")
        return
    if erros:
        log("\nNada foi gravado por causa da divergência acima.")
        sys.exit(1)
    gravar("diario.json", diario2)
    gravar("anuncios.json", anuncios2)
    gravar("atualizacao.json", [{"ultima_data": ultima, "primeira_data": CFG["primeira_data"],
                                  "gerado_em": agora.strftime("%Y-%m-%d %H:%M")}])
    gravar("instagram.json", ig)
    log("\nGravado. Última data: %s" % ultima)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        log("ERRO:", limpa(e))
        sys.exit(1)
