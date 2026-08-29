from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

from quant.data.raw_artifacts import HttpArtifactResponse
from quant.data.usdm_sources import (
    EXCHANGE_INFO_URL,
    FUNDING_RATE_COLUMNS,
    KLINE_COLUMNS,
    build_funding_rate_archive_url,
    build_funding_rate_history_url,
    build_mark_price_kline_archive_url,
    build_trade_kline_archive_url,
    download_usdm_native_5m,
    download_usdm_raw_month,
    inspect_csv_archive,
    validate_exchange_info,
    validate_funding_rate_history,
)


def test_native_5m_download_is_checksummed_and_idempotent(tmp_path: Path) -> None:
    url = (
        "https://data.binance.vision/data/futures/um/monthly/klines/"
        "BTCUSDT/5m/BTCUSDT-5m-2026-07.zip"
    )
    row = tuple(str(index) for index in range(12))
    contents = zip_csv("BTCUSDT-5m-2026-07.csv", KLINE_COLUMNS, row)
    fetcher = RoutingFetcher(
        {url: contents, f"{url}.CHECKSUM": checksum(contents, "BTCUSDT-5m-2026-07.zip")}
    )
    first = download_usdm_native_5m(data_root=tmp_path, fetcher=fetcher)
    second_fetcher = RoutingFetcher({})
    second = download_usdm_native_5m(data_root=tmp_path, fetcher=second_fetcher)
    assert not first.reused
    assert second.reused
    assert second_fetcher.calls == []


def zip_csv(filename: str, header: tuple[str, ...], row: tuple[str, ...]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(filename, f"{','.join(header)}\n{','.join(row)}\n")
    return buffer.getvalue()


def checksum(contents: bytes, filename: str) -> bytes:
    return f"{hashlib.sha256(contents).hexdigest()}  {filename}\n".encode()


class RoutingFetcher:
    def __init__(self, responses: dict[str, bytes]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def __call__(self, url: str, _timeout: float, _attempts: int) -> HttpArtifactResponse:
        self.calls.append(url)
        if url not in self.responses:
            raise OSError(f"unexpected URL: {url}")
        return HttpArtifactResponse(url, self.responses[url], 200, {}, 1)


def test_usdm_archive_urls_match_official_layout() -> None:
    assert build_trade_kline_archive_url("btcusdt", "1m", "2026-07") == (
        "https://data.binance.vision/data/futures/um/monthly/klines/"
        "BTCUSDT/1m/BTCUSDT-1m-2026-07.zip"
    )
    assert build_mark_price_kline_archive_url("BTCUSDT", "1m", "2026-07") == (
        "https://data.binance.vision/data/futures/um/monthly/markPriceKlines/"
        "BTCUSDT/1m/BTCUSDT-1m-2026-07.zip"
    )
    assert build_funding_rate_archive_url("BTCUSDT", "2026-07") == (
        "https://data.binance.vision/data/futures/um/monthly/fundingRate/"
        "BTCUSDT/BTCUSDT-fundingRate-2026-07.zip"
    )


def test_archive_inspection_accepts_official_kline_shape() -> None:
    filename = "BTCUSDT-1m-2026-07.csv"
    archive = zip_csv(filename, KLINE_COLUMNS, tuple(str(index) for index in range(12)))
    result = inspect_csv_archive(
        archive, expected_filename=filename, expected_columns=KLINE_COLUMNS
    )
    assert result["row_count"] == 1
    assert result["columns"] == list(KLINE_COLUMNS)


def test_funding_rate_history_url_and_payload_match_official_contract() -> None:
    url = build_funding_rate_history_url("btcusdt", "2026-07")
    assert url == (
        "https://fapi.binance.com/fapi/v1/fundingRate?"
        "symbol=BTCUSDT&startTime=1782864000000&endTime=1785542399999&limit=1000"
    )
    payload = [
        {
            "symbol": "BTCUSDT",
            "fundingRate": "-0.000012345678901234",
            "fundingTime": 1782864000000,
            "markPrice": "60000.123456789012345678",
            "rateType": "Regular",
        }
    ]
    assert validate_funding_rate_history(payload, "BTCUSDT", "2026-07")["row_count"] == 1


def test_funding_rate_history_rejects_missing_mark_price_and_wrong_month() -> None:
    missing = [{"symbol": "BTCUSDT", "fundingRate": "0.1", "fundingTime": 1782864000000}]
    with pytest.raises(ValueError, match="markPrice"):
        validate_funding_rate_history(missing, "BTCUSDT", "2026-07")
    outside = [
        {
            "symbol": "BTCUSDT",
            "fundingRate": "0.1",
            "fundingTime": 1785542400000,
            "markPrice": "1",
        }
    ]
    with pytest.raises(ValueError, match="月份之外"):
        validate_funding_rate_history(outside, "BTCUSDT", "2026-07")


@pytest.mark.parametrize("contents", [b"not-zip", zip_csv("wrong.csv", ("a",), ("1",))])
def test_archive_inspection_rejects_invalid_zip_or_filename(contents: bytes) -> None:
    with pytest.raises(ValueError):
        inspect_csv_archive(
            contents,
            expected_filename="expected.csv",
            expected_columns=KLINE_COLUMNS,
        )


def test_archive_inspection_rejects_empty_multiple_and_wrong_fields() -> None:
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, "w"):
        pass
    with pytest.raises(ValueError, match="恰好包含一个"):
        inspect_csv_archive(empty.getvalue(), expected_filename="x.csv", expected_columns=("a",))

    multiple = io.BytesIO()
    with zipfile.ZipFile(multiple, "w") as archive:
        archive.writestr("x.csv", "a\n1\n")
        archive.writestr("y.csv", "a\n2\n")
    with pytest.raises(ValueError, match="恰好包含一个"):
        inspect_csv_archive(multiple.getvalue(), expected_filename="x.csv", expected_columns=("a",))

    wrong_fields = zip_csv("x.csv", ("wrong",), ("1",))
    with pytest.raises(ValueError, match="字段错误"):
        inspect_csv_archive(wrong_fields, expected_filename="x.csv", expected_columns=("a",))


def test_exchange_info_requires_requested_symbol_and_fields() -> None:
    payload = exchange_info_payload()
    inspection = validate_exchange_info(payload, "BTCUSDT")
    assert inspection["status"] == "TRADING"
    with pytest.raises(ValueError, match="ETHUSDT"):
        validate_exchange_info(payload, "ETHUSDT")


def test_controlled_month_download_publishes_four_sources_and_reuses_them(
    tmp_path: Path,
) -> None:
    month = "2026-07"
    trade_url = build_trade_kline_archive_url("BTCUSDT", "1m", month)
    mark_url = build_mark_price_kline_archive_url("BTCUSDT", "1m", month)
    funding_url = build_funding_rate_archive_url("BTCUSDT", month)
    funding_history_url = build_funding_rate_history_url("BTCUSDT", month)
    kline_filename = "BTCUSDT-1m-2026-07"
    funding_filename = "BTCUSDT-fundingRate-2026-07"
    kline_row = tuple(str(index) for index in range(12))
    trade = zip_csv(f"{kline_filename}.csv", KLINE_COLUMNS, kline_row)
    mark = zip_csv(f"{kline_filename}.csv", KLINE_COLUMNS, kline_row)
    funding = zip_csv(f"{funding_filename}.csv", FUNDING_RATE_COLUMNS, ("1", "8", "0.0001"))
    exchange_info = json.dumps(exchange_info_payload()).encode()
    funding_history = json.dumps(
        [
            {
                "symbol": "BTCUSDT",
                "fundingRate": "0.0001",
                "fundingTime": 1782864000000,
                "markPrice": "60000.1",
                "rateType": "Regular",
            }
        ]
    ).encode()
    responses = {
        trade_url: trade,
        f"{trade_url}.CHECKSUM": checksum(trade, f"{kline_filename}.zip"),
        mark_url: mark,
        f"{mark_url}.CHECKSUM": checksum(mark, f"{kline_filename}.zip"),
        funding_url: funding,
        f"{funding_url}.CHECKSUM": checksum(funding, f"{funding_filename}.zip"),
        funding_history_url: funding_history,
        EXCHANGE_INFO_URL: exchange_info,
    }
    fetcher = RoutingFetcher(responses)
    downloaded_at = datetime(2026, 8, 22, 12, tzinfo=UTC)

    first = download_usdm_raw_month(
        data_root=tmp_path / "data", fetcher=fetcher, downloaded_at=downloaded_at
    )
    second_fetcher = RoutingFetcher({})
    second = download_usdm_raw_month(
        data_root=tmp_path / "data", fetcher=second_fetcher, downloaded_at=downloaded_at
    )

    assert len(fetcher.calls) == 8
    assert all(not artifact.reused for artifact in result_artifacts(first))
    assert all(artifact.reused for artifact in result_artifacts(second))
    assert second_fetcher.calls == []
    assert first.trade_klines.content_path.parts[-5:] == (
        "BTCUSDT",
        "1m",
        "2026",
        "07",
        "BTCUSDT-1m-2026-07.zip",
    )
    assert first.exchange_info.content_path.name == "exchangeInfo.json"


def result_artifacts(result):
    return (
        result.trade_klines,
        result.mark_price_klines,
        result.funding_rates,
        result.funding_rate_history,
        result.exchange_info,
    )


def exchange_info_payload() -> dict[str, object]:
    return {
        "serverTime": 1,
        "symbols": [
            {
                "symbol": "BTCUSDT",
                "status": "TRADING",
                "contractType": "PERPETUAL",
                "baseAsset": "BTC",
                "quoteAsset": "USDT",
                "marginAsset": "USDT",
                "orderTypes": ["MARKET"],
                "filters": [],
            }
        ],
    }
