import io
import time
import zipfile
from datetime import datetime, timedelta, timezone
import pandas as pd
import requests
import streamlit as st

try:
    import yfinance as yf
except ImportError:
    yf = None

st.set_page_config(page_title="Multi-Asset Data Pullback UI", layout="wide")
st.title("Multi-Asset Data Pullback UI (Crypto, Commodities & Stocks)")
st.caption(
    "Delta Exchange India for derivatives + Yahoo Finance for stocks, commodities & spot crypto."
)

# ------------------------------------------------------------------------------
# Sidebar: Source & Environment
# ------------------------------------------------------------------------------
st.sidebar.header("Data Source")
source = st.sidebar.selectbox(
    "Select Source",
    ["Delta Exchange India", "Yahoo Finance (Stocks / Commodities / Crypto)"],
)

if source == "Delta Exchange India":
    env = st.sidebar.selectbox("Environment", ["Production (Live)", "Testnet (Demo)"])
    BASE_URL = (
        "https://api.india.delta.exchange"
        if "Production" in env
        else "https://cdn-ind.testnet.deltaex.org"
    )

    @st.cache_data(ttl=300, show_spinner=False)
    def fetch_delta_products(base_url: str) -> pd.DataFrame:
        resp = requests.get(f"{base_url}/v2/products", timeout=20)
        resp.raise_for_status()
        rows = resp.json().get("result", [])
        return pd.DataFrame(rows) if rows else pd.DataFrame()

    def fetch_delta_candles(
        base_url: str, symbol: str, resolution: str, start_ts: int, end_ts: int
    ) -> pd.DataFrame:
        params = {
            "resolution": resolution,
            "symbol": symbol,
            "start": start_ts,
            "end": end_ts,
        }
        resp = requests.get(f"{base_url}/v2/history/candles", params=params, timeout=20)
        resp.raise_for_status()
        rows = resp.json().get("result", [])
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(rows)
        if "time" in df.columns:
            df["datetime_ist"] = pd.to_datetime(
                df["time"], unit="s", utc=True
            ).dt.tz_convert("Asia/Kolkata")
            df = df.sort_values("datetime_ist").reset_index(drop=True)
        cols = [
            c
            for c in ["datetime_ist", "open", "high", "low", "close", "volume"]
            if c in df.columns
        ]
        return df[cols] if cols else df

    try:
        products_df = fetch_delta_products(BASE_URL)
    except Exception as e:
        st.error(f"Failed to load Delta products: {e}")
        st.stop()

    if products_df.empty:
        st.warning("No instruments returned by Delta /v2/products.")
        st.stop()

    contract_types = (
        sorted(products_df["contract_type"].dropna().unique().tolist())
        if "contract_type" in products_df.columns
        else []
    )
    selected_types = st.sidebar.multiselect(
        "Contract Types",
        options=contract_types,
        default=[t for t in ["perpetual_futures", "futures"] if t in contract_types]
        or contract_types[:2],
    )

    filtered_df = products_df.copy()
    if selected_types and "contract_type" in filtered_df.columns:
        filtered_df = filtered_df[filtered_df["contract_type"].isin(selected_types)]

    search_q = st.sidebar.text_input("Filter Symbol / Underlying", "").strip().upper()
    if search_q and "symbol" in filtered_df.columns:
        mask = filtered_df["symbol"].astype(str).str.upper().str.contains(search_q, na=False)
        if "underlying_asset_symbol" in filtered_df.columns:
            mask = mask | filtered_df["underlying_asset_symbol"].astype(str).str.upper().str.contains(
                search_q, na=False
            )
        filtered_df = filtered_df[mask]

    symbols = (
        sorted(filtered_df["symbol"].dropna().unique().tolist())
        if "symbol" in filtered_df.columns
        else []
    )

    resolution = st.sidebar.selectbox(
        "Candle Timeframe", ["1m", "5m", "15m", "30m", "1h", "4h", "1d"], index=4
    )

    default_end = datetime.now(timezone.utc).date()
    default_start = default_end - timedelta(days=3)
    start_date = st.sidebar.date_input("Start Date (UTC)", value=default_start, max_value=default_end)
    end_date = st.sidebar.date_input(
        "End Date (UTC)", value=default_end, min_value=start_date, max_value=default_end
    )

    start_ts = int(
        datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0, tzinfo=timezone.utc).timestamp()
    )
    end_ts = int(
        min(
            datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=timezone.utc),
            datetime.now(timezone.utc),
        ).timestamp()
    )

    tab1, tab2, tab3 = st.tabs(["Single Pullback", "Bulk ZIP", "Delta Master"])

    with tab1:
        if not symbols:
            st.info("No Delta symbols match your filter.")
        else:
            default_idx = symbols.index("BTCUSD") if "BTCUSD" in symbols else 0
            sym = st.selectbox("Select Delta Script", symbols, index=default_idx)
            if st.button("Pull Data", type="primary", disabled=(start_ts >= end_ts)):
                df = fetch_delta_candles(BASE_URL, sym, resolution, start_ts, end_ts)
                if df.empty:
                    st.warning("No candles returned.")
                else:
                    st.line_chart(df.set_index("datetime_ist")["close"])
                    st.dataframe(df, use_container_width=True)
                    st.download_button(
                        "Download CSV",
                        df.to_csv(index=False).encode("utf-8"),
                        f"{sym}_{resolution}_{start_date}_to_{end_date}.csv",
                        "text/csv",
                    )

    with tab2:
        bulk_symbols = st.multiselect("Scripts for Bulk ZIP", symbols, default=symbols[:5])
        pause_sec = st.number_input("Delay (sec)", 0.1, 2.0, 0.35, 0.05)
        if st.button("Build ZIP", disabled=(not bulk_symbols or start_ts >= end_ts)):
            buf = io.BytesIO()
            prog = st.progress(0)
            saved = 0
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for i, sym in enumerate(bulk_symbols):
                    try:
                        df = fetch_delta_candles(BASE_URL, sym, resolution, start_ts, end_ts)
                        if not df.empty:
                            zf.writestr(f"{sym}_{resolution}.csv", df.to_csv(index=False))
                            saved += 1
                    except Exception:
                        pass
                    prog.progress((i + 1) / len(bulk_symbols))
                    time.sleep(pause_sec)
            if saved:
                st.download_button(
                    "Download ZIP",
                    buf.getvalue(),
                    f"delta_bulk_{resolution}_{start_date}_to_{end_date}.zip",
                    "application/zip",
                )

    with tab3:
        st.dataframe(filtered_df, use_container_width=True)

else:
    if yf is None:
        st.error("Install `yfinance` in `requirements.txt` and redeploy to use Yahoo Finance.")
        st.stop()

    st.sidebar.subheader("Asset Presets")
    presets = {
        "NSE Stocks": ["RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS", "ICICIBANK.NS"],
        "US Stocks": ["AAPL", "MSFT", "NVDA", "TSLA", "SPY"],
        "Commodities": ["GC=F", "SI=F", "CL=F", "NG=F", "HG=F"],
        "Spot Crypto": ["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD"],
    }
    preset_choice = st.sidebar.selectbox("Quick Category", list(presets.keys()))
    raw_tickers = st.sidebar.text_area(
        "Tickers (comma or newline separated)",
        value="\n".join(presets[preset_choice]),
        height=130,
    )
    tickers = [
        t.strip().upper()
        for t in raw_tickers.replace(",", "\n").splitlines()
        if t.strip()
    ]

    interval = st.sidebar.selectbox("Interval", ["1m", "5m", "15m", "1h", "1d", "1wk", "1mo"], index=4)
    default_end = datetime.now(timezone.utc).date()
    default_start = default_end - timedelta(days=30)
    start_date = st.sidebar.date_input("Start Date", value=default_start, max_value=default_end)
    end_date = st.sidebar.date_input(
        "End Date", value=default_end, min_value=start_date, max_value=default_end
    )

    if st.button("Pull Multi-Asset Data (ZIP)", type="primary", disabled=not tickers):
        buf = io.BytesIO()
        prog = st.progress(0)
        saved = 0
        errors = []

        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for i, tk in enumerate(tickers):
                try:
                    df = yf.download(
                        tk,
                        start=start_date.isoformat(),
                        end=(end_date + timedelta(days=1)).isoformat(),
                        interval=interval,
                        progress=False,
                        auto_adjust=False,
                    )
                    if isinstance(df.columns, pd.MultiIndex):
                        df.columns = df.columns.get_level_values(0)
                    if df is not None and not df.empty:
                        df = df.reset_index()
                        zf.writestr(f"{tk}_{interval}.csv", df.to_csv(index=False))
                        saved += 1
                        if i == 0:
                            st.subheader(f"Preview: {tk} ({interval})")
                            st.dataframe(df.tail(50), use_container_width=True)
                    else:
                        errors.append(f"{tk}: empty")
                except Exception as e:
                    errors.append(f"{tk}: {e}")
                prog.progress((i + 1) / len(tickers))

        st.success(f"Exported {saved} ticker(s) into ZIP.")
        if errors:
            st.warning("Skipped / Errors: " + "; ".join(errors[:15]))
        if saved:
            st.download_button(
                "Download All Tickers (ZIP)",
                buf.getvalue(),
                f"yf_{preset_choice.lower().replace(' ', '_')}_{interval}_{start_date}_to_{end_date}.zip",
                "application/zip",
            )
