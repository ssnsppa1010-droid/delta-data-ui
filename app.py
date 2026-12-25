import hashlib
import hmac
import time
from datetime import datetime, timedelta
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Delta India Data Pullback UI", layout="wide")

# Initialize session state (lives only in your active browser session)
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
if "api_key" not in st.session_state:
    st.session_state.api_key = ""
if "api_secret" not in st.session_state:
    st.session_state.api_secret = ""
if "base_url" not in st.session_state:
    st.session_state.base_url = "https://api.india.delta.exchange"
if "env_name" not in st.session_state:
    st.session_state.env_name = "Production (Live)"


def sign_request(api_secret, method, path, query_string="", payload=""):
    timestamp = str(int(time.time()))
    signature_data = method + timestamp + path + query_string + payload
    signature = hmac.new(
        api_secret.encode("utf-8"),
        signature_data.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return timestamp, signature


def verify_delta_credentials(base_url, api_key, api_secret):
    """Lightweight read-only check against wallet balances to confirm keys work."""
    path = "/v2/wallet/balances"
    timestamp, signature = sign_request(api_secret, "GET", path)
    headers = {
        "api-key": api_key,
        "timestamp": timestamp,
        "signature": signature,
        "Content-Type": "application/json",
    }
    try:
        res = requests.get(f"{base_url}{path}", headers=headers, timeout=10)
        return res.status_code == 200, res.status_code, res.text
    except requests.RequestException as e:
        return False, 0, str(e)


# ==============================================================================
# PAGE 1: LOGIN PAGE (shown first when you open the Streamlit link)
# ==============================================================================
if not st.session_state.logged_in:
    st.title("Delta Exchange India — Login")
    st.caption(
        "Your API credentials are kept only in this browser session and are never saved to GitHub or server files."
    )

    with st.form("login_form"):
        env = st.selectbox(
            "Environment",
            ["Production (Live)", "Testnet (Demo)"],
        )
        base_url = (
            "https://api.india.delta.exchange"
            if "Production" in env
            else "https://cdn-ind.testnet.deltaex.org"
        )

        api_key = st.text_input("Delta API Key", type="password")
        api_secret = st.text_input("Delta API Secret", type="password")

        col1, col2 = st.columns([1, 2])
        with col1:
            submit = st.form_submit_button("Login & Verify", type="primary")
        with col2:
            skip_login = st.form_submit_button("Continue without API Key (Public Data Only)")

    if submit:
        if not api_key.strip() or not api_secret.strip():
            st.error("Please enter both your API Key and API Secret.")
        else:
            with st.spinner("Verifying credentials with Delta Exchange India..."):
                ok, code, msg = verify_delta_credentials(
                    base_url, api_key.strip(), api_secret.strip()
                )
            if ok:
                st.session_state.logged_in = True
                st.session_state.api_key = api_key.strip()
                st.session_state.api_secret = api_secret.strip()
                st.session_state.base_url = base_url
                st.session_state.env_name = env
                st.rerun()
            else:
                st.error(
                    f"Login failed (HTTP {code}). Check your key, secret, environment, and IP whitelist.\n\nDetails: {msg}"
                )

    if skip_login:
        st.session_state.logged_in = True
        st.session_state.api_key = ""
        st.session_state.api_secret = ""
        st.session_state.base_url = base_url
        st.session_state.env_name = env
        st.rerun()

# ==============================================================================
# PAGE 2: DATA DOWNLOAD PAGE (shown only after login)
# ==============================================================================
else:
    st.title("Delta Exchange India — Data Pullback & Download")

    # Sidebar status + logout button
    st.sidebar.success(f"Connected: {st.session_state.env_name}")
    if st.session_state.api_key:
        st.sidebar.caption("Mode: Authenticated (Read-Only Session)")
    else:
        st.sidebar.caption("Mode: Public Market Data Only")

    if st.sidebar.button("Logout & Clear Keys"):
        for key in ["logged_in", "api_key", "api_secret", "base_url", "env_name"]:
            st.session_state.pop(key, None)
        st.rerun()

    st.sidebar.divider()
    st.sidebar.header("Query Settings")

    symbol = st.sidebar.text_input("Symbol (e.g. BTCUSD, ETHUSD, XAUTUSD)", "BTCUSD").upper().strip()
    resolution = st.sidebar.selectbox("Timeframe", ["1m", "5m", "15m", "30m", "1h", "4h", "1d"], index=4)
    days_back = st.sidebar.slider("Days to Pull Back", min_value=1, max_value=30, value=3)

    if st.sidebar.button("Pull Data", type="primary"):
        BASE_URL = st.session_state.base_url

        with st.spinner(f"Fetching {symbol} data..."):
            # 1. Live Ticker
            ticker_res = requests.get(f"{BASE_URL}/v2/tickers/{symbol}", timeout=10)
            if ticker_res.status_code == 200 and ticker_res.json().get("result"):
                t = ticker_res.json()["result"]
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Last Price", t.get("close", "N/A"))
                c2.metric("Mark Price", t.get("mark_price", "N/A"))
                c3.metric("24h Volume", t.get("volume", "N/A"))
                c4.metric("Funding Rate", t.get("funding_rate", "N/A"))
            else:
                st.warning(f"Could not fetch live ticker for {symbol}.")

            # 2. Historical Candles
            end_ts = int(time.time())
            start_ts = int((datetime.utcnow() - timedelta(days=days_back)).timestamp())

            params = {
                "resolution": resolution,
                "symbol": symbol,
                "start": start_ts,
                "end": end_ts,
            }
            res = requests.get(f"{BASE_URL}/v2/history/candles", params=params, timeout=15)

            if res.status_code == 200:
                candles = res.json().get("result", [])
                if candles:
                    df = pd.DataFrame(candles)
                    df["datetime"] = pd.to_datetime(
                        df["time"], unit="s", utc=True
                    ).dt.tz_convert("Asia/Kolkata")
                    df = df.sort_values("datetime").reset_index(drop=True)
                    cols = ["datetime", "open", "high", "low", "close", "volume"]
                    df = df[[c for c in cols if c in df.columns]]

                    st.subheader(f"{symbol} ({resolution}) — {len(df)} Candles")
                    st.line_chart(df.set_index("datetime")["close"])
                    st.dataframe(df, use_container_width=True)

                    csv = df.to_csv(index=False).encode("utf-8")
                    st.download_button(
                        label="Download CSV",
                        data=csv,
                        file_name=f"{symbol}_{resolution}_{days_back}d.csv",
                        mime="text/csv",
                    )
                else:
                    st.info("No candle data returned for this symbol/timeframe.")
            else:
                st.error(f"API Error {res.status_code}: {res.text}")
    else:
        st.info("Adjust the settings on the left sidebar and click **Pull Data**.")