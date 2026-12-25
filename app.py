import io
import time
import zipfile
from datetime import datetime, timedelta, timezone
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Delta India — All Scripts Pullback UI", layout="wide")
st.title("Delta Exchange India — All Scripts Data Pullback UI")
st.caption("Direct public market-data pullback (no API key or IP whitelist required for candles & contract master).")

# ------------------------------------------------------------------------------
# Sidebar: Environment & Filters
# ------------------------------------------------------------------------------
st.sidebar.header("Environment")
env = st.sidebar.selectbox("Select Environment", ["Production (Live)", "Testnet (Demo)"])
BASE_URL = (
    "https://api.india.delta.exchange"
    if "Production" in env
    else "https://cdn-ind.testnet.deltaex.org"
)


@st.cache_data(ttl=300, show_spinner=False)
def fetch_products(base_url: str) -> pd.DataFrame:
    url = f"{base_url}/v2/products"
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    rows = resp.json().get("result", [])
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    keep = [
        c
        for c in [
            "id",
            "symbol",
            "contract_type",
            "underlying_asset_symbol",
            "settlement_currency",
            "tick_size",
            "contract_value",
            "state",
        ]
        if c in df.columns
    ]
    return df[keep] if keep else df


@st.cache_data(ttl=60, show_spinner=False)
def fetch_tickers(base_url: str) -> pd.DataFrame:
    url = f"{base_url}/v2/tickers"
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    rows = resp.json().get("result", [])
    return pd.DataFrame(rows) if rows else pd.DataFrame()


def dates_to_unix_range(start_d, end_d):
    start_dt = datetime(start_d.year, start_d.month, start_d.day, 0, 0, 0, tzinfo=timezone.utc)
    end_dt = datetime(end_d.year, end_d.month, end_d.day, 23, 59, 59, tzinfo=timezone.utc)
    now_dt = datetime.now(timezone.utc)
    if end_dt > now_dt:
        end_dt = now_dt
    return int(start_dt.timestamp()), int(end_dt.timestamp())


def fetch_candles(base_url: str, symbol: str, resolution: str, start_ts: int, end_ts: int) -> pd.DataFrame:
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
        df["datetime_ist"] = pd.to_datetime(df["time"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata")
        df = df.sort_values("datetime_ist").reset_index(drop=True)
    cols = [c for c in ["datetime_ist", "open", "high", "low", "close", "volume"] if c in df.columns]
    return df[cols] if cols else df


# ------------------------------------------------------------------------------
# Load Contract Master
# ------------------------------------------------------------------------------
try:
    products_df = fetch_products(BASE_URL)
except Exception as e:
    st.error(f"Failed to load products from {BASE_URL}: {e}")
    st.stop()

if products_df.empty:
    st.warning("No instruments returned by /v2/products.")
    st.stop()

contract_types = sorted(products_df["contract_type"].dropna().unique().tolist()) if "contract_type" in products_df.columns else []
selected_types = st.sidebar.multiselect(
    "Contract Types",
    options=contract_types,
    default=[t for t in ["perpetual_futures", "futures"] if t in contract_types] or contract_types[:2],
)

filtered_df = products_df.copy()
if selected_types and "contract_type" in filtered_df.columns:
    filtered_df = filtered_df[filtered_df["contract_type"].isin(selected_types)]

search_q = st.sidebar.text_input("Filter Symbol / Underlying", "").strip().upper()
if search_q and "symbol" in filtered_df.columns:
    mask = filtered_df["symbol"].astype(str).str.upper().str.contains(search_q, na=False)
    if "underlying_asset_symbol" in filtered_df.columns:
        mask = mask | filtered_df["underlying_asset_symbol"].astype(str).str.upper().str.contains(search_q, na=False)
    filtered_df = filtered_df[mask]

symbols = sorted(filtered_df["symbol"].dropna().unique().tolist()) if "symbol" in filtered_df.columns else []

st.sidebar.divider()
resolution = st.sidebar.selectbox("Candle Timeframe", ["1m", "5m", "15m", "30m", "1h", "4h", "1d"], index=4)

default_end = datetime.now(timezone.utc).date()
default_start = default_end - timedelta(days=3)
start_date = st.sidebar.date_input("Start Date (UTC)", value=default_start, max_value=default_end)
end_date = st.sidebar.date_input("End Date (UTC)", value=default_end, min_value=start_date, max_value=default_end)

start_ts, end_ts = dates_to_unix_range(start_date, end_date)
if start_ts >= end_ts:
    st.sidebar.error("Start Date must be earlier than End Date.")

# ------------------------------------------------------------------------------
# Tabs: Single Pullback | Bulk Export (ZIP) | All Scripts Master
# ------------------------------------------------------------------------------
tab1, tab2, tab3 = st.tabs(["Single Script Pullback", "Bulk Pull (ZIP)", "All Scripts Master"])

with tab1:
    if not symbols:
        st.info("No symbols match the current sidebar filter.")
    else:
        default_idx = symbols.index("BTCUSD") if "BTCUSD" in symbols else 0
        symbol = st.selectbox("Select Script", options=symbols, index=default_idx)

        if st.button("Pull Candle Data", type="primary", disabled=(start_ts >= end_ts)):
            with st.spinner(f"Fetching {symbol} ({resolution}) from {start_date} to {end_date}..."):
                try:
                    tickers_df = fetch_tickers(BASE_URL)
                    if not tickers_df.empty and "symbol" in tickers_df.columns:
                        match = tickers_df[tickers_df["symbol"] == symbol]
                        if not match.empty:
                            t = match.iloc[0].to_dict()
                            c1, c2, c3, c4 = st.columns(4)
                            c1.metric("Last Price", t.get("close", "N/A"))
                            c2.metric("Mark Price", t.get("mark_price", "N/A"))
                            c3.metric("24h Volume", t.get("volume", "N/A"))
                            c4.metric("Funding Rate", t.get("funding_rate", "N/A"))

                    df = fetch_candles(BASE_URL, symbol, resolution, start_ts, end_ts)
                    if df.empty:
                        st.warning(f"No candle data returned for {symbol} ({resolution}) in this range.")
                    else:
                        st.subheader(f"{symbol} — {len(df)} candles ({start_date} to {end_date})")
                        if "datetime_ist" in df.columns and "close" in df.columns:
                            st.line_chart(df.set_index("datetime_ist")["close"])
                        st.dataframe(df, use_container_width=True)
                        st.download_button(
                            "Download CSV",
                            data=df.to_csv(index=False).encode("utf-8"),
                            file_name=f"{symbol}_{resolution}_{start_date}_to_{end_date}.csv",
                            mime="text/csv",
                        )
                except Exception as e:
                    st.error(f"Error pulling {symbol}: {e}")

with tab2:
    st.write("Select multiple scripts to download as a single `.zip` of CSV files (includes small pause to respect rate limits).")
    bulk_symbols = st.multiselect("Scripts for Bulk Export", options=symbols, default=symbols[:5])
    pause_sec = st.number_input("Delay between requests (seconds)", min_value=0.1, max_value=2.0, value=0.35, step=0.05)

    if st.button("Pull Selected & Build ZIP", disabled=(not bulk_symbols or start_ts >= end_ts)):
        zip_buf = io.BytesIO()
        progress = st.progress(0)
        errors = []
        saved = 0

        with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, sym in enumerate(bulk_symbols):
                try:
                    df = fetch_candles(BASE_URL, sym, resolution, start_ts, end_ts)
                    if not df.empty:
                        zf.writestr(f"{sym}_{resolution}_{start_date}_to_{end_date}.csv", df.to_csv(index=False))
                        saved += 1
                    else:
                        errors.append(f"{sym}: empty")
                except Exception as e:
                    errors.append(f"{sym}: {e}")
                progress.progress((idx + 1) / len(bulk_symbols))
                time.sleep(pause_sec)

        st.success(f"Packaged {saved} CSV file(s) into ZIP.")
        if errors:
            st.warning("Skipped / Errors: " + "; ".join(errors[:15]))

        if saved > 0:
            st.download_button(
                "Download All Selected (ZIP)",
                data=zip_buf.getvalue(),
                file_name=f"delta_bulk_{resolution}_{start_date}_to_{end_date}.zip",
                mime="application/zip",
            )

with tab3:
    st.write(f"Showing **{len(filtered_df)}** matching scripts out of **{len(products_df)}** total on {env}.")
    st.dataframe(filtered_df, use_container_width=True)
    st.download_button(
        "Download Filtered Scripts Master (CSV)",
        data=filtered_df.to_csv(index=False).encode("utf-8"),
        file_name="delta_scripts_master.csv",
        mime="text/csv",
    )

with st.expander("Optional: Private API Notes (Local / Whitelisted IP Only)"):
    st.write(
        "Keep authenticated endpoints (balances, positions, orders) out of public cloud apps. "
        "When running locally from an approved IP, store keys in environment variables or a local `.env` file rather than committing them."
    )
