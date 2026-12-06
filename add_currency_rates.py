from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

import httpx2
import typer
from pydantic import BaseModel, Field, SecretStr
from pydantic_extra_types.currency_code import ISO4217
from pydantic_settings import BaseSettings, SettingsConfigDict

TARGET_CURRENCIES = {
    ISO4217("EUR"),
    ISO4217("GBP"),
    ISO4217("RUB"),
    ISO4217("TRY"),
    ISO4217("USD"),
}
BANK_URL = (
    "https://nbg.gov.ge/gw/api/ct/monetarypolicy/currencies/en/json/?date={target_date}"
)
FIREFLY_API_URL = "http://localhost/api/v1/exchange-rates"


class Settings(BaseSettings):
    token: SecretStr
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="FIREFLY_", extra="ignore"
    )


settings = Settings.model_validate({})


class CurrencyRate(BaseModel):
    code: ISO4217
    quantity: int
    rate: Decimal
    valid_from_date: date = Field(alias="validFromDate")


def get_currency_rates(target_date: date) -> dict[ISO4217, CurrencyRate]:
    url = BANK_URL.format(target_date=target_date)
    response = httpx2.get(url)
    response.raise_for_status()
    data = response.json()
    rates: dict[ISO4217, CurrencyRate] = {}
    for item in data[0]["currencies"]:
        if item["code"] not in TARGET_CURRENCIES:
            continue
        rate = CurrencyRate(**item)
        rates[rate.code] = rate
    return rates


def add_currency_rates(start_dt: datetime, end_dt: datetime) -> None:
    rates_by_currency: defaultdict[ISO4217, dict[str, str]] = defaultdict(dict)
    current_date = start_dt.date()
    while current_date <= end_dt.date():
        daily_rates = get_currency_rates(current_date)
        print(f"Currency rates for {current_date}:")
        for code, rate in daily_rates.items():
            normalized_rate = str(rate.rate / rate.quantity)
            print(f"{code}: {normalized_rate}")
            rates_by_currency[code][str(current_date)] = normalized_rate
        current_date += timedelta(days=1)

    for code, rates_by_date in rates_by_currency.items():
        try:
            response = httpx2.post(
                f"{FIREFLY_API_URL}/by-currencies/{code}/GEL",
                headers={
                    "authorization": f"Bearer {settings.token.get_secret_value()}",
                    "accept": "application/json",
                },
                json=rates_by_date,
                timeout=60,
            )
            response.raise_for_status()
        except httpx2.HTTPError as exc:
            typer.echo(f"Failed to add {code} exchange rates: {exc}", err=True)
            raise typer.Exit(code=1) from exc


if __name__ == "__main__":
    typer.run(add_currency_rates)
