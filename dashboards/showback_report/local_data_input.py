import streamlit as st

from config import DASHBOARD_NAME
from showback_data import EXPECTED_COLUMNS
from render_html import render_footer

def manual_file_upload():
    st.sidebar.header("Data input")
    uploaded_file = st.sidebar.file_uploader(
        f"Upload {DASHBOARD_NAME} CSV export",
        type=["csv"],
    )

    sample_hint = st.sidebar.checkbox("Show expected columns", value=False)
    if sample_hint:
        st.sidebar.write(EXPECTED_COLUMNS)

    if not uploaded_file:
        st.info("Upload your CSV file in the left sidebar to start.")

        render_footer()

        st.stop()

    return uploaded_file

def manual_coh_file_upload():
    """Upload Cost Optimization Hub CSV data."""
    st.sidebar.subheader("Cost Optimization Hub data (optional)")
    coh_file = st.sidebar.file_uploader(
        "Upload AWS Cost Optimization Hub CSV export",
        type=["csv"],
        key="coh_file_uploader",
    )

    coh_sample_hint = st.sidebar.checkbox("Show COH expected columns", value=False, key="coh_columns_hint")
    if coh_sample_hint:
        st.sidebar.write(
            [
                "estimatedMonthlySavings",
                "accountId",
                "accountName",
                "region",
                "currentResourceType",
                "resourceId",
                "actionType",
                "currentResourceSummary",
                "recommendedResourceSummary",
                "estimatedMonthlyCost",
                "estimatedSavingsPercentage",
                "lastRefreshTimestamp",
                "recommendationId",
                "implementationEffort",
                "tags",
                "restartNeeded",
                "rollbackPossible",
                "recommendationLookbackPeriodInDays",
                "source",
                "currencyCode",
                "recommendedResourceType",
                "resourceArn",
            ]
        )

    return coh_file
