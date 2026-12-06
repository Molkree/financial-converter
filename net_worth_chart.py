from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Literal

import httpx2
import pandas as pd
import streamlit as st
from httpx2 import QueryParams
from pydantic import BaseModel, SecretStr, TypeAdapter, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

st.set_page_config(layout="wide")


class Settings(BaseSettings):
    token: SecretStr
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="FIREFLY_", extra="ignore"
    )


settings = Settings.model_validate({})


class ShortAccountTypeProperty(StrEnum):
    ASSET = "asset"
    EXPENSE = "expense"
    IMPORT = "import"
    REVENUE = "revenue"
    CASH = "cash"
    LIABILITY = "liability"
    LIABILITIES = "liabilities"
    INITIAL_BALANCE = "initial-balance"
    RECONCILIATION = "reconciliation"


class ChartPrecision(StrEnum):
    MONTHLY = "Monthly"
    WEEKLY = "Weekly"
    DAILY = "Daily"


class AccountsArray(BaseModel):
    class AccountRead(BaseModel):
        class AccountProperties(BaseModel):
            name: str
            type: ShortAccountTypeProperty

        id: int
        attributes: AccountProperties

    data: list[AccountRead]


@st.cache_data
def get_all_accounts(
    account_type: ShortAccountTypeProperty | None = None,
) -> AccountsArray:
    headers = {"authorization": f"Bearer {settings.token.get_secret_value()}"}
    url = "http://localhost/api/v1/accounts"
    params = None
    if account_type is not None:
        params = QueryParams({"type": account_type})
    response = httpx2.get(url, headers=headers, params=params)
    response.raise_for_status()
    return AccountsArray.model_validate_json(response.content)


class AccountChartData(BaseModel):
    primary_currency_symbol: str
    pc_entries: dict[str, Decimal]


ACCOUNT_CHART_DATA_ADAPTER = TypeAdapter(list[AccountChartData])


class NetWorthData(BaseModel):
    class Dataset(BaseModel):
        currency_symbol: str
        data: list[Decimal]
        label: str

    datasets: list[Dataset]
    labels: list[date]


@st.cache_data
def get_net_worth_data(
    accounts: list[int],
    start_date: date,
    end_date: date,
    period: Literal["1D", "1W", "1M"] = "1W",
) -> NetWorthData:
    params = QueryParams(
        [
            ("start", start_date.isoformat()),
            ("end", end_date.isoformat()),
            ("period", period),
            *(("accounts[]", str(account_id)) for account_id in accounts),
        ]
    )
    headers = {
        "authorization": f"Bearer {settings.token.get_secret_value()}",
        "accept": "application/json",
    }
    response = httpx2.get(
        "http://localhost/api/v1/chart/account/overview",
        params=params,
        headers=headers,
        timeout=60,
    )
    response.raise_for_status()
    account_data = ACCOUNT_CHART_DATA_ADAPTER.validate_python(response.json())
    if not account_data:
        raise ValueError("Firefly returned no chart data for the selected accounts.")
    if any(not item.pc_entries for item in account_data):
        raise ValueError(
            "Firefly returned no primary-currency chart data; "
            "enable currency conversion."
        )

    labels = sorted({label for item in account_data for label in item.pc_entries})
    totals = [
        sum((item.pc_entries.get(label, Decimal()) for item in account_data), Decimal())
        for label in labels
    ]
    return NetWorthData(
        datasets=[
            NetWorthData.Dataset(
                currency_symbol=account_data[0].primary_currency_symbol,
                data=totals,
                label="Net worth",
            )
        ],
        labels=[date.fromisoformat(label[:10]) for label in labels],
    )


def build_chart_frame(data: NetWorthData) -> pd.DataFrame:
    df = pd.DataFrame({"Date": data.labels, "Total": data.datasets[0].data})
    df["Date"] = pd.to_datetime(df["Date"])
    df["Total"] = df["Total"].astype(float)
    return df


def main() -> None:
    st.title("Net worth chart")

    try:
        all_asset_accounts = get_all_accounts(ShortAccountTypeProperty.ASSET)
    except (httpx2.HTTPError, ValidationError) as exc:
        st.error(f"Failed to load accounts: {exc}")
        st.stop()

    all_asset_ids = sorted(account.id for account in all_asset_accounts.data)

    selected_accounts = st.multiselect(
        "Asset accounts",
        options=all_asset_ids,
        default=all_asset_ids,
        format_func=lambda account_id: next(
            account.attributes.name
            for account in all_asset_accounts.data
            if account.id == account_id
        ),
    )

    default_start = date(2022, 3, 22)
    start_date = st.date_input("Start date", value=default_start)
    default_end = datetime.now().date()
    end_date = st.date_input("End date", value=default_end) + timedelta(days=7)
    with st.container(
        horizontal=True,
        horizontal_alignment="left",
        vertical_alignment="center",
        gap="small",
    ):
        precision = st.segmented_control(
            "Chart precision",
            options=ChartPrecision,
            default=ChartPrecision.WEEKLY,
            required=True,
        )
        precision = ChartPrecision(precision)
        if precision is ChartPrecision.DAILY:
            st.warning("Daily precision takes longer; use shorter date ranges.")

    if precision is ChartPrecision.DAILY:
        period: Literal["1D", "1W", "1M"] = "1D"
    elif precision is ChartPrecision.MONTHLY:
        period = "1M"
    else:
        period = "1W"

    if not selected_accounts:
        st.warning("Select at least one asset account to view the chart.")
        st.stop()

    if start_date > end_date:
        st.error("Start date must be on or before end date.")
        st.stop()

    try:
        net_worth_data = get_net_worth_data(
            selected_accounts, start_date, end_date, period
        )
    except (httpx2.HTTPError, ValidationError, ValueError) as exc:
        st.error(f"Failed to fetch net worth data: {exc}")
        st.stop()

    chart_totals = build_chart_frame(net_worth_data)

    st.subheader("Net worth")
    st.line_chart(chart_totals, x="Date", y="Total")

    with st.expander("Raw data"):
        st.write(chart_totals)


if __name__ == "__main__":
    main()
