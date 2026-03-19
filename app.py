import streamlit as st
import pandas as pd
import requests
import plotly.graph_objects as go
import google.generativeai as genai
from datetime import datetime
import time
import json

# --- CONFIG & STYLING ---
st.set_page_config(page_title="POLY-SHADOW TERMINAL", layout="wide", initial_sidebar_state="expanded")

def apply_custom_style():
    st.markdown("""
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Ubuntu+Mono&display=swap');
        
        :root {
            --bg-color: #0a0a0a;
            --text-color: #d1d1d1;
            --accent-color: #ff9900;
            --up-color: #00ff66;
            --down-color: #ff3333;
            --panel-bg: #141414;
        }

        .stApp {
            background-color: var(--bg-color);
            color: var(--text-color);
        }

        h1, h2, h3, p, span, div, .stMetric label {
            font-family: 'Ubuntu Mono', monospace !important;
        }

        .stMetric {
            background-color: var(--panel-bg);
            border: 1px solid #333;
            padding: 15px;
            border-radius: 2px;
        }

        .stButton>button {
            width: 100%;
            border-radius: 0px;
            background-color: #333;
            color: white;
            border: 1px solid #555;
            font-weight: bold;
        }
        
        .stButton>button:hover {
            border-color: var(--accent-color);
            color: var(--accent-color);
        }

        .buy-button > div > button {
            background-color: #004411 !important;
            border-color: #00ff66 !important;
        }

        .sell-button > div > button {
            background-color: #440011 !important;
            border-color: #ff3333 !important;
        }

        [data-testid="stSidebar"] {
            background-color: #0f0f0f;
            border-right: 1px solid #333;
        }
        
        .status-pill {
            padding: 2px 8px;
            border-radius: 10px;
            font-size: 0.8em;
            background: #222;
        }
    </style>
    """, unsafe_allow_html=True)

apply_custom_style()

# --- CONSTANTS ---
GAMMA_API = "https://gamma-api.polymarket.com"
CLOB_API = "https://clob.polymarket.com"

# --- SESSION STATE ---
if 'balance' not in st.session_state:
    st.session_state.balance = 10000.0
if 'portfolio' not in st.session_state:
    st.session_state.portfolio = {} # {token_id: {qty: float, avg_price: float, symbol: str, market_title: str}}
if 'orders' not in st.session_state:
    st.session_state.orders = [] # [{id, token_id, type, side, price, qty, status, timestamp}]
if 'price_history' not in st.session_state:
    st.session_state.price_history = {} # {token_id: [prices]}

# --- API FUNCTIONS ---
@st.cache_data(ttl=60)
def get_active_markets():
    try:
        resp = requests.get(f"{GAMMA_API}/markets", params={
            "active": "true",
            "closed": "false",
            "limit": 50,
            "order": "volume24hr",
            "ascending": "false"
        })
        markets = resp.json()
        return [m for m in markets if 'clobTokenIds' in m and len(json.loads(m['clobTokenIds'])) >= 2]
    except Exception as e:
        st.error(f"Error fetching markets: {e}")
        return []

def get_market_data(token_id):
    try:
        resp = requests.get(f"{CLOB_API}/book", params={"token_id": token_id})
        return resp.json()
    except:
        return None

# --- TRADING LOGIC ---
def place_shadow_order(token_id, side, price, qty, symbol, market_title):
    cost = price * qty
    if side == "BUY":
        if cost > st.session_state.balance:
            st.toast("Insufficient funds!", icon="⚠️")
            return
    
    order = {
        "id": int(time.time() * 1000),
        "token_id": token_id,
        "symbol": symbol,
        "market_title": market_title,
        "side": side,
        "price": price,
        "qty": qty,
        "status": "OPEN",
        "timestamp": datetime.now().strftime("%H:%M:%S")
    }
    st.session_state.orders.append(order)
    st.toast(f"Shadow Order Placed: {side} {qty} @ {price}")

def process_shadow_trades(token_id, last_price):
    for order in st.session_state.orders:
        if order['status'] == 'OPEN' and order['token_id'] == token_id:
            # Simple execution logic: if last price hits or crosses limit price
            filled = False
            if order['side'] == 'BUY' and last_price <= order['price']:
                filled = True
            elif order['side'] == 'SELL' and last_price >= order['price']:
                filled = True
            
            if filled:
                order['status'] = 'FILLED'
                execute_fill(order)

def execute_fill(order):
    tid = order['token_id']
    qty = order['qty']
    price = order['price']
    
    if order['side'] == 'BUY':
        st.session_state.balance -= (qty * price)
        if tid not in st.session_state.portfolio:
            st.session_state.portfolio[tid] = {
                'qty': 0, 'avg_price': 0, 
                'symbol': order['symbol'], 
                'market_title': order['market_title']
            }
        
        p = st.session_state.portfolio[tid]
        new_qty = p['qty'] + qty
        p['avg_price'] = ((p['qty'] * p['avg_price']) + (qty * price)) / new_qty
        p['qty'] = new_qty
    else:
        # Check if they have the tokens to sell
        p = st.session_state.portfolio.get(tid)
        if p and p['qty'] >= qty:
            st.session_state.balance += (qty * price)
            p['qty'] -= qty
            if p['qty'] <= 0:
                del st.session_state.portfolio[tid]
        else:
            order['status'] = 'CANCELLED (Insufficient Tokens)'

# --- AI ANALYSIS ---
def get_ai_sentiment(title, description, api_key):
    if not api_key:
        return "N/A", "Please provide Gemini API Key"
    try:
        genai.configure(api_key=api_key)
        model = genai.GenerativeModel('gemini-1.5-flash')
        prompt = f"""
        Analyze the following Polymarket prediction market:
        Title: {title}
        Description: {description}
        
        Provide a sentiment score from -1 (Extremely Bearish/No) to 1 (Extremely Bullish/Yes) 
        and a 1-sentence recommendation.
        Return in JSON format: {{"score": float, "reason": "string"}}
        """
        response = model.generate_content(prompt)
        data = json.loads(response.text.strip().replace('```json', '').replace('```', ''))
        return data['score'], data['reason']
    except Exception as e:
        return 0, f"Analysis Error: {str(e)}"

# --- UI ---
def main():
    st.sidebar.title("💎 POLY-SHADOW")
    st.sidebar.markdown(f"**Balance:** `${st.session_state.balance:,.2f}`")
    
    gemini_key = st.sidebar.text_input("Gemini API Key", type="password")
    
    if st.sidebar.button("Reset Account"):
        st.session_state.balance = 10000.0
        st.session_state.portfolio = {}
        st.session_state.orders = []
        st.rerun()

    markets = get_active_markets()
    market_titles = {m['question']: m for m in markets}
    selected_title = st.selectbox("Select Market", options=list(market_titles.keys()))
    
    if selected_title:
        m_data = market_titles[selected_title]
        tokens = json.loads(m_data['clobTokenIds'])
        # Simplified: index 0 is YES, index 1 is NO
        yes_token = tokens[0]
        no_token = tokens[1]
        
        col1, col2 = st.columns([2, 1])
        
        with col1:
            st.subheader(selected_title)
            
            # Fetch data for YES token primarily
            book = get_market_data(yes_token)
            if book:
                last_price = float(book.get('last_trade_price', 0.5))
                bids = book.get('bids', [])
                asks = book.get('asks', [])
                
                best_bid = float(bids[0]['price']) if bids else 0.0
                best_ask = float(asks[0]['price']) if asks else 1.0
                
                # Update history for chart
                if yes_token not in st.session_state.price_history:
                    st.session_state.price_history[yes_token] = []
                st.session_state.price_history[yes_token].append(last_price)
                if len(st.session_state.price_history[yes_token]) > 50:
                    st.session_state.price_history[yes_token].pop(0)
                
                # Process trades
                process_shadow_trades(yes_token, last_price)
                
                # Chart
                fig = go.Figure()
                fig.add_trace(go.Scatter(y=st.session_state.price_history[yes_token], mode='lines+markers', name='Price', line=dict(color='#00ff66')))
                fig.update_layout(
                    height=300, margin=dict(l=0, r=0, t=0, b=0),
                    paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
                    xaxis=dict(showgrid=False), yaxis=dict(showgrid=True, gridcolor='#333')
                )
                st.plotly_chart(fig, use_container_width=True)

                # Orderbook display
                c_bid, c_ask = st.columns(2)
                with c_bid:
                    st.markdown("<p style='color:#00ff66'>BIDS (YES)</p>", unsafe_allow_html=True)
                    df_bids = pd.DataFrame(bids[:5]) if bids else pd.DataFrame(columns=['price', 'size'])
                    st.dataframe(df_bids, hide_index=True)
                with c_ask:
                    st.markdown("<p style='color:#ff3333'>ASKS (YES)</p>", unsafe_allow_html=True)
                    df_asks = pd.DataFrame(asks[:5]) if asks else pd.DataFrame(columns=['price', 'size'])
                    st.dataframe(df_asks, hide_index=True)
            else:
                st.warning("Orderbook currently unavailable for this token.")

        with col2:
            st.markdown("### AI SENTIMENT")
            if st.button("Run Sentiment Analysis"):
                with st.spinner("Gemini analyzing..."):
                    score, reason = get_ai_sentiment(m_data['question'], m_data['description'], gemini_key)
                    st.metric("Sentiment Score", f"{score:+.2f}")
                    st.info(reason)
            
            st.markdown("---")
            st.markdown("### QUICK TRADE")
            side = st.radio("Side", ["BUY", "SELL"], horizontal=True)
            qty = st.number_input("Quantity", min_value=1.0, value=10.0, step=1.0)
            
            # Penny Jumping Strategy
            st.markdown("#### Penny Jumping")
            if book and bids and asks:
                pj_buy = best_bid + 0.01 if best_bid < 0.99 else 0.99
                pj_sell = best_ask - 0.01 if best_ask > 0.01 else 0.01
                st.write(f"Jump Bid: {pj_buy:.2f} | Jump Ask: {pj_sell:.2f}")
                if st.button("Apply PJ Price"):
                    st.session_state.pj_price = pj_buy if side == "BUY" else pj_sell
            
            price_val = st.number_input("Limit Price", min_value=0.01, max_value=0.99, value=st.session_state.get('pj_price', 0.50), step=0.01)
            
            if st.button("Place Shadow Order", use_container_width=True):
                place_shadow_order(yes_token, side, price_val, qty, "YES", m_data['question'])

    st.markdown("---")
    t1, t2 = st.tabs(["💼 PORTFOLIO", "📜 OPEN ORDERS"])
    
    with t1:
        if st.session_state.portfolio:
            pdf = pd.DataFrame.from_dict(st.session_state.portfolio, orient='index')
            st.table(pdf)
        else:
            st.write("No active positions.")
            
    with t2:
        if st.session_state.orders:
            odf = pd.DataFrame(st.session_state.orders)
            st.table(odf.sort_values('id', ascending=False))
        else:
            st.write("No orders found.")

    # Refresh hack
    time.sleep(3)
    st.rerun()

if __name__ == "__main__":
    main()
