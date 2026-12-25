import io
import time
import zipfile
from datetime import datetime, timedelta, timezone
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Delta India — Chain & Multi-Contract Pullback", layout="wide")
st.title("Delta Exchange India — Data Pullback UI")
st.caption("Combined Options (Calls + Puts, all strikes) & Futures report based on selected timeframe and dates.")

# ------------------------------------------------------------------------------
# Sidebar: Environment, Contract Types, Expiry, Underlying, Timeframe & Dates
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
    resp = requests.get(f"{base_url}/v2/products", timeout=20)
    resp.raise_for_status()
    rows = resp.json().get("result", [])
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)

    # Normalize expiry date from settlement_time or symbol fallback
    if "settlement_time" in df.columns:
        exp_dt = pd.to_datetime(df["settlement_time"], errors="coerce", utc=True)
        df["expiry"] = exp_dt.dt.strftime("%Y-%m-%d")
    else:
        df["expiry"] = None

    if "symbol" in df.columns:
        missing_exp = df["expiry"].isna() | (df["expiry"] == "NaT")
        # Fallback for codes like C-BTC-46000-251226 -> DDMMYY
        parts = df.loc[missing_exp, "symbol"].astype(str).str.split("-")
        parsed = []
        for p in parts:
            if len(p) >= 4 and len(p[-1]) == 6 and p[-1].isdigit():
                try:
                    parsed.append(datetime.strptime(p[-1], "%d%m%y").strftime("%Y-%m-%d"))
                except ValueError:
                    parsed.append("PERP / NO EXPIRY")
            else:
                parsed.append("PERP / NO EXPIRY")
        df.loc[missing_exp, "expiry"] = parsed

    df["expiry"] = df["expiry"].fillna("PERP / NO EXPIRY")
    return df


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


try:
    products_df = fetch_products(BASE_URL)
except Exception as e:
    st.error(f"Failed to load products: {e}")
    st.stop()

if products_df.empty:
    st.warning("No products returned.")
    st.stop()

contract_types = sorted(products_df["contract_type"].dropna().unique().tolist()) if "contract_type" in products_df.columns else []

# Quick preset so choosing "Options (Calls + Puts)" auto-includes both option sides
preset = st.sidebar.radio(
    "Quick Selection Mode",
    ["Custom", "Options Only (Calls + Puts)", "Options + Futures"],
    index=0,
)

if preset == "Options Only (Calls + Puts)":
    default_types = [t for t in ["call_options", "put_options"] if t in contract_types]
elif preset == "Options + Futures":
    default_types = [t for t in ["call_options", "put_options", "futures", "perpetual_futures"] if t in contract_types]
else:
    default_types = [t for t in ["perpetual_futures", "futures"] if t in contract_types] or contract_types[:2]

selected_types = st.sidebar.multiselect("Contract Types", options=contract_types, default=default_types)

# Expiry filter right below Contract Types
type_filtered_df = products_df.copy()
if selected_types and "contract_type" in type_filtered_df.columns:
    type_filtered_df = type_filtered_df[type_filtered_df["contract_type"].isin(selected_types)]

expiries = sorted(type_filtered_df["expiry"].dropna().unique().tolist())
selected_expiries = st.sidebar.multiselect(
    "Expiry",
    options=expiries,
    default=[],
    help="Leave empty to include all expiries for the selected contract types.",
)

filtered_df = type_filtered_df.copy()
if selected_expiries:
    filtered_df = filtered_df[filtered_df["expiry"].isin(selected_expiries)]

underlying_q = st.sidebar.text_input("Underlying Filter (e.g. BTC, ETH)", "BTC").strip().upper()
if underlying_q:
    mask = filtered_df["symbol"].astype(str).str.upper().str.contains(underlying_q, na=False)
    if "underlying_asset_symbol" in filtered_df.columns:
        mask = mask | filtered_df["underlying_asset_symbol"].astype(str).str.upper().str.contains(underlying_q, na=False)
    filtered_df = filtered_df[mask]

st.sidebar.divider()
resolution = st.sidebar.selectbox("Timeframe", ["1m", "5m", "15m", "30m", "1h", "4h", "1d"], index=2)

default_end = datetime.now(timezone.utc).date()
default_start = default_end - timedelta(days=2)
start_date = st.sidebar.date_input("Start Date (UTC)", value=default_start, max_value=default_end)
end_date = st.sidebar.date_input("End Date (UTC)", value=default_end, min_value=start_date, max_value=default_end)
start_ts, end_ts = dates_to_unix_range(start_date, end_date)

# ------------------------------------------------------------------------------
# Tabs
# ------------------------------------------------------------------------------
tab_report, tab_single, tab_master = st.tabs(
    ["Combined Report (All Strikes + Futures)", "Single Script", "Filtered Contracts"]
)

with tab_report:
    st.subheader("Combined Options & Futures Report")
    st.write(
        f"Matching contracts: **{len(filtered_df)}** | Timeframe: **{resolution}** | "
        f"Range: **{start_date} → {end_date} (UTC)**"
    )

    if filtered_df.empty:
        st.info("No contracts match your Contract Types, Expiry, and Underlying filters.")
    else:
        max_contracts = st.number_input(
            "Max contracts to pull in one report (safety cap)",
            min_value=1,
            max_value=300,
            value=min(60, len(filtered_df)),
            step=1,
        )
        pause_sec = st.number_input("Pause between API calls (sec)", min_value=0.05, max_value=2.0, value=0.25, step=0.05)
        include_zip = st.checkbox("Also build individual CSVs inside a ZIP", value=False)

        target_df = filtered_df.head(int(max_contracts)).copy()

        if st.button("Generate Combined Report", type="primary", disabled=(start_ts >= end_ts)):
            combined_frames = []
            zip_buf = io.BytesIO()
            zf = zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) if include_zip else None

            progress = st.progress(0)
            errors = []

            for i, row in enumerate(target_df.itertuples(index=False)):
                sym = getattr(row, "symbol")
                ctype = getattr(row, "contract_type", "")
                exp = getattr(row, "expiry", "")
                strike = getattr(row, "strike_price", None)

                try:
                    cdf = fetch_candles(BASE_URL, sym, resolution, start_ts, end_ts)
                    if not cdf.empty:
                        cdf.insert(0, "symbol", sym)
                        cdf.insert(1, "contract_type", ctype)
                        cdf.insert(2, "expiry", exp)
                        cdf.insert(3, "strike_price", strike)
                        combined_frames.append(cdf)

                        if zf is not None:
                            zf.writestr(f"{sym}_{resolution}.csv", cdf.to_csv(index=False))
                except Exception as e:
                    errors.append(f"{sym}: {e}")

                progress.progress((i + 1) / len(target_df))
                time.sleep(pause_sec)

            if zf is not None:
                zf.close()

            if combined_frames:
                report_df = pd.concat(combined_frames, ignore_index=True)
                st.success(f"Combined report ready: {len(report_df):,} rows across {len(combined_frames)} contracts.")
                st.dataframe(report_df, use_container_width=True)

                st.download_button(
                    "Download Combined Report (CSV)",
                    data=report_df.to_csv(index=False).encode("utf-8"),
                    file_name=f"delta_combined_{underlying_q or 'ALL'}_{resolution}_{start_date}_to_{end_date}.csv",
                    mime="text/csv",
                )
                if include_zip:
                    st.download_button(
                        "Download Individual CSVs (ZIP)",
                        data=zip_buf.getvalue(),
                        file_name=f"delta_individual_{underlying_q or 'ALL'}_{resolution}_{start_date}_to_{end_date}.zip",
                        mime="application/zip",
                    )
            else:
                st.warning("No candle rows returned for the selected contracts and date range.")

            if errors:
                st.warning("Errors / Skipped: " + "; ".join(errors[:15]))

with tab_single:
    syms = sorted(filtered_df["symbol"].dropna().unique().tolist())
    if syms:
        one_sym = st.selectbox("Select Symbol", syms)
        if st.button("Pull Single Symbol", disabled=(start_ts >= end_ts)):
            df = fetch_candles(BASE_URL, one_sym, resolution, start_ts, end_ts)
            if df.empty:
                st.info("No candles returned.")
            else:
                st.line_chart(df.set_index("datetime_ist")["close"])
                st.dataframe(df, use_container_width=True)
                st.download_button(
                    "Download CSV",
                    data=df.to_csv(index=False).encode("utf-8"),
                    file_name=f"{one_sym}_{resolution}_{start_date}_to_{end_date}.csv",
                    mime="text/csv",
                )

with tab_master:
    cols = [c for c in ["symbol", "contract_type", "expiry", "strike_price", "underlying_asset_symbol", "tick_size"] if c in filtered_df.columns]
    st.dataframe(filtered_df[cols], use_container_width=True)
