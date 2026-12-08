import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from datetime import datetime, timezone
from redis.exceptions import RedisError
import pandas as pd

from services.redis_service import RedisReadService, CacheUnavailable
from showback_data import MissingColumnsError, read_showback_csv
from auth import require_entra_login
from config import APP_ENV, DASHBOARD_NAME, ATHENA_DATABASE, ATHENA_QUERY
from showback_figures import (
    ALL_BUSINESS_UNITS,
    ALL_SERVICE_AREAS,
    filter_history,
    filter_view,
    financial_year_spend,
    largest_with_remainder,
    monthly_spend,
    spend_by_account,
    spend_by_account_aws_service,
    spend_by_account_service_type,
    spend_by_namespace,
    spend_by_namespace_service_type,
    spend_by_service_type,
    tagging_coverage,
    top_accounts_by_spend,
    top_with_remainder,
)
from local_data_input import manual_file_upload, manual_coh_file_upload
from render_html import render_footer, render_header
from s3_data import load_coh_dataframe

st.set_page_config(
    page_title=DASHBOARD_NAME,
    page_icon="💰",
    layout="wide",
)

render_header()

require_entra_login()

st.title(DASHBOARD_NAME)
st.caption(
    "Cost grouped by the AWS Service Area cost category. "
    "Net cost, excluding tax, discount and fee lines."
)

# -----------------------------
# Data load
# -----------------------------

@st.cache_data
def load_hosting_csv(uploaded_file):
    return read_showback_csv(uploaded_file)

@st.cache_data
def load_coh_csv(uploaded_file):
    return pd.read_csv(uploaded_file)

df = pd.DataFrame()
coh_df = pd.DataFrame()
coh_status = False

if APP_ENV != "local":
    redis_service = RedisReadService()


    with st.spinner("Loading your data..."):
        # Attempt to load CUR data
        try:
            df = redis_service.run_query_to_df(ATHENA_DATABASE, ATHENA_QUERY)
        except CacheUnavailable as error:
            print("Cached dataset unavailable")
            st.error(str(error))
            st.stop()
        except RedisError:
            print("Redis access failed")
            st.error(
                "The data cache is unavailable. "
                "Please contact the dashboard support team."
            )
            st.stop()

        # Attempt to download COH data
        # try:
        #     coh_df = load_coh_dataframe()
        #     coh_status = True
        # except Exception as e:
        #     print("Failed to download COH data:", e)

    refreshed_at = datetime.fromtimestamp(
        redis_service.last_refreshed_at,
        timezone.utc,
    )

    st.caption(
        f"Data snapshot: {refreshed_at:%Y-%m-%d %H:%M UTC}. "
        "Refreshed monthly."
    )
else:
    # manually upload COH data
    coh_csv_file = manual_coh_file_upload()

    # manually upload CUR data
    csv_file = manual_file_upload()

    try:
        with st.spinner("Loading and validating the Hosting CSV..."):
            df = load_hosting_csv(csv_file)
    except MissingColumnsError as exc:
        st.error("The CSV is missing these columns:")
        st.write(exc.missing)
        st.stop()
    except ValueError as exc:
        st.error(f"Could not read the CSV: {exc}")
        st.stop()

    # Load COH data if provided
    if coh_csv_file:
        try:
            with st.spinner("Loading and validating the Cost Optimization Hub CSV..."):
                coh_df = load_coh_csv(coh_csv_file)
                coh_status = True
        except Exception as exc:
            st.warning(f"Could not load Cost Optimization Hub CSV: {exc}")
            coh_status = False

if df.empty:
    st.warning("The dataframs is empty.")
    st.stop()

# -----------------------------
# Month, Service Area and Business Unit filters
# -----------------------------
st.sidebar.header("Filters")
months = sorted(df["billing_period"].unique(), reverse=True)
if st.session_state.get("billing_month") not in months:
    st.session_state["billing_month"] = months[0]
month = st.sidebar.selectbox("Billing month", months, key="billing_month")
if len(months) == 1:
    st.sidebar.caption(f"Available reporting month: {month}")
month_rows = df[df["billing_period"] == month]
service_areas = [ALL_SERVICE_AREAS] + sorted(month_rows["cost_category_service_area"].unique())
if st.session_state.get("service_area") not in service_areas:
    st.session_state["service_area"] = ALL_SERVICE_AREAS
service_area = st.sidebar.selectbox("Service Area", service_areas, key="service_area")
business_units = [ALL_BUSINESS_UNITS] + sorted(
    filter_view(df, month, ALL_BUSINESS_UNITS, service_area)["business_unit"].unique()
)
if st.session_state.get("business_unit") not in business_units:
    st.session_state["business_unit"] = ALL_BUSINESS_UNITS
business_unit = st.sidebar.selectbox("Business Unit", business_units, key="business_unit")

view = filter_view(df, month, business_unit, service_area)

account_options = sorted(view["account_name"].unique())
namespace_options = sorted(view["tag_namespace"].unique())
for filter_key, options in (
    ("account_filter", account_options),
    ("namespace_filter", namespace_options),
):
    st.session_state[filter_key] = [
        value for value in st.session_state.get(filter_key, []) if value in options
    ]
selected_accounts = st.sidebar.multiselect(
    "Accounts", account_options, key="account_filter", placeholder="All accounts",
    help="The cloud account where a team runs and manages its cloud resources. It contains the applications, data, and services owned by a team.",
)
selected_namespaces = st.sidebar.multiselect(
    "Namespaces", namespace_options, key="namespace_filter", placeholder="All namespaces",
    help="A namespace represents a specific service or application within the MOJ Cloud Platform, allowing usage, costs, and resources to be tracked and managed independently.",
)
history = filter_history(df, service_area, business_unit, selected_accounts, selected_namespaces)
view = history[history["billing_period"] == month]

account_scope = ", ".join(selected_accounts) or "All accounts"
namespace_scope = ", ".join(selected_namespaces) or "All namespaces"
filter_scope = f"Service Area: {service_area}. Accounts: {account_scope}. Namespaces: {namespace_scope}."
st.caption(
    f"Month: {month}. Service Area: {service_area}. Business Unit: {business_unit}. "
    f"Accounts: {account_scope}. Namespaces: {namespace_scope}. {len(view):,} rows."
)

if view.empty:
    st.info("No rows match the selected filters. Clear an account or namespace selection, or choose another month, service area or business unit.")
    st.stop()

# -----------------------------
# Charts and table formats
# -----------------------------
# GSS accessible categorical palette.
CATEGORY_COLOURS = ["#12436D", "#28A197", "#801650", "#F46A25", "#3D3D3D", "#A285D1"]
BAR_COLOUR = CATEGORY_COLOURS[0]
DEFAULT_SERVICE_ACCOUNTS = 5
PART_TO_WHOLE_FALLBACK = (
    "Net credits or a zero total can't be shown as parts of a whole, so a bar chart is shown instead."
)
TABLE_COLUMNS = {
    "billing_period": "Billing month",
    "availability": "Data availability",
    "business_unit": "Business unit",
    "account_name": "Account",
    "tag_namespace": "Namespace",
    "service_type": "Service type",
    "product_name": "AWS service",
    "tag": "Tag",
    "spend_usd": st.column_config.NumberColumn(
        "Spend (USD)", format="dollar"
    ),
    "pct_of_total": st.column_config.ProgressColumn(
        "Share of total (%)", format="%.1f%%", min_value=0, max_value=100, color="#1d70b8"
    ),
    "pct_of_account": st.column_config.ProgressColumn(
        "Share of account spend (%)", format="%.1f%%", min_value=0, max_value=100, color="#1d70b8"
    ),
    "pct_of_namespace": st.column_config.ProgressColumn(
        "Share of namespace spend (%)", format="%.1f%%", min_value=0, max_value=100, color="#1d70b8"
    ),
    "pct_of_category": st.column_config.ProgressColumn(
        "Share of service type spend (%)", format="%.1f%%", min_value=0, max_value=100, color="#1d70b8"
    ),
    "tagged_usage_cost_usd": st.column_config.NumberColumn(
        "Tagged usage cost (USD)", format="dollar"
    ),
    "taggable_usage_cost_usd": st.column_config.NumberColumn(
        "Taggable usage cost (USD)", format="dollar"
    ),
    "pct_tagged": st.column_config.ProgressColumn(
        "Tagging coverage (%)", format="%.1f%%", min_value=0, max_value=100, color="#1d70b8"
    ),
}


# Fixed widths so the per-account service tables line up with each other.
ACCOUNT_SERVICE_COLUMNS = {
    "product_name": st.column_config.TextColumn("AWS service", width="large"),
    "spend_usd": st.column_config.NumberColumn("Spend (USD)", format="dollar", width="medium"),
    "pct_of_category": st.column_config.ProgressColumn(
        "Share of service type spend (%)", format="%.1f%%", min_value=0, max_value=100,
        color="#1d70b8", width="large",
    ),
}


def report_table(data, description, report_name, column_overrides=None):
    table_data = data.replace([float("inf"), float("-inf")], float("nan"))
    columns = {**TABLE_COLUMNS, **(column_overrides or {})}
    for column in ("pct_of_total", "pct_of_account", "pct_of_namespace", "pct_of_category", "pct_tagged"):
        if column not in table_data:
            continue
        within_tolerance = table_data[column].between(-1e-9, 100 + 1e-9)
        table_data.loc[within_tolerance, column] = table_data.loc[within_tolerance, column].clip(0, 100)
        values = table_data[column].dropna()
        if not values.between(0, 100).all():
            columns[column] = st.column_config.NumberColumn(
                TABLE_COLUMNS[column]["label"], format="%.1f%%"
            )
            st.info("Percentages outside 0-100% are displayed as numbers rather than bars.")
        if table_data[column].isna().any():
            st.info("Some percentages are unavailable and are shown as blank, not zero.")
    st.dataframe(
        table_data,
        hide_index=True,
        column_config=columns,
        alt=f"{description} {filter_scope}",
    )


def bar_chart(data, category, value, value_label, text_format, description):
    fig = px.bar(
        data.iloc[::-1],
        x=value,
        y=category,
        orientation="h",
        text=data.iloc[::-1][value].map(text_format),
        labels={value: value_label, category: ""},
        color_discrete_sequence=[BAR_COLOUR],
    )
    fig.update_traces(textposition="outside", cliponaxis=False, textfont=dict(color="#0b0c0c"))
    fig.update_xaxes(tickfont=dict(color="#0b0c0c"), title_font=dict(color="#0b0c0c"))
    fig.update_yaxes(tickfont=dict(color="#0b0c0c"))
    show_chart(fig, description, margin=dict(l=10, r=40, t=10, b=10), height=max(220, 32 * len(data) + 80))


def show_chart(fig, description, **layout):
    fig.update_layout(font=dict(color="#0b0c0c"), paper_bgcolor="#ffffff", plot_bgcolor="#ffffff", **layout)
    st.plotly_chart(
        fig, width="stretch",
        alt=f"{description} {filter_scope}",
    )


def part_to_whole(values):
    return bool((values >= 0).all() and values.sum() > 0)


def coverage_dials(coverage, description):
    for start in range(0, len(coverage), 4):
        for column, row in zip(st.columns(4), coverage.iloc[start:start + 4].itertuples()):
            with column:
                fig = go.Figure(go.Indicator(
                    mode="gauge+number",
                    value=row.pct_tagged,
                    title=dict(text=row.tag, font=dict(size=16)),
                    number=dict(suffix="%", valueformat=".1f", font=dict(size=28)),
                    gauge=dict(
                        axis=dict(range=[0, 100], ticksuffix="%"),
                        bar=dict(color=BAR_COLOUR),
                        bgcolor="#f3f2f1",
                        borderwidth=0,
                    ),
                ))
                show_chart(
                    fig, f"Dial: {pct(row.pct_tagged)} of taggable usage cost carries the {row.tag} tag. {description}",
                    height=200, margin=dict(l=45, r=45, t=50, b=10),
                )


def donut_chart(data, category, remainder_label, description):
    slices = largest_with_remainder(data, category, len(CATEGORY_COLOURS), remainder_label)
    fig = go.Figure(go.Pie(
        labels=slices[category],
        values=slices["spend_usd"],
        text=slices["pct_of_total"].map(pct),
        textinfo="text",
        textposition="inside",
        hole=0.55,
        sort=False,
        direction="clockwise",
        marker=dict(colors=CATEGORY_COLOURS, line=dict(color="#ffffff", width=2)),
        hovertemplate="%{label}<br>%{value:$,.2f}<br>%{text}<extra></extra>",
    ))
    fig.add_annotation(text=f"Total<br>{money(data['spend_usd'].sum())}", showarrow=False, font=dict(size=18))
    show_chart(
        fig, description, height=420, margin=dict(l=10, r=10, t=10, b=10),
        uniformtext=dict(minsize=12, mode="hide"),
        legend=dict(orientation="h", yanchor="top", y=-0.02, x=0),
    )


def money(value):
    return f"${value:,.0f}"


def pct(value):
    return f"{value:.1f}%"


total_spend = view["spend_usd"].sum()
account_count = view["account_name"].nunique()
ytd = financial_year_spend(history, month)
ytd_missing = ytd.loc[ytd["spend_usd"].isna(), "billing_period"].tolist()
ytd_value = "Not available" if ytd_missing else f"${ytd['spend_usd'].sum():,.2f}"

spend_column, accounts_column, ytd_column = st.columns(3)

with spend_column:
    st.metric("Total spend (USD)", f"${total_spend:,.2f}")

with accounts_column:
    st.metric("Accounts", f"{account_count:,}")

with ytd_column:
    st.metric("YTD spend (USD)", ytd_value)
    if ytd_missing:
        st.caption(f"Incomplete history: {len(ytd) - len(ytd_missing)} of {len(ytd)} financial-year months available.")


tab_ytd, tab_trend, tab_forecast, tab_tags, tab_account, tab_type, tab_cost_opt = st.tabs(
    ["Year-to-date", "Spend trend", "Forecast", "Tagging coverage", "By account / namespace", "By service type", "Cost Optimisation"]
)

with tab_ytd:
    st.subheader("Financial year-to-date spend")
    st.caption(f"April-to-March financial year: {ytd.iloc[0]['billing_period']} to {month}. Current service area, business unit, account and namespace filters apply.")
    if ytd_missing:
        st.info(
            f"Full YTD spend is not available. Missing months for this selection: {', '.join(ytd_missing)}. "
            "It will populate when data for these months is included in the Athena table. Missing months are not treated as zero."
        )
        st.metric("Available-month subtotal (USD, partial)", f"${ytd['spend_usd'].sum():,.2f}")
    else:
        st.metric("Financial YTD spend (USD)", ytd_value)
    report_table(
        ytd,
        f"Financial-year monthly spend through {month}, {business_unit}; unavailable months are blank.",
        "year-to-date",
    )
    st.caption("Based on rows in the data from Athena; month availability does not confirm that an export contains all charges. Budget comparison is not available: no budget data has been supplied.")

with tab_trend:
    st.subheader("12-month spend trend")
    trend = monthly_spend(history, month)
    trend_missing = trend.loc[trend["spend_usd"].isna(), "billing_period"].tolist()
    if trend_missing:
        st.info(
            f"Partial history: {12 - len(trend_missing)} of 12 months available. "
            f"Missing months for this selection: {', '.join(trend_missing)}. "
            "The trend will populate as more months are included in the Athena table; gaps are not zero spend."
        )
    if trend["spend_usd"].notna().sum() < 2:
        st.info("A spend trend is not yet available: at least two months of spend data are needed. The available month is shown below.")
    else:
        plotted = trend.loc[trend["spend_usd"].first_valid_index():]
        plotted_months = plotted["billing_period"].tolist()
        trend_chart = px.line(
            plotted, x="billing_period", y="spend_usd", markers=True,
            labels={"billing_period": "Billing month", "spend_usd": "Spend (USD)"},
            color_discrete_sequence=[BAR_COLOUR],
        )
        trend_chart.update_traces(connectgaps=False, cliponaxis=False)
        trend_chart.update_xaxes(
            type="category", categoryorder="array", categoryarray=plotted_months,
            range=[-0.1, len(plotted_months) - 0.9],
        )
        trend_chart.update_yaxes(rangemode="tozero", tickprefix="$")
        st.plotly_chart(
            trend_chart, width="stretch",
            alt=f"Monthly spend from {plotted_months[0]} to {month}, {business_unit}. "
            f"The y-axis starts at $0. Missing months are gaps. {filter_scope}",
        )
    report_table(
        trend,
        f"12-month spend history ending {month}, {business_unit}; unavailable months are blank.",
        "spend-trend",
    )

with tab_forecast:
    st.subheader("Forecasted spend")
    st.metric("Next 3 months forecast (USD)", "Not available")
    st.info(
        "Forecast data is not available in the current Athena table. This section will populate once a forecast data source "
        "and an agreed forecasting method are connected. Additional actual-spend history alone does not provide a forecast."
    )

# -----------------------------
# 5. Tagging coverage
# -----------------------------
with tab_tags:
    st.info(
        "Service Area via the AWS rule (cost category) is 100% by definition: every row here is assigned "
        "a Service Area cost category. The dials show the share of cost that also carries each mandatory tag."
    )
    coverage = tagging_coverage(view)
    if coverage["pct_tagged"].notna().any():
        coverage_dials(
            coverage,
            f"Tagging coverage for {month}, filtered to {business_unit}. "
            "The table below contains the percentages and cost amounts.",
        )
    else:
        st.info("Tagging coverage is unavailable: the selected rows have no non-zero taggable usage cost. It will populate when taggable usage-cost data is available in the Athena table.")
    report_table(
        coverage,
        f"Tagging coverage for {month}, {business_unit}: tagged and taggable usage cost in USD, and coverage percentage.",
        "tagging-coverage",
    )
    st.caption("Usage lines, unblended cost. Products that never carry tags are left out, as in the model.")
    st.info(
        "Resource-count tagging compliance is not available: resource counts and tag-validation results have not been supplied. "
        "The current measure is cost-weighted tag coverage, not the percentage of resources correctly tagged. "
        "Resource compliance can populate once those inputs are connected."
    )

# -----------------------------
# 6. By account / namespace
# -----------------------------
with tab_account:
    st.info(
        "**Account:** The cloud account where a team runs and manages its cloud resources. "
        "It contains the applications, data, and services owned by a team.\n\n"
        "**Namespace:** A namespace represents a specific service or application within the "
        "MOJ Cloud Platform, allowing usage, costs, and resources to be tracked and managed independently.\n\n"
        "**Note:** Spend related to namespaces are related to Cloud Platform in the list of accounts."
    )
    by_account = spend_by_account(view)
    account_totals = (
        by_account.groupby("account_name", as_index=False)["spend_usd"]
        .sum()
        .sort_values("spend_usd", ascending=False)
    )
    top_accounts = top_with_remainder(account_totals, "account_name", 16, "Other accounts")
    st.subheader("Spend by account")
    bar_chart(
        top_accounts, "account_name", "spend_usd", "Spend (USD)", money,
        f"Bar chart of spend by account for {month}, filtered to {business_unit}, highest first: "
        + "; ".join(f"{row.account_name} {money(row.spend_usd)}" for row in top_accounts.itertuples()) + ".",
    )
    st.subheader("All accounts")
    report_table(
        by_account,
        f"All accounts by business unit for {month}, {business_unit}: USD and share of total spend.",
        "accounts",
    )
    st.subheader("Namespaces (user_namespace tag)")
    report_table(
        spend_by_namespace(view),
        f"Namespace spending for {month}, {business_unit}: USD and share of total spend.",
        "namespaces",
    )

# -----------------------------
# 7. By service type
# -----------------------------
with tab_type:
    by_type = spend_by_service_type(view)
    if part_to_whole(by_type["spend_usd"]):
        largest = by_type.iloc[0]
        donut_chart(
            by_type, "service_type", "Remaining service types",
            f"Donut chart of spend by service category for {month}, filtered to {business_unit}. "
            f"Largest: {largest.service_type} at {pct(largest.pct_of_total)}. Smaller categories may be grouped; "
            "the table below lists every category.",
        )
    else:
        st.info(PART_TO_WHOLE_FALLBACK)
        bar_chart(
            by_type, "service_type", "spend_usd", "Spend (USD)", money,
            f"spend by service category for {month}, filtered to {business_unit}. "
            "Amounts are in US dollars. The table below contains the values.",
        )
    report_table(
        by_type,
        f"Service category spending for {month}, {business_unit}: USD and share of total spend.",
        "service-types",
    )
    st.subheader("Per account")
    if selected_accounts:
        shown_accounts = top_accounts_by_spend(view)
        st.caption("AWS services in each selected account, grouped by service type. The bar next to each service type is its share of the account's spend.")
    else:
        shown_accounts = top_accounts_by_spend(view, DEFAULT_SERVICE_ACCOUNTS)
        st.caption(
            f"Showing the {len(shown_accounts)} accounts with the highest spend. "
            "Select accounts in the sidebar to see specific ones. "
            "The bar next to each service type is its share of the account's spend."
        )
    account_categories = spend_by_account_service_type(view)
    account_services = spend_by_account_aws_service(view)
    for account in shown_accounts:
        st.markdown(f"#### {account}")
        services = account_services[account_services["account_name"] == account]
        for category in account_categories[account_categories["account_name"] == account].itertuples():
            category_services = services[services["service_type"] == category.service_type]
            count = len(category_services)
            label_column, spend_column, share_column = st.columns([3, 1, 3], vertical_alignment="center")
            label_column.markdown(f"**{category.service_type}** ({count} service{'' if count == 1 else 's'})")
            spend_column.markdown(f"${category.spend_usd:,.2f}")
            if 0 <= category.pct_of_account <= 100:
                share_column.progress(category.pct_of_account / 100, text=pct(category.pct_of_account))
            elif pd.isna(category.pct_of_account):
                share_column.markdown("Share not available")
            else:
                share_column.markdown(pct(category.pct_of_account))
            report_table(
                category_services[["product_name", "spend_usd", "pct_of_category"]],
                f"AWS services in the {category.service_type} service type for account {account}, {month}: USD and share of the service type's spend.",
                f"account-services-{account}-{category.service_type}",
                ACCOUNT_SERVICE_COLUMNS,
            )
    st.subheader("Per namespace")
    if view["tag_namespace"].str.strip().str.lower().isin(["", "untagged"]).any():
        st.info("Some rows have no namespace attribution. Their costs remain in the untagged group and will be attributed when namespace tags are supplied in the Athena table.")
    report_table(
        spend_by_namespace_service_type(view),
        f"Service breakdown for all namespaces in the current selection, {month}, {business_unit}: USD and share of each namespace's spend across the selected accounts.",
        "namespace-services",
    )
    st.caption("Mapping from AWS product name, as in showback_scope.html section 7. EC2 includes its storage volumes, NAT gateways and data transfer.")

# -----------------------------
# 7. Cost Optimisation
# -----------------------------
    
def process_coh_df(coh_df):
    # Process the COH dataframe similar to coh_dashboard
    numeric_columns = [
        "estimatedMonthlySavings",
        "estimatedMonthlyCost",
        "estimatedSavingsPercentage",
        "recommendationLookbackPeriodInDays",
    ]
    for col in numeric_columns:
        if col in coh_df.columns:
            coh_df[col] = pd.to_numeric(coh_df[col], errors="coerce")
        
    if "lastRefreshTimestamp" in coh_df.columns:
        coh_df["lastRefreshTimestamp"] = pd.to_datetime(
            coh_df["lastRefreshTimestamp"], errors="coerce", utc=True
        )
        
    # Classify savings and add effort factor
    if "estimatedMonthlySavings" in coh_df.columns:
        coh_df["savingsValueCategory"] = coh_df["estimatedMonthlySavings"].apply(
            lambda x: (
                ">=$1000/month" if x >= 1000 else
                ">=$500/month and <$1000/month" if x >= 500 else
                ">=$100/month and <$500/month" if x >= 100 else
                ">=$1/month and <$100/month" if x >= 1 else
                "<$1/month" if pd.notna(x) else "Unknown"
            )
        )
        
    if "estimatedMonthlySavings" in coh_df.columns:
        coh_df["estimatedAnnualSavings"] = coh_df["estimatedMonthlySavings"].fillna(0) * 12
        
    if "implementationEffort" in coh_df.columns:
        effort_factor_map = {"Low": 1, "Medium": 2, "High": 6, "VeryHigh": 10}
        coh_df["effortFactor"] = coh_df["implementationEffort"].apply(
            lambda x: effort_factor_map.get(str(x).strip(), 1) if pd.notna(x) else 1
        )
        
    drill_df = coh_df.copy()

    return drill_df

if coh_status:
    # with tab_cost_opt:
    #     st.subheader("Individual Recommendations Drill-Down")
        
    #     st.markdown("Filter individual recommendations by Action Type, Resource Type, and Savings Category.")

    #     # Process the COH dataframe
    #     drill_df = process_coh_df(coh_df)

    #     with st.spinner("Creating your recommendations..."):
    #         # Create filter columns
    #         filter_col1, filter_col2, filter_col3 = st.columns(3)
                
    #         with filter_col1:
    #             available_actions = sorted([x for x in drill_df["actionType"].dropna().unique().tolist()]) if "actionType" in drill_df.columns else []
    #             selected_action = st.selectbox(
    #                 "Filter by Action Type",
    #                 options=["All"] + available_actions,
    #                 key="drill_action_type",
    #             )
                
    #         with filter_col2:
    #             available_resources = sorted([x for x in drill_df["currentResourceType"].dropna().unique().tolist()]) if "currentResourceType" in drill_df.columns else []
    #             selected_resource = st.selectbox(
    #                 "Filter by Resource Type",
    #                 options=["All"] + available_resources,
    #                 key="drill_resource_type",
    #             )
                
    #         with filter_col3:
    #             available_categories = sorted([x for x in drill_df["savingsValueCategory"].dropna().unique().tolist()]) if "savingsValueCategory" in drill_df.columns else []
    #             selected_category = st.selectbox(
    #                 "Filter by Savings Category",
    #                 options=["All"] + available_categories,
    #                 key="drill_savings_category",
    #             )
                
    #         # Apply filters
    #         drill_display_df = drill_df.copy()
                
    #         if selected_action != "All":
    #             drill_display_df = drill_display_df[drill_display_df["actionType"] == selected_action]
                
    #         if selected_resource != "All":
    #             drill_display_df = drill_display_df[drill_display_df["currentResourceType"] == selected_resource]
                
    #         if selected_category != "All":
    #             drill_display_df = drill_display_df[drill_display_df["savingsValueCategory"] == selected_category]
                
    #         # Sort by estimated monthly savings
    #         if "estimatedMonthlySavings" in drill_display_df.columns:
    #             drill_display_df = drill_display_df.sort_values("estimatedMonthlySavings", ascending=False)
                
    #         if not drill_display_df.empty:
    #             preferred_columns = [
    #                 "estimatedMonthlySavings",
    #                 "estimatedAnnualSavings",
    #                 "savingsValueCategory",
    #                 "accountId",
    #                 "accountName",
    #                 "region",
    #                 "currentResourceType",
    #                 "recommendedResourceType",
    #                 "actionType",
    #                 "implementationEffort",
    #                 "effortFactor",
    #                 "estimatedMonthlyCost",
    #                 "estimatedSavingsPercentage",
    #                 "resourceId",
    #                 "currentResourceSummary",
    #                 "recommendedResourceSummary",
    #                 "restartNeeded",
    #                 "rollbackPossible",
    #                 "source",
    #                 "lastRefreshTimestamp",
    #                 "recommendationId",
    #                 "resourceArn",
    #             ]
                    
    #             display_columns = [c for c in preferred_columns if c in drill_display_df.columns]
                    
    #             st.dataframe(
    #                 drill_display_df[display_columns],
    #                 use_container_width=True,
    #                 hide_index=True,
    #             )
                    
    #             st.markdown(f"**Showing {len(drill_display_df)} recommendations**")
    #         else:
    #             st.info("No recommendations match the selected filters.")
    st.info("Reccs have been loaded into a df.")
else:
    st.info("Cost Recommendations are currently unavailable.")

render_footer()