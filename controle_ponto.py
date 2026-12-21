from datetime import date, datetime
import math
import time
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

COLUNAS_FERIADOS = [
    "ID Feriado",
    "Data",
    "Descrição",
    "Esfera",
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


def executar_com_retry(funcao, *args, tentativas=4, espera_inicial=1.5, **kwargs):
    """Executa chamadas à API do Google Sheets com retentativa automática para evitar erro 429/503."""
    ultimo_erro = None
    for tentativa in range(tentativas):
        try:
            return funcao(*args, **kwargs)
        except gspread.exceptions.APIError as e:
            ultimo_erro = e
            if tentativa < tentativas - 1:
                time.sleep(espera_inicial * (tentativa + 1))
            else:
                raise ultimo_erro
    raise ultimo_erro

def calcular_distancia_metros(lat1, lon1, lat2, lon2):
    """Calcula a distância em metros entre duas coordenadas GPS."""
    r = 6371000.0
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    dphi = math.radians(float(lat2) - float(lat1))
    dlambda = math.radians(float(lon2) - float(lon1))

    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return r * c

def gerar_feriados_padrao_manaus(ano):
    """Retorna lista de feriados nacionais, estaduais (AM) e municipais (Manaus) para o ano."""
    a = ano % 19
    b = ano // 100
    c = ano % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes_pascoa = (h + l - 7 * m + 114) // 31
    dia_pascoa = ((h + l - 7 * m + 114) % 31) + 1
    pascoa = date(ano, mes_pascoa, dia_pascoa)

    sexta_santa = date.fromordinal(pascoa.toordinal() - 2)
    corpus_christi = date.fromordinal(pascoa.toordinal() + 60)

    lista = [
        (date(ano, 1, 1), "Confraternização Universal", "Nacional"),
        (sexta_santa, "Paixão de Cristo (Sexta-feira Santa)", "Nacional"),
        (date(ano, 4, 21), "Tiradentes", "Nacional"),
        (date(ano, 5, 1), "Dia Mundial do Trabalho", "Nacional"),
        (corpus_christi, "Corpus Christi", "Municipal (Manaus)"),
        (date(ano, 9, 5), "Elevação do Amazonas à Categoria de Província", "Estadual (AM)"),
        (date(ano, 9, 7), "Independência do Brasil", "Nacional"),
        (date(ano, 10, 12), "Nossa Senhora Aparecida", "Nacional"),
        (date(ano, 10, 24), "Aniversário de Manaus", "Municipal (Manaus)"),
        (date(ano, 11, 2), "Finados", "Nacional"),
        (date(ano, 11, 15), "Proclamação da República", "Nacional"),
        (date(ano, 11, 20), "Dia Nacional de Zumbi e da Consciência Negra", "Nacional"),
        (date(ano, 12, 8), "Nossa Senhora da Conceição (Padroeira do AM)", "Estadual / Municipal"),
        (date(ano, 12, 25), "Natal", "Nacional"),
    ]
    return lista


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
# CONEXÃO COM GOOGLE SHEETS (COM CACHE E RETRY)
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
def obter_abas_ponto():
    cliente = conectar_gspread()
    planilha = executar_com_retry(cliente.open_by_key, ID_PLANILHA_PONTO)

    # 1. Aba principal de registros de ponto
    aba_ponto = planilha.sheet1
    primeira_linha = executar_com_retry(aba_ponto.row_values, 1)
    if not primeira_linha:
        executar_com_retry(aba_ponto.update, values=[COLUNAS_PONTO], range_name="A1")

    # 2. Aba de Feriados (cria automaticamente se não existir)
    try:
        aba_feriados = executar_com_retry(planilha.worksheet, "Feriados")
    except gspread.exceptions.WorksheetNotFound:
        aba_feriados = executar_com_retry(
            planilha.add_worksheet, title="Feriados", rows=300, cols=6
        )
        executar_com_retry(
            aba_feriados.update, values=[COLUNAS_FERIADOS], range_name="A1"
        )

    primeira_fer = executar_com_retry(aba_feriados.row_values, 1)
    if not primeira_fer:
        executar_com_retry(
            aba_feriados.update, values=[COLUNAS_FERIADOS], range_name="A1"
        )

    return aba_ponto, aba_feriados

def converter_coordenada_sheets(valor_str):
    """Converte coordenadas mesmo que o Google Sheets tenha formatado com milhar (ex: '-3.117.439' -> -3.117439)."""
    s = "".join(ch for ch in str(valor_str).strip() if ch in "-0123456789.,")
    if not s:
        return None
    s = s.replace(",", ".")
    if s.count(".") > 1:
        partes = s.split(".")
        s = partes[0] + "." + "".join(partes[1:])
    try:
        val = float(s)
        return val if -180.0 <= val <= 180.0 else None
    except ValueError:
        return None

@st.cache_data(ttl=120, show_spinner=False)
def carregar_dados_clientes_gps():
    """Retorna dicionário {Nome Cliente: {'lat': float|None, 'lon': float|None, 'raio': float}}."""
    try:
        cliente = conectar_gspread()
        planilha_cli = executar_com_retry(cliente.open_by_key, ID_PLANILHA_CLIENTES)
        aba_cli = executar_com_retry(planilha_cli.worksheet, "Clientes")
        valores = executar_com_retry(aba_cli.get_all_values)
        if len(valores) <= 1:
            return {}

        cabecalho = [str(c).strip().lower() for c in valores[0]]
        idx_nome = cabecalho.index("nome cliente") if "nome cliente" in cabecalho else 2
        idx_lat = cabecalho.index("latitude") if "latitude" in cabecalho else 5
        idx_lon = cabecalho.index("longitude") if "longitude" in cabecalho else 6
        idx_raio = next((i for i, c in enumerate(cabecalho) if "raio" in c), 7)

        mapa = {}
        for linha in valores[1:]:
            if len(linha) <= idx_nome:
                continue
            nome = str(linha[idx_nome]).strip()
            if not nome:
                continue

            raw_lat = str(linha[idx_lat]).strip().replace(",", ".") if len(linha) > idx_lat else ""
            raw_lon = str(linha[idx_lon]).strip().replace(",", ".") if len(linha) > idx_lon else ""
            raw_raio = str(linha[idx_raio]).strip().replace(",", ".") if len(linha) > idx_raio else "250"

            raw_lat = "".join(ch for ch in raw_lat if ch in "-0123456789.")
            raw_lon = "".join(ch for ch in raw_lon if ch in "-0123456789.")
            raw_raio = "".join(ch for ch in raw_raio if ch in "0123456789.")

            try:
                 lat_v = converter_coordenada_sheets(raw_lat)
                 lon_v = converter_coordenada_sheets(raw_lon)
            except ValueError:
                lat_v, lon_v = None, None

            try:
                raio_v = float(raw_raio) if raw_raio else 250.0
            except ValueError:
                raio_v = 250.0

            mapa[nome] = {"lat": lat_v, "lon": lon_v, "raio": raio_v}

        return dict(sorted(mapa.items()))
    except Exception as e:
        st.error(f"Erro ao ler coordenadas dos clientes: {e}")
        return {}

def carregar_lista_industrias():
    return list(carregar_dados_clientes_gps().keys())


@st.cache_data(ttl=25, show_spinner=False)
def carregar_registros_ponto():
    aba_ponto, _ = obter_abas_ponto()
    valores = executar_com_retry(aba_ponto.get_all_values)
    if len(valores) <= 1:
        return pd.DataFrame(columns=COLUNAS_PONTO)
    df = pd.DataFrame(valores[1:], columns=valores[0]).astype(str)
    for col in COLUNAS_PONTO:
        if col not in df.columns:
            df[col] = ""
    return df[COLUNAS_PONTO]


def salvar_registros_completos(df):
    aba_ponto, _ = obter_abas_ponto()
    executar_com_retry(aba_ponto.clear)
    dados_lista = [COLUNAS_PONTO] + df[COLUNAS_PONTO].values.tolist()
    executar_com_retry(
        aba_ponto.update,
        values=dados_lista,
        range_name="A1",
        value_input_option="USER_ENTERED",
    )
    carregar_registros_ponto.clear()


@st.cache_data(ttl=60, show_spinner=False)
def carregar_feriados():
    _, aba_feriados = obter_abas_ponto()
    valores = executar_com_retry(aba_feriados.get_all_values)
    if len(valores) <= 1:
        return pd.DataFrame(columns=COLUNAS_FERIADOS)
    df = pd.DataFrame(valores[1:], columns=valores[0]).astype(str)
    for col in COLUNAS_FERIADOS:
        if col not in df.columns:
            df[col] = ""
    return df[COLUNAS_FERIADOS]


def salvar_feriados_completos(df):
    _, aba_feriados = obter_abas_ponto()
    executar_com_retry(aba_feriados.clear)
    dados_lista = [COLUNAS_FERIADOS] + df[COLUNAS_FERIADOS].values.tolist()
    executar_com_retry(
        aba_feriados.update,
        values=dados_lista,
        range_name="A1",
        value_input_option="USER_ENTERED",
    )
    carregar_feriados.clear()


def formatar_horas(horas_float):
    sinal = "-" if horas_float < 0 else ""
    total_min = int(round(abs(horas_float) * 60))
    h = total_min // 60
    m = total_min % 60
    return f"{sinal}{h:02d}:{m:02d}"


def calcular_resumo_diario(df_registros, mapa_feriados=None):
    """Calcula horas trabalhadas (08h às 17h com 1h almoço), extras úteis e extras sáb/dom/feriados."""
    if df_registros.empty:
        return pd.DataFrame()

    if mapa_feriados is None:
        mapa_feriados = {}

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

        desc_feriado = mapa_feriados.get(data_str, "")
        eh_feriado = bool(desc_feriado)
        dia_exibicao = (
            f"{dia_semana_nome} (Feriado: {desc_feriado})"
            if eh_feriado
            else dia_semana_nome
        )

        tipos = grupo["Tipo Batida"].tolist()
        if "Abono / Atestado (8h)" in tipos:
            linhas_resumo.append({
                "Data_dt": dt_data,
                "Data": data_str,
                "Dia": dia_exibicao,
                "Funcionário": func,
                "Entrada": "-",
                "Saída Almoço": "-",
                "Volta Almoço": "-",
                "Saída": "-",
                "Local": grupo["Indústria / Local"].iloc[0],
                "Trabalhado (h)": 8.0,
                "Extra Dia Útil (h)": 0.0,
                "Extra Fim de Semana / Feriado (h)": 0.0,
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
        eh_fim_de_semana_ou_feriado = (dia_semana_num in (5, 6)) or eh_feriado

        if eh_fim_de_semana_ou_feriado:
            extra_util = 0.0
            extra_fds_fer = horas_trab
            falta_atraso = 0.0
            if eh_feriado and status_dia == "Completo":
                status_dia = "Feriado Trabalhado"
        else:
            jornada_padrao = 8.0
            if status_dia == "Incompleto":
                extra_util = 0.0
                extra_fds_fer = 0.0
                falta_atraso = 0.0
            else:
                diff = horas_trab - jornada_padrao
                if abs(diff) <= (10 / 60.0):
                    extra_util = 0.0
                    falta_atraso = 0.0
                elif diff > 0:
                    extra_util = diff
                    falta_atraso = 0.0
                else:
                    extra_util = 0.0
                    falta_atraso = abs(diff)
            extra_fds_fer = 0.0

        locais = " / ".join(
            [loc for loc in grupo["Indústria / Local"].unique() if loc]
        )

        linhas_resumo.append({
            "Data_dt": dt_data,
            "Data": data_str,
            "Dia": dia_exibicao,
            "Funcionário": func,
            "Entrada": h_ent or "-",
            "Saída Almoço": h_s_alm or "-",
            "Volta Almoço": h_v_alm or "-",
            "Saída": h_sai or "-",
            "Local": locais,
            "Trabalhado (h)": horas_trab,
            "Extra Dia Útil (h)": extra_util,
            "Extra Fim de Semana / Feriado (h)": extra_fds_fer,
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
    nome_funcionario,
    periodo_str,
    df_resumo_func,
    nome_empresa="Controle de Ponto - Equipe Técnica",
):
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 8, texto_seguro_pdf("ESPELHO DE PONTO MENSAL"), ln=True, align="C")
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(0, 6, texto_seguro_pdf(nome_empresa), ln=True, align="C")
    pdf.ln(3)

    pdf.set_fill_color(240, 240, 240)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(
        140, 7, texto_seguro_pdf(f"Colaborador: {nome_funcionario}"), border=1, fill=True
    )
    pdf.cell(
        137,
        7,
        texto_seguro_pdf(f"Competência / Período: {periodo_str}"),
        border=1,
        fill=True,
        ln=True,
    )
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(
        277,
        6,
        texto_seguro_pdf(
            "Jornada Contratual: Segunda a Sexta das 08:00 às 17:00 (01:00 de intervalo) | Sábados, Domingos e Feriados: 100% Hora Extra"
        ),
        border=1,
        ln=True,
    )
    pdf.ln(3)

    larguras = [22, 34, 16, 17, 17, 16, 67, 19, 21, 25, 23]
    cabecalhos = [
        "Data",
        "Dia / Feriado",
        "Entrada",
        "S. Almoço",
        "V. Almoço",
        "Saída",
        "Indústria / Local",
        "Trabalh.",
        "Ext. Útil",
        "Ext. FDS/Fer.",
        "Falta/Atraso",
    ]

    pdf.set_font("Helvetica", "B", 8)
    pdf.set_fill_color(220, 230, 241)
    for w, h_txt in zip(larguras, cabecalhos):
        pdf.cell(w, 7, texto_seguro_pdf(h_txt), border=1, align="C", fill=True)
    pdf.ln()

    pdf.set_font("Helvetica", "", 7.5)
    for _, row in df_resumo_func.iterrows():
        local_curto = str(row["Local"])[:38]
        dia_curto = str(row["Dia"])[:20]
        vals = [
            row["Data"],
            dia_curto,
            row["Entrada"],
            row["Saída Almoço"],
            row["Volta Almoço"],
            row["Saída"],
            local_curto,
            formatar_horas(row["Trabalhado (h)"]),
            formatar_horas(row["Extra Dia Útil (h)"]),
            formatar_horas(row["Extra Fim de Semana / Feriado (h)"]),
            formatar_horas(row["Falta / Atraso (h)"]),
        ]
        alinhamentos = ["C", "L", "C", "C", "C", "C", "L", "C", "C", "C", "C"]
        for w, val, al in zip(larguras, vals, alinhamentos):
            pdf.cell(w, 6, texto_seguro_pdf(val), border=1, align=al)
        pdf.ln()

    tot_dias = len(df_resumo_func)
    tot_trab = formatar_horas(df_resumo_func["Trabalhado (h)"].sum())
    tot_ex_u = formatar_horas(df_resumo_func["Extra Dia Útil (h)"].sum())
    tot_ex_f = formatar_horas(
        df_resumo_func["Extra Fim de Semana / Feriado (h)"].sum()
    )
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
    pdf.cell(
        120, 5, "____________________________________________________", align="C", ln=True
    )

    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(
        120,
        5,
        texto_seguro_pdf(f"Assinatura do Colaborador: {nome_funcionario}"),
        align="C",
    )
    pdf.cell(37, 5, "")
    pdf.cell(
        120,
        5,
        texto_seguro_pdf("Assinatura do Responsável / Gestor"),
        align="C",
        ln=True,
    )

    pdf.ln(4)
    pdf.set_font("Helvetica", "I", 7.5)
    pdf.cell(
        0,
        4,
        texto_seguro_pdf(
            f"Documento gerado eletronicamente em Manaus/AM em {emissao_str}."
        ),
        align="R",
    )

    return bytes(pdf.output())

def gerar_pdf_comprovante_batida(
    id_registro,
    nome_funcionario,
    data_str,
    dia_semana,
    tipo_batida,
    hora_str,
    local_str,
    lat_str="",
    lon_str="",
    obs_str="",
    nome_empresa="Dielétrica Ltda - Controle de Ponto",
):
    """Gera comprovante individual em PDF da batida de ponto (estilo recibo A6)."""
    import hashlib

    pdf = FPDF(orientation="P", unit="mm", format=(105, 148))
    pdf.set_auto_page_break(auto=False)
    pdf.add_page()

    pdf.set_draw_color(180, 180, 180)
    pdf.rect(5, 5, 95, 138)

    pdf.set_xy(8, 9)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(89, 5, texto_seguro_pdf("COMPROVANTE DE REGISTRO DE PONTO"), ln=True, align="C")

    pdf.set_font("Helvetica", "", 8)
    pdf.cell(89, 4, texto_seguro_pdf(nome_empresa), ln=True, align="C")
    pdf.ln(3)

    pdf.line(8, pdf.get_y(), 97, pdf.get_y())
    pdf.ln(3)

    campos = [
        ("Código Registro:", str(id_registro)),
        ("Colaborador:", str(nome_funcionario)),
        ("Data:", f"{data_str} ({dia_semana})"),
        ("Horário (Manaus):", str(hora_str)),
        ("Evento / Batida:", str(tipo_batida)),
        ("Local / Cliente:", str(local_str)[:42]),
    ]
    if lat_str and lon_str:
        campos.append(("Coordenadas GPS:", f"{lat_str}, {lon_str}"))
    if obs_str:
        campos.append(("Validação / Obs.:", str(obs_str)[:42]))

    for rotulo, valor in campos:
        pdf.set_x(8)
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(33, 5.5, texto_seguro_pdf(rotulo))
        pdf.set_font("Helvetica", "", 8)
        pdf.cell(56, 5.5, texto_seguro_pdf(valor), ln=True)

    pdf.ln(3)
    pdf.line(8, pdf.get_y(), 97, pdf.get_y())
    pdf.ln(3)

    assinatura_base = f"{id_registro}|{nome_funcionario}|{data_str}|{hora_str}|{tipo_batida}|{lat_str}|{lon_str}"
    codigo_hash = hashlib.sha256(assinatura_base.encode("utf-8")).hexdigest()[:24].upper()

    pdf.set_x(8)
    pdf.set_font("Helvetica", "B", 7.5)
    pdf.cell(89, 4, texto_seguro_pdf("Código de Autenticidade (SHA-256):"), ln=True, align="C")
    pdf.set_x(8)
    pdf.set_font("Courier", "B", 7.5)
    pdf.cell(89, 4.5, codigo_hash, ln=True, align="C")

    pdf.ln(3)
    pdf.set_x(8)
    pdf.set_font("Helvetica", "I", 6.8)
    pdf.multi_cell(
        89,
        3.5,
        texto_seguro_pdf(
            "Documento emitido eletronicamente como comprovante individual de marcação de ponto."
        ),
        align="C",
    )

    return bytes(pdf.output())

# ==========================================
# CABEÇALHO E RELÓGIO DE MANAUS
# ==========================================
agora_manaus = datetime.now(FUSO_MANAUS)
usuario_atual = st.session_state["ponto_usuario"]
perfil_atual = st.session_state["ponto_perfil"]

df_feriados_geral = carregar_feriados()
mapa_feriados_ativos = dict(
    zip(df_feriados_geral["Data"], df_feriados_geral["Descrição"])
)

# Carrega uma única vez por execução para evitar estourar cota da API do Google Sheets
df_registros_geral = carregar_registros_ponto()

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
        "5. Cadastro de Feriados",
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

    hoje_str = agora_manaus.strftime("%d/%m/%Y")
    if hoje_str in mapa_feriados_ativos:
        st.info(
            f"Hoje ({hoje_str}) está cadastrado como **Feriado ({mapa_feriados_ativos[hoje_str]})**. Todas as horas trabalhadas hoje serão contabilizadas como **Hora Extra (100%)**."
        )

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

    c_cli1, c_cli2 = st.columns([4, 1.2])
    with c_cli2:
        st.write("")
        st.write("")
        if st.button("Atualizar Clientes", key="btn_atualizar_clientes_ponto", use_container_width=True):
            carregar_dados_clientes_gps.clear()
            st.rerun()

    mapa_clientes_gps = carregar_dados_clientes_gps()
    lista_industrias = list(mapa_clientes_gps.keys())

    opcoes_local = ["-- Selecione a Indústria / Cliente --"] + lista_industrias

    with c_cli1:
        local_selecionado = st.selectbox(
            "Indústria / Cliente onde está prestando serviço *",
            options=opcoes_local,
        )
    if not lista_industrias:
        st.warning(
            "Nenhum cliente/local encontrado. Cadastre os clientes e a Base/Escritório no sistema de Notas Fiscais e clique em 'Atualizar Clientes'."
        )

    # --- VERIFICAÇÃO EM TEMPO REAL DA DISTÂNCIA (CERCA VIRTUAL) ---
    dentro_do_raio = False
    distancia_atual_m = None
    raio_limite_m = 250.0

    if local_selecionado in mapa_clientes_gps:
        info_cli = mapa_clientes_gps[local_selecionado]
        raio_limite_m = info_cli["raio"]
        if info_cli["lat"] is None or info_cli["lon"] is None:
            dentro_do_raio = False
            st.error(
                f"O local **{local_selecionado}** ainda não possui coordenadas GPS cadastradas na planilha de Clientes. Peça ao gestor para cadastrar o CEP/GPS antes de bater o ponto."
            )
        elif gps_ok:
            distancia_atual_m = calcular_distancia_metros(
                float(lat_str), float(lon_str), info_cli["lat"], info_cli["lon"]
            )
            if distancia_atual_m <= raio_limite_m:
                dentro_do_raio = True
                st.info(
                    f"Distância até **{local_selecionado}**: **{distancia_atual_m:.0f} m** (Dentro do limite permitido de {raio_limite_m:.0f} m)."
                )
            else:
                dentro_do_raio = False
                st.error(
                    f"Fora da área permitida! Você está a **{distancia_atual_m:.0f} m** de **{local_selecionado}** (máximo permitido: **{raio_limite_m:.0f} m**)."
                )

    minhas_hoje = df_registros_geral[
        (df_registros_geral["Funcionário"] == usuario_atual)
        & (df_registros_geral["Data"] == hoje_str)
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
        if local_selecionado == "-- Selecione a Indústria / Cliente --":
            st.error(
                "Selecione em qual Indústria / Cliente você está antes de bater o ponto."
            )
        elif not gps_ok:
            st.error(
                "Ative a localização (GPS) do celular e recarregue a página para registrar o ponto no local."
            )
        elif not dentro_do_raio:
            if distancia_atual_m is not None:
                st.error(
                    f"Batida bloqueada: você está a {distancia_atual_m:.0f} m de '{local_selecionado}' (limite de {raio_limite_m:.0f} m). Aproxime-se do local de serviço para registrar."
                )
            else:
                st.error(
                    f"Batida bloqueada: '{local_selecionado}' está sem coordenadas GPS válidas na leitura da planilha."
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

                obs_final = obs_batida.strip()
                if distancia_atual_m is not None:
                    tag_dist = f"[GPS: {distancia_atual_m:.0f}m do alvo]"
                    obs_final = f"{obs_final} {tag_dist}".strip()

                nova_linha = [
                    novo_id,
                    agora_registro.strftime("%d/%m/%Y"),
                    dia_sem,
                    usuario_atual,
                    tipo_batida,
                    agora_registro.strftime("%H:%M"),
                    local_selecionado,
                    lat_str,
                    lon_str,
                    link_mapa,
                    obs_final,
                ]

                aba_ponto, _ = obter_abas_ponto()
                executar_com_retry(
                    aba_ponto.append_row,
                    nova_linha,
                    value_input_option="USER_ENTERED",
                )
                carregar_registros_ponto.clear()
                st.success(
                    f"Ponto registrado! **{tipo_batida}** às **{agora_registro.strftime('%H:%M')}** em **{local_selecionado}**."
                )
                st.session_state["ultimo_comprovante_ponto"] = {
                    "id": novo_id,
                    "funcionario": usuario_atual,
                    "data": agora_registro.strftime("%d/%m/%Y"),
                    "dia_sem": dia_sem,
                    "tipo": tipo_batida,
                    "hora": agora_registro.strftime("%H:%M"),
                    "local": local_selecionado,
                    "lat": lat_str,
                    "lon": lon_str,
                    "obs": obs_final,
                }
                st.rerun()
            except Exception as e:
                st.error(f"Erro ao salvar ponto: {e}")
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
        elif local_selecionado in mapa_clientes_gps and not dentro_do_raio:
            if distancia_atual_m is not None:
                st.error(
                    f"Batida bloqueada: você está a {distancia_atual_m:.0f} m do cliente (limite de {raio_limite_m:.0f} m). Aproxime-se do local de serviço para registrar."
                )
            else:
                st.error(
                    "Batida bloqueada: este cliente está sem coordenadas GPS cadastradas."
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

                obs_final = obs_batida.strip()
                if distancia_atual_m is not None:
                    tag_dist = f"[GPS: {distancia_atual_m:.0f}m do alvo]"
                    obs_final = f"{obs_final} {tag_dist}".strip()

                nova_linha = [
                    novo_id,
                    agora_registro.strftime("%d/%m/%Y"),
                    dia_sem,
                    usuario_atual,
                    tipo_batida,
                    agora_registro.strftime("%H:%M"),
                    local_selecionado,
                    lat_str,
                    lon_str,
                    link_mapa,
                    obs_final,
                ]

                aba_ponto, _ = obter_abas_ponto()
                executar_com_retry(
                    aba_ponto.append_row,
                    nova_linha,
                    value_input_option="USER_ENTERED",
                )
                carregar_registros_ponto.clear()
                st.success(
                    f"Ponto registrado! **{tipo_batida}** às **{agora_registro.strftime('%H:%M')}** em **{local_selecionado}**."
                )
                st.session_state["ultimo_comprovante_ponto"] = {
                    "id": novo_id,
                    "funcionario": usuario_atual,
                    "data": agora_registro.strftime("%d/%m/%Y"),
                    "dia_sem": dia_sem,
                    "tipo": tipo_batida,
                    "hora": agora_registro.strftime("%H:%M"),
                    "local": local_selecionado,
                    "lat": lat_str,
                    "lon": lon_str,
                    "obs": obs_final,
                }
                st.rerun()
            except Exception as e:
                st.error(f"Erro ao salvar ponto: {e}")

    comp = st.session_state.get("ultimo_comprovante_ponto")
    if comp and comp.get("funcionario") == usuario_atual and comp.get("data") == hoje_str:
        pdf_comp_bytes = gerar_pdf_comprovante_batida(
            id_registro=comp["id"],
            nome_funcionario=comp["funcionario"],
            data_str=comp["data"],
            dia_semana=comp["dia_sem"],
            tipo_batida=comp["tipo"],
            hora_str=comp["hora"],
            local_str=comp["local"],
            lat_str=comp["lat"],
            lon_str=comp["lon"],
            obs_str=comp["obs"],
        )
        nome_arq_comp = f"Comprovante_Ponto_{comp['data'].replace('/', '-')}_{comp['hora'].replace(':', 'h')}.pdf"
        st.download_button(
            label=f"Baixar Comprovante da Batida ({comp['tipo']} - {comp['hora']}) em PDF",
            data=pdf_comp_bytes,
            file_name=nome_arq_comp,
            mime="application/pdf",
            type="secondary",
            use_container_width=True,
        )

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
    meus_regs = df_registros_geral[
        df_registros_geral["Funcionário"] == usuario_atual
    ].copy()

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

        resumo_meu = calcular_resumo_diario(df_m_filt, mapa_feriados_ativos)
        if not resumo_meu.empty:
            tot_trab = resumo_meu["Trabalhado (h)"].sum()
            tot_ex_util = resumo_meu["Extra Dia Útil (h)"].sum()
            tot_ex_fds = resumo_meu["Extra Fim de Semana / Feriado (h)"].sum()

            k1, k2, k3 = st.columns(3)
            k1.metric("Horas Trabalhadas", formatar_horas(tot_trab))
            k2.metric("Extras (Seg a Sex)", formatar_horas(tot_ex_util))
            k3.metric("Extras (Sáb, Dom e Feriados)", formatar_horas(tot_ex_fds))

            resumo_exib = resumo_meu.sort_values(
                by="Data_dt", ascending=False
            ).copy()
            resumo_exib["Trabalhado"] = resumo_exib["Trabalhado (h)"].map(formatar_horas)
            resumo_exib["Extra Útil"] = resumo_exib["Extra Dia Útil (h)"].map(
                formatar_horas
            )
            resumo_exib["Extra Sáb/Dom/Fer."] = resumo_exib[
                "Extra Fim de Semana / Feriado (h)"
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
                        "Extra Sáb/Dom/Fer.",
                    ]
                ],
                use_container_width=True,
                hide_index=True,
            )


# ==========================================
# ABAS EXCLUSIVAS DO GESTOR
# ==========================================
if perfil_atual == "Gestor":
    # ==========================================
    # ABA 3: FECHAMENTO E ESPELHO DE PONTO EM PDF
    # ==========================================
    with abas[2]:
        if st.button("Atualizar Registros da Equipe"):
            carregar_registros_ponto.clear()
            carregar_feriados.clear()
            st.rerun()

        df_geral = df_registros_geral.copy()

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

            df_resumo_g = calcular_resumo_diario(df_g_filt, mapa_feriados_ativos)

            if not df_resumo_g.empty:
                consolidado_func = (
                    df_resumo_g.groupby("Funcionário", as_index=False)
                    .agg(
                        Dias_Trabalhados=("Data", "count"),
                        Total_Trabalhado_h=("Trabalhado (h)", "sum"),
                        Extra_Util_h=("Extra Dia Útil (h)", "sum"),
                        Extra_FDS_h=("Extra Fim de Semana / Feriado (h)", "sum"),
                        Falta_Atraso_h=("Falta / Atraso (h)", "sum"),
                    )
                )
                consolidado_func["Horas Trabalhadas"] = consolidado_func[
                    "Total_Trabalhado_h"
                ].map(formatar_horas)
                consolidado_func["Extras Seg-Sex"] = consolidado_func[
                    "Extra_Util_h"
                ].map(formatar_horas)
                consolidado_func["Extras Sáb/Dom/Fer."] = consolidado_func[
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
                            "Extras Sáb/Dom/Fer.",
                            "Atrasos / Faltas",
                        ]
                    ],
                    use_container_width=True,
                    hide_index=True,
                )

                # --- GERADOR DE ESPELHO DE PONTO EM PDF PARA ASSINATURA ---
                st.markdown(
                    "**Gerar Espelho de Ponto Individual em PDF (para Impressão e Assinatura):**"
                )
                funcs_com_registro = sorted(
                    df_resumo_g["Funcionário"].unique().tolist()
                )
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
                df_espelho["Extra Sáb/Dom/Fer."] = df_espelho[
                    "Extra Fim de Semana / Feriado (h)"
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
                    "Extra Sáb/Dom/Fer.",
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
        df_manut = df_registros_geral.copy()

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
        opcoes_loc_aj = lista_industrias_aj + [
            "Base / Escritório",
            "Abono / Atestado Médico",
            "Outro",
        ]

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
                aba_p, _ = obter_abas_ponto()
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
                executar_com_retry(
                    aba_p.append_row,
                    linha_aj,
                    value_input_option="USER_ENTERED",
                )
                carregar_registros_ponto.clear()
                st.success("Lançamento registrado com sucesso!")
                st.rerun()

    # ==========================================
    # ABA 5: CADASTRO DE FERIADOS (MANAUS / AM / NACIONAL)
    # ==========================================
    with abas[4]:
        st.subheader("Cadastro de Feriados (Manaus / Amazonas / Nacional)")
        st.caption(
            "Qualquer dia cadastrado nesta aba será tratado automaticamente como **Feriado**: se algum funcionário trabalhar nessa data, 100% das horas serão contabilizadas como Hora Extra."
        )

        with st.expander(
            "Importar Automaticamente Feriados Oficiais de Manaus / AM / Brasil",
            expanded=True,
        ):
            cf_imp1, cf_imp2 = st.columns([1.5, 2.5])
            ano_importar = cf_imp1.number_input(
                "Ano para importar feriados:",
                min_value=2025,
                max_value=2035,
                value=agora_manaus.year,
                step=1,
            )
            cf_imp2.write("")
            cf_imp2.write("")
            if cf_imp2.button(
                f"Importar Feriados de {ano_importar} (Nacional + AM + Manaus)",
                type="primary",
            ):
                df_fer_atual = df_feriados_geral.copy()
                datas_existentes = set(df_fer_atual["Data"].tolist())
                lista_padrao = gerar_feriados_padrao_manaus(int(ano_importar))

                novos_registros = []
                for idx_f, (dt_f, desc_f, esf_f) in enumerate(lista_padrao):
                    dt_str = dt_f.strftime("%d/%m/%Y")
                    if dt_str not in datas_existentes:
                        id_f = f"{datetime.now(FUSO_MANAUS).strftime('%Y%m%d%H%M%S')}{idx_f:02d}"
                        novos_registros.append({
                            "ID Feriado": id_f,
                            "Data": dt_str,
                            "Descrição": desc_f,
                            "Esfera": esf_f,
                        })

                if not novos_registros:
                    st.info(
                        f"Todos os feriados oficiais de {ano_importar} já estão cadastrados!"
                    )
                else:
                    df_novo_fer = pd.concat(
                        [df_fer_atual, pd.DataFrame(novos_registros)],
                        ignore_index=True,
                    )
                    salvar_feriados_completos(df_novo_fer)
                    st.success(
                        f"{len(novos_registros)} feriado(s) de {ano_importar} importado(s) com sucesso!"
                    )
                    st.rerun()

        st.divider()
        st.markdown("#### Cadastrar Feriado Manualmente (ou Ponto Facultativo)")
        with st.form("form_novo_feriado", clear_on_submit=True):
            ff1, ff2, ff3 = st.columns([1.2, 2, 1.3])
            data_fer_nova = ff1.date_input(
                "Data do Feriado *", value=date.today(), format="DD/MM/YYYY"
            )
            desc_fer_nova = ff2.text_input(
                "Descrição do Feriado *",
                placeholder="Ex: Aniversário de Manaus / Recesso",
            )
            esfera_fer_nova = ff3.selectbox(
                "Esfera:",
                options=[
                    "Municipal (Manaus)",
                    "Estadual (AM)",
                    "Nacional",
                    "Outro / Recesso",
                ],
            )

            if st.form_submit_button("Salvar Feriado"):
                if not desc_fer_nova.strip():
                    st.error("Informe a descrição do feriado.")
                else:
                    df_fer_atual = df_feriados_geral.copy()
                    dt_nova_str = data_fer_nova.strftime("%d/%m/%Y")
                    if dt_nova_str in df_fer_atual["Data"].tolist():
                        st.warning(
                            f"A data {dt_nova_str} já está cadastrada na lista de feriados."
                        )
                    else:
                        _, aba_fer_sheet = obter_abas_ponto()
                        id_f_novo = datetime.now(FUSO_MANAUS).strftime(
                            "%Y%m%d%H%M%S%f"
                        )[:16]
                        executar_com_retry(
                            aba_fer_sheet.append_row,
                            [
                                id_f_novo,
                                dt_nova_str,
                                desc_fer_nova.strip(),
                                esfera_fer_nova,
                            ],
                            value_input_option="USER_ENTERED",
                        )
                        carregar_feriados.clear()
                        st.success(
                            f"Feriado '{desc_fer_nova.strip()}' ({dt_nova_str}) cadastrado!"
                        )
                        st.rerun()

        st.divider()
        st.markdown("#### Feriados Cadastrados na Planilha")
        df_fer_lista = df_feriados_geral.copy()
        if df_fer_lista.empty:
            st.info(
                "Nenhum feriado cadastrado ainda. Use o botão acima para importar os feriados de Manaus, Amazonas e Brasil com 1 clique."
            )
        else:
            df_fer_lista["Data_dt"] = pd.to_datetime(
                df_fer_lista["Data"], format="%d/%m/%Y", errors="coerce"
            )
            df_fer_ord = df_fer_lista.sort_values(by="Data_dt", ascending=True)
            df_fer_ord["Dia Semana"] = df_fer_ord["Data_dt"].dt.weekday.map(
                DIAS_SEMANA_PT
            ).fillna("")

            st.dataframe(
                df_fer_ord[["Data", "Dia Semana", "Descrição", "Esfera"]],
                use_container_width=True,
                hide_index=True,
            )

            with st.expander("Excluir um Feriado Cadastrado", expanded=False):
                opcoes_fer_del = {
                    f"{r['Data']} - {r['Descrição']} ({r['Esfera']})": r["ID Feriado"]
                    for _, r in df_fer_ord.iterrows()
                }
                fer_del_sel = st.selectbox(
                    "Selecione o feriado para remover:",
                    options=list(opcoes_fer_del.keys()),
                )
                if st.button("Remover Feriado Selecionado"):
                    id_f_del = opcoes_fer_del[fer_del_sel]
                    df_fer_restante = (
                        df_fer_lista.drop(columns=["Data_dt"])
                        [df_fer_lista["ID Feriado"] != id_f_del]
                        .reset_index(drop=True)
                    )
                    salvar_feriados_completos(df_fer_restante)
                    st.success("Feriado removido com sucesso!")
                    st.rerun()
