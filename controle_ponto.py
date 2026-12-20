from datetime import date, datetime
from zoneinfo import ZoneInfo
from fpdf import FPDF
import gspread
from google.oauth2.service_account import Credentials
import pandas as pd
import streamlit as st
from streamlit_js_eval import get_geolocation

st.set_page_config(page_title="Controle de Ponto - Equipe", layout="wide")

FUSO_MANAUS = ZoneInfo("America/Manaus")

# ID da planilha de Notas Fiscais (para puxar a lista de clientes/indústrias)
ID_PLANILHA_CLIENTES = "1QNRVz8m7SnhUigFVGUsVz20LaodAUudpdxnEifCAJYU"

# ID da planilha exclusiva para o Ponto
ID_PLANILHA_PONTO = "1MJLQfsi6FCs5e2jwVwuDB6NMHeeUkCkK_HcP8TxSn_g"

COLUNAS_PONTO = [
    "ID Registro",
    "Data",
    "Dia Semana",
    "Funcionário",
    "Tipo Batida",
    "Hora",
    "Indústria / Local",
    "Latitude",
    "Longitude",
    "Link Mapa",
    "Observação",
]

DIAS_SEMANA_PT = {
    0: "Segunda-feira",
    1: "Terça-feira",
    2: "Quarta-feira",
    3: "Quinta-feira",
    4: "Sexta-feira",
    5: "Sábado",
    6: "Domingo",
}

NOMES_MESES = {
    1: "01 - Janeiro",
    2: "02 - Fevereiro",
    3: "03 - Março",
    4: "04 - Abril",
    5: "05 - Maio",
    6: "06 - Junho",
    7: "07 - Julho",
    8: "08 - Agosto",
    9: "09 - Setembro",
    10: "10 - Outubro",
    11: "11 - Novembro",
    12: "12 - Dezembro",
}


# ==========================================
# CONTROLE DE ACESSO (GESTOR E FUNCIONÁRIOS)
# ==========================================
def verificar_login():
    if "ponto_usuario" not in st.session_state:
        st.session_state["ponto_usuario"] = None
    if "ponto_perfil" not in st.session_state:
        st.session_state["ponto_perfil"] = None

    if st.session_state["ponto_usuario"]:
        return True

    st.title("Ponto Eletrônico - Equipe Técnica")

    if "usuarios_ponto" not in st.secrets and "gestores" not in st.secrets:
        st.error(
            "Configure '[gestores]' e '[usuarios_ponto]' nos Secrets do Streamlit."
        )
        st.stop()

    usuarios = dict(st.secrets.get("usuarios_ponto", {}))
    gestores = dict(st.secrets.get("gestores", {}))

    todos_perfis = {}
    for g, s in gestores.items():
        todos_perfis[g] = (s, "Gestor")
    for u, s in usuarios.items():
        if u not in todos_perfis:
            todos_perfis[u] = (s, "Funcionário")

    with st.form("form_login_ponto"):
        nome_sel = st.selectbox("Selecione seu Nome:", list(todos_perfis.keys()))
        senha_dig = st.text_input("Senha:", type="password")
        btn_entrar = st.form_submit_button("Entrar", type="primary")

        if btn_entrar:
            senha_certa, perfil = todos_perfis[nome_sel]
            if senha_dig == str(senha_certa) and senha_dig != "":
                st.session_state["ponto_usuario"] = nome_sel
                st.session_state["ponto_perfil"] = perfil
                st.rerun()
            else:
                st.error("Senha incorreta.")

    return False


if not verificar_login():
    st.stop()


# ==========================================
# CONEXÃO COM GOOGLE SHEETS
# ==========================================
@st.cache_resource
def conectar_gspread():
    escopos = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    credenciais_dict = dict(st.secrets["gcp_service_account"])
    creds = Credentials.from_service_account_info(credenciais_dict, scopes=escopos)
    return gspread.authorize(creds)


@st.cache_resource
def obter_aba_ponto():
    cliente = conectar_gspread()
    planilha = cliente.open_by_key(ID_PLANILHA_PONTO)
    aba = planilha.sheet1
    primeira_linha = aba.row_values(1)
    if not primeira_linha:
        aba.update(values=[COLUNAS_PONTO], range_name="A1")
    return aba


@st.cache_data(ttl=300)
def carregar_lista_industrias():
    try:
        cliente = conectar_gspread()
        planilha_cli = cliente.open_by_key(ID_PLANILHA_CLIENTES)
        aba_cli = planilha_cli.worksheet("Clientes")
        valores = aba_cli.get_all_values()
        if len(valores) <= 1:
            return []
        df_cli = pd.DataFrame(valores[1:], columns=valores[0])
        if "Nome Cliente" in df_cli.columns:
            return sorted(
                [c.strip() for c in df_cli["Nome Cliente"].unique() if c.strip()]
            )
        return []
    except Exception:
        return []


def carregar_registros_ponto():
    aba = obter_aba_ponto()
    valores = aba.get_all_values()
    if len(valores) <= 1:
        return pd.DataFrame(columns=COLUNAS_PONTO)
    df = pd.DataFrame(valores[1:], columns=valores[0]).astype(str)
    for col in COLUNAS_PONTO:
        if col not in df.columns:
            df[col] = ""
    return df[COLUNAS_PONTO]


def salvar_registros_completos(df):
    aba = obter_aba_ponto()
    aba.clear()
    dados_lista = [COLUNAS_PONTO] + df[COLUNAS_PONTO].values.tolist()
    aba.update(
        values=dados_lista, range_name="A1", value_input_option="USER_ENTERED"
    )


def formatar_horas(horas_float):
    sinal = "-" if horas_float < 0 else ""
    total_min = int(round(abs(horas_float) * 60))
    h = total_min // 60
    m = total_min % 60
    return f"{sinal}{h:02d}:{m:02d}"


def calcular_resumo_diario(df_registros):
    """Calcula horas trabalhadas (08h às 17h com 1h almoço), extras úteis e extras sáb/dom."""
    if df_registros.empty:
        return pd.DataFrame()

    linhas_resumo = []
    agrupado = df_registros.groupby(["Funcionário", "Data"], sort=False)

    for (func, data_str), grupo in agrupado:
        try:
            dt_data = datetime.strptime(data_str, "%d/%m/%Y").date()
            dia_semana_num = dt_data.weekday()
            dia_semana_nome = DIAS_SEMANA_PT[dia_semana_num]
        except ValueError:
            dt_data = date.today()
            dia_semana_num = 0
            dia_semana_nome = ""

        tipos = grupo["Tipo Batida"].tolist()
        if "Abono / Atestado (8h)" in tipos:
            linhas_resumo.append({
                "Data_dt": dt_data,
                "Data": data_str,
                "Dia": dia_semana_nome,
                "Funcionário": func,
                "Entrada": "-",
                "Saída Almoço": "-",
                "Volta Almoço": "-",
                "Saída": "-",
                "Local": grupo["Indústria / Local"].iloc[0],
                "Trabalhado (h)": 8.0,
                "Extra Dia Útil (h)": 0.0,
                "Extra Fim de Semana (h)": 0.0,
                "Falta / Atraso (h)": 0.0,
                "Status Dia": "Abono / Atestado",
            })
            continue

        def pegar_hora(tipo_nome):
            regs = grupo[grupo["Tipo Batida"] == tipo_nome]["Hora"].tolist()
            return regs[0] if regs else ""

        h_ent = pegar_hora("1. Entrada")
        h_s_alm = pegar_hora("2. Saída Almoço")
        h_v_alm = pegar_hora("3. Volta Almoço")
        h_sai = pegar_hora("4. Saída")

        def para_minutos(hhmm):
            if not hhmm or ":" not in hhmm:
                return None
            partes = hhmm.split(":")
            return int(partes[0]) * 60 + int(partes[1])

        m_ent = para_minutos(h_ent)
        m_s_alm = para_minutos(h_s_alm)
        m_v_alm = para_minutos(h_v_alm)
        m_sai = para_minutos(h_sai)

        minutos_trab = 0
        status_dia = "Incompleto"

        if (
            m_ent is not None
            and m_s_alm is not None
            and m_v_alm is not None
            and m_sai is not None
        ):
            manha = max(0, m_s_alm - m_ent)
            tarde = max(0, m_sai - m_v_alm)
            minutos_trab = manha + tarde
            status_dia = "Completo"
        elif m_ent is not None and m_sai is not None:
            bruto = max(0, m_sai - m_ent)
            minutos_trab = max(0, bruto - 60) if bruto > 360 else bruto
            status_dia = "Sem reg. almoço"

        horas_trab = minutos_trab / 60.0
        eh_fim_de_semana = dia_semana_num in (5, 6)  # 5=Sábado, 6=Domingo

        if eh_fim_de_semana:
            extra_util = 0.0
            extra_fds = horas_trab
            falta_atraso = 0.0
        else:
            jornada_padrao = 8.0
            if status_dia == "Incompleto":
                extra_util = 0.0
                extra_fds = 0.0
                falta_atraso = 0.0
            else:
                diff = horas_trab - jornada_padrao
                # Tolerância de 10 minutos (CLT art. 58 § 1º)
                if abs(diff) <= (10 / 60.0):
                    extra_util = 0.0
                    falta_atraso = 0.0
                elif diff > 0:
                    extra_util = diff
                    falta_atraso = 0.0
                else:
                    extra_util = 0.0
                    falta_atraso = abs(diff)
            extra_fds = 0.0

        locais = " / ".join(
            [loc for loc in grupo["Indústria / Local"].unique() if loc]
        )

        linhas_resumo.append({
            "Data_dt": dt_data,
            "Data": data_str,
            "Dia": dia_semana_nome,
            "Funcionário": func,
            "Entrada": h_ent or "-",
            "Saída Almoço": h_s_alm or "-",
            "Volta Almoço": h_v_alm or "-",
            "Saída": h_sai or "-",
            "Local": locais,
            "Trabalhado (h)": horas_trab,
            "Extra Dia Útil (h)": extra_util,
            "Extra Fim de Semana (h)": extra_fds,
            "Falta / Atraso (h)": falta_atraso,
            "Status Dia": status_dia,
        })

    df_res = pd.DataFrame(linhas_resumo)
    if not df_res.empty:
        df_res = df_res.sort_values(
            by=["Data_dt", "Funcionário"], ascending=[True, True]
        )
    return df_res


def texto_seguro_pdf(txt):
    return str(txt).encode("latin-1", "replace").decode("latin-1")


def gerar_pdf_espelho_ponto(
    nome_funcionario, periodo_str, df_resumo_func, nome_empresa="Controle de Ponto - Equipe Técnica"
):
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    # Cabeçalho
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 8, texto_seguro_pdf("ESPELHO DE PONTO MENSAL"), ln=True, align="C")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, texto_seguro_pdf(nome_empresa), ln=True, align="C")
    pdf.ln(3)

    # Dados do Colaborador e Jornada
    pdf.set_fill_color(240, 240, 240)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(140, 7, texto_seguro_pdf(f"Colaborador: {nome_funcionario}"), border=1, fill=True)
    pdf.cell(137, 7, texto_seguro_pdf(f"Competência / Período: {periodo_str}"), border=1, fill=True, ln=True)
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(
        277,
        6,
        texto_seguro_pdf(
            "Jornada Contratual: Segunda a Sexta das 08:00 às 17:00 (01:00 de intervalo) | Sábados e Domingos: 100% Hora Extra"
        ),
        border=1,
        ln=True,
    )
    pdf.ln(3)

    # Cabeçalho da Tabela
    larguras = [22, 26, 16, 18, 18, 16, 75, 19, 21, 23, 23]
    cabecalhos = [
        "Data",
        "Dia Semana",
        "Entrada",
        "S. Almoço",
        "V. Almoço",
        "Saída",
        "Indústria / Local",
        "Trabalh.",
        "Ext. Útil",
        "Ext. Sáb/Dom",
        "Falta/Atraso",
    ]

    pdf.set_font("Helvetica", "B", 8)
    pdf.set_fill_color(220, 230, 241)
    for w, h_txt in zip(larguras, cabecalhos):
        pdf.cell(w, 7, texto_seguro_pdf(h_txt), border=1, align="C", fill=True)
    pdf.ln()

    # Linhas da Tabela
    pdf.set_font("Helvetica", "", 8)
    for _, row in df_resumo_func.iterrows():
        local_curto = str(row["Local"])[:42]
        vals = [
            row["Data"],
            row["Dia"][:13],
            row["Entrada"],
            row["Saída Almoço"],
            row["Volta Almoço"],
            row["Saída"],
            local_curto,
            formatar_horas(row["Trabalhado (h)"]),
            formatar_horas(row["Extra Dia Útil (h)"]),
            formatar_horas(row["Extra Fim de Semana (h)"]),
            formatar_horas(row["Falta / Atraso (h)"]),
        ]
        alinhamentos = ["C", "L", "C", "C", "C", "C", "L", "C", "C", "C", "C"]
        for w, val, al in zip(larguras, vals, alinhamentos):
            pdf.cell(w, 6, texto_seguro_pdf(val), border=1, align=al)
        pdf.ln()

    # Totalizadores
    tot_dias = len(df_resumo_func)
    tot_trab = formatar_horas(df_resumo_func["Trabalhado (h)"].sum())
    tot_ex_u = formatar_horas(df_resumo_func["Extra Dia Útil (h)"].sum())
    tot_ex_f = formatar_horas(df_resumo_func["Extra Fim de Semana (h)"].sum())
    tot_falt = formatar_horas(df_resumo_func["Falta / Atraso (h)"].sum())

    pdf.set_font("Helvetica", "B", 8.5)
    pdf.set_fill_color(240, 240, 240)
    pdf.cell(
        sum(larguras[:7]),
        7,
        texto_seguro_pdf(f"TOTAIS DO PERÍODO ({tot_dias} dias registrados):"),
        border=1,
        align="R",
        fill=True,
    )
    pdf.cell(larguras[7], 7, tot_trab, border=1, align="C", fill=True)
    pdf.cell(larguras[8], 7, tot_ex_u, border=1, align="C", fill=True)
    pdf.cell(larguras[9], 7, tot_ex_f, border=1, align="C", fill=True)
    pdf.cell(larguras[10], 7, tot_falt, border=1, align="C", fill=True)
    pdf.ln(12)

    # Declaração e Assinaturas
    pdf.set_font("Helvetica", "", 8.5)
    pdf.cell(
        0,
        5,
        texto_seguro_pdf(
            "Reconheço a exatidão das marcações de horários e locais de prestação de serviço constantes neste espelho de ponto."
        ),
        ln=True,
    )
    pdf.ln(10)

    emissao_str = datetime.now(FUSO_MANAUS).strftime("%d/%m/%Y às %H:%M")
    pdf.cell(120, 5, "____________________________________________________", align="C")
    pdf.cell(37, 5, "")
    pdf.cell(120, 5, "____________________________________________________", align="C", ln=True)

    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(120, 5, texto_seguro_pdf(f"Assinatura do Colaborador: {nome_funcionario}"), align="C")
    pdf.cell(37, 5, "")
    pdf.cell(120, 5, texto_seguro_pdf("Assinatura do Responsável / Gestor"), align="C", ln=True)

    pdf.ln(4)
    pdf.set_font("Helvetica", "I", 7.5)
    pdf.cell(
        0,
        4,
        texto_seguro_pdf(f"Documento gerado eletronicamente em Manaus/AM em {emissao_str}."),
        align="R",
    )

    return bytes(pdf.output())


# ==========================================
# CABEÇALHO E RELÓGIO DE MANAUS
# ==========================================
agora_manaus = datetime.now(FUSO_MANAUS)
usuario_atual = st.session_state["ponto_usuario"]
perfil_atual = st.session_state["ponto_perfil"]

c_top1, c_top2, c_top3 = st.columns([4, 2.5, 1])
with c_top1:
    st.title("Controle de Ponto - Equipe")
with c_top2:
    st.markdown(
        f"**Colaborador:** {usuario_atual} ({perfil_atual})  \n"
        f"**Horário Manaus:** {agora_manaus.strftime('%d/%m/%Y %H:%M')}"
    )
with c_top3:
    if st.button("Sair"):
        st.session_state["ponto_usuario"] = None
        st.session_state["ponto_perfil"] = None
        st.rerun()

if perfil_atual == "Gestor":
    abas = st.tabs([
        "1. Registrar Ponto",
        "2. Meus Registros",
        "3. Fechamento e Espelho PDF",
        "4. Editar ou Excluir Batidas",
    ])
else:
    abas = st.tabs([
        "1. Registrar Ponto",
        "2. Meus Registros",
    ])

# ==========================================
# ABA 1: BATER PONTO COM GPS E CLIENTE/INDÚSTRIA
# ==========================================
with abas[0]:
    st.subheader("Registrar Batida no Local de Serviço")

    loc_gps = get_geolocation(component_key="get_gps_ponto")

    lat_str = ""
    lon_str = ""
    link_mapa = ""
    gps_ok = False

    if isinstance(loc_gps, dict) and "coords" in loc_gps:
        lat = loc_gps["coords"].get("latitude")
        lon = loc_gps["coords"].get("longitude")
        if lat is not None and lon is not None:
            lat_str = f"{lat:.6f}"
            lon_str = f"{lon:.6f}"
            link_mapa = f"https://www.google.com/maps?q={lat_str},{lon_str}"
            gps_ok = True

    if gps_ok:
        st.success(f"Localização GPS capturada com sucesso ({lat_str}, {lon_str}).")
    else:
        st.warning(
            "Aguardando permissão de localização (GPS) do celular... Toque em 'Permitir' no aviso do navegador."
        )

    lista_industrias = carregar_lista_industrias()
    opcoes_local = (
        ["-- Selecione a Indústria / Cliente --"]
        + lista_industrias
        + ["Base / Escritório", "Outro Local (Digitar abaixo)"]
    )

    local_selecionado = st.selectbox(
        "Indústria / Cliente onde está prestando serviço *",
        options=opcoes_local,
    )

    local_outro = ""
    if local_selecionado == "Outro Local (Digitar abaixo)":
        local_outro = st.text_input(
            "Digite o nome da Indústria ou Local:",
            placeholder="Ex: Fábrica Distrito Industrial II",
        )

    df_ponto_hoje = carregar_registros_ponto()
    hoje_str = agora_manaus.strftime("%d/%m/%Y")
    minhas_hoje = df_ponto_hoje[
        (df_ponto_hoje["Funcionário"] == usuario_atual)
        & (df_ponto_hoje["Data"] == hoje_str)
    ]

    batidas_feitas = minhas_hoje["Tipo Batida"].tolist()
    todas_batidas = [
        "1. Entrada",
        "2. Saída Almoço",
        "3. Volta Almoço",
        "4. Saída",
    ]
    sugestao_idx = 0
    for idx_b, nome_b in enumerate(todas_batidas):
        if nome_b not in batidas_feitas:
            sugestao_idx = idx_b
            break

    tipo_batida = st.radio(
        "Selecione o Tipo de Batida *",
        options=todas_batidas,
        index=sugestao_idx,
        horizontal=True,
    )

    obs_batida = st.text_input(
        "Observação (Opcional):",
        placeholder="Ex: Manutenção preventiva na linha 2",
    )

    if st.button(
        "CONFIRMAR E REGISTRAR PONTO", type="primary", use_container_width=True
    ):
        local_final = (
            local_outro.strip()
            if local_selecionado == "Outro Local (Digitar abaixo)"
            else local_selecionado
        )

        if (
            local_selecionado == "-- Selecione a Indústria / Cliente --"
            or not local_final
        ):
            st.error(
                "Selecione em qual Indústria / Cliente você está antes de bater o ponto."
            )
        elif not gps_ok:
            st.error(
                "Ative a localização (GPS) do celular e recarregue a página para registrar o ponto no local."
            )
        elif tipo_batida in batidas_feitas:
            st.warning(
                f"Você já registrou '{tipo_batida}' hoje ({hoje_str}). Caso tenha errado, avise o gestor."
            )
        else:
            try:
                agora_registro = datetime.now(FUSO_MANAUS)
                dia_sem = DIAS_SEMANA_PT[agora_registro.weekday()]
                novo_id = agora_registro.strftime("%Y%m%d%H%M%S%f")[:16]

                nova_linha = [
                    novo_id,
                    agora_registro.strftime("%d/%m/%Y"),
                    dia_sem,
                    usuario_atual,
                    tipo_batida,
                    agora_registro.strftime("%H:%M"),
                    local_final,
                    lat_str,
                    lon_str,
                    link_mapa,
                    obs_batida.strip(),
                ]

                aba_ponto = obter_aba_ponto()
                aba_ponto.append_row(
                    nova_linha, value_input_option="USER_ENTERED"
                )
                st.success(
                    f"Ponto registrado! **{tipo_batida}** às **{agora_registro.strftime('%H:%M')}** em **{local_final}**."
                )
                st.rerun()
            except Exception as e:
                st.error(f"Erro ao salvar ponto: {e}")

    st.divider()
    st.markdown(f"### Suas batidas de hoje ({hoje_str})")
    if minhas_hoje.empty:
        st.info("Nenhuma batida registrada hoje.")
    else:
        st.dataframe(
            minhas_hoje[["Tipo Batida", "Hora", "Indústria / Local", "Observação"]],
            use_container_width=True,
            hide_index=True,
        )


# ==========================================
# ABA 2: MEUS REGISTROS (HISTÓRICO DO COLABORADOR)
# ==========================================
with abas[1]:
    st.subheader("Meu Histórico de Ponto")
    df_todos = carregar_registros_ponto()
    meus_regs = df_todos[df_todos["Funcionário"] == usuario_atual].copy()

    if meus_regs.empty:
        st.info("Você ainda não possui registros de ponto.")
    else:
        meus_regs["Data_dt"] = pd.to_datetime(
            meus_regs["Data"], format="%d/%m/%Y", errors="coerce"
        )
        meus_regs["Ano"] = meus_regs["Data_dt"].dt.year.fillna(0).astype(int)
        meus_regs["Mês"] = (
            meus_regs["Data_dt"].dt.month.map(NOMES_MESES).fillna("")
        )

        cm1, cm2 = st.columns(2)
        anos_m = sorted([a for a in meus_regs["Ano"].unique() if a > 0], reverse=True)
        ano_m_sel = cm1.selectbox(
            "Ano:", [str(a) for a in anos_m], key="meu_ano"
        )
        mes_m_sel = cm2.selectbox(
            "Mês:",
            ["Todos os Meses"] + list(NOMES_MESES.values()),
            key="meu_mes",
        )

        df_m_filt = meus_regs[meus_regs["Ano"] == int(ano_m_sel)]
        if mes_m_sel != "Todos os Meses":
            df_m_filt = df_m_filt[df_m_filt["Mês"] == mes_m_sel]

        resumo_meu = calcular_resumo_diario(df_m_filt)
        if not resumo_meu.empty:
            tot_trab = resumo_meu["Trabalhado (h)"].sum()
            tot_ex_util = resumo_meu["Extra Dia Útil (h)"].sum()
            tot_ex_fds = resumo_meu["Extra Fim de Semana (h)"].sum()

            k1, k2, k3 = st.columns(3)
            k1.metric("Horas Trabalhadas", formatar_horas(tot_trab))
            k2.metric("Extras (Seg a Sex)", formatar_horas(tot_ex_util))
            k3.metric("Extras (Sáb e Dom)", formatar_horas(tot_ex_fds))

            resumo_exib = resumo_meu.sort_values(
                by="Data_dt", ascending=False
            ).copy()
            resumo_exib["Trabalhado"] = resumo_exib["Trabalhado (h)"].map(formatar_horas)
            resumo_exib["Extra Útil"] = resumo_exib["Extra Dia Útil (h)"].map(
                formatar_horas
            )
            resumo_exib["Extra Sáb/Dom"] = resumo_exib[
                "Extra Fim de Semana (h)"
            ].map(formatar_horas)

            st.dataframe(
                resumo_exib[
                    [
                        "Data",
                        "Dia",
                        "Entrada",
                        "Saída Almoço",
                        "Volta Almoço",
                        "Saída",
                        "Local",
                        "Trabalhado",
                        "Extra Útil",
                        "Extra Sáb/Dom",
                    ]
                ],
                use_container_width=True,
                hide_index=True,
            )


# ==========================================
# ABA 3: FECHAMENTO E ESPELHO DE PONTO EM PDF
# ==========================================
if perfil_atual == "Gestor":
    with abas[2]:
        if st.button("Atualizar Registros da Equipe"):
            st.rerun()

        df_geral = carregar_registros_ponto()

        if df_geral.empty:
            st.info("Nenhum registro de ponto lançado pela equipe ainda.")
        else:
            df_geral["Data_dt"] = pd.to_datetime(
                df_geral["Data"], format="%d/%m/%Y", errors="coerce"
            )
            df_geral["Ano"] = df_geral["Data_dt"].dt.year.fillna(0).astype(int)
            df_geral["Mês"] = (
                df_geral["Data_dt"].dt.month.map(NOMES_MESES).fillna("")
            )

            st.subheader("Acompanhamento de Hoje e Conferência de GPS")
            regs_hoje = df_geral[df_geral["Data"] == hoje_str]
            if regs_hoje.empty:
                st.caption(f"Nenhuma batida registrada hoje ({hoje_str}).")
            else:
                st.dataframe(
                    regs_hoje[
                        [
                            "Funcionário",
                            "Tipo Batida",
                            "Hora",
                            "Indústria / Local",
                            "Link Mapa",
                            "Observação",
                        ]
                    ],
                    use_container_width=True,
                    hide_index=True,
                    column_config={
                        "Link Mapa": st.column_config.LinkColumn(
                            "Localização GPS", display_text="Ver no Mapa"
                        )
                    },
                )

            st.divider()
            st.subheader("Fechamento Mensal por Funcionário (Jornada 08h às 17h)")

            cg1, cg2, cg3 = st.columns([1, 1, 1.5])
            anos_g = sorted(
                [a for a in df_geral["Ano"].unique() if a > 0], reverse=True
            )
            ano_g_sel = cg1.selectbox(
                "Ano:", [str(a) for a in anos_g], key="gest_ano"
            )
            mes_g_sel = cg2.selectbox(
                "Mês:",
                ["Todos os Meses"] + list(NOMES_MESES.values()),
                key="gest_mes",
            )
            funcs_g = ["Todos os Funcionários"] + sorted(
                df_geral["Funcionário"].unique().tolist()
            )
            func_g_sel = cg3.selectbox(
                "Funcionário:", funcs_g, key="gest_func"
            )

            df_g_filt = df_geral[df_geral["Ano"] == int(ano_g_sel)]
            if mes_g_sel != "Todos os Meses":
                df_g_filt = df_g_filt[df_g_filt["Mês"] == mes_g_sel]
            if func_g_sel != "Todos os Funcionários":
                df_g_filt = df_g_filt[df_g_filt["Funcionário"] == func_g_sel]

            df_resumo_g = calcular_resumo_diario(df_g_filt)

            if not df_resumo_g.empty:
                consolidado_func = (
                    df_resumo_g.groupby("Funcionário", as_index=False)
                    .agg(
                        Dias_Trabalhados=("Data", "count"),
                        Total_Trabalhado_h=("Trabalhado (h)", "sum"),
                        Extra_Util_h=("Extra Dia Útil (h)", "sum"),
                        Extra_FDS_h=("Extra Fim de Semana (h)", "sum"),
                        Falta_Atraso_h=("Falta / Atraso (h)", "sum"),
                    )
                )
                consolidado_func["Horas Trabalhadas"] = consolidado_func[
                    "Total_Trabalhado_h"
                ].map(formatar_horas)
                consolidado_func["Extras Seg-Sex"] = consolidado_func[
                    "Extra_Util_h"
                ].map(formatar_horas)
                consolidado_func["Extras Sáb/Dom"] = consolidado_func[
                    "Extra_FDS_h"
                ].map(formatar_horas)
                consolidado_func["Atrasos / Faltas"] = consolidado_func[
                    "Falta_Atraso_h"
                ].map(formatar_horas)

                st.markdown("**Resumo Consolidado para Contabilidade:**")
                st.dataframe(
                    consolidado_func[
                        [
                            "Funcionário",
                            "Dias_Trabalhados",
                            "Horas Trabalhadas",
                            "Extras Seg-Sex",
                            "Extras Sáb/Dom",
                            "Atrasos / Faltas",
                        ]
                    ],
                    use_container_width=True,
                    hide_index=True,
                )

                # --- GERADOR DE ESPELHO DE PONTO EM PDF PARA ASSINATURA ---
                st.markdown("**Gerar Espelho de Ponto Individual em PDF (para Impressão e Assinatura):**")
                funcs_com_registro = sorted(df_resumo_g["Funcionário"].unique().tolist())
                cp1, cp2, cp3 = st.columns([2, 1.5, 1.5])
                with cp1:
                    nome_empresa_pdf = st.text_input(
                        "Nome da Empresa no Cabeçalho do PDF:",
                        value="Controle de Ponto - Prestação de Serviços Industriais",
                    )
                with cp2:
                    func_pdf_sel = st.selectbox(
                        "Colaborador para gerar PDF:",
                        options=funcs_com_registro,
                        index=0,
                    )
                with cp3:
                    st.write("")
                    st.write("")
                    df_pdf_func = df_resumo_g[
                        df_resumo_g["Funcionário"] == func_pdf_sel
                    ].sort_values(by="Data_dt", ascending=True)
                    periodo_label = (
                        f"{mes_g_sel} / {ano_g_sel}"
                        if mes_g_sel != "Todos os Meses"
                        else f"Ano {ano_g_sel}"
                    )
                    bytes_pdf = gerar_pdf_espelho_ponto(
                        func_pdf_sel, periodo_label, df_pdf_func, nome_empresa_pdf
                    )
                    nome_arquivo_pdf = (
                        f"Espelho_Ponto_{func_pdf_sel}_{ano_g_sel}_{mes_g_sel[:2]}.pdf".replace(
                            " ", "_"
                        )
                    )
                    st.download_button(
                        label="Baixar Espelho em PDF",
                        data=bytes_pdf,
                        file_name=nome_arquivo_pdf,
                        mime="application/pdf",
                        type="primary",
                    )

                st.divider()
                st.markdown("**Espelho Diário Detalhado:**")
                df_espelho = df_resumo_g.sort_values(
                    by=["Data_dt", "Funcionário"], ascending=[False, True]
                ).copy()
                df_espelho["Trabalhado"] = df_espelho["Trabalhado (h)"].map(
                    formatar_horas
                )
                df_espelho["Extra Seg-Sex"] = df_espelho[
                    "Extra Dia Útil (h)"
                ].map(formatar_horas)
                df_espelho["Extra Sáb/Dom"] = df_espelho[
                    "Extra Fim de Semana (h)"
                ].map(formatar_horas)
                df_espelho["Atraso/Falta"] = df_espelho[
                    "Falta / Atraso (h)"
                ].map(formatar_horas)

                cols_espelho = [
                    "Data",
                    "Dia",
                    "Funcionário",
                    "Entrada",
                    "Saída Almoço",
                    "Volta Almoço",
                    "Saída",
                    "Local",
                    "Trabalhado",
                    "Extra Seg-Sex",
                    "Extra Sáb/Dom",
                    "Atraso/Falta",
                    "Status Dia",
                ]
                st.dataframe(
                    df_espelho[cols_espelho],
                    use_container_width=True,
                    hide_index=True,
                )

                csv_ponto = (
                    df_espelho[cols_espelho]
                    .to_csv(index=False, sep=";")
                    .encode("utf-8-sig")
                )
                st.download_button(
                    label="Exportar Espelho de Ponto (CSV / Excel)",
                    data=csv_ponto,
                    file_name=f"espelho_ponto_{ano_g_sel}_{mes_g_sel[:2]}.csv".replace(
                        " ", "_"
                    ),
                    mime="text/csv",
                )

            st.divider()
            st.subheader("Todas as Batidas Brutas e Links de Mapa")
            st.dataframe(
                df_g_filt[
                    [
                        "Data",
                        "Dia Semana",
                        "Funcionário",
                        "Tipo Batida",
                        "Hora",
                        "Indústria / Local",
                        "Link Mapa",
                        "Observação",
                    ]
                ],
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Link Mapa": st.column_config.LinkColumn(
                        "Mapa GPS", display_text="Abrir no Maps"
                    )
                },
            )


    # ==========================================
    # ABA 4: EDITAR, EXCLUIR OU LANÇAR AJUSTES
    # ==========================================
    with abas[3]:
        st.subheader("Editar ou Excluir Batida Registrada")
        df_manut = carregar_registros_ponto()

        if df_manut.empty:
            st.info("Nenhuma batida registrada para editar ou excluir.")
        else:
            df_manut["Data_dt"] = pd.to_datetime(
                df_manut["Data"], format="%d/%m/%Y", errors="coerce"
            )
            df_manut_ord = df_manut.sort_values(
                by=["Data_dt", "Hora"], ascending=[False, False]
            )

            lista_funcs_manut = ["Todos"] + sorted(
                df_manut_ord["Funcionário"].unique().tolist()
            )
            filtro_func_manut = st.selectbox(
                "Filtrar batidas por funcionário:",
                options=lista_funcs_manut,
                key="filt_func_manut",
            )

            if filtro_func_manut != "Todos":
                df_manut_filt = df_manut_ord[
                    df_manut_ord["Funcionário"] == filtro_func_manut
                ]
            else:
                df_manut_filt = df_manut_ord

            if df_manut_filt.empty:
                st.warning("Nenhum registro encontrado para este funcionário.")
            else:
                opcoes_batida_edit = {
                    f"{r['Data']} ({r['Dia Semana'][:3]}) | {r['Funcionário']} | {r['Tipo Batida']} às {r['Hora']} | {r['Indústria / Local']}": r[
                        "ID Registro"
                    ]
                    for _, r in df_manut_filt.iterrows()
                }

                batida_sel_label = st.selectbox(
                    "Selecione o registro de ponto que deseja alterar ou excluir:",
                    options=list(opcoes_batida_edit.keys()),
                    key="sel_batida_editar",
                )
                id_reg_sel = opcoes_batida_edit[batida_sel_label]
                idx_reg = df_manut[df_manut["ID Registro"] == id_reg_sel].index[0]
                reg_atual = df_manut.loc[idx_reg]

                lista_todos_usuarios = sorted(
                    list(
                        set(
                            list(st.secrets.get("usuarios_ponto", {}).keys())
                            + list(st.secrets.get("gestores", {}).keys())
                            + [reg_atual["Funcionário"]]
                        )
                    )
                )
                opcoes_tipos_batida = [
                    "1. Entrada",
                    "2. Saída Almoço",
                    "3. Volta Almoço",
                    "4. Saída",
                    "Abono / Atestado (8h)",
                ]
                idx_tipo_b = (
                    opcoes_tipos_batida.index(reg_atual["Tipo Batida"])
                    if reg_atual["Tipo Batida"] in opcoes_tipos_batida
                    else 0
                )

                with st.form(f"form_editar_batida_{id_reg_sel}"):
                    eb1, eb2, eb3, eb4 = st.columns(4)
                    edit_func = eb1.selectbox(
                        "Funcionário:",
                        options=lista_todos_usuarios,
                        index=lista_todos_usuarios.index(reg_atual["Funcionário"]),
                    )
                    try:
                        dt_reg_obj = datetime.strptime(
                            reg_atual["Data"], "%d/%m/%Y"
                        ).date()
                    except ValueError:
                        dt_reg_obj = date.today()
                    edit_data_b = eb2.date_input(
                        "Data:", value=dt_reg_obj, format="DD/MM/YYYY"
                    )
                    edit_tipo_b = eb3.selectbox(
                        "Tipo de Batida:",
                        options=opcoes_tipos_batida,
                        index=idx_tipo_b,
                    )
                    edit_hora_b = eb4.text_input(
                        "Hora (HH:MM):", value=reg_atual["Hora"]
                    )

                    edit_local_b = st.text_input(
                        "Indústria / Local:", value=reg_atual["Indústria / Local"]
                    )
                    edit_obs_b = st.text_input(
                        "Observação:", value=reg_atual["Observação"]
                    )

                    if st.form_submit_button(
                        "Salvar Alterações na Batida", type="primary"
                    ):
                        hora_limpa = edit_hora_b.strip()
                        if ":" not in hora_limpa or len(hora_limpa) != 5:
                            st.error("Informe a hora no formato HH:MM (ex: 08:00).")
                        else:
                            df_salvar = df_manut.drop(columns=["Data_dt"]).copy()
                            df_salvar.loc[idx_reg, "Funcionário"] = edit_func
                            df_salvar.loc[idx_reg, "Data"] = edit_data_b.strftime(
                                "%d/%m/%Y"
                            )
                            df_salvar.loc[idx_reg, "Dia Semana"] = DIAS_SEMANA_PT[
                                edit_data_b.weekday()
                            ]
                            df_salvar.loc[idx_reg, "Tipo Batida"] = edit_tipo_b
                            df_salvar.loc[idx_reg, "Hora"] = hora_limpa
                            df_salvar.loc[idx_reg, "Indústria / Local"] = (
                                edit_local_b.strip()
                            )
                            df_salvar.loc[idx_reg, "Observação"] = (
                                edit_obs_b.strip()
                            )

                            salvar_registros_completos(df_salvar)
                            st.success("Registro de ponto atualizado com sucesso!")
                            st.rerun()

                st.markdown("#### Excluir esta Batida")
                conf_excluir_batida = st.checkbox(
                    "Confirmo que desejo excluir permanentemente este registro de ponto.",
                    key=f"chk_del_b_{id_reg_sel}",
                )
                if st.button("Excluir Registro Selecionado"):
                    if conf_excluir_batida:
                        df_salvar = (
                            df_manut.drop(columns=["Data_dt"])
                            .drop(index=idx_reg)
                            .reset_index(drop=True)
                        )
                        salvar_registros_completos(df_salvar)
                        st.success("Registro excluído com sucesso!")
                        st.rerun()
                    else:
                        st.warning("Marque a caixa de confirmação antes de excluir.")

        st.divider()
        st.subheader("Lançar Batida Esquecida ou Abono / Atestado")
        lista_funcionarios = sorted(
            list(
                set(
                    list(st.secrets.get("usuarios_ponto", {}).keys())
                    + list(st.secrets.get("gestores", {}).keys())
                )
            )
        )
        lista_industrias_aj = carregar_lista_industrias()
        opcoes_loc_aj = (
            lista_industrias_aj
            + ["Base / Escritório", "Abono / Atestado Médico", "Outro"]
        )

        with st.form("form_ajuste_gestor"):
            ja1, ja2, ja3, ja4 = st.columns(4)
            func_aj = ja1.selectbox("Funcionário:", lista_funcionarios)
            data_aj = ja2.date_input(
                "Data:", value=date.today(), format="DD/MM/YYYY"
            )
            tipo_aj = ja3.selectbox(
                "Tipo de Registro:",
                [
                    "1. Entrada",
                    "2. Saída Almoço",
                    "3. Volta Almoço",
                    "4. Saída",
                    "Abono / Atestado (8h)",
                ],
            )
            hora_aj = ja4.text_input("Hora (HH:MM):", value="08:00")

            local_aj = st.selectbox(
                "Indústria / Local / Motivo:", options=opcoes_loc_aj
            )
            obs_aj = st.text_input(
                "Observação / Justificativa:",
                value=f"Lançado manualmente por {usuario_atual}",
            )

            if st.form_submit_button("Salvar Novo Lançamento"):
                aba_p = obter_aba_ponto()
                id_aj = datetime.now(FUSO_MANAUS).strftime("%Y%m%d%H%M%S%f")[:16]
                linha_aj = [
                    id_aj,
                    data_aj.strftime("%d/%m/%Y"),
                    DIAS_SEMANA_PT[data_aj.weekday()],
                    func_aj,
                    tipo_aj,
                    hora_aj.strip(),
                    local_aj,
                    "",
                    "",
                    "",
                    obs_aj.strip(),
                ]
                aba_p.append_row(linha_aj, value_input_option="USER_ENTERED")
                st.success("Lançamento registrado com sucesso!")
                st.rerun()
