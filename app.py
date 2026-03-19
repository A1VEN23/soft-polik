import streamlit as st
import pandas as pd
import requests
import plotly.graph_objects as go
import google.generativeai as genai
from datetime import datetime
import time
import json

# --- CONFIGURATION & CONSTANTS ---
GAMMA_API_URL = "https://gamma-api.polymarket.com"
CLOB_API_URL = "https://clob.polymarket.com"
DEFAULT_BALANCE = 10000.0

# Bloomberg-style Custom CSS
BLOOMBERG_CSS = """
<style>
    @import url('https://fonts.googleapis.com/css2?family=Roboto+Mono:wght@400;700&display=swap');

    html, body, [data-testid="stAppViewContainer"] {
        background-color: #000000;
        color: #d1d1d1;
        font-family: 'Roboto Mono', monospace;
    }
    
    .stSidebar {
        background-color: #111111;
        border-right: 1px solid #333333;
    }
    
    h1, h2, h3 {
        color: #ff9900 !important;
        text-transform: uppercase;
        letter-spacing: 2px;
        font-weight: 700;
    }
    
    .stButton>button {
        background-color: #222222;
        color: #ff9900;
        border: 1px solid #ff9900;
        border-radius: 0px;
        font-weight: bold;
        width: 100%;
    }
    
    .stButton>button:hover {
        background-color: #ff9900;
        color: #000000;
    }
    
    .price-up { color: #00ff00; }
    .price-down { color: #ff0000; }
    
    .metric-card {
        background-color: #111111;
        padding: 15px;
        border: 1px solid #333333;
        margin-bottom: 15px;
        border-left: 5px solid #ff9900;
    }

    /* Dataframe styling */
    [data-testid="stDataFrame"] {
        border: 1px solid #333333;
    }

    .stTabs [data-baseweb="tab-list"] {
        background-color: #000000;
    }
    .stTabs [data-baseweb="tab"] {
        color: #d1d1d1;
    }
    .stTabs [aria-selected="true"] {
        color: #ff9900 !important;
        border-bottom-color: #ff9900 !important;
    }
</style>
"""

# --- SESSION STATE INITIALIZATION ---
def init_state():
    if 'balance' not in st.session_state:
        st.session_state.balance = DEFAULT_BALANCE
    if 'portfolio' not in st.session_state:
        st.session_state.portfolio = {} # {token_id: {'qty': 0, 'avg_price': 0, 'market_name': ''}}
    if 'orders' not in st.session_state:
        st.session_state.orders = [] # list of dicts
    if 'price_history' not in st.session_state:
        st.session_state.price_history = {} # {token_id: [prices]}
    if 'last_refresh' not in st.session_state:
        st.session_state.last_refresh = time.time()
    if 'sentiment_cache' not in st.session_state:
        st.session_state.sentiment_cache = {}

init_state()

# --- API HELPERS ---
@st.cache_data(ttl=60)
def get_active_markets():
    try:
        # Fetching active, non-closed markets from Gamma API
        response = requests.get(f"{GAMMA_API_URL}/markets?active=true&closed=false&limit=30")
        if response.status_code == 200:
            return response.json()
        return []
    except Exception as e:
        return []

def get_orderbook(token_id):
    try:
        response = requests.get(f"{CLOB_API_URL}/book?token_id={token_id}")
        if response.status_code == 200:
            return response.json()
        return None
    except Exception as e:
        return None

# --- SHADOW TRADING ENGINE ---
def execute_shadow_trades(token_id, current_price):
    executed_any = False
    for order in st.session_state.orders:
        if order['status'] == 'OPEN' and order['token_id'] == token_id:
            filled = False
            # Execution condition: price touches or crosses
            if order['side'] == 'BUY' and current_price <= order['price']:
                filled = True
            elif order['side'] == 'SELL' and current_price >= order['price']:
                filled = True
            
            if filled:
                order['status'] = 'FILLED'
                order['filled_at'] = datetime.now().strftime("%H:%M:%S")
                
                qty = order['qty']
                price = order['price'] # Fill at limit price
                
                if order['side'] == 'BUY':
                    st.session_state.balance -= (qty * price)
                    if token_id not in st.session_state.portfolio:
                        st.session_state.portfolio[token_id] = {'qty': 0, 'avg_price': 0, 'market_name': order['market_name']}
                    
                    p = st.session_state.portfolio[token_id]
                    total_cost = (p['qty'] * p['avg_price']) + (qty * price)
                    p['qty'] += qty
                    p['avg_price'] = total_cost / p['qty']
                else:
                    st.session_state.balance += (qty * price)
                    st.session_state.portfolio[token_id]['qty'] -= qty
                    # Clean up empty positions
                    if st.session_state.portfolio[token_id]['qty'] <= 0:
                        del st.session_state.portfolio[token_id]
                
                executed_any = True
                st.toast(f"✅ FILLED: {order['side']} {qty} at {price}", icon="💰")
    return executed_any

# --- AI SENTIMENT ---
def analyze_sentiment(market_title, description, api_key):
    cache_key = f"{market_title}_{description}"
    if cache_key in st.session_state.sentiment_cache:
        return st.session_state.sentiment_cache[cache_key]

    if not api_key:
        return "N/A", "Please provide Gemini API Key in sidebar"
    
    try:
        genai.configure(api_key=api_key)
        model = genai.GenerativeModel('gemini-pro')
        prompt = f"""
        Analyze this Polymarket prediction market:
        Title: {market_title}
        Description: {description}
        
        Provide:
        1. A sentiment score from -1.0 (Extremely Bearish) to 1.0 (Extremely Bullish).
        2. A recommendation (BUY YES, BUY NO, or NEUTRAL).
        3. A one-sentence justification.
        
        Format your response exactly like this:
        Score: [score]
        Rec: [rec]
        Why: [justification]
        """
        response = model.generate_content(prompt)
        res_text = response.text
        
        # Simple parsing
        score = "0.0"
        rec = "NEUTRAL"
        why = res_text
        for line in res_text.split('\n'):
            if line.startswith('Score:'): score = line.split(':')[1].strip()
            if line.startswith('Rec:'): rec = line.split(':')[1].strip()
            if line.startswith('Why:'): why = line.split(':')[1].strip()
        
        result = (score, f"{rec} - {why}")
        st.session_state.sentiment_cache[cache_key] = result
        return result
    except Exception as e:
        return "Error", str(e)

# --- UI LAYOUT ---
st.set_page_config(page_title="Polymarket Shadow Terminal", layout="wide", initial_sidebar_state="expanded")
st.markdown(BLOOMBERG_CSS, unsafe_allow_html=True)

# Top Header
col_h1, col_h2 = st.columns([3, 1])
with col_h1:
    st.title("⚡ POLYMARKET SHADOW TERMINAL")
with col_h2:
    st.markdown(f"<div style='text-align: right; padding-top: 20px;'>{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</div>", unsafe_allow_html=True)

# Sidebar
with st.sidebar:
    st.header("TERMINAL CONFIG")
    gemini_key = st.text_input("Gemini API Key", type="password", help="Needed for AI Sentiment Analysis")
    
    st.divider()
    st.subheader("ACCOUNT SUMMARY")
    st.markdown(f"""
    <div class='metric-card'>
        <small>CASH BALANCE</small><br/>
        <span style='font-size: 24px; color: #ff9900;'>${st.session_state.balance:,.2f}</span>
    </div>
    """, unsafe_allow_html=True)
    
    if st.session_state.portfolio:
        st.subheader("PORTFOLIO")
        for tid, pos in st.session_state.portfolio.items():
            short_name = (pos['market_name'][:30] + '...') if len(pos['market_name']) > 30 else pos['market_name']
            st.markdown(f"""
            <div style='border-bottom: 1px solid #333; padding: 5px 0;'>
                <small>{short_name}</small><br/>
                <b>{pos['qty']} units</b> @ ${pos['avg_price']:.3f}
            </div>
            """, unsafe_allow_html=True)
    
    st.divider()
    if st.button("RESET TERMINAL"):
        for key in list(st.session_state.keys()):
            del st.session_state[key]
        st.rerun()

# Market Selection
markets = get_active_markets()
if not markets:
    st.error("Unable to load markets. Check your connection to Polymarket APIs.")
    st.stop()

market_options = {m['question']: m for m in markets}
selected_question = st.selectbox("SEARCH MARKET", options=list(market_options.keys()))

if selected_question:
    m_data = market_options[selected_question]
    try:
        tokens = json.loads(m_data.get('clobTokenIds', '[]'))
    except:
        tokens = []
        
    if not tokens:
        st.warning("This market does not support CLOB trading.")
    else:
        # We focus on the YES token (usually the first one)
        yes_token = tokens[0]
        book = get_orderbook(yes_token)
        
        # Get current price
        raw_price = book.get('last_trade_price', 0.5) if book else 0.5
        current_price = float(raw_price)
        
        # Update price history
        if yes_token not in st.session_state.price_history:
            st.session_state.price_history[yes_token] = [current_price]
        else:
            if st.session_state.price_history[yes_token][-1] != current_price:
                st.session_state.price_history[yes_token].append(current_price)
        
        if len(st.session_state.price_history[yes_token]) > 100:
            st.session_state.price_history[yes_token].pop(0)

        # Run Shadow Engine
        execute_shadow_trades(yes_token, current_price)

        # UI Columns
        col_main, col_trade = st.columns([2, 1])
        
        with col_main:
            st.subheader(f"MARKET: {selected_question}")
            
            # Sentiment Header
            s_col1, s_col2 = st.columns([1, 3])
            with s_col1:
                if st.button("🤖 ANALYZE"):
                    with st.spinner("Gemini AI Processing..."):
                        score, rec = analyze_sentiment(m_data['question'], m_data.get('description', ''), gemini_key)
            with s_col2:
                if selected_question + "_" + m_data.get('description', '') in st.session_state.sentiment_cache:
                    score, rec = st.session_state.sentiment_cache[selected_question + "_" + m_data.get('description', '')]
                    st.markdown(f"**SENTIMENT:** `{score}` | **REC:** `{rec}`")

            # Main Tabs
            tab_chart, tab_orders = st.tabs(["REAL-TIME CHART", "ORDER LOG"])
            
            with tab_chart:
                fig = go.Figure()
                fig.add_trace(go.Scatter(
                    y=st.session_state.price_history[yes_token], 
                    mode='lines+markers', 
                    name='Price',
                    line=dict(color='#ff9900', width=2),
                    marker=dict(size=4)
                ))
                fig.update_layout(
                    template='plotly_dark', 
                    height=450, 
                    margin=dict(l=0, r=0, t=20, b=0),
                    xaxis=dict(showgrid=False),
                    yaxis=dict(gridcolor='#222')
                )
                st.plotly_chart(fig, use_container_width=True)
            
            with tab_orders:
                if st.session_state.orders:
                    df_o = pd.DataFrame(st.session_state.orders)
                    # Filter for current market for better view
                    df_m = df_o[df_o['token_id'] == yes_token].iloc[::-1]
                    if not df_m.empty:
                        st.dataframe(df_m[['side', 'price', 'qty', 'status', 'timestamp', 'filled_at']], use_container_width=True)
                    else:
                        st.info("No orders for this market.")
                else:
                    st.info("Your order history is empty.")

        with col_trade:
            st.subheader("ORDERBOOK (YES)")
            if book:
                bids = pd.DataFrame(book.get('bids', []))
                asks = pd.DataFrame(book.get('asks', []))
                
                ob_col1, ob_col2 = st.columns(2)
                with ob_col1:
                    st.markdown("<p style='color:#00ff00; font-weight:bold;'>BIDS</p>", unsafe_allow_html=True)
                    if not bids.empty:
                        st.dataframe(bids[['price', 'size']].head(10), height=300)
                    else: st.write("No Bids")
                with ob_col2:
                    st.markdown("<p style='color:#ff0000; font-weight:bold;'>ASKS</p>", unsafe_allow_html=True)
                    if not asks.empty:
                        st.dataframe(asks[['price', 'size']].head(10), height=300)
                    else: st.write("No Asks")
                
                # Trading Form
                st.divider()
                st.subheader("EXECUTION")
                
                trade_side = st.radio("SIDE", ["BUY", "SELL"], horizontal=True)
                
                # Penny Jumping Suggestion
                best_bid = float(bids.iloc[0]['price']) if not bids.empty else 0.0
                best_ask = float(asks.iloc[0]['price']) if not asks.empty else 1.0
                
                if trade_side == "BUY":
                    suggested_price = best_bid + 0.001
                else:
                    suggested_price = best_ask - 0.001
                
                t_price = st.number_input("LIMIT PRICE ($)", value=round(suggested_price, 3), step=0.001, format="%.3f")
                t_qty = st.number_input("QUANTITY (Units)", value=100.0, step=10.0)
                
                if st.button(f"PLACE SHADOW {trade_side} ORDER"):
                    can_place = True
                    if trade_side == "BUY":
                        cost = t_price * t_qty
                        if cost > st.session_state.balance:
                            st.error(f"Insufficient funds. Need ${cost:.2f}")
                            can_place = False
                    else:
                        pos = st.session_state.portfolio.get(yes_token, {}).get('qty', 0)
                        if t_qty > pos:
                            st.error(f"Insufficient position. Have {pos} units.")
                            can_place = False
                    
                    if can_place:
                        st.session_state.orders.append({
                            'token_id': yes_token,
                            'market_name': m_data['question'],
                            'side': trade_side,
                            'price': t_price,
                            'qty': t_qty,
                            'status': 'OPEN',
                            'timestamp': datetime.now().strftime("%H:%M:%S"),
                            'filled_at': None
                        })
                        st.success(f"Order Placed: {trade_side} {t_qty} @ {t_price}")
                        time.sleep(1)
                        st.rerun()
            else:
                st.warning("Orderbook data unavailable.")

# Auto-Refresh Logic (Poll every 3 seconds)
time.sleep(3)
st.rerun()
